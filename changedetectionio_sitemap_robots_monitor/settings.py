"""The settings of a watch, with their defaults, and the filter they make"""
import hashlib
import json
import os
import re
from urllib.parse import urlsplit, urlunsplit

DEFAULTS = {
    'max_changes': 20,          # "Show [20] sitemap changes in the change report"
    'include': [],
    'exclude': [],
    'ignore_query': False,
    'track_lastmod': False,
    'track_robots': True,
    'track_problems': True,
    'confirm_drop_percent': 30,
    'check_urls': False,        # Open the pages? Never by default
    'check_urls_which': 'changed',  # changed, rolling, all
    'check_urls_max': 20,
    'check_urls_report': 'batch',  # batch, end
    'check_urls_plain': True,   # False: with the fetch method of the watch, so maybe a browser
}


def with_defaults(saved):
    return {key: default if (saved or {}).get(key) is None else saved[key] for key, default in DEFAULTS.items()}


def check_mode(settings):
    """Which pages to open: off, changed, rolling or all"""
    return settings['check_urls_which'] if settings['check_urls'] is True else 'off'


def _from_env(name, default):
    try:
        return max(1, int(os.getenv(name, '').strip() or default))
    except ValueError:
        return default


def max_time_batch():
    """Seconds that one check may take, the rest waits for the next one"""
    return _from_env('SITEMAP_VALIDATOR_MAX_TIME_BATCH', 40)


def max_files():
    return _from_env('SITEMAP_VALIDATOR_MAX_FILES', 2_000)


def max_urls():
    return _from_env('SITEMAP_VALIDATOR_MAX_URLS', 2_000_000)


def line_to_regex(line):
    """One line of the include/exclude list: /a regex/ , or text where * is anything. Raises re.error"""
    line = line.strip()
    if len(line) > 2 and line.startswith('/') and line.endswith('/') and re.search(r'[\\^$.|?+()\[\]{}]', line):
        return re.compile(line[1:-1], re.IGNORECASE)
    return re.compile('.*'.join(re.escape(part) for part in line.split('*')), re.IGNORECASE)


class UrlFilter:
    def __init__(self, settings):
        self.include = [line_to_regex(line) for line in settings['include'] if line.strip()]
        self.exclude = [line_to_regex(line) for line in settings['exclude'] if line.strip()]
        self.ignore_query = settings['ignore_query']

    def __call__(self, url):
        """The URL as it is compared, None when it is left out"""
        if self.include and not any(r.search(url) for r in self.include):
            return None
        if any(r.search(url) for r in self.exclude):
            return None
        if self.ignore_query and ('?' in url or '#' in url):
            parts = urlsplit(url)
            return urlunsplit((parts.scheme, parts.netloc, parts.path, '', ''))
        return url


def config_key(url, settings):
    """Another one means that the lists before and after can't be compared: a new starting point"""
    relevant = [url, settings['include'], settings['exclude'], settings['ignore_query']]
    return hashlib.sha256(json.dumps(relevant).encode()).hexdigest()[:16]
