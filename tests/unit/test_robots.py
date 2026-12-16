import pytest

from changedetectionio_sitemap_robots_monitor import robots

URLS = [f'https://example.com{p}' for p in ('/', '/shop/a', '/shop/b', '/shop/ok', '/blog/x')]


def parse(text):
    return robots.parse(text.encode())


def who(text, token, urls=URLS):
    return next(w for w in robots.access(parse(text), urls, len(urls)) if w['token'] == token)


def test_reads_groups_and_sitemaps():
    result = parse('User-agent: A\nUser-agent: B\nDisallow: /x # why\nAllow: /x/y\n\nUser-agent: *\nDisallow:\nSitemap: https://example.com/s.xml\nSITEMAP: https://example.com/s.xml')
    assert result.groups == {'a': ['Disallow: /x', 'Allow: /x/y'], 'b': ['Disallow: /x', 'Allow: /x/y'], '*': ['Disallow:']}
    assert result.sitemaps == ['https://example.com/s.xml']
    assert not result.problems.items


@pytest.mark.parametrize('text, problem', [
    ('<!DOCTYPE html><html></html>', 'robots_html'),
    ('User-agent: *\nDissalow: /', 'robots_unknown'),
    ('just words', 'robots_unknown'),
    ('Disallow: /x', 'robots_no_agent'),
    ('Sitemap: /sitemap.xml', 'robots_sitemap'),
    ('# ' + 'x' * 600_000, 'robots_large'),
])
def test_problem_is_found(text, problem):
    assert problem in parse(text).problems.items


def test_a_typing_mistake_is_explained():
    assert 'is that Disallow?' in parse('User-agent: *\nDissalow: /').problems.items['robots_unknown']['example']


def test_who_is_blocked():
    text = 'User-agent: *\nDisallow: /shop\nAllow: /shop/ok\n\nUser-agent: GPTBot\nDisallow: /'
    assert who(text, 'GPTBot')['state'] == 'blocked'
    google = who(text, 'Googlebot')
    assert (google['state'], google['blocked'], google['total'], google['rules']) == ('partly', 2, 5, [('/shop', 2)])
    assert who('', 'GPTBot')['state'] == 'allowed'
    assert who('User-agent: *\nDisallow: /', 'OAI-SearchBot', urls=[])['state'] == 'blocked'


def test_the_rule_that_counts_is_named():
    rules = who('User-agent: *\nDisallow: /*.pdf$\nDisallow: /shop/a', 'Googlebot', URLS + ['https://example.com/blog/x.pdf'])['rules']
    assert dict(rules) == {'/shop/a': 1, '/*.pdf$': 1}


def test_what_cloudflare_added():
    text = '# BEGIN Cloudflare Managed content\nUser-agent: GPTBot\nDisallow: /\n# END Cloudflare Managed Content\nUser-agent: CCBot\nDisallow: /'
    assert who(text, 'GPTBot')['cloudflare'] is True
    assert who(text, 'CCBot')['cloudflare'] is False


def test_order_and_comments_are_no_change():
    before = parse('User-agent: *\nDisallow: /a\nDisallow: /b').groups
    assert robots.rule_changes(before, parse('# hello\nUser-Agent: *\n\nDisallow: /b\nDisallow: /a').groups) == []
    assert robots.rule_changes(before, parse('User-agent: *\nDisallow: /a\nDisallow: /c').groups) == [('removed', '*', 'Disallow: /b'), ('added', '*', 'Disallow: /c')]
