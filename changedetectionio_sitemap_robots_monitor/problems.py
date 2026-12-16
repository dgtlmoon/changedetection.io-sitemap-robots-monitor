"""What is wrong with a file: collected per kind, with a count and the first example, so that a sitemap with 50,000 bad
dates is one line in the report."""
import re

ERROR, WARNING, SECURITY = 'error', 'warning', 'security'
SEVERITIES = (SECURITY, ERROR, WARNING)


class Problems:
    def __init__(self, items=None):
        # key -> {'severity', 'text' with {n}, 'n', 'example'}
        self.items = {} if items is None else items

    def add(self, severity, key, text, example=None, n=1):
        item = self.items.setdefault(key, {'severity': severity, 'text': text, 'n': 0, 'example': example})
        item['n'] += n

    def merge(self, other):
        for key, item in other.items.items():
            self.add(item['severity'], key, item['text'], item.get('example'), n=item['n'])

    def sorted(self):
        """[(key, item)] the most important first, always in the same order"""
        return sorted(self.items.items(), key=lambda i: (SEVERITIES.index(i[1]['severity']), i[0]))


_ONE = {'lines': 'line', 'entries': 'entry', 'addresses': 'address', 'dates': 'date', 'values': 'value', 'images': 'image', 'articles': 'article',
        'videos': 'video', 'pages': 'page', 'versions': 'version', 'rules': 'rule', 'indexes': 'index', 'URLs': 'URL', 'sitemaps': 'sitemap',
        'are': 'is', 'have': 'has', 'go': 'goes', 'do': 'does', 'use': 'uses', 'miss': 'misses', 'look': 'looks', 'come': 'comes', 'their': 'its'}


def problem_text(item):
    text = item['text']
    if item['n'] == 1 and '{n}' in text:
        text = re.sub(r'[A-Za-z]+', lambda word: _ONE.get(word[0], word[0]), text)
    text = text.replace('{n}', f"{item['n']:,}")
    return f"{text}, for example {item['example']}" if item.get('example') else text
