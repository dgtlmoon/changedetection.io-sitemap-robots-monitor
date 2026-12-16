"""Where the sitemaps are found, and reading in parts: the result must not depend on how many parts it took"""
import asyncio
import json

import pytest
from changedetectionio.plugin_api import UrlFetchFailed

from changedetectionio_sitemap_robots_monitor import compare, crawler, settings
from fake_site import HOST, Site, full_report, index, new_round_store, urlset


def files(state):
    return {f['final'].removeprefix(HOST): f['state'] for f in state['files'].values()}


def urls(site):
    return sorted(u.removeprefix(HOST) for u in site.store.urls)


# --- where it looks ---

def test_website_uses_robots_txt():
    site = Site({'/robots.txt': f'Sitemap: {HOST}/a.xml\nSitemap: {HOST}/b.xml', '/a.xml': urlset('/1'), '/b.xml': urlset('/2'), '/sitemap.xml': urlset('/no')})
    site.read()
    assert urls(site) == ['/1', '/2']
    assert site.asked == [f'{HOST}/robots.txt', f'{HOST}/a.xml', f'{HOST}/b.xml']


@pytest.mark.parametrize('robots', [404, 410, 'User-agent: *\nDisallow:', '<html>Not found</html>'])
def test_without_a_sitemap_line_it_tries_the_usual_places(robots):
    site = Site({'/robots.txt': robots, '/sitemap.xml': urlset('/1')})
    site.read()
    assert urls(site) == ['/1']
    site = Site({'/robots.txt': robots, '/sitemap.xml': '<html>Oops</html>', '/sitemap_index.xml': urlset('/2')})
    site.read()
    assert urls(site) == ['/2']


def test_nothing_found_lists_what_was_tried():
    with pytest.raises(crawler.SiteUnreachable) as e:
        Site({}).read()
    for path in ('/robots.txt', '/sitemap.xml', '/sitemap_index.xml'):
        assert HOST + path in str(e.value)


def test_one_sitemap_is_only_that_one():
    site = Site({'/robots.txt': f'Sitemap: {HOST}/other.xml', '/mine.xml': urlset('/1'), '/other.xml': urlset('/2')})
    site.read(f'{HOST}/mine.xml')
    assert urls(site) == ['/1']
    assert f'{HOST}/other.xml' not in site.asked


def test_a_typed_sitemap_that_is_gone_is_an_error_not_another_sitemap():
    site = Site({'/robots.txt': f'Sitemap: {HOST}/other.xml', '/other.xml': urlset('/2')})
    with pytest.raises(crawler.SiteUnreachable, match='404'):
        site.read(f'{HOST}/mine.xml')


def test_content_decides_for_an_address_without_xml():
    site = Site({'/sitemap.php?id=1': urlset('/1'), '/blog': '<html>Blog</html>', '/robots.txt': 404, '/sitemap.xml': urlset('/all')})
    site.read(f'{HOST}/sitemap.php?id=1')
    assert urls(site) == ['/1']
    site.read(f'{HOST}/blog')
    assert urls(site) == ['/all']


def test_robots_txt_as_the_address():
    site = Site({'/robots.txt': f'Sitemap: {HOST}/a.xml', '/a.xml': urlset('/1')})
    site.read(f'{HOST}/robots.txt')
    assert urls(site) == ['/1']
    site = Site({'/shop/robots.txt': f'Sitemap: {HOST}/a.xml', '/a.xml': urlset('/1')})
    assert 'robots_place' in site.data(f'{HOST}/shop/robots.txt')['problems']


def test_redirect_to_www():
    www = 'https://www.example.com'
    site = Site({'/robots.txt': (f'{www}/robots.txt',), f'{www}/robots.txt': 'User-agent: *\nDisallow:', f'{www}/sitemap.xml': urlset(f'{www}/1')})
    state = site.read()
    assert state['robots']['url'] == f'{www}/robots.txt'
    assert list(state['files']) == [f'{www}/sitemap.xml']


def test_robots_txt_that_fails_uses_the_sitemaps_of_last_time():
    site = Site({'/robots.txt': 503, '/special.xml': urlset('/1'), '/sitemap.xml': urlset('/other')})
    site.read(remembered=[f'{HOST}/special.xml'])
    assert urls(site) == ['/1']
    site.read()
    assert urls(site) == ['/other']


def test_loops_and_the_same_file_twice():
    site = Site({'/robots.txt': f'Sitemap: {HOST}/i.xml\nSitemap: {HOST}/copy.xml', '/i.xml': index('/i.xml', '/j.xml', '/a.xml'),
                 '/j.xml': index('/i.xml', '/a.xml'), '/a.xml': urlset('/1'), '/copy.xml': (f'{HOST}/a.xml',)})
    state = site.read()
    assert urls(site) == ['/1']
    assert len(state['files']) == 4 and len(site.asked) == 6
    assert 'nested_index' in state['files'][f'{HOST}/j.xml']['problems']


def test_endless_indexes_stop():
    class Endless(Site):
        async def fetch(self, url, **kwargs):
            self[url] = index(f'{url}x.xml', '/a.xml') if url.endswith('x.xml') else self.pages.get(url, 404)
            return await super().fetch(url, **kwargs)
    site = Endless({'/robots.txt': f'Sitemap: {HOST}/x.xml', '/a.xml': urlset('/1')})
    site.read()
    assert urls(site) == ['/1']
    assert len(site.asked) < 10


def test_limits_are_told_and_not_fetched():
    many = [f'/s{i}.xml' for i in range(20)]
    site = Site({'/robots.txt': f'Sitemap: {HOST}/i.xml', '/i.xml': index(*many), **{p: urlset(f'/page{p}', f'/more{p}') for p in many}})
    state = site.read(max_files=5)
    assert len(site.asked) == 6
    assert list(files(state).values()).count('limit') == 16

    site.asked.clear()
    state = site.read(max_urls=10)
    assert list(files(state).values()).count('limit') == 15 and len(site.asked) == 7
    data = compare.build(site.store, state, None, 0)
    assert 'limited' in data['problems'] and data['total'] == 10


def test_stops_asking_a_site_that_is_down():
    site = Site({'/robots.txt': f'Sitemap: {HOST}/i.xml', '/i.xml': index(*[f'/s{i}.xml' for i in range(50)]), **{f'/s{i}.xml': 429 for i in range(50)}})
    with pytest.raises(crawler.SiteUnreachable, match='429'):
        site.read()
    assert len(site.asked) == 2 + crawler.FAILED_IN_A_ROW


# --- in parts ---

def large_site(**kwargs):
    children = [f'/s{i}.xml' for i in range(30)]
    pages = {'/robots.txt': f'User-agent: GPTBot\nDisallow: /\nSitemap: {HOST}/i.xml', '/i.xml': index(*children)}
    pages |= {p: urlset(*[f'/part{n}/{i}' for i in range(5)]) for n, p in enumerate(children)}
    pages['/s3.xml'] = 404
    pages['/s4.xml'] = urlset('/part0/0', '/part4/x')  # Listed twice
    pages['/s5.xml'] = '<broken'
    return Site(pages, **kwargs)


def read_in_parts(site, max_time, between=lambda state, part: None):
    state, parts = crawler.new_round(HOST, 'key', 1000), 1
    site.store = new_round_store()
    while not site.part(state, site.store, max_time=max_time):
        state = json.loads(json.dumps(state))  # As from disk, the app can be restarted between the parts
        between(state, parts)
        parts += 1
        assert parts < 200
    return state, parts


def report_of(site, state):
    return full_report(compare.build(site.store, json.loads(json.dumps(state)), None, 0))


@pytest.mark.parametrize('max_time', [1, 3.5, 4, 5, 7, 10, 17, 31, 33, 40, 1000])
def test_the_report_is_the_same_however_many_parts(max_time):
    in_one, site = large_site(), large_site()
    expected, parts = read_in_parts(in_one, 10_000)
    assert parts == 1
    state, parts = read_in_parts(site, max_time)
    assert report_of(site, state) == report_of(in_one, expected)
    assert len(site.asked) == len(set(site.asked)), "nothing is read twice"
    if max_time < 10:
        assert parts > 3


def test_every_part_reads_something_even_without_time():
    site = large_site(seconds=100)
    site.seconds = 1
    _, parts = read_in_parts(site, 0.001)
    assert parts == len(site.asked)


def test_a_slow_file_gets_the_whole_time_of_the_next_part():
    site = Site({'/robots.txt': f'Sitemap: {HOST}/a.xml\nSitemap: {HOST}/slow.xml', '/a.xml': urlset('/1'),
                 '/slow.xml': {'seconds': 30, 'answer': urlset('/2')}})
    state, parts = read_in_parts(site, 31)
    assert parts == 2
    assert urls(site) == ['/1', '/2']
    # Too slow even with all of the time: that is told, and it does not go on for ever
    site['/slow.xml'] = {'seconds': 300, 'answer': urlset('/2')}
    state, parts = read_in_parts(site, 31)
    assert files(state)['/slow.xml'] == 'failed' and parts <= 3


def test_status_says_how_far_it_is():
    site, seen = large_site(), []
    state = crawler.new_round(HOST, 'key', 1000)
    everything = settings.UrlFilter(settings.with_defaults({}))
    asyncio.run(crawler.Crawler(state, new_round_store(), everything, site.fetch, request_timeout=45, max_time=12, max_files=2000, max_urls=250_000, progress=seen.append, clock=site.clock).run())
    assert seen[0] == 'Reading robots.txt' and 'Reading sitemaps, 1 of 31' in seen
    assert crawler.Crawler(state, None, None, site.fetch, 45, 12, 2000, 250_000).status_text() == f"Reading sitemaps, {len(state['files'])} of 31"


def test_a_round_is_not_used_for_ever():
    state = crawler.new_round(HOST, 'key', 1000)
    assert crawler.is_usable(state, 'key', 1000 + 3600)
    assert not crawler.is_usable(state, 'key', 1000 + crawler.MAX_ROUND_AGE)
    assert not crawler.is_usable(state, 'other filters', 1001)
    assert not crawler.is_usable(state, 'key', 1)  # The clock was set back
    assert not crawler.is_usable(None, 'key', 1000)


def test_failures_in_the_middle_keep_the_old_pages():
    site = large_site()
    old = site.data()
    site['/s7.xml'] = UrlFetchFailed(url='x', message='connection reset')
    new = site.data(previous=old, max_time=5)
    assert list(new['urls']) == list(old['urls'])
