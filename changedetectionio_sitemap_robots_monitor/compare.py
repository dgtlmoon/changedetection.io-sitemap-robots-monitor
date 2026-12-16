"""What is different between two complete rounds, and what that means. No network in here.

The URLs are never all in memory, see store.py. So: one pass after the other through the sorted lists.
"""
import re
import unicodedata
from urllib.parse import unquote, urlsplit

from . import robots as robots_txt
from .crawler import FAILED, LIMIT, OK, SKIPPED, check_urls, is_internal, number_of, without_www
from .problems import ERROR, SECURITY, WARNING, Problems
from .sitemap import parse_lastmod

BURST = 50  # This many new pages at once in a new directory is worth a warning


def section_of(url):
    """/blog/a/post -> /blog/ , a page at the top is in /"""
    parts = urlsplit(url).path.split('/')
    return f"/{parts[1]}/" if len(parts) > 2 and parts[1] else '/'


def build(store, state, previous, now):
    """A complete round -> what is saved and compared: files, problems, access, sections.., and 'urls' (in the store).

    previous: the same of last time, or None. A file that failed this time keeps its pages of last time.
    """
    files = {url: dict(file) for url, file in state['files'].items()}
    if previous:
        _keep_what_failed(files, state, store, previous)

    problems = Problems()
    limited = sum(1 for file in files.values() if file['state'] == LIMIT)
    if limited:
        problems.add(WARNING, 'limited', "{n} sitemaps are over the limit and were not read. Removed pages can't be reported for this site", n=limited)
    for file in files.values():
        if file['state'] == OK:
            problems.merge(Problems(file.get('problems')))
        elif file['state'] not in (SKIPPED, LIMIT) and (not previous or file.get('failures', 1) > 1):
            problems.add(ERROR, 'unread', "{n} sitemaps could not be read, their pages are kept as they were", example=f"{file['final']}: {file['reason']}")

    seen = _Overview(store.urls, files)
    if seen.twice:
        problems.add(WARNING, 'twice', "{n} URLs are listed twice", example=seen.twice_example, n=seen.twice)
    site_url = _site_of(seen.hosts, state['robots']['url'])
    problems.merge(check_urls(store.urls, site_url))
    _check_file_hosts(files, state['robots'], problems)
    robots = _robots_of(state['robots'], previous, problems)
    parsed = robots_txt.parse(robots['text'].encode())
    problems.merge(parsed.problems)
    access = robots_txt.access(parsed, store.urls, seen.total)
    _check_blocked(access, problems)

    return {
        'files': files, 'urls': store.urls, 'store': store, 'total': seen.total, 'sections': seen.sections, 'scripts': sorted(seen.scripts),
        'problems': problems.items, 'access': access, 'site': site_url,
        'robots': {**robots, 'rules': parsed.groups, 'cloudflare': sorted(parsed.cloudflare)},
        'when': now,
    }


def to_save(data):
    return {key: value for key, value in data.items() if key not in ('urls', 'store')}


class _Overview:
    """What can be counted in one pass"""
    def __init__(self, urls, files):
        self.total, self.sections, self.hosts, self.scripts = 0, {}, {}, set()
        in_files = [file['twice'] for file in files.values() if 'twice' in file]
        self.twice = sum(n for n, _ in in_files)
        examples = [example for _, example in in_files]
        for url, _, how_many in urls.rows():
            self.total += 1
            section = section_of(url)
            self.sections[section] = self.sections.get(section, 0) + 1
            host = urlsplit(url).netloc.rpartition('@')[2].lower()
            self.hosts[host] = self.hosts.get(host, 0) + 1
            self.scripts |= _scripts(url)
            if how_many > 1:
                self.twice += 1
                examples = examples or [url]
        self.twice_example = min(examples, default=None)


def _site_of(hosts, robots_url):
    """The address that most pages are on. The sitemaps can be somewhere else (a CDN), and robots.txt answers with and without www"""
    robots = urlsplit(robots_url)
    if not hosts or is_internal(max(sorted(hosts), key=hosts.get)):
        # A live site whose sitemap is full of staging addresses is what we want to find, not what to compare with
        return f"{robots.scheme}://{robots.netloc}/"
    return f"{robots.scheme}://{max(sorted(hosts), key=hosts.get)}/"


def _other_query(old, new):
    """{new address: old address} of the sitemaps where only the part after the ? is different. Webshops have
    sitemap_products_1.xml?from=1&to=5, and that is ?from=1&to=6 when there is another product: still the same file.
    """
    def without_query(addresses, others):
        found = {}
        for address in addresses:
            if address not in others:
                found.setdefault(address.partition('?')[0], []).append(address)
        return found
    before, after = without_query(old, new), without_query(new, old)
    # With more of them (sitemap.php?page=1) nobody knows which is which
    return {addresses[0]: before[key][0] for key, addresses in after.items() if len(addresses) == 1 and len(before.get(key, [])) == 1}


def _keep_what_failed(files, state, store, previous):
    old_files = previous['files']
    renamed = _other_query(old_files, files)
    for url, file in list(files.items()):
        if file['state'] in (OK, SKIPPED, LIMIT):
            continue
        old = old_files.get(renamed.get(url, url))
        file['failures'] = (old or {}).get('failures', 0) + 1
        if not old:
            continue
        for key in ('count', 'kind', 'twice'):
            if key in old:
                file[key] = old[key]
        store.replace_file(file['number'], previous['store'].urls_of_file(old['number']))
        # An index: the files that were found in it, and in those
        keep = {url, renamed.get(url, url)}
        for old_url, old_file in old_files.items():
            if old_file.get('parent') in keep and old_url not in files:
                keep.add(old_url)
                number = number_of(state, old_url)
                files[old_url] = {**old_file, 'number': number}
                store.replace_file(number, previous['store'].urls_of_file(old_file['number']))


def _check_file_hosts(files, robots, problems):
    here = without_www(urlsplit(robots['url']).hostname or '')
    for file in files.values():
        host = without_www(urlsplit(file['final']).hostname or '')
        if host != here and not host.endswith(f'.{here}') and not here.endswith(f'.{host}'):
            problems.add(SECURITY, 'file_host', "{n} sitemaps are on another site", example=file['final'])


def _robots_of(robots, previous, problems):
    robots = dict(robots)
    problems.merge(Problems(robots.pop('problems', None)))
    if robots['state'] != FAILED:
        robots['failures'] = 0
        return robots
    before = (previous or {}).get('robots') or {}
    robots['failures'] = before.get('failures', 0) + 1
    if not previous or robots['failures'] > 1:
        if robots['status'] >= 500:
            problems.add(ERROR, 'robots_error', f"robots.txt answers with an error ({robots['status']}). Google stops reading the site, uses its last copy "
                                                "after 12 hours, and acts as if there is none after about 30 days")
        else:
            problems.add(WARNING, 'robots_unread', f"robots.txt could not be read, {robots['reason']}")
    # The rules of last time, until we know better
    return {**robots, 'text': before.get('text', ''), 'sitemaps': before.get('sitemaps', [])}


def _check_blocked(access, problems):
    for who in access:
        if who['token'] != 'Googlebot' or who['state'] == 'allowed':
            continue
        if who['state'] == 'blocked':
            problems.add(ERROR, 'all_blocked', "robots.txt blocks every page of the sitemap for Google")
        else:
            rule = f"Disallow: {who['rules'][0][0]}, for example {who['example']}" if who['rules'] else who['example']
            problems.add(WARNING, 'some_blocked', "{n} pages of the sitemap are blocked for Google by robots.txt", example=rule, n=who['blocked'])


MAX_LISTED = 10_000  # Of each kind, the numbers are always of all


class Found(list):
    """The first ones, and how many there are"""
    total = 0

    def add(self, item):
        self.total += 1
        if len(self) < MAX_LISTED:
            self.append(item)


def _side_by_side(old_urls, new_urls):
    """Both lists are sorted: (url, row of old or None, row of new or None)"""
    old_rows, new_rows = old_urls.rows(), new_urls.rows()
    old, new = next(old_rows, None), next(new_rows, None)
    while old or new:
        if new is None or old and old[0] < new[0]:
            yield old[0], old, None
            old = next(old_rows, None)
        elif old is None or new[0] < old[0]:
            yield new[0], None, new
            new = next(new_rows, None)
        else:
            yield new[0], old, new
            old, new = next(old_rows, None), next(new_rows, None)


def compare(old, new, settings):
    """-> removed, moved, new, updated: Found, and security, notes, other: [text]"""
    added, removed, updated = Found(), Found(), Found()
    sections, scripts, days = {}, {}, {}
    for url, before, after in _side_by_side(old['urls'], new['urls']):
        if after is None:
            removed.add(url)
            continue
        day = after[1] and after[1][:10]
        if day:
            days[day] = days.get(day, 0) + 1
        if before is None:
            added.add(url)
            section = section_of(url)
            sections[section] = sections.get(section, 0) + 1
            for script in _scripts(url):
                scripts.setdefault(script, Found()).add(url)
        elif day and before[1] and before[1] != after[1] and parse_lastmod(before[1]) != parse_lastmod(after[1]):
            updated.add(url)

    # With files that weren't read, a page can just as well have moved to one of those
    if any(file['state'] == LIMIT for file in new['files'].values()):
        removed = Found()
    # Nearly all the same: the date of when the file was made, not of the pages
    one_date = sum(days.values()) >= 20 and max(days.values()) >= sum(days.values()) * 0.9
    if one_date or not settings['track_lastmod']:
        updated = Found()

    result = {**no_changes(), 'removed': removed, 'new': added, 'updated': updated}
    if max(removed.total, added.total) <= MAX_LISTED:
        _find_moved(result)
    _new_sections(old, sections, result)
    _new_scripts(old, scripts, result)
    _file_changes(old, new, result)
    if settings['track_robots']:
        _robots_changes(old, new, result)
    if settings['track_problems']:
        _problem_changes(old['problems'], new['problems'], result)
    return result


def no_changes():
    return {'removed': Found(), 'moved': Found(), 'new': Found(), 'updated': Found(), 'security': [], 'notes': [], 'other': []}


def is_empty(changes):
    return not any(changes.values())


def dropped_percent(old, changes):
    gone = changes['removed'].total + changes['moved'].total
    return 100 * gone / old['total'] if gone >= 10 else 0


def _find_moved(result):
    """Gone here and new there with the same last part of the address, and only one of each"""
    def by_name(urls):
        names = {}
        for url in urls:
            name = urlsplit(url).path.rstrip('/').rpartition('/')[2].lower()
            if name and not re.fullmatch(r'\d+|index(\.\w+)?', name):
                names.setdefault(name, []).append(url)
        return names

    targets = by_name(result['new'])
    moved = [(urls[0], targets[name][0]) for name, urls in by_name(result['removed']).items() if len(urls) == 1 and len(targets.get(name, [])) == 1]
    gone, arrived = {m[0] for m in moved}, {m[1] for m in moved}
    for key, items in (('moved', sorted(moved)), ('removed', [u for u in result['removed'] if u not in gone]), ('new', [u for u in result['new'] if u not in arrived])):
        result[key] = Found()
        for item in items:
            result[key].add(item)


def _new_sections(old, added, result):
    before = old['sections']
    known = set(old.get('sections_seen') or before)
    for section, count in sorted(added.items()):
        if section in before or section == '/':
            continue
        pages = '1 page' if count == 1 else f'{count:,} pages'
        if section in known:
            result['notes'].append(f"Section {section} is back, with {pages}")
        elif count >= BURST:
            result['security'].append(f"{section} is new and has {count:,} pages at once. If nobody on your team added them, the site may be hacked")
        else:
            result['notes'].append(f"New section {section}, with {pages}")


SCRIPTS = {'CJK': 'Chinese or Japanese', 'HIRAGANA': 'Japanese', 'KATAKANA': 'Japanese', 'HANGUL': 'Korean', 'CYRILLIC': 'Cyrillic',
           'ARABIC': 'Arabic', 'THAI': 'Thai', 'HEBREW': 'Hebrew', 'GREEK': 'Greek', 'DEVANAGARI': 'Hindi'}


def _scripts(url):
    if '%' not in url and url.isascii():
        return set()
    return {SCRIPTS[name] for c in unquote(url) if ord(c) > 0x2ff
            for name in [unicodedata.name(c, '').split(' ')[0].split('-')[0]] if name in SCRIPTS}


def _new_scripts(old, found, result):
    if not old['total']:
        return
    for script, urls in sorted(found.items()):
        if script not in old['scripts']:
            how_many = '1 new page has' if urls.total == 1 else f'{urls.total:,} new pages have'
            result['security'].append(f"{how_many} {script} letters in the address, no page had that before, for example {urls[0]}")


def _file_changes(old, new, result):
    renamed = _other_query(old['files'], new['files'])
    for url in sorted(set(new['files']) - set(old['files']) - set(renamed)):
        result['other'].append(f"new sitemap file: {new['files'][url]['final']}")
    for url in sorted(set(old['files']) - set(new['files']) - set(renamed.values())):
        result['other'].append(f"sitemap file is gone: {old['files'][url]['final']}")


def _robots_changes(old, new, result):
    before, after = old['robots'], new['robots']
    if after['failures']:
        return
    here = without_www(urlsplit(after['url']).hostname or '')
    renamed = _other_query(before['sitemaps'], after['sitemaps'])
    for url in after['sitemaps']:
        if url not in before['sitemaps'] and url not in renamed:
            elsewhere = without_www(urlsplit(url).hostname or '') != here
            result['security' if elsewhere else 'other'].append(f"robots.txt lists a new sitemap{' on another site' if elsewhere else ''}: {url}")
    for url in before['sitemaps']:
        if url not in after['sitemaps'] and url not in renamed.values():
            result['other'].append(f"robots.txt no longer lists the sitemap {url}")

    changed = robots_txt.rule_changes(before['rules'], after['rules'])
    states = {who['token']: who['state'] for who in old['access']}
    for who in new['access']:
        was = states.get(who['token'])
        if was is None or was == who['state'] or 'blocked' not in (was, who['state']):
            continue
        if not changed:
            continue  # Only the pages are different, that is told as a problem
        if who['state'] == 'blocked':
            by = ", by the part that Cloudflare adds to robots.txt" if who['cloudflare'] else ""
            result['other'].append(f"{who['name']} ({who['token']}) is now BLOCKED{by}: {who['means']}")
        else:
            result['other'].append(f"{who['name']} ({who['token']}) is no longer blocked")
    cloudflare = set(after['cloudflare']) | set(before['cloudflare'])
    for sign, agent, rule in changed:
        who = 'everyone' if agent == '*' else agent
        by = " (by Cloudflare)" if agent in cloudflare else ""
        result['other'].append(f"robots.txt rule {sign} for {who}: {rule}{by}")
    lines = robots_txt.other_changes(before['text'], after['text'])
    for sign in ('removed', 'added'):
        comments = [line for s, line in lines if s == sign and line.startswith('#')]
        rest = [line for s, line in lines if s == sign and not line.startswith('#')]
        # What Cloudflare adds comes with a page of text
        shown = comments if len(comments) <= 3 else []
        result['other'] += [f"robots.txt line {sign}: {line[:200]}" for line in rest + shown]
        if comments and not shown:
            result['other'].append(f"robots.txt: {len(comments)} lines of comments {sign}, the first is {comments[0][:200]}")
    if changed:
        result['notes'].append("Google can keep using the robots.txt of before for up to 24 hours")


def _problem_changes(before, after, result):
    from .problems import problem_text
    for key, item in Problems(after).sorted():
        if key not in before:
            result['security' if item['severity'] == SECURITY else 'other'].append(
                problem_text(item) if item['severity'] == SECURITY else f"new problem: {problem_text(item)}")
    for key, item in Problems(before).sorted():
        if key not in after:
            result['other'].append(f"solved: {problem_text({**item, 'example': None})}")
