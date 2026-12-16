"""The list of pages in the "Sitemap Analyses" tab: one part at a time, with what is known of each (see store.py)"""
import sqlite3
import time
from urllib.parse import urlsplit

from . import PROCESSOR_NAME, analyses, settings, store
from .report import mask

PER_PAGE = 50
MAX_FOUND = 10_000      # Of a search, more are not counted
MAX_SEARCH = 200
THERE = 'gone_on IS NULL'
# What to show: (label, which pages, in what order). Except "all" each has an index, so it is quick with a million pages
SHOW = {
    'all': ('All', THERE, 'url'),
    'new': ('New', f'appeared_on >= :since AND {THERE}', 'appeared_on DESC, url'),
    'broken': ('Not working', f'fails >= 2 AND fails > 0 AND {THERE}', 'broken_on DESC, url'),
    'removed': ('Removed', 'gone_on IS NOT NULL', 'gone_on DESC, url'),
}
COLUMNS = 'url, lastmod, known_since, appeared_on, gone_on, moved_to, checked_on, last_http_status, error, redirects_to, http_response_time, fails, broken_on'


def find(db, show='all', search='', number=1, now=None):
    """Part `number` of the pages. Nothing in here is masked yet, except what can be searched"""
    db.row_factory = sqlite3.Row
    _, where, order = SHOW[show]
    values = {'since': (now or int(time.time())) - analyses.DAYS * store.DAY}
    counts = {name: db.execute(f'SELECT count(*) FROM page WHERE {w}', values).fetchone()[0] for name, (_, w, _) in SHOW.items()}
    total = counts[show]
    if search:
        # Who can see this page doesn't have to be somebody who may know the tokens in an address, so those can't be guessed by searching
        db.create_function('masked', 1, mask, deterministic=True)
        values['search'] = '%' + search.replace('\\', '\\\\').replace('%', '\\%').replace('_', '\\_') + '%'
        where += " AND url LIKE :search ESCAPE '\\' AND masked(url) LIKE :search ESCAPE '\\'"
        total = db.execute(f'SELECT count(*) FROM (SELECT 1 FROM page WHERE {where} LIMIT {MAX_FOUND})', values).fetchone()[0]
    parts = max(1, -(-total // PER_PAGE))
    number = min(max(1, number), parts)
    rows = db.execute(f'SELECT {COLUMNS} FROM page WHERE {where} ORDER BY {order} LIMIT {PER_PAGE} OFFSET {(number - 1) * PER_PAGE}', values)
    return {'rows': [dict(r) for r in rows], 'counts': counts, 'total': total, 'parts': parts, 'number': number, 'since': values['since'],
            'more_than_counted': bool(search) and total >= MAX_FOUND}


def state_of(page):
    """-> (kind, words). The kind is the colour: good, bad, unsure, moved, gone or none"""
    if page['gone_on']:
        return ('moved', 'Moved') if page['moved_to'] else ('gone', 'Removed')
    if page['fails'] >= 2:
        return 'bad', 'Not working'
    if page['fails']:
        return 'unsure', 'Trying again'
    if not page['checked_on']:
        return 'none', 'Not opened yet'
    if page['error']:
        return 'unsure', 'Blocked us'
    if page['redirects_to']:
        return 'moved', 'Redirects'
    return 'good', 'Works'


def _address(url, host):
    """-> (what to show, the link or None). Without the host when it is the site itself. No link when there is a secret in it"""
    shown = mask(url)
    try:
        parts = urlsplit(url)
    except ValueError:
        return shown, None
    link = url if shown == url and parts.scheme in ('http', 'https') else None
    if parts.netloc and parts.netloc == host:
        shown = shown.split(parts.netloc, 1)[1] or '/'
    return shown, link


def _milliseconds(n):
    return '' if n is None else f'{n} ms' if n < 1000 else f'{n / 1000:.1f} s'


def context(watch, datastore, args):
    """Variables for pages.html, None when there is nothing yet"""
    from changedetectionio.processors.base import difference_detection_processor
    show = args.get('show') if args.get('show') in SHOW else 'all'
    search = (args.get('q') or '').strip()[:MAX_SEARCH]
    number = args.get('page') or ''
    number = int(number) if number.isascii() and number.isdigit() and len(number) < 8 else 1
    found = analyses.read(watch.data_dir, find, show, search, number)
    if found is None:
        return None
    # The site's own address is in most of them
    hosts = [urlsplit(p['url']).netloc for p in found['rows']]
    host = max(set(hosts), key=hosts.count) if hosts else ''
    for page in found['rows']:
        if page['gone_on'] and (page['checked_on'] or 0) < page['gone_on']:
            # What it answered while it was still there says nothing about now
            page.update(last_http_status=None, http_response_time=None, error=None)
        target = page['moved_to'] if page['gone_on'] else page['redirects_to']
        page['kind'], page['state'] = state_of(page)
        page['shown'], page['link'] = _address(page['url'], host)
        page['target'] = _address(target, host)[0] if target else None
        page['is_new'] = not page['gone_on'] and bool(page['appeared_on']) and page['appeared_on'] >= found['since']
        page['took'] = _milliseconds(page['http_response_time'])
        page['why'] = mask(page['error'] or '')
        page['url'] = mask(page['url'])
        page['moved_to'] = page['redirects_to'] = page['error'] = None
    saved = difference_detection_processor(datastore, watch.get('uuid')).get_extra_watch_config(f'{PROCESSOR_NAME}.json')
    opens = settings.check_mode(settings.with_defaults(saved)) != 'off'
    first = (found['number'] - 1) * PER_PAGE
    return {**found, 'show': show, 'q': search, 'host': host, 'first': first + 1, 'last': first + len(found['rows']),
            'filters': [(name, label, found['counts'][name]) for name, (label, _, _) in SHOW.items()],
            'opens_pages': opens, 'with_answers': opens or any(p['checked_on'] for p in found['rows']),
            'with_lastmod': show != 'removed' and any(p['lastmod'] for p in found['rows'])}


def html(watch, datastore, args):
    from flask import render_template
    found = context(watch, datastore, args)
    return render_template(f'{PROCESSOR_NAME}/pages.html', uuid=watch.get('uuid'), **found) if found else None
