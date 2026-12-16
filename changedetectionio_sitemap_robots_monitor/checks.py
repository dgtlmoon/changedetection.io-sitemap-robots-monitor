"""Do the pages answer? Off by default: opening many pages in a short time is how to get blocked.

A batch at each check, a few pages at the same time, each of those with a pause after every page. It stops at the first sign that
the site doesn't want it. What is left is for the next batch, which comes soon and doesn't read the sitemaps again (see processor.py).
"""
import asyncio
import threading
import time
from collections import deque
from dataclasses import dataclass

from .crawler import FAILED, MISSING, ask

PAUSE = 1.0
BLOCKED_FOR = 3600
RETRY_AFTER = 600       # A page that failed once. Twice in a minute can be one restart of the server
NEXT_BATCH_SECONDS = 60
ROUND_EVERY = 86400     # "All pages": at most this often
FAILED_IN_A_ROW = 5     # Then it's not the page
MIN_SECONDS = 3         # Less than this left: no other page


class Slots:
    """How many pages are open at the same time, in all watches together: never more than changedetection.io has workers"""
    def __init__(self):
        self.taken, self.lock = 0, threading.Lock()

    def take(self, total, wanted):
        # Always one, a watch never waits for another
        with self.lock:
            number = max(1, min(wanted, total - self.taken))
            self.taken += number
            return number

    def give_back(self, number):
        with self.lock:
            self.taken -= number


slots = Slots()


@dataclass
class Opened:
    """One page, what is saved of it"""
    url: str
    status: int
    error: str | None
    redirects_to: str | None
    http_response_time: int | None
    fails: int


def new_state(saved=None):
    """What is remembered between the batches.

    waiting: new and removed pages that had no turn yet. blocked_until: nothing is opened before that time. round: when the round of
    "all pages" that we are in began, None when there is none. last_round: when the last one began. to_tell: found, not reported yet
    """
    return {'waiting': [], 'blocked_until': 0, 'round': None, 'last_round': 0, 'to_tell': {'broken': {}, 'works': []}, **(saved or {})}


def choose(site, state, urls, changes, mode, limit, now):
    """Which to open now: those that waited, removed and new ones, a second try, then never opened and the longest ago"""
    waiting = [url for url in state['waiting'] if url in urls]
    chosen = dict.fromkeys(waiting + list(changes.get('removed', [])) + list(changes.get('new', [])))
    if site:
        chosen.update(dict.fromkeys(url for url in site.once_failed(limit, before=now - RETRY_AFTER) if url in urls))
    later = list(chosen)[limit:limit + 1000]
    if mode != 'changed' and len(chosen) < limit:
        if not site:
            others = iter(urls)
        elif mode == 'all':
            others = site.longest_unchecked(2 * limit, before=state['round']) if state['round'] else []
        else:
            others = site.longest_unchecked(2 * limit)
        for url in others:
            if len(chosen) >= limit:
                break
            if not site or url in urls:
                chosen.setdefault(url)
    return list(chosen)[:limit], later


async def run(site, state, urls, changes, mode, limit, fetch, request_timeout, seconds_left, progress=lambda text: None,
              now=time.time, sleep=asyncio.sleep, at_once=1, started=None):
    """Opens pages until the limit or the time is reached. state: see new_state(), is updated.

    fetch: raises BrowserConnectError when there is no browser, then nothing is known about the page and it waits

    site: what is known of before (a store.Site), or None at the first check. at_once: this many pages at the same time.
    started: the time that is saved with the pages
    -> {'broken': [(url, why)], 'works': [url], 'gone': {removed url: what it answers}, 'opened': [Opened], 'no_browser': why or None}
    """
    from changedetectionio.plugin_api import BrowserConnectError
    found = {'broken': [], 'works': [], 'gone': {}, 'opened': [], 'no_browser': None}
    started = int(now()) if started is None else started
    if mode != 'all':
        state['round'] = None
    elif not state['round'] and started - state['last_round'] >= ROUND_EVERY:
        state['round'] = state['last_round'] = started
    if now() < state['blocked_until']:
        return found

    chosen, later = choose(site, state, urls, changes, mode, limit, started)
    waiting, queue = dict.fromkeys(chosen + later), deque(chosen)
    number = slowest = failed_in_a_row = 0

    async def open_pages():
        nonlocal number, slowest, failed_in_a_row
        mine = 0
        while queue:
            if mine:
                await sleep(PAUSE)
            # The first always has its turn, or a site with many sitemaps would never get to it. After that the slowest so far
            # (a browser needs several seconds) tells if there is time for another
            left = seconds_left() if number else max(seconds_left(), request_timeout)
            if not queue or left < max(MIN_SECONDS, 1.5 * slowest):
                return
            url = queue.popleft()
            number, mine = number + 1, mine + 1
            progress(f"Checking URLs, {number} of {len(chosen)}")
            before_it = seconds_left()
            try:
                answer = await ask(fetch, url, max(1, min(request_timeout, left)), read_body=False)
            except BrowserConnectError as e:
                found['no_browser'] = e.msg
                queue.clear()
                return
            slowest = max(slowest, before_it - seconds_left())
            if not answer.status and left < request_timeout and seconds_left() < 1:
                return  # It had less time than it should have, so that says nothing. It is first in line at the next check
            del waiting[url]
            _note(url, answer)
            failed_in_a_row = failed_in_a_row + 1 if answer.state == FAILED else 0
            if answer.blocked or failed_in_a_row >= FAILED_IN_A_ROW:
                state['blocked_until'] = now() + BLOCKED_FOR
                queue.clear()

    def _note(url, answer):
        redirects_to = answer.url if answer.url.rstrip('/') != url.rstrip('/') else None
        before = fails = site.fails_of(url) if site else 0
        # Blocked is not the fault of the page as far as we know. It goes to the back of the line, or one page that is for members
        # only would keep the others waiting for ever
        if not answer.blocked:
            if url not in urls:
                found['gone'][url] = _what_became_of_it(answer, redirects_to)
                fails = 0
            else:
                fails = min(before + 1, 2) if answer.state in (MISSING, FAILED) else 0
                if fails == 2 and before < 2:
                    found['broken'].append((url, answer.reason))
                elif not fails and before == 2:
                    found['works'].append(url)
        found['opened'].append(Opened(url, answer.status, answer.reason or None, redirects_to, answer.http_response_time, fails))

    tasks = [asyncio.ensure_future(open_pages()) for _ in range(min(at_once, len(chosen)))]
    try:
        await asyncio.gather(*tasks)
    finally:
        for task in tasks:
            task.cancel()

    # What became of a removed page belongs to the report of now, later it is no news
    state['waiting'] = [url for url in waiting if url in urls] if mode == 'changed' or later or changes.get('new') else []
    if mode == 'all' and state['round'] and site and not chosen and not site.once_failed(1):
        state['round'] = None
    return found


def seconds_to_next_batch(state, mode, no_browser, now):
    """None when there is nothing left to open before the next normal check"""
    if mode == 'off' or not (state['waiting'] or state['round']):
        return None
    if state['blocked_until'] > now:
        return int(state['blocked_until'] - now) + 1
    return RETRY_AFTER if no_browser else NEXT_BATCH_SECONDS


def remember(state, found):
    """For the report when all is done"""
    broken, works = state['to_tell']['broken'], state['to_tell']['works']
    for url, why in found['broken']:
        if url in works:
            works.remove(url)
        else:
            broken[url] = why
    for url in found['works']:
        if broken.pop(url, None) is None:
            works.append(url)


def take_what_is_to_tell(state):
    """-> {'broken': [(url, why)], 'works': [url]}, for compare's changes"""
    to_tell, state['to_tell'] = state['to_tell'], {'broken': {}, 'works': []}
    return {'broken': sorted(to_tell['broken'].items()), 'works': sorted(to_tell['works'])}


def _what_became_of_it(answer, redirects_to):
    if answer.state == MISSING:
        return f"deleted, {answer.status}"
    if answer.state == FAILED:
        return answer.reason
    return f"goes to {redirects_to}" if redirects_to else "still online, but no longer listed"


def broken_urls(site, found, urls):
    """All that are broken now, also those of before"""
    broken = {url: why for url, why in (site.broken() if site else []) if url in urls}
    broken.update(found['broken'])
    return sorted((url, why) for url, why in broken.items() if url not in found['works'])
