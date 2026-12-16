"""Reads robots.txt and all the sitemaps, in as many parts as it takes.

A round is everything once. Its state is a dict that goes to disk between the parts (the URLs go to the Store immediately), so a
round goes on after the time of a check is up, or after a restart. Nothing is compared before the round is complete: a page that "is gone" can be in a file
that wasn't read yet.
"""
import asyncio
import re
import time
from dataclasses import dataclass
from urllib.parse import urljoin, urlsplit

from . import robots as robots_txt
from . import sitemap
from .problems import ERROR, SECURITY, WARNING, Problems

MAX_DEPTH = 3
MAX_ROUND_AGE = 24 * 3600
FAILED_IN_A_ROW = 5     # The site is down or blocks us, going on only makes it worse
MIN_SECONDS = 3         # Less than this left: don't start another request
TYPED, FROM_ROBOTS, TRIED, REMEMBERED = 'the address of this watch', 'robots.txt', 'tried, robots.txt lists none', 'robots.txt of last time'

# What became of a file
# LIMIT: we didn't read it, too large for us
OK, MISSING, FAILED, SKIPPED, LIMIT = 'ok', 'missing', 'failed', 'skipped', 'limit'


class SiteUnreachable(Exception):
    """Nothing could be read. For the user, as the error of the watch."""


@dataclass
class Answer:
    """How a request went: one of OK, MISSING (it isn't there) or FAILED (we don't know)"""
    state: str
    url: str
    content: bytes = b''
    status: int = 0
    reason: str = ''
    http_response_time: int | None = None   # Milliseconds until the server began to answer, None: no answer or not known
    blocked: bool = False   # The site doesn't want us, says nothing about this address


def _is_challenge(response):
    headers = response.headers or {}
    return str(headers.get('cf-mitigated', '')).lower() == 'challenge'


async def ask(fetch, url, timeout, **kwargs):
    """fetch: an async function like difference_detection_processor.fetch_url()"""
    from changedetectionio.plugin_api import UrlFetchFailed
    try:
        response = await fetch(url, timeout=timeout, **kwargs)
    except UrlFetchFailed as e:
        if e.too_large:
            return Answer(FAILED, url, reason="larger than 50 MB, the limit for a sitemap", status=200)
        return Answer(FAILED, url, reason=f"no answer: {str(e)[:200]}")
    answer = _what_it_means(response)
    answer.http_response_time = response.response_time
    return answer


def _what_it_means(response):
    status = response.status_code
    if status in (401, 403, 429, 503) or _is_challenge(response):
        why = {401: 'it wants a login', 429: 'too many requests', 503: 'not available right now'}.get(status, 'access was blocked')
        return Answer(FAILED, response.url, status=status, reason=f"{why} ({status})", blocked=status != 401)
    if 200 <= status < 300:
        return Answer(OK, response.url, content=response.content, status=status)
    if 400 <= status < 500:
        return Answer(MISSING, response.url, status=status, reason=f"not found ({status})")
    return Answer(FAILED, response.url, status=status, reason=f"the server answered with an error ({status})")


def kind_of(url):
    path = urlsplit(url).path.lower()
    if path.endswith('/robots.txt'):
        return 'robots'
    if path.endswith(('.xml', '.xml.gz', '.txt', '.txt.gz')):
        return 'sitemap'
    return 'page' if path.strip('/') or urlsplit(url).query else 'site'


def new_round(url, config_key, now, remembered=None, numbers=None):
    """remembered: the sitemaps that robots.txt listed last time, for when it can't be read now
    numbers: {address of a file: its number} of before, a file keeps it
    """
    kind = kind_of(url)
    root = urljoin(url, '/robots.txt')
    tasks = [['robots', url if kind == 'robots' else root, TYPED if kind == 'robots' else '', None]]
    if kind in ('sitemap', 'page'):
        tasks.append(['sitemap' if kind == 'sitemap' else 'sniff', url, TYPED, None])
    return {
        'started': now, 'config_key': config_key, 'kind': kind, 'url': url, 'remembered': remembered or [],
        'queue': tasks, 'files': {}, 'robots': None, 'tried': [], 'total_urls': 0, 'numbers': numbers or {},
    }


def _usual_names(state):
    # wp-sitemap.xml is WordPress without an SEO plugin, sitemap-index.xml is of static site generators
    names = [urljoin(state['robots']['url'], f'/{name}') for name in ('sitemap.xml', 'sitemap_index.xml', 'wp-sitemap.xml', 'sitemap-index.xml')]
    path = urlsplit(state.get('url') or '').path
    directory = path if '.' not in path.rpartition('/')[2] else path.rpartition('/')[0]
    if state['kind'] == 'site' and directory.strip('/'):
        names.append(urljoin(state['robots']['url'], f"/{directory.strip('/')}/sitemap.xml"))
    return names


def number_of(state, address):
    numbers = state['numbers']
    if address not in numbers:
        numbers[address] = max(numbers.values(), default=0) + 1
    return numbers[address]


def is_usable(state, config_key, now):
    return bool(state) and state.get('config_key') == config_key and 0 <= now - state.get('started', 0) < MAX_ROUND_AGE


class Crawler:
    def __init__(self, state, store, url_filter, fetch, request_timeout, max_time, max_files, max_urls, progress=lambda text: None, clock=time.monotonic):
        self.state = state
        self.store = store
        self.url_filter = url_filter
        self.fetch = fetch
        self.request_timeout = request_timeout
        self.max_files = max_files
        self.max_urls = max_urls
        self.progress = progress
        self.clock = clock
        self.deadline = clock() + max_time
        self.failed_in_a_row = 0

    def seconds_left(self):
        return self.deadline - self.clock()

    def status_text(self):
        done, waiting = len(self.state['files']), len(self.state['queue'])
        return f"Reading sitemaps, {done} of {done + waiting}" if done else "Reading robots.txt"

    async def run(self):
        """Reads until the round is complete (True) or the time is up (False). Always at least one file."""
        first = True
        while self.state['queue']:
            left = self.seconds_left()
            if not first and left < MIN_SECONDS:
                return False
            self.progress(self.status_text())
            if self.state['total_urls'] >= self.max_urls:
                self._leave_out_the_rest()
                return True
            what, url, found, parent = task = self.state['queue'].pop(0)
            timeout = max(1, min(self.request_timeout, left))
            answer = await ask(self.fetch, url, timeout)
            if answer.state == FAILED and not answer.status and not first and timeout < self.request_timeout and self.seconds_left() < MIN_SECONDS:
                # It had only the rest of our time. It is the first of the next part, with all of the time
                self.state['queue'].insert(0, task)
                return False
            first = False
            await getattr(self, f'_{what}')(answer, url, found, parent)
            self._give_up_when_down(answer)
        return True

    def _give_up_when_down(self, answer):
        self.failed_in_a_row = self.failed_in_a_row + 1 if answer.state == FAILED else 0
        if self.failed_in_a_row >= FAILED_IN_A_ROW:
            raise SiteUnreachable(f"{self.failed_in_a_row} files in a row could not be read, stopped so that the site isn't asked more. "
                                  f"The last one was {answer.url}: {answer.reason}")

    async def _robots(self, answer, url, found, parent):
        robots = {'url': answer.url, 'state': answer.state, 'status': answer.status, 'reason': answer.reason, 'text': '', 'sitemaps': []}
        if answer.state == OK:
            parsed = robots_txt.parse(answer.content)
            robots['sitemaps'] = parsed.sitemaps
            robots['text'] = parsed.text
            robots['problems'] = parsed.problems.items
            if 'robots_html' in parsed.problems.items:
                robots.update(state=MISSING, reason="an HTML page, not a robots.txt")
        self.state['robots'] = robots
        if urlsplit(answer.url).path != '/robots.txt' and self.state['kind'] == 'robots':
            robots.setdefault('problems', {})['robots_place'] = {
                'severity': WARNING, 'n': 1, 'example': None,
                'text': "Search engines only read the robots.txt at the top of a site, they never see this one"}
        if self.state['kind'] in ('robots', 'site'):
            self._look_for_sitemaps()

    def _look_for_sitemaps(self):
        robots = self.state['robots']
        listed, found = robots['sitemaps'], FROM_ROBOTS
        if robots['state'] == FAILED and self.state['remembered']:
            listed, found = self.state['remembered'], REMEMBERED
        if listed:
            self.state['queue'] += [['sitemap', url, found, None] for url in listed]
        else:
            self.state['queue'].append(['guess', _usual_names(self.state)[0], TRIED, None])

    async def _sniff(self, answer, url, found, parent):
        """An address that doesn't look like a sitemap: it is one when that is what comes back (/sitemap.php?id=1)"""
        if answer.state == OK and answer.content:
            parsed, _ = await self._parse(answer)
            if parsed:
                return await self._add(url, answer, found, parent, parsed)
        self.state['kind'] = 'site'
        self._look_for_sitemaps()

    async def _guess(self, answer, url, found, parent):
        """The usual names one after the other, when robots.txt lists none. Last in the directory of the watch: /en/sitemap.xml"""
        parsed, reason = await self._parse(answer)
        if not parsed and reason.kind in ('html', 'empty', MISSING):
            self.state['tried'].append(f"{answer.url}: {reason}")
            names = _usual_names(self.state)
            if url in names[:-1]:
                self.state['queue'].append(['guess', names[names.index(url) + 1], TRIED, None])
            return
        await self._add(url, answer, found, parent, parsed, reason)

    async def _sitemap(self, answer, url, found, parent):
        parsed, reason = await self._parse(answer)
        await self._add(url, answer, found, parent, parsed, reason)

    @staticmethod
    async def _parse(answer):
        if answer.state != OK:
            return None, sitemap.NotASitemap(answer.reason, kind=answer.state)
        try:
            # A large file takes some tenths of a second, other watches use this thread too
            return await asyncio.to_thread(sitemap.parse, answer.content), None
        except sitemap.NotASitemap as e:
            return None, e

    async def _add(self, url, answer, found, parent, parsed, reason=None):
        files = self.state['files']
        depth = files[parent]['depth'] + 1 if parent else 0
        file = files[url] = {'number': number_of(self.state, url), 'final': answer.url, 'found': found, 'parent': parent, 'depth': depth, 'state': OK,
                             'status': answer.status, 'bytes': len(answer.content), 'http_response_time': answer.http_response_time}
        if not parsed:
            file.update(state=MISSING if answer.state == MISSING else FAILED, reason=str(reason))
            return
        # Two addresses that end at the same file, it counts once
        if any(other is not file and other['state'] == OK and other['final'] == answer.url for other in files.values()):
            file.update(state=SKIPPED, reason="the same file as another one in this list")
            return
        file.update(kind=parsed.kind, problems=parsed.problems.items)
        if parsed.kind == 'index':
            file['count'] = len(parsed.entries)
            self._add_children(url, answer.url, depth, parsed)
            return
        if self.state['total_urls'] + len(parsed.entries) > self.max_urls and self.state['total_urls']:
            file.update(state=LIMIT, reason=f"over the limit of {self.max_urls:,} URLs", problems={})
            self.state['total_urls'] = self.max_urls
            return
        self.state['total_urls'] += len(parsed.entries)
        file['count'] = len(parsed.entries)
        await asyncio.to_thread(self._store_urls, file, parsed)

    def _store_urls(self, file, parsed):
        rows = [(key, lastmod) for url, lastmod in parsed.entries if (key := self.url_filter(url)) is not None]
        twice = self.store.add(file['number'], rows)
        if twice and not self.url_filter.ignore_query:
            seen = set()
            file['twice'] = [twice, next(url for url, _ in sorted(rows, key=lambda r: r[0]) if url in seen or seen.add(url))]

    def _leave_out_the_rest(self):
        for _, url, found, parent in self.state['queue']:
            self.state['files'].setdefault(url, {'number': number_of(self.state, url), 'final': url, 'found': found, 'parent': parent, 'depth': 0, 'state': LIMIT,
                                                 'reason': f"over the limit of {self.max_urls:,} URLs"})
        self.state['queue'] = []

    def _add_children(self, url, final, depth, parsed):
        files, queue = self.state['files'], self.state['queue']
        problems = Problems(files[url]['problems'])
        if depth:
            problems.add(ERROR, 'nested_index', "{n} sitemap indexes are inside another index, search engines refuse that", example=final)
        known = {task[1] for task in queue} | {f['final'] for f in files.values()} | set(files)
        for child, _ in parsed.entries:
            if child in known:
                continue
            known.add(child)
            if depth >= MAX_DEPTH or len(files) + len(queue) >= self.max_files:
                why = "too many levels of indexes" if depth >= MAX_DEPTH else f"over the limit of {self.max_files:,} files"
                files[child] = {'number': number_of(self.state, child), 'final': child, 'found': final, 'parent': url, 'depth': depth + 1, 'state': LIMIT, 'reason': why}
                continue
            queue.append(['sitemap', child, final, url])


def result_or_error(state):
    """Of a complete round: raises SiteUnreachable when not one sitemap could be read"""
    files = state['files']
    if any(f['state'] == OK for f in files.values()):
        return state
    if not files:
        robots = state['robots']
        where = [f"{robots['url']}: {robots['reason'] or 'lists no sitemap'}"] + state['tried']
        raise SiteUnreachable("No sitemap found. Tried " + ", ".join(where)
                              + ". If it is somewhere else, use the address of the sitemap as the URL of this watch.")
    url, file = next(iter(files.items()))
    raise SiteUnreachable(f"The sitemap could not be read. {file['final']}: {file['reason']}"
                          + (f" (and {len(files) - 1} more)" if len(files) > 1 else ""))


# What the addresses in a sitemap give away
_SENSITIVE = re.compile(r'/(\.git|\.env|\.svn|\.aws|wp-admin|phpmyadmin|adminer|administrator|admin|backups?)(/|$)'
                        r'|\.(sql|bak|old|log|env|pem|key)$', re.IGNORECASE)
_SECRET_PARAM = re.compile(r'[?&;](access_token|api_?key|auth|password|passwd|secret|session_?id|phpsessid|sid|token)=[^&]', re.IGNORECASE)
_STAGING = re.compile(r'(^|[.-])(staging|stage|stg|dev|develop|test|testing|uat|preprod|qa|local|localhost|internal|intranet)([.-]|\d|$)', re.IGNORECASE)
_PRIVATE_IP = re.compile(r'^(127\.|10\.|192\.168\.|172\.(1[6-9]|2\d|3[01])\.|169\.254\.|\[?::1|\[?f[cd])')


def without_www(host):
    return host[4:] if host.startswith('www.') else host


def is_internal(host):
    return bool(_STAGING.search(host) or _PRIVATE_IP.match(host))


def check_urls(urls, site_url):
    """Problems of the list of URLs as a whole"""
    problems = Problems()
    site = urlsplit(site_url)
    site_host = (site.hostname or '').lower()
    site_is_staging = is_internal(site_host)
    for url in urls:
        parts = urlsplit(url)
        host = (parts.hostname or '').lower()
        if host != site_host:
            if without_www(host) == without_www(site_host):
                problems.add(WARNING, 'www_mixed', f"{{n}} URLs are not on {site_host} but on the address with or without www", example=url)
            elif not site_is_staging and is_internal(host):
                problems.add(SECURITY, 'staging', "{n} URLs go to what looks like a test or internal site", example=url)
            else:
                problems.add(WARNING, 'other_host', "{n} URLs are on another site", example=url)
        elif parts.scheme == 'http' and site.scheme == 'https':
            problems.add(WARNING, 'http_mixed', "{n} URLs are http://, the sitemap is https://", example=url)
        if _SENSITIVE.search(parts.path):
            problems.add(SECURITY, 'sensitive', "{n} URLs look like they should not be public", example=url)
        if parts.query and _SECRET_PARAM.search(f"?{parts.query}"):
            problems.add(SECURITY, 'secret', "{n} URLs have a password, token or session in them", example=url)
    return problems
