"""What counts as a change, what doesn't, and how it is told"""
import asyncio

import pytest
from changedetectionio.plugin_api import UrlFetchFailed

from changedetectionio_sitemap_robots_monitor import checks, compare, report
from fake_site import HOST, Site, changes, full_report, index, saved, urlset


def site_with(*paths, robots='', **kwargs):
    return Site({'/robots.txt': robots + f'\nSitemap: {HOST}/s.xml', '/s.xml': urlset(*paths, **kwargs)})


def difference(before, after, options=None, **kwargs):
    old = before.data(options=options)
    return changes(old, after.data(previous=old, options=options), **(options or {}), **kwargs)


def test_every_other_line_of_robots_txt_is_told_too():
    before = 'User-agent: *\nCrawl-delay: 5\nDisallow: /a\n# made on 2026-12-15\n# ask Anna\n'
    after = '# made on 2026-12-16\nUser-agent: *\nDisallow: /a\nCrawl-delay: 10\n# ask Bob\n'
    assert difference(site_with('/a', robots=before), site_with('/a', robots=after))['other'] == [
        'robots.txt line removed: Crawl-delay: 5', 'robots.txt line removed: # ask Anna',
        'robots.txt line added: Crawl-delay: 10', 'robots.txt line added: # ask Bob'], "not the date, and not the other order"
    long = before + ''.join(f'# {word}\n' for word in ('these', 'are', 'our', 'conditions'))
    assert difference(site_with('/a', robots=before), site_with('/a', robots=long))['other'] == [
        'robots.txt: 4 lines of comments added, the first is # these']


def short(urls):
    return [u.removeprefix(HOST) for u in urls]


def test_order_never_matters():
    assert compare.is_empty(difference(site_with('/a', '/b', '/c'), site_with('/c', '/a', '/b')))


def test_new_removed_moved():
    found = difference(site_with('/a', '/old-post', '/about'), site_with('/a', '/new-post', '/company/about'))
    assert short(found['new']) == ['/new-post'] and short(found['removed']) == ['/old-post']
    assert found['moved'] == [(f'{HOST}/about', f'{HOST}/company/about')]


def test_moved_only_when_it_is_clear():
    found = difference(site_with('/x/1', '/a/same'), site_with('/y/1', '/b/same', '/c/same'))
    assert found['moved'] == []
    assert len(found['new']) == 3 and len(found['removed']) == 2


def test_moving_pages_between_files_is_no_change():
    def split(first, second):
        return Site({'/robots.txt': f'Sitemap: {HOST}/i.xml', '/i.xml': index('/1.xml', '/2.xml'), '/1.xml': urlset(*first), '/2.xml': urlset(*second)})
    assert compare.is_empty(difference(split(['/a', '/b'], ['/c']), split(['/a'], ['/b', '/c'])))


def test_filters():
    options = {'include': ['/blog/*'], 'exclude': ['/tag/', r'/\d{4}$/'], 'ignore_query': True}
    data = site_with('/blog/a?x=1', '/blog/a?x=2', '/blog/tag/b', '/blog/2024', '/shop').data(options=options)
    assert short(data['urls']) == ['/blog/a']


def test_lastmod_is_off_by_default():
    before, after = site_with('/a', lastmod='2026-01-01'), site_with('/a', lastmod='2026-02-01')
    assert compare.is_empty(difference(before, after))
    assert short(difference(before, after, track_lastmod=True)['updated']) == ['/a']


def test_lastmod_of_when_the_file_was_made_is_ignored():
    pages = [f'/{i}' for i in range(40)]
    assert compare.is_empty(difference(site_with(*pages, lastmod='2026-01-01'), site_with(*pages, lastmod='2026-02-01'), track_lastmod=True))


def test_priority_is_ignored():
    assert compare.is_empty(difference(site_with('/a', extra='<priority>0.1</priority>'), site_with('/a', extra='<priority>0.9</priority>')))


# --- a sitemap that fails for a moment ---

def family():
    return Site({'/robots.txt': f'Sitemap: {HOST}/i.xml\nSitemap: {HOST}/z.xml', '/i.xml': index('/1.xml', '/2.xml'), '/1.xml': urlset('/a', '/b'), '/2.xml': urlset('/c'), '/z.xml': urlset('/z')})


@pytest.mark.parametrize('broken', ['/1.xml', '/i.xml', '/z.xml'])
@pytest.mark.parametrize('answer', [503, 404, 500, '<html>Checking your browser</html>', '<urlset><url>'])
def test_one_failure_is_silent_two_are_a_problem_and_nothing_is_removed(broken, answer):
    site = family()
    first = site.data()
    good = site.pages[HOST + broken]
    site[broken] = answer
    second = site.data(previous=first)
    assert compare.is_empty(changes(first, second))
    assert full_report(second) == full_report(first)
    third = site.data(previous=second)
    found = changes(second, third)
    assert not found['removed'] and any('could not be read' in text for text in found['other'])
    assert 'NOT READ' in full_report(third)
    site[broken] = good
    fourth = site.data(previous=third)
    assert any(text.startswith('solved') for text in changes(third, fourth)['other'])
    assert full_report(fourth) == full_report(first)


def test_a_file_that_is_no_longer_listed_removes_its_pages():
    site = family()
    old = site.data()
    site['/i.xml'] = index('/2.xml')
    found = changes(old, site.data(previous=old))
    assert short(found['removed']) == ['/a', '/b']
    assert found['other'] == [f'sitemap file is gone: {HOST}/1.xml']


def test_robots_txt_with_an_error():
    site = family()
    first = site.data()
    site['/robots.txt'] = 500
    second = site.data(previous=first)
    assert compare.is_empty(changes(first, second))
    third = site.data(previous=second)
    assert 'Google stops reading the site' in changes(second, third)['other'][0]
    assert list(third['urls']) == list(first['urls'])


def test_dropped_percent():
    pages = [f'/{i}' for i in range(100)]
    old = site_with(*pages).data()
    assert compare.dropped_percent(old, changes(old, site_with(*pages[:40]).data())) == 60
    few = site_with('/a', '/b').data()
    assert compare.dropped_percent(few, changes(few, site_with('/a').data())) == 0  # 1 of 2 is not a disaster


# --- robots.txt ---

def test_a_blocked_ai_search_is_explained():
    found = difference(site_with('/a'), site_with('/a', robots='User-agent: OAI-SearchBot\nDisallow: /'))
    text = '\n'.join(found['other'])
    assert 'ChatGPT search (OAI-SearchBot) is now BLOCKED: your site will not be shown in ChatGPT search answers' in text
    assert 'robots.txt rule added for oai-searchbot: Disallow: /' in text
    assert any('24 hours' in note for note in found['notes'])
    assert compare.is_empty(difference(site_with('/a'), site_with('/a', robots='User-agent: OAI-SearchBot\nDisallow: /'), track_robots=False))


def test_cloudflare_is_named():
    block = '# BEGIN Cloudflare Managed content\nUser-agent: GPTBot\nDisallow: /\n# END Cloudflare Managed Content\n'
    old, new = site_with('/a').data(), site_with('/a', robots=block).data()
    assert any('by the part that Cloudflare adds' in text for text in changes(old, new)['other'])
    assert 'added by Cloudflare, not in your own file' in full_report(new)


def test_staging_robots_txt_went_live():
    found = difference(site_with('/a', '/b'), site_with('/a', '/b', robots='User-agent: *\nDisallow: /'))
    assert any('blocks every page of the sitemap for Google' in text for text in found['other'])


def test_sitemap_on_another_site_is_security():
    site = site_with('/a')
    old = site.data()
    site[HOST + '/robots.txt'] = site.pages[HOST + '/robots.txt'] + '\nSitemap: https://evil.example.net/s.xml'
    site['https://evil.example.net/s.xml'] = urlset('/a')
    found = changes(old, site.data(previous=old))
    assert any('evil.example.net' in text for text in found['security'])


# --- security ---

@pytest.mark.parametrize('url, problem', [
    ('https://staging.example.com/a', 'staging'), ('http://192.168.0.4/a', 'staging'), ('https://other.net/a', 'other_host'), ('https://www.example.com/a', 'www_mixed'),
    ('http://example.com/a', 'http_mixed'), ('/wp-admin/x', 'sensitive'), ('/dump.sql', 'sensitive'), ('/a?token=abc', 'secret'),
])
def test_addresses_that_should_not_be_there(url, problem):
    assert problem in site_with('/1', '/2', url).data()['problems']


@pytest.mark.parametrize('url', ['/latest/news', '/administration', '/token-economy', '/contest', '/developers/'])
def test_normal_addresses_are_fine(url):
    assert not site_with('/1', '/2', url).data()['problems']


def test_a_watch_of_a_staging_site_is_not_full_of_warnings():
    staging = 'https://staging.example.com'
    site = Site({f'{staging}/robots.txt': f'Sitemap: {staging}/s.xml', f'{staging}/s.xml': urlset(f'{staging}/a')})
    assert not site.data(staging)['problems']


def test_hacked_site():
    old = site_with('/a', '/b')
    found = difference(old, site_with('/a', '/b', *[f'/cheap/{i}' for i in range(60)], '/%E6%BF%80%E5%AE%89'))
    assert any('/cheap/ is new and has 60 pages at once' in text for text in found['security'])
    assert any('Chinese or Japanese letters' in text for text in found['security'])
    assert difference(old, site_with('/a', '/b', '/news/first'))['notes'] == ['New section /news/, with 1 page']


# --- the report ---

def test_report_never_has_all_pages_and_the_important_ones_first():
    old = site_with(*[f'/p/{i}' for i in range(30)])
    new = site_with(*[f'/p/{i}' for i in range(25)], *[f'/q/{i}' for i in range(60)])
    text = full_report(new.data(), difference(old, new), max_changes=10)
    part = text.split('\nCHANGES\n')[1].splitlines()
    assert part[0] == 'Pages: 60 new, 5 removed'
    assert [line.split()[0] for line in part[1:11]] == ['security'] + ['removed'] * 5 + ['new'] * 4
    assert part[11] == '... and 56 more'
    assert len(text.splitlines()) < 60


def test_zero_shows_only_the_numbers():
    text = full_report(site_with('/b').data(), difference(site_with('/a'), site_with('/b')), max_changes=0)
    assert text.split('\nCHANGES\n')[1] == 'Pages: 1 new, 1 removed\n... and 2 more\n'


def test_the_changes_part_is_left_out_of_the_next_comparison():
    first, second = site_with('/a').data(), site_with('/a', '/b').data()
    text = full_report(second, changes(first, second))
    assert f'{HOST}/b' in text and f'{HOST}/b' not in report.before_changes(text)
    assert report.before_changes(text).startswith('SITEMAP & ROBOTS.TXT REPORT')
    assert report.before_changes('something else') == 'something else\n'


def test_secrets_are_masked():
    text = report.mask('https://user:pass@example.com/s.xml?api_key=abc&x=1 and /a?token=q, /keyboard?monkey=1')
    assert text == 'https://***@example.com/s.xml?api_key=***&x=1 and /a?token=***, /keyboard?monkey=1' or 'abc' not in text and 'pass@' not in text
    data = site_with('/a', '/b?access_token=s3cret').data()
    assert 's3cret' not in full_report(data)


def test_many_files_are_cut():
    many = [f'/s{i}.xml' for i in range(80)]
    site = Site({'/robots.txt': f'Sitemap: {HOST}/i.xml', '/i.xml': index(*many), **{p: urlset(f'/x{p}') for p in many}})
    assert '... and 31 more' in full_report(site.data())


def test_one_is_written_as_one():
    text = full_report(site_with('/a', '/b', 'https://other.net/x').data())
    assert 'warning  1 URL is on another site, for example https://other.net/x' in text


# --- opening the pages ---

class Pages(Site):
    """A site of which the pages are opened. Remembers like the real thing: in the database, between the checks"""
    def __init__(self, pages):
        super().__init__(pages)
        self.known, self.state, self.time = None, checks.new_state(), 1_000_000

    def open(self, urls, mode='changed', limit=20, max_time=1000, at_once=1, later=700):
        self['/robots.txt'], self['/s.xml'] = f'Sitemap: {HOST}/s.xml', urlset(*urls)
        new = self.data(previous=self.known)
        found = changes(self.known, new) if self.known else None
        self.asked.clear()
        end = self.now + max_time
        result = asyncio.run(checks.run(self.known and self.known['store'], self.state, new['urls'], found or {}, mode, limit, self.fetch, 45, lambda: end - self.now,
                                        now=lambda: self.time, sleep=self.sleep, at_once=at_once))
        self.broken = checks.broken_urls(self.known and self.known['store'], result, new['urls'])
        self.known = saved(new, found, now=self.time, site=self.known and self.known['store'], opened=result['opened'])
        self.time += later
        return result


def test_only_new_and_removed_pages_are_opened():
    site = Pages({'/new': 'x', '/moved': (f'{HOST}/to',), '/to': 'x', '/still': 'x'})
    site.open(['/other', '/deleted', '/moved', '/still'])
    assert site.asked == []
    result = site.open(['/other', '/new'])
    assert result['gone'] == {f'{HOST}/deleted': 'deleted, 404', f'{HOST}/moved': f'goes to {HOST}/to', f'{HOST}/still': 'still online, but no longer listed'}
    assert f'{HOST}/other' not in site.asked and f'{HOST}/new' in site.asked


def test_broken_is_told_the_second_time_and_once():
    site = Pages({})
    site.open([])
    assert site.open(['/a'])['broken'] == []
    assert site.open(['/a'])['broken'] == [(f'{HOST}/a', 'not found (404)')]
    assert site.open(['/a'], mode='rolling')['broken'] == []
    assert site.broken == [(f'{HOST}/a', 'not found (404)')]
    site['/a'] = 'x'
    assert site.open(['/a'], mode='rolling')['works'] == [f'{HOST}/a']
    assert site.broken == []


@pytest.mark.parametrize('from_the_start', [True, False])
def test_rolling_gives_every_page_its_turn(from_the_start):
    pages = [f'/{i}' for i in range(50)]
    site, asked = Pages({p: 'x' for p in pages}), []
    if not from_the_start:
        site.open(pages)
    for _ in range(5):
        site.open(pages, mode='rolling', limit=10)
        asked += site.asked
    assert len(set(asked)) == len(asked) == 50


@pytest.mark.parametrize('status', [403, 429, 503])
def test_stops_at_the_first_sign_of_being_blocked(status):
    pages = [f'/{i}' for i in range(10)]
    site = Pages({p: status for p in pages})
    assert site.open(pages, mode='rolling')['broken'] == []
    first = list(site.asked)
    assert len(first) == 1
    site.open(pages, mode='rolling')
    assert site.asked == [], "it waits before it asks again"
    site.time += 7200
    site.open(pages, mode='rolling')
    assert len(site.asked) == 1 and site.asked != first, "and the page that was blocked is not first in line for ever"


def test_out_of_time_goes_on_next_time():
    pages = [f'/{i}' for i in range(10)]
    site = Pages({p: 'x' for p in pages})
    site.open([])
    site.open(pages, max_time=8)
    first = list(site.asked)
    assert 2 <= len(first) < 10
    site.open(pages)
    assert sorted(first + site.asked) == sorted(HOST + p for p in pages)


def test_slow_pages_stop_in_time_and_a_shortened_one_is_not_broken():
    """As with a browser: 10 seconds for each"""
    pages = [f'/{i}' for i in range(10)]
    site = Pages({p: {'seconds': 10, 'answer': 'x'} for p in pages})
    site.open([])
    site.open(pages, max_time=41)   # 1 second goes to the sitemap
    assert len(site.asked) == 3, "no page is started that will not be ready"

    # Others were fast, this one takes longer than what is left: that is our time, not a page that doesn't answer
    site = Pages({'/a': 'x', '/b': {'seconds': 30, 'answer': 'x'}})
    site.open([])
    site.open(['/a', '/b'], max_time=20)
    assert site.asked == [f'{HOST}/a', f'{HOST}/b'] and site.known['store'].fails_of(f'{HOST}/b') == 0
    assert site.state['waiting'] == [f'{HOST}/b']


def test_one_page_has_its_turn_also_when_the_sitemaps_took_all_the_time():
    site = Pages({'/a': 'x', '/b': 'x'})
    site.open([])
    site.open(['/a', '/b'], max_time=0)
    assert len(site.asked) == 1


def test_no_browser_says_nothing_about_the_pages():
    from changedetectionio.plugin_api import BrowserConnectError
    site = Pages({'/a': BrowserConnectError(msg='nobody there'), '/b': 'x'})
    site.open([])
    result = site.open(['/a', '/b'])
    assert result['no_browser'] == 'nobody there' and result['opened'] == [] and site.broken == []
    assert site.state['waiting'] == [f'{HOST}/a', f'{HOST}/b']


def test_several_pages_at_the_same_time():
    pages = [f'/{i}' for i in range(30)]
    site, open_now, most = Pages({p: 'x' for p in pages}), 0, 0
    fetch = site.fetch

    async def slow(url, **kwargs):
        nonlocal open_now, most
        if url.endswith(('.txt', '.xml')):
            return await fetch(url, **kwargs)
        open_now += 1
        most = max(most, open_now)
        await asyncio.sleep(0.001)
        open_now -= 1
        return await fetch(url, **kwargs)
    site.fetch = slow
    site.open(pages, mode='rolling', limit=30, at_once=5)
    assert most == 5 and sorted(site.asked) == sorted(HOST + p for p in pages), "all of them, each once"


def test_all_watches_together_have_no_more_pages_open_than_there_are_workers():
    slots = checks.Slots()
    assert [slots.take(5, wanted=5), slots.take(5, wanted=5)] == [5, 1], "but a watch never waits for another"
    slots.give_back(5)
    assert slots.take(5, wanted=3) == 3


@pytest.mark.parametrize('mode', ['changed', 'all'])
def test_batches_go_on_until_all_had_their_turn(mode):
    pages = [f'/{i:02}' for i in range(50)]
    site, asked, batches = Pages({p: 'x' for p in pages}), [], 0
    site.open([])
    while not batches or checks.seconds_to_next_batch(site.state, mode, None, site.time):
        site.open(pages, mode=mode, limit=10, later=60)
        asked += site.asked
        batches += 1
        assert batches < 10
    assert sorted(asked) == sorted(HOST + p for p in pages)
    # Not again the same day, the next day only "all"
    site.open(pages, mode=mode, limit=10)
    assert site.asked == []
    site.time += 90_000
    site.open(pages, mode=mode, limit=10)
    assert len(site.asked) == (10 if mode == 'all' else 0)


def test_a_page_that_failed_has_its_second_try_in_the_same_round_but_not_at_once():
    site = Pages({'/a': 'x', '/b': 404})
    site.open(['/a', '/b'])
    site.open(['/a', '/b'], mode='all', later=60)
    assert site.open(['/a', '/b'], mode='all', later=600)['broken'] == [] and site.asked == []
    assert checks.seconds_to_next_batch(site.state, 'all', None, site.time), "the round waits for it"
    assert site.open(['/a', '/b'], mode='all', later=60)['broken'] == [(f'{HOST}/b', 'not found (404)')]
    site.open(['/a', '/b'], mode='all')
    assert checks.seconds_to_next_batch(site.state, 'all', None, site.time) is None


def test_a_site_that_is_down_is_left_alone():
    pages = [f'/{i:02}' for i in range(50)]
    site = Pages({p: 500 for p in pages})
    site.open(pages, mode='all', limit=50)
    assert len(site.asked) == 5
    assert 2000 < checks.seconds_to_next_batch(site.state, 'all', None, site.time) <= 3600


def test_what_is_told_at_the_end():
    state = checks.new_state()
    checks.remember(state, {'broken': [('/a', '404'), ('/b', '404')], 'works': ['/c']})
    checks.remember(state, {'broken': [('/c', '500')], 'works': ['/a']})
    assert checks.take_what_is_to_tell(state) == {'broken': [('/b', '404')], 'works': []}, "there and back again is no news"
    assert checks.take_what_is_to_tell(state) == {'broken': [], 'works': []}


# --- the lists are never in memory ---

def test_many_changes_are_counted_but_not_all_listed(monkeypatch):
    monkeypatch.setattr(compare, 'MAX_LISTED', 100)
    old, new = site_with(*[f'/p/{i}' for i in range(500)]), site_with(*[f'/q/{i}' for i in range(700)])
    found = difference(old, new)
    assert (len(found['new']), found['new'].total, found['removed'].total) == (100, 700, 500)
    text = full_report(new.data(), found)
    assert 'Pages: 700 new, 500 removed' in text
    assert '... and 1,181 more' in text  # And one security warning, 20 are shown


def test_two_lists_side_by_side():
    old, new = site_with('/a', '/b', '/d', '/é', '/z').data(), site_with('/b', '/c', '/d', '/é', '/ü').data()
    rows = [(u.removeprefix(HOST), bool(a), bool(b)) for u, a, b in compare._side_by_side(old['urls'], new['urls'])]
    assert rows == [('/a', True, False), ('/b', True, True), ('/c', False, True), ('/d', True, True), ('/z', True, False), ('/é', True, True), ('/ü', False, True)]


def test_memory_does_not_grow_with_the_site(tmp_path):
    import tracemalloc

    from changedetectionio_sitemap_robots_monitor.crawler import new_round
    from changedetectionio_sitemap_robots_monitor.robots import parse
    from changedetectionio_sitemap_robots_monitor.store import Round

    def peak(name, count):
        def made(which):
            store = Round(str(tmp_path / f'{name}{which}.db'))
            for number in range(count // 1000):
                store.add(number, [(f'{HOST}/section/{number}/{which if i == 0 else "page"}-{i}', None) for i in range(1000)])
            state = new_round(HOST, 'key', 0)
            state['robots'] = {'url': f'{HOST}/robots.txt', 'state': 'ok', 'status': 200, 'reason': '', 'text': 'User-agent: *\nDisallow: /section/1', 'sitemaps': []}
            state['files'] = {f'{HOST}/s.xml': {'number': 0, 'final': f'{HOST}/s.xml', 'found': 'robots.txt', 'parent': None, 'depth': 0, 'state': 'ok', 'count': count}}
            return compare.build(store, state, None, 0)
        tracemalloc.start()
        found = changes(made('old'), made('new'))
        result = tracemalloc.get_traced_memory()[1]
        tracemalloc.stop()
        assert found['new'].total == found['removed'].total == count // 1000
        return result

    assert parse(b'').groups == {}  # Imports are not counted
    peak('warm', 1000)
    assert peak('large', 100_000) < peak('small', 10_000) * 1.5


def test_the_last_http_status_of_each_page_is_kept():
    site = Pages({'/a': 'x', '/b': 404, '/c': (f'{HOST}/a',), '/d': 500, '/e': UrlFetchFailed(url='', message='no route')})
    site.open(['/a', '/b', '/c', '/d', '/e', '/f'], mode='rolling', limit=5)
    rows = {url.removeprefix(HOST): (status, checked is not None) for url, status, checked in
            site.known['store'].db.execute('SELECT url, last_http_status, checked_on FROM page')}
    assert rows == {'/a': (200, True), '/b': (404, True), '/c': (200, True), '/d': (500, True), '/e': (0, True), '/f': (None, False)}
    site['/b'] = 'it is back'
    site.time += 10 * 86400
    site.open(['/a', '/b', '/c', '/d', '/e', '/f'], mode='rolling', limit=6)
    assert dict(site.known['store'].db.execute('SELECT url, last_http_status FROM page'))[f'{HOST}/b'] == 200


def test_the_response_time_of_each_page_is_kept():
    site = Pages({'/a': {'seconds': 0.25, 'answer': 'x'}, '/b': UrlFetchFailed(url='', message='no route')})
    site.open(['/a', '/b', '/c'], mode='rolling', limit=2)
    rows = dict(site.known['store'].db.execute('SELECT url, http_response_time FROM page'))
    assert rows == {f'{HOST}/a': 250, f'{HOST}/b': None, f'{HOST}/c': None}, "no answer has no response time"
