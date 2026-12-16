"""A website in a dict, with a clock that only moves when something is fetched"""
import asyncio
import gzip
import itertools
import json
import tempfile
from types import SimpleNamespace

from changedetectionio.plugin_api import UrlFetchFailed

from changedetectionio_sitemap_robots_monitor import compare, crawler, report, settings
from changedetectionio_sitemap_robots_monitor.store import Round
from changedetectionio_sitemap_robots_monitor.store import Site as SiteDb

HOST = 'https://example.com'


_directory = tempfile.TemporaryDirectory()
_numbers = itertools.count()


def new_round_store():
    return Round(f'{_directory.name}/{next(_numbers)}.db')


def saved(data, changes=None, now=1000, site=None, opened=()):
    """What compare.build() gave, as it is when it was saved and is loaded for the next check"""
    if not data or isinstance(data['store'], SiteDb):
        return data
    site = site or SiteDb(f'{_directory.name}/{next(_numbers)}.db')
    site.update(data['store'], data, changes, now, opened=opened)
    return {**json.loads(json.dumps(compare.to_save(data))), 'store': site, 'urls': site.urls}


def urlset(*paths, extra='', lastmod=None):
    date = f'<lastmod>{lastmod}</lastmod>' if lastmod else ''
    entries = ''.join(f"<url><loc>{p if '://' in p else HOST + p}</loc>{date}{extra}</url>" for p in paths)
    return f'<?xml version="1.0" encoding="UTF-8"?><urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9" xmlns:xhtml="http://www.w3.org/1999/xhtml" xmlns:image="http://www.google.com/schemas/sitemap-image/1.1" xmlns:news="http://www.google.com/schemas/sitemap-news/0.9" xmlns:video="http://www.google.com/schemas/sitemap-video/1.1">{entries}</urlset>'


def index(*paths):
    entries = ''.join(f"<sitemap><loc>{p if '://' in p else HOST + p}</loc></sitemap>" for p in paths)
    return f'<sitemapindex xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">{entries}</sitemapindex>'


class Site:
    """pages: address -> text | bytes | status code | (status, text) | (redirect to,) | Exception"""

    def __init__(self, pages=None, seconds=1.0):
        self.pages = {HOST + k if k.startswith('/') else k: v for k, v in (pages or {}).items()}
        self.seconds = seconds
        self.now = 0.0
        self.asked = []

    def __setitem__(self, path, value):
        self.pages[HOST + path if path.startswith('/') else path] = value

    def __delitem__(self, path):
        del self.pages[HOST + path if path.startswith('/') else path]

    def clock(self):
        return self.now

    async def sleep(self, seconds):
        self.now += seconds

    async def fetch(self, url, timeout=None, read_body=True, **kwargs):
        self.asked.append(url)
        answer = self.pages.get(url, 404)
        seconds = self.seconds
        if isinstance(answer, dict):
            seconds, answer = answer['seconds'], answer['answer']
        self.now += min(seconds, timeout)
        if seconds > timeout:
            raise UrlFetchFailed(url=url, message='timed out')
        if isinstance(answer, Exception):
            raise answer
        if isinstance(answer, tuple) and len(answer) == 1:
            return await self.fetch(answer[0], timeout=timeout, read_body=read_body)
        status, body = (answer, '') if isinstance(answer, int) else answer if isinstance(answer, tuple) else (200, answer)
        return SimpleNamespace(url=url, status_code=status, headers={}, content=(body.encode() if isinstance(body, str) else body) if read_body else b'',
                               response_time=int(seconds * 1000))

    def part(self, state, store, max_time=10_000, filters=None, **kwargs):
        """One check's worth of reading. -> complete?"""
        options = {'request_timeout': 45, 'max_files': 2000, 'max_urls': 250_000, **kwargs}
        return asyncio.run(crawler.Crawler(state, store, settings.UrlFilter(settings.with_defaults(filters)), self.fetch, max_time=max_time, clock=self.clock, **options).run())

    def read(self, url=HOST, remembered=None, numbers=None, **kwargs):
        state = crawler.new_round(url, 'key', 1000, remembered=remembered, numbers=numbers)
        self.store = new_round_store()
        while not self.part(state, self.store, **kwargs):
            pass
        return crawler.result_or_error(state)

    def data(self, url=HOST, previous=None, options=None, **kwargs):
        remembered = previous['robots']['sitemaps'] if previous else None
        previous = saved(previous)
        state = self.read(url, remembered, numbers=previous and previous['store'].file_numbers(), filters=options, **kwargs)
        return compare.build(self.store, state, previous, 1000)


def changes(old, new, **options):
    old = saved(old)
    return compare.compare(old, new, settings.with_defaults(options))


def full_report(data, found=None, **options):
    return report.render(HOST, data, found, settings.with_defaults(options), first=found is None)


def gz(text):
    return gzip.compress(text.encode())
