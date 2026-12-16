"""The text that becomes the snapshot: short, always in the same order, with what changed at the end.

Never all the URLs, and no dates that move: every line that is different without a reason is noise in the next comparison.
"""
import re
from urllib.parse import urlsplit

from .crawler import FAILED, FROM_ROBOTS, LIMIT, MISSING, OK, REMEMBERED
from .problems import SECURITY, Problems, problem_text

CHANGES_HEADING = 'CHANGES'
MAX_FILES_SHOWN = 50
MAX_SECTIONS_SHOWN = 20
MAX_URL_LENGTH = 300

_USER_INFO = re.compile(r'(https?://)[^/@\s]+@')
_SECRET = re.compile(r'(?i)([?&;](?:[a-z_-]*(?:token|key|secret|password|passwd|signature)|auth|sig|sid|session_?id|phpsessid)=)[^&\s,)]+')


def mask(text):
    return _SECRET.sub(r'\1***', _USER_INFO.sub(r'\1***@', text))


def before_changes(report):
    """The report without its last part, to compare the next one with"""
    return re.split(rf'(?m)^{CHANGES_HEADING}$', report, maxsplit=1)[0].rstrip() + '\n'


def _short(url):
    return url if len(url) <= MAX_URL_LENGTH else url[:MAX_URL_LENGTH] + '...'


def _count(n, one, many=None):
    return f"{n:,} {one if n == 1 else many or one + 's'}"


def _columns(rows):
    """Lines with the first columns under each other"""
    widths = [max(len(row[i]) for row in rows) for i in range(len(rows[0]) - 1)] if rows else []
    return ['  '.join([cell.ljust(w) for cell, w in zip(row, widths, strict=False)] + [row[-1]]).rstrip() for row in rows]


def render(watch_url, data, changes, settings, first=False, broken=(), gone=None, days_quiet=0):
    lines = [f"SITEMAP & ROBOTS.TXT REPORT {watch_url}",
             f"Sitemaps: {sum(1 for f in data['files'].values() if f['state'] == OK or 'count' in f):,}",
             f"URLs: {data['total']:,}"]
    for heading, part in (('FILES', _files(data)), ('SECTIONS', _sections(data)), ('PROBLEMS', _problems(data, broken)),
                          ('WHO CAN READ YOUR SITE', _access(data))):
        lines += ['', heading, *part]
    lines += ['', CHANGES_HEADING]
    lines += [f"First check, {_count(data['total'], 'URL')}. Changes are shown here from now on"] if first \
        else _changes(changes, settings['max_changes'], gone or {}, days_quiet)
    return mask('\n'.join(lines)) + '\n'


def _natural(text):
    """So that sitemap-2 comes before sitemap-10"""
    return [int(part) if part.isdecimal() else part for part in re.split(r'([0-9]+)', text)]


def _files(data):
    robots = data['robots']
    if robots['state'] == OK or robots.get('failures') == 1 and robots['text']:
        state = ''
    else:
        state = robots['reason']
    lines = [(robots['url'], state)]
    rows = []
    for file in data['files'].values():
        found = 'from ' + (urlsplit(file['found']).path.rpartition('/')[2] or file['found']) if '//' in file['found'] else file['found']
        if found in (FROM_ROBOTS, REMEMBERED):
            found = 'from robots.txt'
        what = f"{_count(file['count'], 'sitemap' if file.get('kind') == 'index' else 'URL')}, {found}" if 'count' in file else found
        # Once is no news, see compare.py
        told = file['state'] not in (OK,) and not (file.get('failures') == 1 and 'count' in file)
        if told:
            what = f"{'NOT READ: ' if file['state'] in (FAILED, MISSING, LIMIT) else ''}{file['reason']}, {found}"
        rows.append((file.get('kind') != 'index', _natural(file['final']), file['final'], what))
    rows.sort()
    lines += [(_short(address), what) for _, _, address, what in rows[:MAX_FILES_SHOWN]]
    result = _columns(lines)
    if len(rows) > MAX_FILES_SHOWN:
        result.append(f"... and {len(rows) - MAX_FILES_SHOWN:,} more")
    return result


def _sections(data):
    counts = data['sections']
    if not counts:
        return ['none']
    biggest = sorted(counts.items(), key=lambda c: (-c[1], c[0]))
    shown = _columns([(section, f"{count:,}") for section, count in sorted(biggest[:MAX_SECTIONS_SHOWN])])
    if len(biggest) > MAX_SECTIONS_SHOWN:
        shown.append(f"... and {len(biggest) - MAX_SECTIONS_SHOWN:,} more")
    return shown


def _problems(data, broken):
    rows = [(item['severity'], problem_text(item)) for _, item in Problems(data['problems']).sorted()]
    if broken:
        url, why = broken[0]
        rows.append(('error', f"{_count(len(broken), 'page does', 'pages do')} not work, for example {_short(url)}: {why}"))
    return _columns(rows) if rows else ['none found']


def _access(data):
    rows = []
    for who in data['access']:
        state = {'allowed': 'yes', 'blocked': 'BLOCKED', 'partly': 'partly'}[who['state']]
        note = ''
        if who['state'] == 'blocked':
            note = who['means'] + (" (added by Cloudflare, not in your own file)" if who['cloudflare'] else "")
        elif who['state'] == 'partly':
            note = f"{who['blocked']:,} of {who['total']:,} pages are blocked"
            if who['rules']:
                note += f" by Disallow: {who['rules'][0][0]}"
        rows.append((who['name'], who['token'], state, note))
    return _columns(rows)


def _changes(changes, limit, gone, days_quiet):
    pages = ('new', 'removed', 'moved', 'updated')
    summary = ', '.join(f"{changes[what].total:,} {what}" for what in pages if changes[what])
    lines = [f"Pages: {summary}"] if summary else []
    if days_quiet >= 7:
        lines.append(f"First change in {days_quiet} days")
    lines += changes['notes']
    # What matters most first, so that it is never in the "and 392 more"
    items = [('security', text) for text in changes['security']]
    items += [('broken', f"{_short(url)}  ({why})") for url, why in changes.get('broken', [])]
    items += [('site', text) for text in changes['other']]
    items += [('works', f"{_short(url)}  (works again)") for url in changes.get('works', [])]
    items += [('removed', _short(url) + (f"  ({gone[url]})" if url in gone else '')) for url in changes['removed']]
    items += [('moved', f"{_short(old)} -> {_short(new)}  (probably)") for old, new in changes['moved']]
    items += [('new', _short(url)) for url in changes['new']]
    items += [('updated', _short(url)) for url in changes['updated']]
    lines += _columns(items[:limit])
    # The lists have only the first ones, see compare.MAX_LISTED
    total = len(items) + sum(changes[what].total - len(changes[what]) for what in pages)
    if total > limit:
        lines.append(f"... and {total - limit:,} more")
    return lines


def problem_count(data, broken=()):
    return len(data['problems']) + bool(broken), any(i['severity'] == SECURITY for i in data['problems'].values())
