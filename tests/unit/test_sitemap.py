"""The parser: what it accepts, what it says is wrong, and that a hostile file does no harm"""
import gzip
import tracemalloc
from datetime import datetime, timezone

import pytest

from changedetectionio_sitemap_robots_monitor import sitemap
from fake_site import gz, index, urlset

NOW = datetime(2026, 12, 16, tzinfo=timezone.utc)


def parse(text):
    return sitemap.parse(text if isinstance(text, bytes) else text.encode(), now=NOW)


def problems(text):
    return set(parse(text).problems.items)


def test_reads_every_format():
    assert parse(urlset('/a', '/b', lastmod='2026-01-02')).entries == [('https://example.com/a', '2026-01-02'), ('https://example.com/b', '2026-01-02')]
    assert parse(gz(urlset('/a'))).entries == [('https://example.com/a', None)]
    assert parse('https://example.com/a\n\nhttps://example.com/b\n').entries == [('https://example.com/a', None), ('https://example.com/b', None)]
    assert parse(index('/one.xml')).kind == 'index'
    assert parse('﻿' + urlset('/a')).entries
    assert problems(urlset('/a', '/b')) == set()


def test_entities_and_spaces_in_an_address():
    assert parse(urlset('/?a=1&amp;b=2')).entries[0][0] == 'https://example.com/?a=1&b=2'
    assert parse(urlset('/a').replace('<loc>', '<loc>\n  ').replace('</loc>', '\n</loc>')).entries[0][0] == 'https://example.com/a'


@pytest.mark.parametrize('content, kind', [
    ('<!DOCTYPE html><html><body>Not found</body></html>', 'html'),
    ('<html><head></head></html>', 'html'),
    ('', 'empty'),
    ('  \n ', 'empty'),
    ('<rss version="2.0"><channel/></rss>', 'feed'),
    ('<feed xmlns="http://www.w3.org/2005/Atom"/>', 'feed'),
    ('<something/>', 'other'),
    ('Hello there', 'other'),
    (b'\x89PNG\r\n\x1a\n\xff\xfe', 'other'),
    (urlset('/a', '/b')[:-30], 'broken'),
    (gz(urlset('/a'))[:-12], 'broken'),
    (b'\x1f\x8b garbage', 'broken'),
])
def test_says_what_it_is_instead(content, kind):
    with pytest.raises(sitemap.NotASitemap) as e:
        parse(content)
    assert e.value.kind == kind


def test_entities_are_never_resolved():
    for doctype in ('<!DOCTYPE urlset [<!ENTITY x SYSTEM "file:///etc/passwd">]>',
                    '<!DOCTYPE urlset [<!ENTITY a "aaaaaaaaaa"><!ENTITY x "&a;&a;&a;&a;">]>'):
        with pytest.raises(sitemap.NotASitemap):
            parse(doctype + '<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9"><url><loc>https://example.com/&x;</loc></url></urlset>')


def test_a_gzip_bomb_stops_at_the_limit():
    bomb = gzip.compress(b' ' * 200_000_000)
    tracemalloc.start()
    with pytest.raises(sitemap.NotASitemap) as e:
        parse(bomb)
    peak = tracemalloc.get_traced_memory()[1]
    tracemalloc.stop()
    assert e.value.kind == 'too_large'
    assert peak < 3 * sitemap.MAX_BYTES


@pytest.mark.parametrize('value, ok', [
    ('2026', True), ('2026-12', True), ('2026-12-31', True), ('2026-12-31T10:00Z', True), ('2026-12-31T10:00:00+01:00', True),
    ('2026-12-31T10:00:00.1234567Z', True), ('2026-12-31T10:00:00', False), ('2026-13-01', False), ('31-12-2026', False), ('2026-12-31 10:00:00', False), ('', False),
])
def test_lastmod(value, ok):
    assert bool(sitemap.parse_lastmod(value)) is ok


@pytest.mark.parametrize('text, problem', [
    (urlset('/a').replace('xmlns="http://www.sitemaps.org/schemas/sitemap/0.9" ', ''), 'namespace'),
    (urlset('/a').replace('sitemaps.org/schemas/sitemap/0.9', 'google.com/schemas/sitemap/0.84'), 'namespace'),
    (urlset(), 'empty'),
    ('\n' + urlset('/a'), 'leading_space'),
    (urlset('/a', extra='<loc>https://example.com/2</loc>'), 'loc_twice'),
    (urlset('/a').replace('https://example.com/a', ''), 'loc_missing'),
    (urlset('/a').replace('https://example.com/a', '/a'), 'loc_invalid'),
    (urlset('/' + 'a' * 2100), 'loc_long'),
    (urlset('/a', lastmod='yesterday'), 'lastmod_invalid'),
    (urlset('/a', lastmod='2027-05-01'), 'lastmod_future'),
    (urlset('/a', extra='<changefreq>sometimes</changefreq>'), 'changefreq'),
    (urlset('/a', extra='<priority>5</priority>'), 'priority'),
    (urlset('/a', extra='<priority>high</priority>'), 'priority'),
    (urlset(*[f'/{i}' for i in range(30)], lastmod='2026-12-01'), 'lastmod_same'),
    (urlset('/a', extra='<image:image></image:image>'), 'image_loc'),
    (urlset('/a', extra='<image:image><image:loc>x</image:loc><image:caption>x</image:caption></image:image>'), 'image_dropped'),
    (urlset('/a', extra='<image:image><image:loc>x</image:loc></image:image>' * 1001), 'image_many'),
    (urlset('/a', extra='<news:news><news:title>x</news:title></news:news>'), 'news_missing'),
    (urlset('/a', extra='<news:news><news:publication_date>2026-11-01</news:publication_date></news:news>'), 'news_old'),
    (urlset('/a', extra='<video:video><video:title>x</video:title></video:video>'), 'video_missing'),
    ('https://example.com/a\nnot a url', 'text_line'),
])
def test_problem_is_found(text, problem):
    assert problem in problems(text)


def test_languages_that_do_not_point_back():
    def page(path, *others):
        links = ''.join(f'<xhtml:link rel="alternate" hreflang="x" href="https://example.com{o}"/>' for o in others)
        return urlset(path, extra=links).split('<url>')[1].split('</urlset>')[0]
    head, tail = urlset().split('</urlset>')[0], '</urlset>'
    assert 'hreflang_return' in problems(head + '<url>' + page('/en', '/en', '/de') + '<url>' + page('/de', '/de') + tail)
    assert 'hreflang_return' not in problems(head + '<url>' + page('/en', '/en', '/de') + '<url>' + page('/de', '/de', '/en') + tail)


def test_many_bad_values_are_one_problem_with_a_count():
    result = parse(urlset('/a', '/b', '/c', lastmod='soon'))
    assert result.problems.items['lastmod_invalid']['n'] == 3
    assert len(result.entries) == 3
    assert all(lastmod is None for _, lastmod in result.entries)


def test_the_largest_allowed_file():
    result = parse(urlset(*[f'/products/{i}' for i in range(50_000)]))
    assert len(result.entries) == 50_000 and 'too_many' not in result.problems.items
    assert 'too_many' in problems(urlset(*[f'/products/{i}' for i in range(50_001)]))
