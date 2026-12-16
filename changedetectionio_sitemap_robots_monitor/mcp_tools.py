"""Tools for AI assistants, on the MCP server of changedetection.io (register_mcp_tools). All only read what was recorded:

- sitemap_timeline: "our traffic dropped on 3 March, what changed around then?"
- sitemap_lost_pages: "which old addresses need a redirect since the relaunch?"
- sitemap_compare_sites: "what did our competitors publish this month?"
"""
import re
import time
from collections import Counter
from urllib.parse import unquote, urlsplit

from . import PROCESSOR_NAME, analyses
from .compare import section_of
from .report import mask
from .store import DAY

MAX_EVENTS = 300
MAX_PAGES = 200
MAX_EXAMPLES = 10
# What is worth reading first. The pages can be thousands, the others are few
KINDS = {'security': 'security', 'site': 'robots.txt, access and problems', 'removed': 'pages removed', 'moved': 'pages moved', 'new': 'pages new',
         'broken': 'pages that stopped working', 'works': 'pages that work again', 'updated': 'pages with another last modified date'}
_WORD = re.compile(r'[^\W\d_]{4,}')


def _period(args, default_days):
    from changedetectionio.blueprint.mcp import tools
    start, end = tools._range(args)
    end = end or int(time.time())
    return start if start is not None else end - default_days * DAY, end


def _when(timestamp):
    return time.strftime('%Y-%m-%d %H:%M', time.gmtime(timestamp))


def _site(watch):
    return {'uuid': watch.get('uuid'), 'title': watch.label, 'url': mask(watch.get('url') or '')}


def _answer(lines, found):
    from changedetectionio.blueprint.mcp.tools import UNTRUSTED_NOTE
    return '\n'.join([UNTRUSTED_NOTE, *lines]), found


def _recorded(watch, what, *args):
    from changedetectionio.blueprint.mcp.tools import ToolError
    found = analyses.read(watch.data_dir, what, *args)
    if found is None:
        raise ToolError(f"Nothing is recorded yet for '{watch.label}', its sitemaps have to be read completely once")
    return found


def _timeline(db, start, end, kinds):
    """The events of each check, the few important ones always, of the pages the number and some examples"""
    marks = ','.join('?' * len(kinds))
    found = {}
    for moment, kind, n in db.execute(f'SELECT time, kind, count(*) FROM event WHERE time BETWEEN ? AND ? AND kind IN ({marks}) '
                                      'GROUP BY time, kind ORDER BY time DESC', (start, end, *kinds)):
        found.setdefault(moment, {})[kind] = {'count': n, 'examples': []}
    left = MAX_EVENTS
    checks = []
    for moment, by_kind in found.items():
        if left <= 0:
            break
        for kind in KINDS:
            if kind not in by_kind:
                continue
            limit = min(left, 50 if kind in ('security', 'site') else MAX_EXAMPLES)
            for url, detail in db.execute('SELECT url, detail FROM event WHERE time = ? AND kind = ? ORDER BY id LIMIT ?', (moment, kind, limit)):
                text = f'{url} -> {detail}' if url and detail else url or detail
                by_kind[kind]['examples'].append(mask(text))
                left -= 1
        checks.append({'time': moment, 'changes': {k: by_kind[k] for k in KINDS if k in by_kind}})
    return {'checks': checks, 'checks_not_shown': len(found) - len(checks),
            'pages_by_day': [{'time': t, 'pages': n} for t, n in db.execute(
                'SELECT time, total FROM report_run WHERE time BETWEEN ? AND ? ORDER BY time DESC LIMIT 60', (start, end))],
            'recorded_since': db.execute('SELECT min(time) FROM report_run').fetchone()[0]}


def timeline(ctx, args, watch):
    start, end = _period(args, 30)
    found = _recorded(watch, _timeline, start, end, args.get('kinds') or [k for k in KINDS if k != 'updated'])
    lines = [f"{watch.label}, {_when(start)} to {_when(end)} UTC, newest first. Recorded since {_when(found['recorded_since'])}."]
    if found['recorded_since'] > start:
        lines.append("Nothing is known of before that.")
    for check in found['checks']:
        check['time'] = _when(check['time'])
        lines.append(f"\n{check['time']}")
        for kind, what in check['changes'].items():
            lines.append(f"- {KINDS[kind]}: {what['count']:,}")
            lines.extend(f"    {text}" for text in what['examples'])
            if what['count'] > len(what['examples']):
                lines.append(f"    ... and {what['count'] - len(what['examples']):,} more")
    if not found['checks']:
        lines.append("No changes in this period.")
    if found['checks_not_shown']:
        lines.append(f"\n{found['checks_not_shown']} older checks are left out, ask for a shorter period.")
    for day in found['pages_by_day']:
        day['time'] = _when(day['time'])
    found['recorded_since'] = _when(found['recorded_since'])
    return _answer(lines, {**_site(watch), **found})


def _lost(db, start, end, limit):
    gone = 'FROM page WHERE gone_on BETWEEN ? AND ?'
    return {
        'total': db.execute(f'SELECT count(*) {gone}', (start, end)).fetchone()[0],
        'lost': [{'url': mask(url), 'gone': _when(gone_on), 'probably_moved_to': mask(moved) if moved else None, 'answers': status,
                  'redirects_to': mask(redirect) if redirect else None}
                 for url, gone_on, moved, status, redirect in db.execute(
                     f'SELECT url, gone_on, moved_to, CASE WHEN checked_on >= gone_on THEN last_http_status END, CASE WHEN checked_on >= gone_on THEN redirects_to END '
                     f'{gone} ORDER BY gone_on DESC, url LIMIT ?', (start, end, limit))],
        # To find where the others could go. Not all pages of the site, that can be a million
        'new_pages': [mask(url) for url, in db.execute('SELECT url FROM page WHERE appeared_on BETWEEN ? AND ? AND gone_on IS NULL '
                                                       'ORDER BY appeared_on DESC, url LIMIT ?', (start, end, limit))],
    }


def lost_pages(ctx, args, watch):
    start, end = _period(args, 90)
    found = _recorded(watch, _lost, start, end, args.get('limit') or MAX_PAGES)
    lines = [f"{watch.label}: {found['total']:,} pages left the sitemap between {_when(start)} and {_when(end)} UTC and did not come back"
             + (f", the last {len(found['lost']):,} are listed" if found['total'] > len(found['lost']) else '') + '.']
    for page in found['lost']:
        line = f"- {page['url']} | gone {page['gone'][:10]}"
        if page['probably_moved_to']:
            line += f" | probably moved to {page['probably_moved_to']}"
        if page['redirects_to']:
            line += f" | redirects to {page['redirects_to']}"
        elif page['answers'] is not None:
            line += f" | answers {page['answers'] or 'nothing'}"
        lines.append(line)
    if found['lost']:
        lines.append("\nNot in the sitemap does not always mean deleted. Without 'answers' or 'redirects to' the address was not opened since, "
                     "so a redirect can be there already.")
    if found['new_pages']:
        lines += ["\nPages that are new in the same period, where the old ones could redirect to:", *(f"- {url}" for url in found['new_pages'])]
    return _answer(lines, {**_site(watch), **found})


def _activity(db, start, end):
    counts = dict(db.execute('SELECT kind, count(*) FROM event WHERE time BETWEEN ? AND ? AND kind IN (?, ?, ?) GROUP BY kind',
                             (start, end, 'new', 'removed', 'moved')))
    sections, words, examples = Counter(), Counter(), []
    for url, in db.execute("SELECT url FROM event WHERE time BETWEEN ? AND ? AND kind = 'new' ORDER BY time DESC, id LIMIT 20000", (start, end)):
        sections[section_of(url)] += 1
        path = unquote(urlsplit(url).path)
        words.update(set(_WORD.findall(path.rsplit('/', 2)[-1].lower() or path.lower())))
        if len(examples) < MAX_EXAMPLES:
            examples.append(mask(url))
    gone = Counter(section_of(url) for url, in db.execute("SELECT url FROM event WHERE time BETWEEN ? AND ? AND kind = 'removed' LIMIT 20000", (start, end)))
    return {
        'pages': db.execute('SELECT total FROM report_run WHERE time <= ? ORDER BY time DESC LIMIT 1', (end,)).fetchone(),
        'recorded_since': db.execute('SELECT min(time) FROM report_run').fetchone()[0],
        'new': counts.get('new', 0), 'removed': counts.get('removed', 0), 'moved': counts.get('moved', 0),
        'new_by_section': dict(sections.most_common(MAX_EXAMPLES)), 'removed_by_section': dict(gone.most_common(MAX_EXAMPLES)),
        'words_in_new_addresses': {word: n for word, n in words.most_common(20) if n > 1}, 'newest': examples,
    }


def compare_sites(ctx, args, watch):
    from changedetectionio.blueprint.mcp import tools
    start, end = _period(args, 30)
    tag = tools._resolve_tag(ctx, args['tag']) if args.get('tag') else None
    watches = [w for w in ctx.watches() if w.get('processor') == PROCESSOR_NAME and (not tag or tag in (w.get('tags') or []))]
    sites, waiting, deadline = [], [], time.monotonic() + tools.CHANGES_TIME_BUDGET
    for w in watches:
        found = analyses.read(w.data_dir, _activity, start, end) if time.monotonic() < deadline else None
        if found is None:
            waiting.append(w.label)
            continue
        since = found['recorded_since']
        sites.append({**_site(w), **found, 'pages': found['pages'][0] if found['pages'] else None, 'recorded_since': _when(since), 'whole_period': since <= start})
    sites.sort(key=lambda s: (-s['new'], s['title'] or ''))
    lines = [f"{len(sites)} sites, {_when(start)} to {_when(end)} UTC, the most new pages first"]
    for s in sites:
        pages = f"{s['pages']:,} pages, " if s['pages'] is not None else ''
        lines.append(f"\n{s['title']} | {pages}{s['new']:,} new, {s['removed']:,} removed, {s['moved']:,} moved"
                     + ('' if s['whole_period'] else f" | recorded only since {s['recorded_since']}, so not the whole period") + f" | uuid {s['uuid']}")
        for title, counts in (('new in', s['new_by_section']), ('removed from', s['removed_by_section']), ('words in new addresses', s['words_in_new_addresses'])):
            if counts:
                lines.append(f"  {title}: " + ', '.join(f'{name} {n:,}' for name, n in counts.items()))
        lines.extend(f"  new: {url}" for url in s['newest'])
    if waiting:
        lines.append(f"\nNothing recorded yet or no time left for: {', '.join(waiting)}")
    if not watches:
        lines.append(f"No monitors here. Add one with create_watch and processor '{PROCESSOR_NAME}'.")
    return _answer(lines, {'sites': sites, 'not_included': waiting})


def all_tools():
    period = {name: {'type': 'string', 'description': f"{what}, ISO date like 2026-10-01 or unix seconds"}
              for name, what in (('from', 'Start of the period'), ('to', 'End of the period, default now'))}
    watch = {'type': 'string', 'description': 'uuid of the monitor, or part of its title or URL'}
    return [
        {'name': 'sitemap_timeline', 'title': 'What changed on a site, and when', 'kind': 'read', 'processor': PROCESSOR_NAME, 'handler': timeline,
         'description': "Everything that was seen on one site in a period, newest first: pages that were added, removed or moved, robots.txt rules and what they "
                        "block (Google, ChatGPT search..), sitemap problems that began or were solved, security warnings. Use it to find what happened around the day "
                        "that traffic, rankings or AI visibility changed. Default the last 30 days.",
         'input_schema': {'watch': watch, **period, 'kinds': {'type': 'array', 'items': {'type': 'string', 'enum': list(KINDS)},
                                                              'description': "Only these, default all but 'updated'"}}, 'required': ['watch']},
        {'name': 'sitemap_lost_pages', 'title': 'Pages that are gone', 'kind': 'read', 'processor': PROCESSOR_NAME, 'handler': lost_pages,
         'description': "Addresses that left the sitemap of a site in a period and did not come back, where each probably moved to, what it answers now when that was "
                        "checked, and the pages that are new in that period. Use it after a relaunch or migration to make a redirect list. Default the last 90 days.",
         'input_schema': {'watch': watch, **period, 'limit': {'type': 'integer', 'minimum': 1, 'maximum': 1000, 'description': f'Default {MAX_PAGES}'}},
         'required': ['watch']},
        {'name': 'sitemap_compare_sites', 'title': 'What sites publish', 'kind': 'read', 'handler': compare_sites,
         'description': "Compares what several monitored sites did in a period: how many pages they added, removed and moved, in which sections, the words in the new "
                        "addresses and examples. Use it for 'what did our competitors publish or stop this month'. Default all sites and the last 30 days.",
         'input_schema': {'tag': {'type': 'string', 'description': "Only the sites in this tag/group, e.g. 'competitors'"}, **period}},
    ]
