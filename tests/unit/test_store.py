"""What is remembered of a site, for later"""
import pytest

from changedetectionio_sitemap_robots_monitor import analyses, pages, store
from fake_site import HOST, Site, changes, index, saved, urlset

DAY = 86400


class History:
    """A site that is checked once a day"""
    def __init__(self, **pages):
        self.site, self.known, self.day = Site(pages), None, 0

    def check(self, *paths, robots='', lastmod=None, options=None):
        self.site['/robots.txt'] = robots + f'\nSitemap: {HOST}/s.xml'
        if paths:
            self.site['/s.xml'] = urlset(*paths, lastmod=lastmod)
        self.day += 1
        new = self.site.data(previous=self.known, options=options)
        found = changes(self.known, new, **(options or {})) if self.known else None
        self.known = saved(new, found, now=self.day * DAY, site=self.known and self.known['store'])
        return self

    def ask(self, sql, *args):
        return self.known['store'].db.execute(sql, args).fetchall()

    def page(self, path, columns='known_since, appeared_on, gone_on, times_gone'):
        days = [value and value // DAY if isinstance(value, int) and value >= DAY else value for value in self.ask(f'SELECT {columns} FROM page WHERE url = ?', HOST + path)[0]]
        return tuple(days)


def test_when_a_page_appeared_and_disappeared():
    h = History().check('/a', '/b').check('/a', '/b', '/new').check('/a', '/new').check('/a', '/b', '/new')
    assert h.page('/a') == (1, None, None, 0), "it was there before we started"
    assert h.page('/new') == (2, 2, None, 0)
    assert h.page('/b') == (1, 4, None, 1), "it came back"
    h.check('/a')
    assert h.page('/b') == (1, 4, 5, 2)
    assert list(h.known['urls']) == [f'{HOST}/a']
    assert h.ask('SELECT time / 86400, kind FROM event WHERE url = ? ORDER BY id', f'{HOST}/b') == [(3, 'removed'), (4, 'new'), (5, 'removed')]


def test_where_a_page_moved_to():
    h = History().check('/a', '/about').check('/a', '/company/about')
    assert h.page('/about', 'moved_to') == (f'{HOST}/company/about',)
    assert h.ask("SELECT url, detail FROM event WHERE kind = 'moved'") == [(f'{HOST}/about', f'{HOST}/company/about')]
    h.check('/a', '/about')
    assert h.page('/about', 'moved_to') == (None,)


def test_when_the_date_of_a_page_changed():
    h = History().check('/a', lastmod='2026-01-01').check('/a', lastmod='2026-01-01')
    assert h.page('/a', 'lastmod_on') == (None,)
    h.check('/a', lastmod='2026-01-09')
    assert h.page('/a', 'lastmod_on') == (3,), "also when nobody wants to be told"


def test_every_version_of_robots_txt():
    h = History().check('/a').check('/a').check('/a', robots='User-agent: GPTBot\nDisallow: /').check('/a')
    assert [day for day, in h.ask('SELECT time / 86400 FROM robots_txt')] == [1, 3, 4]


def test_how_long_a_problem_was_there():
    h = History().check('/a').check('/a', 'https://other.net/').check('/a').check('/a', 'https://other.net/x')
    assert h.ask("SELECT since / 86400, solved_on / 86400 FROM problem WHERE key = 'other_host'") == [(2, 3), (4, None)]


def test_the_size_of_the_site_over_time():
    h = History().check('/a').check('/a', '/b').check('/a', '/b')
    assert h.ask('SELECT time / 86400, total, new, first FROM report_run') == [(1, 1, 0, 1), (2, 2, 1, 0), (3, 2, 0, 0)]


def test_files():
    h = History()
    h.site['/1.xml'], h.site['/2.xml'] = urlset('/a', '/both'), urlset('/b', '/both')
    h.site['/s.xml'] = index('/1.xml', '/2.xml')
    h.check()
    numbers = dict(h.ask('SELECT address, id FROM file'))
    h.site['/s.xml'] = index('/2.xml')
    h.check()
    assert dict(h.ask('SELECT address, id FROM file')) == numbers, "a file keeps its number"
    assert h.ask('SELECT address FROM file WHERE gone_on IS NOT NULL') == [(f'{HOST}/1.xml',)]
    h.site['/2.xml'] = urlset('/b')
    h.check()
    assert h.ask('SELECT urls FROM file_read WHERE file = ? ORDER BY time', numbers[f'{HOST}/2.xml']) == [(2,), (1,)]


def test_a_page_in_two_files_stays_when_one_of_them_fails():
    h = History()
    h.site['/1.xml'], h.site['/2.xml'], h.site['/s.xml'] = urlset('/a', '/both'), urlset('/b', '/both'), index('/1.xml', '/2.xml')
    h.check()
    h.site['/1.xml'], h.site['/2.xml'] = urlset('/a'), 503
    h.check()
    assert f'{HOST}/both' in h.known['urls']


def test_other_filters_keep_what_is_known():
    h = History().check('/blog/a', '/shop/b')
    h.check('/blog/a', '/blog/new', '/shop/b')
    new = h.site.data(options={'include': ['/blog/']})
    saved(new, None, now=9 * DAY, site=h.known['store'])
    assert h.page('/blog/new') == (2, 2, None, 0)
    assert h.ask('SELECT count(*) FROM page') == [(2,)]


def test_the_oldest_are_forgotten(monkeypatch):
    monkeypatch.setattr(store, 'MAX_GONE', 2)
    monkeypatch.setattr(store, 'MAX_EVENTS', 3)
    h = History().check('/0', '/1', '/2', '/3', '/4')
    for i in range(1, 5):
        h.check(*[f'/{n}' for n in range(i, 5)])
    assert h.ask('SELECT url FROM page ORDER BY url') == [(f'{HOST}/{i}',) for i in (2, 3, 4)]
    assert h.ask('SELECT count(*) FROM event') == [(3,)]


def test_all_or_nothing(monkeypatch):
    h = History().check('/a', '/b')
    monkeypatch.setattr(store.Site, '_add_run', lambda *args: 1 / 0)
    with pytest.raises(ZeroDivisionError):
        h.check('/a', '/c')
    assert list(h.known['urls']) == [f'{HOST}/a', f'{HOST}/b']
    monkeypatch.undo()
    h.check('/a', '/c')
    assert list(h.known['urls']) == [f'{HOST}/a', f'{HOST}/c']


def test_analyses(tmp_path):
    h = History().check('/a', '/about').check('/a', '/about', '/new').check('/a', '/new', '/company/about', 'https://other.net/?token=abc')
    path = store.path_of(tmp_path, store.SITE)
    h.ask('VACUUM INTO ?', path)
    found = analyses.stats(tmp_path, now=4 * DAY)
    assert (found['total'], found['since'], found['robots_versions'], found['month']) == (4, DAY, 1, {'new': 2, 'removed': 0, 'moved': 1})
    assert {p['severity'] for p in found['problems']} == {'security', 'warning'}

    class FakeWatch:
        data_dir = str(tmp_path)
    assert 'abc' not in str(analyses.tab(FakeWatch)['context'])


def test_no_analyses_without_or_with_a_broken_database(tmp_path):
    assert analyses.stats(tmp_path) is None
    (tmp_path / 'sitemap_robots_monitor-site.db').write_bytes(b'garbage' * 1000)
    assert analyses.stats(tmp_path) is None
    assert (tmp_path / 'sitemap_robots_monitor-site.db').exists(), "only the next check may start again"


def test_analyses_never_read_all_pages():
    h = History().check('/a')
    for sql in ('SELECT count(*) FROM page WHERE fails >= 2 AND fails > 0 AND gone_on IS NULL',
                *(f'SELECT url FROM page WHERE {where} ORDER BY {order} LIMIT 50' for name, (_, where, order) in pages.SHOW.items() if name != 'all')):
        assert 'INDEX page_' in str(h.known['store'].db.execute(f'EXPLAIN QUERY PLAN {sql}', {'since': 1} if ':since' in sql else {}).fetchall()), sql


def test_list_of_pages():
    h = History().check('/a', '/about').check('/a', '/about', '/new').check('/a', '/new', '/company/about', '/b?token=abc')
    db = h.known['store'].db

    def urls(**kwargs):
        return [p['url'].removeprefix(HOST) for p in pages.find(db, now=4 * DAY, **kwargs)['rows']]
    assert urls() == ['/a', '/b?token=abc', '/company/about', '/new']
    assert urls(show='new') == ['/b?token=abc', '/company/about', '/new'] and urls(show='removed') == ['/about'] and urls(show='broken') == []
    assert pages.find(db, now=4 * DAY)['counts'] == {'all': 4, 'new': 3, 'broken': 0, 'removed': 1}
    assert pages.find(db, now=90 * DAY)['counts']['new'] == 0

    assert urls(search='ABOUT') == ['/company/about'] and urls(search='about', show='removed') == ['/about']
    assert urls(search='%') == urls(search='_') == urls(search="'") == [], "Only text, not a pattern"
    assert urls(search='token') == ['/b?token=abc'] and urls(search='token=a') == [], "A secret can't be guessed by searching"


def test_list_of_pages_in_parts(monkeypatch):
    db = History().check(*(f'/p{i:03}' for i in range(120))).known['store'].db
    first, last = pages.find(db), pages.find(db, number=3)
    assert (len(first['rows']), first['parts'], first['total']) == (50, 3, 120) and first['rows'][0]['url'] == f'{HOST}/p000'
    assert [p['url'] for p in last['rows']] == [f'{HOST}/p{i}' for i in range(100, 120)]
    assert pages.find(db, number=99)['number'] == 3 and pages.find(db, number=0)['number'] == 1
    monkeypatch.setattr(pages, 'MAX_FOUND', 70)
    found = pages.find(db, search='/p')
    assert found['total'] == 70 and found['more_than_counted']


@pytest.mark.parametrize('known, expected', [
    ({}, ('none', 'Not opened yet')),
    ({'checked_on': 1, 'last_http_status': 200}, ('good', 'Works')),
    ({'checked_on': 1, 'redirects_to': '/x'}, ('moved', 'Redirects')),
    ({'checked_on': 1, 'fails': 1, 'error': 'not found (404)'}, ('unsure', 'Trying again')),
    ({'checked_on': 1, 'fails': 2, 'error': 'not found (404)'}, ('bad', 'Not working')),
    ({'checked_on': 1, 'error': 'access was blocked (403)'}, ('unsure', 'Blocked us')),
    ({'checked_on': 1, 'gone_on': 2, 'fails': 2}, ('gone', 'Removed')),
    ({'gone_on': 2, 'moved_to': '/x'}, ('moved', 'Moved')),
])
def test_state_of_a_page(known, expected):
    assert pages.state_of({'gone_on': None, 'moved_to': None, 'fails': 0, 'checked_on': None, 'error': None, 'redirects_to': None, **known}) == expected
