"""Things that went wrong in other programs that read sitemaps and robots.txt, from their bug reports"""
import time

import pytest

from changedetectionio_sitemap_robots_monitor import robots, sitemap
from changedetectionio_sitemap_robots_monitor.crawler import SiteUnreachable
from fake_site import HOST, Site, changes, full_report, index, urlset

NS = 'xmlns="http://www.sitemaps.org/schemas/sitemap/0.9"'


def access(text, *urls):
    urls = urls or (f'{HOST}/a',)
    return {who['token']: who['state'] for who in robots.access(robots.parse(text.encode()), urls, len(urls))}


# --- robots.txt

@pytest.mark.parametrize('line', ['Crawl-delay: 10', f'Sitemap: {HOST}/s.xml', 'Content-Signal: search=yes', 'Something: else', '', '# a comment'])
def test_only_rules_end_the_list_of_user_agents(line):
    who = access(f'User-agent: Googlebot\n{line}\nUser-agent: Bingbot\nDisallow: /\n')
    assert (who['Googlebot'], who['Bingbot'], who['GPTBot']) == ('blocked', 'blocked', 'allowed')


def test_everybody_gets_the_rules_of_a_bad_bot():
    """Looks fine, and blocks Google"""
    text = 'User-agent: *\nCrawl-delay: 10\n\nUser-agent: BadBot\nDisallow: /\n'
    assert access(text)['Googlebot'] == 'blocked'
    problem = robots.parse(text.encode()).problems.items['robots_shared']
    assert problem['n'] == 1 and problem['example'] == 'line 1, "User-agent: *"'


@pytest.mark.parametrize('text', [
    'User-agent: GPTBot\nUser-agent: CCBot\nDisallow: /\n',
    'User-agent: GPTBot\n# and\nUser-agent: CCBot\nDisallow: /\n',
    'User-agent: *\nCrawl-delay: 10\nDisallow:\n\nUser-agent: BadBot\nDisallow: /\n',
    'User-agent: *\nContent-Signal: search=yes\nAllow: /\n\nUser-agent: GPTBot\nDisallow: /\n',
])
def test_groups_that_are_meant_like_that(text):
    assert 'robots_shared' not in robots.parse(text.encode()).problems.items
    assert access(text)['Googlebot'] == 'allowed'


@pytest.mark.parametrize('name, state', [
    ('Googlebot', 'blocked'), ('GOOGLEBOT', 'blocked'), ('Googlebot/2.1', 'blocked'), ('Googlebot Images', 'blocked'), ('Googlebot*', 'blocked'), ('*', 'blocked'),
    ('Google', 'allowed'), ('Googlebot-News', 'allowed'), ('bot', 'allowed'), ('Mozilla/5.0 (compatible; Googlebot/2.1)', 'allowed')])
def test_name_of_a_crawler(name, state):
    assert access(f'User-agent: {name}\nDisallow: /\n')['Googlebot'] == state


def test_two_groups_for_the_same_crawler_are_one():
    who = access('User-agent: Googlebot\nDisallow: /a\n\nUser-agent: Googlebot/2.1\nDisallow: /b\n', f'{HOST}/a', f'{HOST}/b')
    assert who['Googlebot'] == 'blocked'


@pytest.mark.parametrize('rules, path, state', [
    ('Disallow: //debug/*', '/a', 'allowed'), ('disallow:/', '/a', 'blocked'), ('Disallow: /', '', 'blocked'), ('Disallow: /a\nDisallow:', '/a', 'blocked'),
    ('Disallow: /foo/baz', '/foo/%62%61%7A', 'blocked'), ('Disallow: /\u00e4', '/%C3%A4', 'blocked'), ('Disallow: /%c3%a4', '/\u00e4', 'blocked'),
    ('Disallow: */$', '/a/b/', 'blocked'), ('Disallow: /*.html$', '/a.html/b.html', 'blocked'), ('Disallow: /\nAllow: /$', '/', 'allowed'),
    ('Allow: /*/filter/page=*/$\nDisallow: /', '/1/filter/page=5/', 'allowed'), ('Disallow: /x?b=', '/x?b=1', 'blocked')])
def test_rules(rules, path, state):
    assert access(f'User-agent: *\n{rules}\n', HOST + path)['Googlebot'] == state


@pytest.mark.parametrize('rule, target, yes', [
    ('/a', '/ab', True), ('/a$', '/ab', False), ('/a$', '/a', True), ('/*/$', '/a/b/', True), ('*/$', '/a/', True), ('/a*a$', '/a', False), ('/a*a$', '/aa', True),
    ('/a*', '/a', True), ('/*b*c', '/xbxc', True), ('/*c*b', '/xbxc', False), ('*', '/', True), ('/a**b', '/ab', True), ('/a*$', '/abc', True)])
def test_matches(rule, target, yes):
    assert robots._matches(rule, target) is yes


def test_a_rule_that_takes_forever():
    started = time.monotonic()
    assert access('User-agent: *\nDisallow: /' + '*a' * 40 + '*b\nDisallow: /', f'{HOST}/{"a" * 2000}')['Googlebot'] == 'blocked'
    assert time.monotonic() - started < 2


# --- Sitemaps

def test_urlset_in_a_urlset():
    result = sitemap.parse(f'<urlset {NS}><urlset><url><loc>{HOST}/a</loc></url><url><loc>{HOST}/b</loc></url></urlset></urlset>'.encode())
    assert [url for url, _ in result.entries] == [f'{HOST}/a', f'{HOST}/b']
    assert list(result.problems.items) == ['nested_root']


def test_two_addresses_in_one_entry_of_an_index():
    result = sitemap.parse(f'<sitemapindex {NS}><sitemap><loc>{HOST}/1.xml</loc><loc>{HOST}/2.xml</loc></sitemap></sitemapindex>'.encode())
    assert {url for url, _ in result.entries} == {f'{HOST}/1.xml', f'{HOST}/2.xml'}
    assert 'loc_twice' in result.problems.items


def test_invisible_characters():
    result = sitemap.parse(f'<urlset {NS}><url><loc>\u00a0{HOST}/a\u200b</loc></url><url><loc>\ufeff{HOST}/b</loc></url></urlset>'.encode())
    assert [url for url, _ in result.entries] == [f'{HOST}/a', f'{HOST}/b']
    assert result.problems.items['loc_invisible']['n'] == 2


def shop(to, body=None, **more):
    """The numbers in the address of a webshop's sitemap are of its first and last product"""
    path = f'/sitemap_products_1.xml?from=1&to={to}'
    return Site({'/robots.txt': f'Sitemap: {HOST}/sitemap.xml', '/sitemap.xml': index(path.replace('&', '&amp;'), '/pages.xml'),
                 path: body or urlset('/products/a', '/products/b'), '/pages.xml': urlset('/about'), **more})


def test_only_the_query_of_a_sitemap_changes():
    old = shop(5).data()
    found = changes(old, shop(6).data(previous=old))
    assert not any(found.values()), found


def test_the_query_of_a_sitemap_changes_and_it_fails():
    old = shop(5).data()
    new = shop(6, body=500).data(previous=old)
    assert new['total'] == 3 and not changes(old, new)['removed'].total
    assert 'removed' not in full_report(new)


def test_the_query_says_which_sitemap_it_is():
    def site(*pages):
        return Site({'/robots.txt': '\n'.join(f'Sitemap: {HOST}/s.xml?page={n}' for n in pages), **{f'/s.xml?page={n}': urlset(f'/{n}') for n in pages}})
    old = site(1, 2).data()
    found = changes(old, site(1, 3, 4).data(previous=old))
    assert len([text for text in found['other'] if text.startswith(('new sitemap file', 'sitemap file is gone'))]) == 3


def test_a_sitemap_that_redirects_to_its_index():
    site = Site({'/robots.txt': f'Sitemap: {HOST}/sitemap.xml', '/sitemap.xml': index('/a.xml', '/b.xml'), '/a.xml': urlset('/1'), '/b.xml': (f'{HOST}/sitemap.xml',)})
    assert site.data()['total'] == 1 and len(site.asked) < 8


@pytest.mark.parametrize('url', [f'{HOST}/en', f'{HOST}/en/', f'{HOST}/en/index.html'])
def test_website_in_a_directory(url):
    assert Site({'/en/sitemap.xml': urlset('/en/a')}).data(url)['total'] == 1


@pytest.mark.parametrize('name', ['sitemap.xml', 'sitemap_index.xml', 'wp-sitemap.xml', 'sitemap-index.xml'])
def test_usual_names(name):
    assert Site({f'/{name}': urlset('/a')}).data()['total'] == 1


def test_no_sitemap_anywhere():
    site = Site()
    with pytest.raises(SiteUnreachable, match='No sitemap found'):
        site.data()
    assert len(site.asked) == 5, "robots.txt and the usual names, each once"


@pytest.mark.parametrize('namespace', ['', 'xmlns="https://www.sitemaps.org/schemas/sitemap/0.9"', 'xmlns="http://www.google.com/schemas/sitemap/0.84"', NS])
def test_no_or_another_namespace(namespace):
    result = sitemap.parse(f'<urlset {namespace}><url><loc>{HOST}/a</loc><lastmod>2026-01-02</lastmod></url></urlset>'.encode())
    assert result.entries == [(f'{HOST}/a', '2026-01-02')]
    assert ('namespace' in result.problems.items) is (namespace != NS)


def test_prefix():
    result = sitemap.parse(b'<s:urlset xmlns:s="http://www.sitemaps.org/schemas/sitemap/0.9"><s:url><s:loc>https://example.com/a</s:loc></s:url></s:urlset>')
    assert [url for url, _ in result.entries] == ['https://example.com/a'] and not result.problems.items


def test_the_address_of_an_image_is_not_the_page():
    result = sitemap.parse(f'<urlset {NS} xmlns:image="http://www.google.com/schemas/sitemap-image/1.1"><url><image:image><image:loc>{HOST}/x.png</image:loc>'
                           f'</image:image><image:loc>{HOST}/y.png</image:loc><loc>{HOST}/a</loc></url></urlset>'.encode())
    assert [url for url, _ in result.entries] == [f'{HOST}/a']
