"""Reads robots.txt: what it lists, what is wrong with it, what it blocks. No network in here.

https://www.rfc-editor.org/rfc/rfc9309.html
"""
import difflib
import re
from dataclasses import dataclass, field
from urllib.parse import quote, urlsplit

from .bots import AI, SEARCH
from .problems import ERROR, WARNING, Problems
from .sitemap import is_web_url

MAX_BYTES = 500 * 1024  # What Google reads of it

RULES = ('allow', 'disallow')
KNOWN = {'user-agent', *RULES, 'sitemap',
         # Not in the RFC, but used: some search engines know them, others skip the line
         'crawl-delay', 'host', 'clean-param', 'request-rate', 'visit-time', 'content-signal', 'content-usage', 'license', 'llm-policy'}


@dataclass
class Robots:
    sitemaps: list = field(default_factory=list)
    groups: dict = field(default_factory=dict)      # user agent in lower case -> ["Disallow: /x", ...]
    cloudflare: set = field(default_factory=set)    # user agents in the part that Cloudflare wrote
    problems: Problems = field(default_factory=Problems)
    text: str = ''


def _agent(value):
    """The name that counts: "Googlebot/2.1" and "Googlebot Images" are read as Googlebot"""
    return '*' if value.startswith('*') else re.split(r'[\s/*]', value.lower())[0]


def parse(content):
    """bytes -> Robots. An HTML page is a Robots with that as its problem."""
    result = Robots()
    problems = result.problems
    if len(content) > MAX_BYTES:
        problems.add(WARNING, 'robots_large', "robots.txt is larger than 500 KB, Google ignores the rest")
        content = content[:MAX_BYTES]
    result.text = text = content.decode('utf-8-sig', errors='replace')
    if re.match(r'\s*<(!doctype|html|head|\?xml)', text, re.IGNORECASE):
        problems.add(ERROR, 'robots_html', "robots.txt is an HTML page, not a text file")
        result.text = ''
        return result

    # Only Allow and Disallow end the list of user agents, nothing else does: not an empty line, not Crawl-delay. So with
    #   User-agent: * / Crawl-delay: 10 / (empty line) / User-agent: BadBot / Disallow: /
    # everybody is blocked. `apart`: there was something in between, `sharing`: the lines that get the rules of the next ones
    agents, rules_started, in_cloudflare = [], False, False
    apart, sharing, last_agent = False, [], None
    for number, line in enumerate(text.splitlines(), start=1):
        if 'cloudflare' in line.lower() and line.lstrip().startswith('#'):
            if re.search(r'\bbegin\b', line, re.IGNORECASE):
                in_cloudflare = True
            elif re.search(r'\bend\b', line, re.IGNORECASE):
                in_cloudflare = False
        apart = apart or not line.strip()
        line = line.partition('#')[0].strip()
        if not line:
            continue
        name, colon, value = (part.strip() for part in line.partition(':'))
        name = name.lower()
        if not colon or name not in KNOWN:
            guess = difflib.get_close_matches(name.split()[0], [k for k in KNOWN], n=1, cutoff=0.75) if name else []
            example = f'line {number}, "{line[:80]}"' + (f" (is that {guess[0].capitalize()}?)" if guess else "")
            problems.add(WARNING, 'robots_unknown', "{n} lines in robots.txt are not understood by search engines", example=example)
        elif name == 'sitemap':
            # Belongs to no group, may be anywhere
            if not is_web_url(value):
                problems.add(WARNING, 'robots_sitemap', "{n} Sitemap lines in robots.txt are not a full URL", example=value[:200])
            elif value not in result.sitemaps:
                result.sitemaps.append(value)
        elif name == 'user-agent':
            if rules_started:
                agents, rules_started, sharing = [], False, []
            elif agents and apart:
                sharing.append(last_agent)
            last_agent, apart = f'line {number}, "{line[:80]}"', False
            agents.append(_agent(value))
            result.groups.setdefault(agents[-1], [])
            if in_cloudflare:
                result.cloudflare.add(agents[-1])
        else:
            apart = True
            if name in RULES:
                rules_started = True
                if sharing and name == 'disallow' and value:
                    problems.add(WARNING, 'robots_shared', "{n} User-agent lines in robots.txt have no Allow or Disallow of their own, so the rules of the "
                                 "next User-agent are also for them", example=sharing[0], n=len(sharing))
                    sharing = []
                if not agents:
                    problems.add(WARNING, 'robots_no_agent', "{n} rules in robots.txt come before any User-agent line and do nothing", example=f"line {number}")
                for agent in agents:
                    rule = f"{name.capitalize()}: {value}".rstrip()
                    if rule not in result.groups[agent]:
                        result.groups[agent].append(rule)
    return result


def rule_changes(before, after):
    """What was added to and removed from the rules, [(sign, user agent, rule)]. Order and comments are no change."""
    changes = []
    for agent in sorted(set(before) | set(after)):
        old, new = before.get(agent, []), after.get(agent, [])
        changes += [('removed', agent, rule) for rule in old if rule not in new]
        changes += [('added', agent, rule) for rule in new if rule not in old]
    return changes


def other_changes(before, after):
    """The lines that are no rule and no sitemap, [(sign, line)] of two texts: comments, Crawl-delay, and what nobody understands.

    A comment in which only a number is different is no change, or "# generated on 2026-12-16" would be news every day.
    """
    def lines(text):
        found = {}
        for line in text.splitlines():
            line = line.strip()
            if line.strip('# \t') and line.partition(':')[0].strip().lower() not in ('user-agent', 'sitemap', *RULES):
                found.setdefault(re.sub(r'\d+', '0', line) if line.startswith('#') else line, line)
        return found
    old, new = lines(before), lines(after)
    return [('removed', line) for key, line in old.items() if key not in new] + [('added', line) for key, line in new.items() if key not in old]


def _group_of(groups, token):
    """The group a crawler follows: its own, else the one for everybody. None when there is neither."""
    token = token.lower()
    if token in groups:
        return token
    return '*' if '*' in groups else None


def _matches(rule, target):
    """* is anything, $ at the end is the end. Not a regex: one with many * can take forever, and anybody can write a robots.txt"""
    end = rule.endswith('$')
    first, *others = (rule[:-1] if end else rule).split('*')
    if not target.startswith(first):
        return False
    at = len(first)
    if not others:
        return not end or at == len(target)
    for part in others[:-1]:
        at = target.find(part, at)
        if at < 0:
            return False
        at += len(part)
    return target.endswith(others[-1]) and len(target) - at >= len(others[-1]) if end else target.find(others[-1], at) >= 0


def access(robots, urls, total):
    """What each crawler may read of these `total` URLs (or of the homepage, without any).

    -> [{'name', 'token', 'ai', 'state': allowed|partly|blocked, 'blocked': how many, 'total', 'by': '*' or its own group,
         'cloudflare': bool, 'means', 'rules': [(rule, how many)]}]
    """
    from protego import Protego

    if not total:
        urls, total = ['https://example.com/'], 1
    seen = {}  # Crawlers that follow the same group get the same answer
    result = []
    for ai, crawlers in ((False, SEARCH), (True, AI)):
        for name, token, means in crawlers:
            group = _group_of(robots.groups, token)
            if group not in seen:
                has_rules = any(rule.startswith('Disallow: ') for rule in robots.groups.get(group, []))
                # Only the rules of this group, which ones those are is decided in parse()
                parser = Protego.parse('User-agent: *\n' + '\n'.join(robots.groups.get(group, [])))
                seen[group] = _count_blocked(robots.groups[group], (url for url in urls if not parser.can_fetch(url, token))) if has_rules else (0, None, [])
            blocked, example, rules = seen[group]
            result.append({
                'name': name, 'token': token, 'ai': ai, 'means': means,
                'state': 'allowed' if not blocked else 'blocked' if blocked == total else 'partly',
                'blocked': blocked, 'total': total, 'example': example,
                'by': group, 'cloudflare': group in robots.cloudflare, 'rules': rules,
            })
    return result


def _count_blocked(rules, blocked):
    """(how many, the first, [(rule, how many of them)]), the rule that counts for a URL is the longest that matches"""
    patterns = sorted(((path, quote(path, safe="/*$%?=&;:@!'()+,~#[]")) for kind, _, path in (r.partition(': ') for r in rules)
                       if kind == 'Disallow' and path), key=lambda p: -len(p[0]))
    counts, total, first = {}, 0, None
    for url in blocked:
        total += 1
        first = first or url
        parts = urlsplit(url)
        target = quote(parts.path or '/', safe="/%:@!$&'()*+,;=~") + (f"?{parts.query}" if parts.query else '')
        rule = next((path for path, pattern in patterns if _matches(pattern, target)), None)
        if rule:
            counts[rule] = counts.get(rule, 0) + 1
    return total, first, sorted(counts.items(), key=lambda c: (-c[1], c[0]))
