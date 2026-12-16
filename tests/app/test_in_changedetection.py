"""The plugin in a running changedetection.io, reading a real (local) website. Run with changedetection.io's own fixtures:

    pytest -p changedetectionio.tests.conftest tests/app
"""
import json
import os
import re
import sqlite3
import threading
import time
from html import escape
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest
from changedetectionio.tests.util import delete_all_watches, wait_for_all_checks
from flask import url_for

from changedetectionio_sitemap_robots_monitor import PROCESSOR_NAME, settings, status


class Website:
    def __init__(self):
        self.pages, self.asked, self.headers = {}, [], []
        self.when_asked = lambda path: None
        website = self

        class Handler(BaseHTTPRequestHandler):
            def do_GET(self):
                website.asked.append(self.path)
                website.headers.append(dict(self.headers))
                website.when_asked(self.path)
                answer = website.pages.get(self.path, 404)
                code, body = (answer, '') if isinstance(answer, int) else (200, answer)
                self.send_response(code)
                self.send_header('Content-Length', str(len(body.encode())))
                self.end_headers()
                self.wfile.write(body.encode())

            def log_message(self, *args):
                pass

        self.server = ThreadingHTTPServer(('127.0.0.1', 0), Handler)
        self.url = f'http://127.0.0.1:{self.server.server_port}'
        threading.Thread(target=self.server.serve_forever, daemon=True).start()

    def sitemap(self, *paths, at='/sitemap.xml'):
        paths = [escape(path) for path in paths]
        self.pages[at] = ('<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">' + ''.join(f'<url><loc>{self.url}{p}</loc></url>' for p in paths) + '</urlset>')

    def index(self, *paths, at='/sitemap.xml'):
        self.pages[at] = ('<sitemapindex xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">' + ''.join(f'<sitemap><loc>{self.url}{p}</loc></sitemap>' for p in paths) + '</sitemapindex>')


@pytest.fixture
def website():
    site = Website()
    yield site
    site.server.shutdown()


class Watched:
    def __init__(self, client, website, **config):
        self.client, self.website = client, website
        self.datastore = client.application.config['DATASTORE']
        res = client.post(url_for('ui.ui_views.form_quick_watch_add'), data={'url': website.url, 'tags': '', 'processor': PROCESSOR_NAME,
                                                                               'edit_and_watch_submit_button': 'Edit > Watch'}, follow_redirects=True)
        assert res.status_code == 200
        self.uuid = next(iter(self.datastore.data['watching']))
        # Stays paused: only check() checks it, never the scheduler
        if config:
            self.configure(**config)

    @property
    def watch(self):
        return self.datastore.data['watching'][self.uuid]

    def configure(self, **config):
        from changedetectionio.processors import save_processor_config
        save_processor_config(self.datastore, self.uuid, config)

    def check(self, scheduled=False):
        # A snapshot is named by its second
        time.sleep(1.1)
        if scheduled:
            from changedetectionio import queuedWatchMetaData, worker_pool
            from changedetectionio.flask_app import update_q
            worker_pool.queue_item_async_safe(update_q, queuedWatchMetaData.PrioritizedItem(priority=1, item={'uuid': self.uuid, 'scheduled_at': time.time()}))
            wait_for_all_checks(self.client)
            return self
        self.client.post(url_for('ui.form_watch_checknow', uuid=self.uuid), follow_redirects=True)
        wait_for_all_checks(self.client)
        return self

    def reports(self):
        return [self.watch.get_history_snapshot(timestamp=t) for t in self.watch.history]

    def files(self):
        return {f.removeprefix(f'{PROCESSOR_NAME}-') for f in os.listdir(self.watch.data_dir) if f.startswith(PROCESSOR_NAME)}

    def in_parts(self, monkeypatch, files_in_a_part=1):
        """Each check has no time left after its first file"""
        monkeypatch.setattr(settings, 'max_time_batch', lambda: 0.5)
        return self


@pytest.fixture
def watched(client, live_server, website):
    made = []

    def make(**config):
        made.append(1)
        return Watched(client, website, **config)
    yield make
    delete_all_watches(client)


def test_is_offered(client, live_server):
    assert b'Sitemap &amp; robots.txt Monitor' in client.get(url_for('watchlist.index')).data


def test_first_report_then_only_changes(client, watched, website):
    website.pages['/robots.txt'] = f'User-agent: *\nDisallow: /x\nSitemap: {website.url}/sitemap.xml'
    website.sitemap('/a', '/b', '/blog/c')
    w = watched().check()
    assert not w.watch.get('last_error')
    assert len(w.reports()) == 1
    assert 'First check, 3 URLs' in w.reports()[0] and f'{website.url}/blog/c' not in w.reports()[0]

    # Another order is the same sitemap
    website.sitemap('/blog/c', '/b', '/a')
    assert len(w.check().reports()) == 1
    assert b'3 URLs' in client.get(url_for('watchlist.index')).data

    website.sitemap('/a', '/b', '/blog/new-post')
    assert len(w.check().reports()) == 2
    website.sitemap('/a', '/b', '/blog/new-post', '/blog/newest')
    last = w.check().reports()[-1]
    assert 'Pages: 1 new' in last and f'new  {website.url}/blog/newest' in last

    # What was new last time is not "removed" now
    page = client.get(url_for('ui.ui_diff.diff_history_page', uuid=w.uuid)).data.decode()
    diff = page.split('id="difference"')[1].split('</pre>')[0]
    assert '/blog/newest' in diff and '/blog/new-post' not in diff


def test_analyses_tab(client, watched, website):
    website.sitemap('/a', '/b')
    w = watched().check()
    website.sitemap('/a', '/<i>new')
    w.check()
    for endpoint in ('ui.ui_diff.diff_history_page', 'ui.ui_preview.preview_page'):
        page = client.get(url_for(endpoint, uuid=w.uuid)).data.decode()
        assert '<a href="#sitemap-analyses">Sitemap Analyses</a>' in page
        part = page.split('<div class="tab-pane-inner" id="sitemap-analyses">')[1]
        assert 'more analyses coming soon!' in part and '<strong>1</strong><span>new in 30 days</span>' in part
        # The pages themselves are loaded when somebody looks
        assert f'data-from="/diff/{w.uuid}/processor-asset/pages"' in part and '&lt;i&gt;new' not in part


def test_list_of_pages(client, watched, website):
    website.sitemap('/a', '/b?token=abc', *(f'/p{i:02}' for i in range(60)))
    w = watched()

    def pages(**query):
        return client.get(url_for('ui.ui_diff.processor_asset', uuid=w.uuid, asset_name='pages', **query))
    assert pages().status_code == 404, "Nothing is known yet"
    w.check()
    website.sitemap('/a', '/b?token=abc', '/"><i>new', *(f'/p{i:02}' for i in range(59)))
    w.check()

    first = pages().data.decode()
    assert first.count('<tr style') == 50 and '1–50 of 62' in first and 'page=2' in first
    assert '/&#34;&gt;&lt;i&gt;new' in first and '<i>new' not in first
    assert 'token=***' in first and 'abc' not in first
    assert '>Status<' not in first and 'Check that the pages work</a>' in first, "No page was opened, so there is no status"
    assert pages(page=2).data.decode().count('<tr style') == 12
    assert pages(page='x', show='oops').data.decode().count('<tr style') == 50

    removed = pages(show='removed').data.decode()
    assert removed.count('<tr style') == 1 and '/p59' in removed and 'sp-gone' in removed
    found = pages(q='p1').data.decode()
    assert found.count('<tr style') == 10 and 'show=new&amp;q=p1' in found
    assert 'No address with “&lt;b&gt;” in here' in pages(q='<b>').data.decode()
    assert client.get(url_for('ui.ui_diff.processor_asset', uuid=w.uuid, asset_name='other')).status_code == 404


def test_list_of_pages_tells_which_work(client, watched, website):
    website.sitemap('/a', '/gone')
    website.pages['/a'] = 'hello'
    w = watched(check_urls=True, check_urls_which='all').check()
    page = client.get(url_for('ui.ui_diff.processor_asset', uuid=w.uuid, asset_name='pages')).data.decode()
    rows = {name: page.split(f'>/{name}</a>')[1].split('</tr>')[0] for name in ('a', 'gone')}
    assert 'sp-good' in rows['a'] and 'Works <i>200</i>' in rows['a'] and ' ms' in rows['a']
    assert 'sp-unsure' in rows['gone'] and '<i>404</i>' in rows['gone']
    assert 'Check that the pages work</a>' not in page

    # It worked while it was there, that is not its answer now
    website.sitemap('/gone')
    w.configure(check_urls=False)
    w.check()
    page = client.get(url_for('ui.ui_diff.processor_asset', uuid=w.uuid, asset_name='pages', show='removed')).data.decode()
    assert '>/a</a>' in page and 'sp-gone' in page and '200' not in page.split('>/a</a>')[1].split('</tr>')[0]


def test_settings_page(client, watched, website):
    website.sitemap('/a')
    w = watched()
    page = client.get(url_for('ui.ui_edit.edit_page', uuid=w.uuid)).data.decode()
    assert 'Show this many sitemap changes in the change report' in page and 'Cloudflare' in page

    form = {'url': website.url, 'tags': '', 'headers': '', 'fetch_backend': 'html_requests', 'time_between_check_use_default': 'y', 'processor': PROCESSOR_NAME,
            'processor_config_max_changes': '7', 'processor_config_include': '/blog/*\r\n/shop/', 'processor_config_exclude': '', 'processor_config_confirm_drop_percent': '30',
            'processor_config_check_urls': 'y', 'processor_config_check_urls_which': 'changed', 'processor_config_check_urls_max': '5'}
    res = client.post(url_for('ui.ui_edit.edit_page', uuid=w.uuid), data=form, follow_redirects=True)
    assert b'Updated watch.' in res.data
    with open(os.path.join(w.watch.data_dir, f'{PROCESSOR_NAME}.json')) as f:
        saved = json.load(f)
    assert saved['max_changes'] == 7 and saved['include'] == ['/blog/*', '/shop/'] and saved['track_robots'] is False

    res = client.post(url_for('ui.ui_edit.edit_page', uuid=w.uuid), data={**form, 'processor_config_exclude': '/(oops.*/'}, follow_redirects=True)
    assert b'is not a valid regular expression' in res.data


def test_errors_are_shown_and_change_nothing(client, watched, website):
    website.sitemap('/a', '/b')
    w = watched().check()
    del website.pages['/sitemap.xml']
    w.check()
    assert 'No sitemap found' in w.watch.get('last_error')
    website.pages['/sitemap.xml'] = 503
    w.check()
    assert '503' in w.watch.get('last_error')
    website.sitemap('/a', '/b')
    w.check()
    assert not w.watch.get('last_error') and len(w.reports()) == 1


def large(website, files=6):
    website.index(*[f'/s{i}.xml' for i in range(files)])
    for i in range(files):
        website.sitemap(f'/part{i}/a', f'/part{i}/b', at=f'/s{i}.xml')


def check_until_done(w, at_most=30):
    for parts in range(1, at_most):
        w.check()
        if not status.get(w.watch).get('open'):
            return parts
    raise AssertionError('never complete')


def test_in_parts_is_one_report(client, watched, website, monkeypatch):
    large(website)
    w = watched().in_parts(monkeypatch).check()
    assert w.reports() == [] and not w.watch.get('last_error')
    assert 'round.db' in w.files() and 'site.db' not in w.files()

    from changedetectionio_sitemap_robots_monitor.plugin import recheck_seconds_override
    assert recheck_seconds_override(w.watch, None, 86400) == 60, "the next part doesn't wait a day"
    w.check().check()
    assert b'Reading sitemaps, 2 of 7' in client.get(url_for('watchlist.index')).data

    status._known.clear()  # As after a restart
    assert recheck_seconds_override(w.watch, None, 86400) == 60
    assert check_until_done(w) > 3
    assert len(w.reports()) == 1 and 'First check, 12 URLs' in w.reports()[0]
    assert 'round.db' not in w.files()
    assert recheck_seconds_override(w.watch, None, 86400) is None
    assert len(website.asked) == len(set(website.asked)) == 8

    website.sitemap('/part5/a', '/part5/c', at='/s5.xml')
    check_until_done(w)
    assert len(w.reports()) == 2
    assert 'Pages: 1 new, 1 removed' in w.reports()[1]


def test_clear_history_between_parts(client, watched, website, monkeypatch):
    large(website)
    w = watched().in_parts(monkeypatch).check().check().check()
    client.post(url_for('ui.clear_watch_history', uuid=w.uuid), follow_redirects=True)
    assert not any(name.endswith(('.gz', '.db')) for name in w.files())
    website.asked.clear()
    check_until_done(w)
    assert website.asked[0] == '/robots.txt' and len(website.asked) == 8
    assert 'First check, 12 URLs' in w.reports()[0]


def test_clear_history_during_a_check(client, watched, website):
    website.sitemap('/a')
    w = watched().check()
    website.sitemap('/a', '/b')
    website.when_asked = lambda path: path == '/sitemap.xml' and w.watch.clear_watch()
    w.check()
    assert w.reports() == [] and 'site.db' not in w.files(), "nothing of before is written back"
    website.when_asked = lambda path: None
    assert 'First check, 2 URLs' in w.check().reports()[0]


def test_edited_filters_start_again(client, watched, website, monkeypatch):
    large(website)
    w = watched()
    check_until_done(w)
    w.configure(include=['/part1/'])
    w.in_parts(monkeypatch)
    check_until_done(w)
    assert 'First check, 2 URLs' in w.reports()[-1], "not: 10 pages removed"


def test_state_that_cannot_be_read_starts_again(client, watched, website):
    website.sitemap('/a')
    w = watched().check()
    with open(os.path.join(w.watch.data_dir, f'{PROCESSOR_NAME}-site.db'), 'wb') as f:
        f.write(b'garbage' * 1000)
    website.sitemap('/a', '/b')
    w.check()
    assert not w.watch.get('last_error')
    assert 'First check, 2 URLs' in w.reports()[-1]


def test_a_big_drop_is_checked_again_first(client, watched, website):
    pages = [f'/{i}' for i in range(40)]
    website.sitemap(*pages)
    w = watched().check()
    website.sitemap(*pages[:5])
    assert len(w.check().reports()) == 1
    assert status.get(w.watch)['open']
    website.sitemap(*pages)
    assert len(w.check().reports()) == 1, "it was only for a moment"
    website.sitemap(*pages[:5])
    w.check()
    assert 'Pages: 35 removed' in w.check().reports()[-1]
    assert not status.get(w.watch)['open']


def test_pages_are_opened_only_when_asked_to(client, watched, website, monkeypatch):
    monkeypatch.setattr('changedetectionio_sitemap_robots_monitor.checks.RETRY_AFTER', 0)
    website.sitemap('/a')
    w = watched().check()
    website.sitemap('/a', '/new')
    w.check()
    assert '/new' not in website.asked
    w.configure(check_urls=True)
    website.sitemap('/new')
    report = w.check().reports()[-1]
    assert f'removed  {website.url}/a  (deleted, 404)' in report
    # The sitemap is the same, the page is still broken: now it is told
    website.sitemap('/new', '/newer')
    w.check()
    report = w.check().reports()[-1]
    assert f'broken  {website.url}/newer  (not found (404))' in report


@pytest.fixture
def browser_and_proxy(client, website, monkeypatch):
    """A stand-in for Chrome as another fetch method, and a proxy: both only write down what they are asked"""
    from changedetectionio import content_fetchers
    from changedetectionio.content_fetchers.base import Fetcher
    opened = []

    class Browser(Fetcher):
        fetcher_description = "Stand-in for a browser"

        def __init__(self, proxy_override=None, custom_browser_connection_url=None, **kwargs):
            super().__init__(**kwargs)
            self.proxy = proxy_override

        async def run(self, url=None, request_headers=None, **kwargs):
            opened.append(('browser', self.proxy, url.removeprefix(website.url)))
            self.status_code, self.headers, self.content = 200, {}, '<html>'
            self.response_time = 123

        async def quit(self, watch=None):
            pass

        def get_error(self):
            return None

        def get_last_status_code(self):
            return self.status_code

        def is_ready(self):
            return True

    class Proxy(BaseHTTPRequestHandler):
        def do_GET(self):
            path = self.path.removeprefix(website.url)
            opened.append(('plain', proxy_url, path))
            answer = website.pages.get(path, 404)
            code, body = (answer, '') if isinstance(answer, int) else (200, answer)
            self.send_response(code)
            self.send_header('Content-Length', str(len(body.encode())))
            self.end_headers()
            self.wfile.write(body.encode())

        def log_message(self, *args):
            pass

    server = ThreadingHTTPServer(('127.0.0.1', 0), Proxy)
    proxy_url = f'http://127.0.0.1:{server.server_port}'
    threading.Thread(target=server.serve_forever, daemon=True).start()
    # requests never uses a proxy for localhost when the environment says so
    monkeypatch.delenv('NO_PROXY', raising=False)
    monkeypatch.delenv('no_proxy', raising=False)
    monkeypatch.setattr(type(client.application.config['DATASTORE']), 'proxy_list', {'p1': {'label': 'p1', 'url': proxy_url}})
    monkeypatch.setattr(content_fetchers, 'html_stand_in_browser', Browser, raising=False)
    yield opened, proxy_url
    server.shutdown()


@pytest.mark.parametrize('config, with_what', [
    ({}, 'plain'),      # The default, also when the watch has a browser
    ({'check_urls_plain': False}, 'browser'),
])
def test_pages_are_opened_with_the_proxy_and_when_asked_to_the_browser_of_the_watch(client, watched, website, browser_and_proxy, config, with_what):
    opened, proxy_url = browser_and_proxy
    website.sitemap('/a')
    website.pages['/new'] = 'x'
    w = watched(check_urls=True, **config)
    w.watch.update({'fetch_backend': 'html_stand_in_browser', 'proxy': 'p1'})
    w.check()
    website.sitemap('/a', '/new')
    w.check()
    assert not w.watch.get('last_error')
    assert [o for o in opened if o[2] == '/new'] == [(with_what, proxy_url, '/new')]
    # robots.txt and sitemaps are for machines: never in a browser, but through the proxy
    assert {o[:2] for o in opened if o[2] != '/new'} == {('plain', proxy_url)}
    assert website.asked == [], "nothing went around the proxy"
    with sqlite3.connect(os.path.join(w.watch.data_dir, f'{PROCESSOR_NAME}-site.db')) as db:
        status_code, response_time = db.execute('SELECT last_http_status, http_response_time FROM page WHERE url = ?', (f'{website.url}/new',)).fetchone()
    assert status_code == 200
    assert response_time == 123 if with_what == 'browser' else response_time is not None


def test_plain_requests_for_pages_is_on_until_it_is_switched_off(client, watched, website):
    w = watched()
    edit = url_for('ui.ui_edit.edit_page', uuid=w.uuid)

    def box():
        page = client.get(edit).data.decode()
        assert 'id="request"' in page, "where the fetch method and proxy are chosen"
        return re.search(r'<input[^>]*name="processor_config_check_urls_plain"[^>]*>', page)[0]

    assert 'checked' in box()
    # A checkbox that is not set isn't sent
    res = client.post(edit, data={'url': website.url, 'processor': PROCESSOR_NAME, 'fetch_backend': 'system', 'time_between_check_use_default': 'y',
                                  'processor_config_check_urls': 'y', 'processor_config_check_urls_which': 'changed', 'processor_config_check_urls_max': '5'}, follow_redirects=True)
    assert b'Updated watch' in res.data
    assert 'checked' not in box()


@pytest.mark.parametrize('when', ['end', 'batch', None])
def test_batches_go_on_by_themselves_with_one_report_or_one_for_each(client, watched, website, monkeypatch, when):
    from changedetectionio.pluggy_interface import apply_recheck_seconds_override

    from changedetectionio_sitemap_robots_monitor import checks
    monkeypatch.setattr(checks, 'PAUSE', 0)
    monkeypatch.setattr(checks, 'RETRY_AFTER', 0)
    website.sitemap('/a', '/b', '/c', '/d')
    website.pages['/a'] = 'x'
    w = watched(check_urls=True, check_urls_which='all', check_urls_max=2, **({'check_urls_report': when} if when else {}))
    w.check()
    assert len(w.reports()) == 1 and ' of 4 ' not in w.reports()[0]
    sitemap_reads = website.asked.count('/sitemap.xml')

    batches = 0
    while status.get(w.watch)['open']:
        # What the scheduler does: it asks when, and then sends it
        assert apply_recheck_seconds_override(w.watch, w.datastore, 86400) <= 60
        w.check(scheduled=True)
        assert not w.watch.get('last_error')
        batches += 1
        assert batches < 10
    assert apply_recheck_seconds_override(w.watch, w.datastore, 86400) == 86400
    assert website.asked.count('/sitemap.xml') == sitemap_reads, "the batches don't read the sitemap again"
    assert {'/a', '/b', '/c', '/d'} <= set(website.asked)

    reports = w.reports()[1:]
    broken = [[page for page in 'bcd' if f'broken  {website.url}/{page} ' in report] for report in reports]
    assert sorted(sum(broken, [])) == ['b', 'c', 'd'], "each is told once"
    if when == 'end':
        assert len(reports) == 1
    else:
        assert len(reports) > 1, "also when nothing was chosen"

    # A person who clicks on "Recheck" means the sitemap
    w.check()
    assert website.asked.count('/sitemap.xml') == sitemap_reads + 1


def test_no_page_is_opened_unless_the_box_is_ticked(client, watched, website):
    website.sitemap('/a')
    w = watched(check_urls_which='all').check()
    website.sitemap('/a', '/b')
    w.check()
    assert set(website.asked) == {'/robots.txt', '/sitemap.xml'} and not status.get(w.watch)['open']
    page = client.get(url_for('ui.ui_edit.edit_page', uuid=w.uuid)).data.decode()
    assert 'Sitemap & Robots.txt</a>' in page and 'no page of the site is ever opened' in page
    box = re.search(r'<input[^>]*name="processor_config_check_urls"[^>]*>', page)[0]
    assert 'type="checkbox"' in box and 'checked' not in box


def test_headers_of_the_watch_are_sent(client, watched, website):
    website.sitemap('/a')
    w = watched()
    w.watch['headers'] = {'X-Let-Me-In': 'yes'}
    w.check()
    assert all(h.get('X-Let-Me-In') == 'yes' for h in website.headers)


def test_private_addresses_are_refused(client, watched, website, monkeypatch):
    website.sitemap('/a')
    w = watched()
    monkeypatch.setenv('ALLOW_IANA_RESTRICTED_ADDRESSES', 'false')
    w.check()
    assert w.watch.get('last_error') and website.asked == []


def test_a_sitemap_or_robots_txt_url_gets_this_processor(client, live_server):
    def ask(url):
        return client.get(url_for('ui.ui_views.processor_for_url'), query_string={'url': url}).json['processor']

    here = url_for('test_endpoint', _external=True).replace('/test-endpoint', '')
    for path in ('/robots.txt', '/sitemap.xml', '/sitemap_index.xml', '/wp-sitemap.xml', '/shop/Sitemap-products-1.xml.gz?from=1', '/sitemap.txt'):
        assert ask(here + path) == PROCESSOR_NAME, path
    assert ask(here.partition('//')[2] + '/sitemap.xml') == PROCESSOR_NAME, "typed without http://"
    for other in (here, f'{here}/feed.xml', f'{here}/about-robots.txt', f'{here}/sitemap.xml/page', f'{here}/?to=sitemap.xml', f'{here}/sitemap',
                  f'source:{here}/robots.txt', 'http://[oops/sitemap.xml', ''):
        assert ask(other) is None, other


def test_mcp_tools(client, watched, website):
    from changedetectionio.tests.util import new_mcp_token
    client.application.config['DATASTORE'].data['settings']['application']['mcp_enabled'] = True
    token = new_mcp_token(client)

    def call(name, **arguments):
        answer = client.post('/mcp/v1', json={'jsonrpc': '2.0', 'id': 1, 'method': 'tools/call', 'params': {'name': name, 'arguments': arguments}},
                             headers={'Authorization': f'Bearer {token}'}).json['result']
        return answer['content'][0]['text'], answer.get('structuredContent'), answer['isError']

    website.pages['/robots.txt'] = 'User-agent: *\nAllow: /\n'
    website.sitemap('/blog/garden-tips', '/old-offer', '/about')
    w = watched()
    assert call('sitemap_timeline', watch=w.uuid)[2], "nothing is recorded yet"
    w.check()
    website.sitemap('/blog/garden-tips', '/blog/garden-tools?token=abc', '/company/about')
    website.pages['/robots.txt'] = 'User-agent: OAI-SearchBot\nDisallow: /\n'
    w.check()

    text, found, error = call('sitemap_timeline', watch=w.uuid)
    assert not error and 'ChatGPT search (OAI-SearchBot) is now BLOCKED' in text
    changes = found['checks'][0]['changes']
    assert {k: changes[k]['count'] for k in ('new', 'removed', 'moved')} == {'new': 1, 'removed': 1, 'moved': 1}
    assert list(call('sitemap_timeline', watch=w.uuid, kinds=['removed'])[1]['checks'][0]['changes']) == ['removed']
    assert call('sitemap_timeline', watch=w.uuid, to='2020-01-01')[1]['checks'] == []

    text, found, error = call('sitemap_lost_pages', watch=w.uuid)
    assert not error and {p['url']: p['probably_moved_to'] for p in found['lost']} == {
        f'{website.url}/old-offer': None, f'{website.url}/about': f'{website.url}/company/about'}
    assert 'garden-tools' in text and 'abc' not in text

    text, found, error = call('sitemap_compare_sites')
    assert not error and (found['sites'][0]['new'], found['sites'][0]['new_by_section']) == (1, {'/blog/': 1})
    assert 'abc' not in text
