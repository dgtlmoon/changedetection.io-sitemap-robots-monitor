"""Looks in the site database (see store.py for what is in it), for the "Sitemap Analyses" tab of the History and Preview page."""
import sqlite3
import time
from pathlib import Path

from loguru import logger

from . import PROCESSOR_NAME, store

DAYS = 30


def read(directory, what, *args):
    """what(db, *args) on the site database, or None when there is nothing yet. Never makes, changes or deletes the file"""
    path = Path(store.path_of(directory, store.SITE))
    if not path.is_file():
        return None
    db = None
    try:
        db = sqlite3.connect(f'{path.resolve().as_uri()}?mode=ro', uri=True, timeout=1)
        if db.execute('SELECT 1 FROM report_run LIMIT 1').fetchone():
            return what(db, *args)
    except sqlite3.Error as e:
        logger.warning(f"Sitemap Monitor: {path} can't be read now: {e}")
    finally:
        if db:
            db.close()


def stats(directory, now=None):
    """None when there is nothing yet. Runs each time the page is opened: only small tables and indexes, never all pages"""
    return read(directory, _stats, now or int(time.time()))


def _stats(db, now):
    db.row_factory = sqlite3.Row
    latest = db.execute('SELECT * FROM report_run ORDER BY time DESC LIMIT 1').fetchone()
    month = db.execute('SELECT coalesce(sum(new), 0) AS new, coalesce(sum(removed), 0) AS removed, coalesce(sum(moved), 0) AS moved '
                       'FROM report_run WHERE time >= ?', (now - DAYS * store.DAY,)).fetchone()
    return {
        'days': DAYS,
        'since': db.execute('SELECT min(time) FROM report_run').fetchone()[0],
        'total': latest['total'], 'files': latest['files'],
        'month': dict(month),
        'broken': db.execute('SELECT count(*) FROM page WHERE fails >= 2 AND fails > 0 AND gone_on IS NULL').fetchone()[0],
        'robots_versions': db.execute('SELECT count(*) FROM robots_txt').fetchone()[0],
        'newest': [dict(r) for r in db.execute('SELECT url, appeared_on AS time FROM page WHERE appeared_on IS NOT NULL AND gone_on IS NULL '
                                               'ORDER BY appeared_on DESC, url LIMIT 5')],
        'gone': [dict(r) for r in db.execute('SELECT url, gone_on AS time, moved_to FROM page WHERE gone_on IS NOT NULL ORDER BY gone_on DESC, url LIMIT 5')],
        'problems': [dict(r) for r in db.execute('SELECT severity, count AS n, text, example, since FROM problem WHERE solved_on IS NULL ORDER BY since, key')],
    }


def tab(watch):
    from .problems import problem_text
    from .report import mask

    found = stats(watch.data_dir)
    if found:
        for page in found['newest'] + found['gone']:
            page.update(url=mask(page['url']), moved_to=page.get('moved_to') and mask(page['moved_to']))
        found['problems'] = [{'severity': p['severity'], 'since': p['since'], 'text': mask(problem_text(p))} for p in found['problems']]
    return {'id': 'sitemap-analyses', 'label': 'Sitemap Analyses', 'template': f'{PROCESSOR_NAME}/analyses.html', 'context': {'stats': found}}
