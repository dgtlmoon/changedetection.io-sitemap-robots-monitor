"""What is kept between checks, as SQLite files in the watch's directory. Not in memory: a site can have a million pages.

- Round: the pages of the round that is being read, deleted when it is complete
- Site: everything we know about the site. Its pages, also those that are gone, and what happened when

"Clear history" deletes every file there with a dot in its name, except the settings ({processor}.json). So these go too, and
the next check starts from zero.

Site keeps more than the report of now needs, because nobody can find out later when a page appeared. All times are unix
timestamps. Only columns that say what was seen, what it means can be worked out from them:

  pages that live short, or come and go       page.known_since / appeared_on / gone_on / times_gone
  how much is published in a month            page.appeared_on, or event
  which section is never updated              page.lastmod_on (when we saw it change, whatever the site says)
  broken for how long                         page.broken_on
  how large the site was at some time         report_run.total
  since when ChatGPT is blocked               robots_txt (every version)
  how long problems stay                      problem.since / solved_on
  a sitemap that gets slower or larger        file_read
"""
import json
import os
import sqlite3

from loguru import logger

from . import PROCESSOR_NAME

SITE, ROUND = 'site.db', 'round.db'
MAX_GONE = 200_000      # Pages that are gone, the oldest are forgotten first
MAX_EVENTS = 500_000
DAY = 86400
NEVER = 1 << 62         # A time after all others

SITE_TABLES = '''
CREATE TABLE about (name TEXT PRIMARY KEY, value TEXT);

CREATE TABLE page (
    url TEXT PRIMARY KEY,
    file INTEGER,           -- file.id, the first one it is in
    lastmod TEXT,           -- As in the sitemap
    known_since INTEGER,    -- When we saw it first
    appeared_on INTEGER,    -- The same, or when it came back. NULL: it was there before we started
    gone_on INTEGER,        -- NULL: it is there
    times_gone INTEGER NOT NULL DEFAULT 0,
    moved_to TEXT,          -- Probably, see compare._find_moved()
    lastmod_on INTEGER,     -- When we saw another lastmod
    -- From opening the page, NULL when that was never done (it is off by default)
    checked_on INTEGER,
    last_http_status INTEGER,   -- 200, 404.., 0 is no answer
    error TEXT,
    redirects_to TEXT,
    http_response_time INTEGER, -- Milliseconds until the server began to answer, also when a browser opened it. NULL: no answer
    fails INTEGER NOT NULL DEFAULT 0,   -- In a row, 2 is broken
    broken_on INTEGER       -- The first of those fails, NULL: it works
) WITHOUT ROWID;

-- Only of the few pages that have it, so these are small also when there are a million pages
CREATE INDEX page_appeared ON page (appeared_on) WHERE appeared_on IS NOT NULL;
CREATE INDEX page_gone ON page (gone_on) WHERE gone_on IS NOT NULL;
CREATE INDEX page_fails ON page (fails) WHERE fails > 0;

-- Pages that are in more than one file, the others than page.file
CREATE TABLE page_also_in (url TEXT, file INTEGER, PRIMARY KEY (url, file)) WITHOUT ROWID;

CREATE TABLE file (
    id INTEGER PRIMARY KEY,
    address TEXT UNIQUE,
    final TEXT,             -- After redirects
    kind TEXT,              -- urls, index
    appeared_on INTEGER,    -- NULL: it was there before we started
    gone_on INTEGER
);
-- Only when it is different from the time before
CREATE TABLE file_read (file INTEGER, time INTEGER, state TEXT, reason TEXT, status INTEGER, urls INTEGER, bytes INTEGER,
                        http_response_time INTEGER, PRIMARY KEY (file, time)) WITHOUT ROWID;

-- Every version
CREATE TABLE robots_txt (time INTEGER PRIMARY KEY, state TEXT, status INTEGER, text TEXT);

CREATE TABLE problem (key TEXT, since INTEGER, solved_on INTEGER, severity TEXT, count INTEGER, text TEXT, example TEXT, PRIMARY KEY (key, since)) WITHOUT ROWID;

-- Each check with a change, and one a day of the others
CREATE TABLE report_run (
    time INTEGER PRIMARY KEY, total INTEGER, new INTEGER, removed INTEGER, moved INTEGER, updated INTEGER,
    problems INTEGER, security INTEGER, files INTEGER, seconds INTEGER, first INTEGER
);
CREATE TABLE event (id INTEGER PRIMARY KEY, time INTEGER, kind TEXT, url TEXT, detail TEXT);
CREATE INDEX event_time ON event (time);
'''
SITE_VERSION = 1


class ClearedMeanwhile(Exception):
    """The history was cleared while a check was running, what that check knows is of before"""


def path_of(directory, name):
    return os.path.join(directory, f'{PROCESSOR_NAME}-{name}')


def delete(path):
    for name in (path, f'{path}-journal'):
        try:
            os.unlink(name)
        except FileNotFoundError:
            pass


class Urls:
    """The pages that are there, in their order, each once. Goes through the file, nothing is kept in memory."""

    def __init__(self, db, all_rows, has):
        self.db, self.all_rows, self.has = db, all_rows, has

    def __iter__(self):
        return (url for url, _, _ in self.rows())

    def rows(self):
        """(url, last modified or None, in how many files)"""
        return iter(self.db.execute(self.all_rows))

    def __contains__(self, url):
        return self.db.execute(self.has, (url,)).fetchone() is not None


class _Database:
    tables = None
    version = 1

    def __init__(self, path):
        self.path = path
        # Used by one check, but in several threads after each other
        self.db = sqlite3.connect(path, check_same_thread=False)
        # A crash of the app is fine (there is a journal), after a power cut we may have to start again
        self.db.execute('PRAGMA synchronous = OFF')
        if not self.db.execute('PRAGMA user_version').fetchone()[0]:
            self.db.executescript(self.tables + f';PRAGMA user_version = {self.version};')
        self.inode = os.stat(path).st_ino

    @classmethod
    def open(cls, path, name):
        """-> (database, what was saved as `name`), or (None, None) when there is nothing (or it can't be read: then we start again)"""
        if not os.path.isfile(path):
            return None, None
        database = None
        try:
            database = cls(path)
            value = database.get(name)
            if value:
                return database, value
        except (sqlite3.Error, ValueError) as e:
            logger.warning(f"Sitemap Monitor: {path} can't be read, starting again ({e})")
        if database:
            database.close()
        delete(path)
        return None, None

    @classmethod
    def new(cls, path):
        delete(path)
        return cls(path)

    def get(self, name):
        row = self.db.execute('SELECT value FROM about WHERE name = ?', (name,)).fetchone()
        return json.loads(row[0]) if row else None

    def put(self, name, value):
        self.db.execute('INSERT OR REPLACE INTO about VALUES (?, ?)', (name, json.dumps(value)))

    def refuse_when_cleared(self):
        """Raises ClearedMeanwhile when the file is no longer there, or another one took its place"""
        try:
            if os.stat(self.path).st_ino == self.inode:
                return
        except FileNotFoundError:
            pass
        raise ClearedMeanwhile()

    def close(self):
        self.db.close()


class Round(_Database):
    tables = '''CREATE TABLE url (url TEXT, file INTEGER, lastmod TEXT, PRIMARY KEY (url, file)) WITHOUT ROWID;
                CREATE TABLE about (name TEXT PRIMARY KEY, value TEXT);'''

    @property
    def urls(self):
        return Urls(self.db, 'SELECT url, max(lastmod), count(*) FROM url GROUP BY url ORDER BY url', 'SELECT 1 FROM url WHERE url = ? LIMIT 1')

    def add(self, file_number, rows):
        """rows: (url, last modified or None). -> how many were in it already"""
        before = self.db.total_changes
        rows = sorted(rows, key=lambda row: row[0])
        self.db.executemany('INSERT OR IGNORE INTO url VALUES (?, ?, ?)', ((url, file_number, lastmod) for url, lastmod in rows))
        return len(rows) - (self.db.total_changes - before)

    def replace_file(self, file_number, rows):
        self.db.execute('DELETE FROM url WHERE file = ?', (file_number,))
        self.db.executemany('INSERT OR IGNORE INTO url VALUES (?, ?, ?)', ((url, file_number, lastmod) for url, lastmod in rows))

    def save(self, name, value):
        self.put(name, value)
        self.db.commit()


class Site(_Database):
    tables = SITE_TABLES
    version = SITE_VERSION

    @property
    def urls(self):
        return Urls(self.db, 'SELECT url, lastmod, 1 FROM page WHERE gone_on IS NULL ORDER BY url', 'SELECT 1 FROM page WHERE url = ? AND gone_on IS NULL')

    def urls_of_file(self, number):
        return self.db.execute('SELECT url, lastmod FROM page WHERE file = ?1 AND gone_on IS NULL UNION ALL '
                               'SELECT url, lastmod FROM page_also_in JOIN page USING (url) WHERE page_also_in.file = ?1 AND gone_on IS NULL', (number,))

    # --- opening pages, see checks.py ---

    def fails_of(self, url):
        row = self.db.execute('SELECT fails FROM page WHERE url = ?', (url,)).fetchone()
        return row[0] if row else 0

    def once_failed(self, limit, before=NEVER):
        return [url for url, in self.db.execute('SELECT url FROM page WHERE fails = 1 AND fails > 0 AND gone_on IS NULL AND checked_on <= ? '
                                                'ORDER BY checked_on LIMIT ?', (before, limit))]

    def longest_unchecked(self, limit, before=NEVER):
        """Those that were never opened first. before: only when it was not opened since then"""
        return [url for url, in self.db.execute('SELECT url FROM page WHERE gone_on IS NULL AND (checked_on IS NULL OR checked_on < ?) '
                                                'ORDER BY checked_on, url LIMIT ?', (before, limit))]

    def opened_since(self, time):
        return self.db.execute('SELECT count(*) FROM page WHERE gone_on IS NULL AND checked_on >= ?', (time,)).fetchone()[0]

    def update_pages(self, data, changes, now, opened, seconds):
        """After a batch of pages, without a new round. changes: None when there is no report of it"""
        with self.db:
            self._update_opened(opened, now)
            if changes:
                self._add_run(data, changes, now, seconds)

    def broken(self):
        return self.db.execute('SELECT url, error FROM page WHERE fails >= 2 AND fails > 0 AND gone_on IS NULL ORDER BY url').fetchall()

    # --- a complete round ---

    def update(self, a_round, data, changes, now, opened=(), seconds=0):
        """Everything that is different after a complete round, all of it or nothing.

        data: what compare.build() made. changes: of compare.compare(), None when this is a starting point. opened: [checks.Opened]
        """
        self.db.commit()
        a_round.db.commit()
        self.db.execute('ATTACH ? AS round', (a_round.path,))
        try:
            with self.db:
                self.db.execute('BEGIN')
                is_first = changes is None
                self._update_files(data['files'], None if is_first else now, now)
                self._update_pages(changes, now, limited='limited' in data['problems'])
                self._update_opened(opened, now)
                self._update_robots(data['robots'], now)
                self._update_problems(data['problems'], now)
                self._add_run(data, changes, now, seconds)
                self._forget_the_oldest()
        finally:
            self.db.execute('DETACH round')

    def _update_pages(self, changes, now, limited):
        run = self.db.execute
        if changes is None:
            # A starting point (the first check, or other filters): pages that are not in it are not "gone", we no longer look at them
            run('DELETE FROM page WHERE NOT EXISTS (SELECT 1 FROM round.url r WHERE r.url = page.url)')
        elif not limited:
            run('UPDATE page SET gone_on = ?, times_gone = times_gone + 1 WHERE gone_on IS NULL AND NOT EXISTS (SELECT 1 FROM round.url r WHERE r.url = page.url)', (now,))
        run('UPDATE page SET gone_on = NULL, moved_to = NULL, appeared_on = ? WHERE gone_on IS NOT NULL AND EXISTS (SELECT 1 FROM round.url r WHERE r.url = page.url)', (now,))
        run('''UPDATE page SET file = new.file, lastmod = new.lastmod,
                               lastmod_on = CASE WHEN new.lastmod IS NOT page.lastmod THEN ? ELSE lastmod_on END
               FROM (SELECT url, min(file) AS file, max(lastmod) AS lastmod FROM round.url GROUP BY url) AS new
               WHERE new.url = page.url AND (new.file IS NOT page.file OR new.lastmod IS NOT page.lastmod)''', (now,))
        run('''INSERT INTO page (url, file, lastmod, known_since, appeared_on)
               SELECT url, min(file), max(lastmod), ?, ? FROM round.url r WHERE NOT EXISTS (SELECT 1 FROM page WHERE page.url = r.url) GROUP BY url''',
            (now, None if changes is None else now))
        run('DELETE FROM page_also_in')
        run('INSERT INTO page_also_in SELECT r.url, r.file FROM round.url r JOIN page USING (url) WHERE r.file != page.file')
        if changes:
            self.db.executemany('UPDATE page SET moved_to = ? WHERE url = ?', ((new, old) for old, new in changes['moved']))

    def _update_opened(self, opened, now):
        self.db.executemany('''UPDATE page SET checked_on = ?, last_http_status = ?, error = ?, redirects_to = ?, http_response_time = ?, fails = ?,
                                               broken_on = CASE WHEN ?6 THEN coalesce(broken_on, ?1) END WHERE url = ?''',
                            ((now, o.status, o.error, o.redirects_to, o.http_response_time, o.fails, o.url) for o in opened))

    def _update_files(self, files, appeared_on, now):
        for address, file in files.items():
            number = file['number']
            self.db.execute('''INSERT INTO file (id, address, final, kind, appeared_on) VALUES (?, ?, ?, ?, ?)
                               ON CONFLICT DO UPDATE SET final = excluded.final, kind = excluded.kind, gone_on = NULL''',
                            (number, address, file['final'], file.get('kind'), appeared_on))
            read = (file['state'], file.get('reason'), file.get('status'), file.get('count'), file.get('bytes'))
            last = self.db.execute('SELECT state, reason, status, urls, bytes FROM file_read WHERE file = ? ORDER BY time DESC LIMIT 1', (number,)).fetchone()
            if read != last:
                self.db.execute('INSERT OR REPLACE INTO file_read VALUES (?, ?, ?, ?, ?, ?, ?, ?)', (number, now, *read, file.get('http_response_time')))
        there = {file['number'] for file in files.values()}
        self.db.executemany('UPDATE file SET gone_on = ? WHERE id = ?',
                            [(now, number) for number, in self.db.execute('SELECT id FROM file WHERE gone_on IS NULL').fetchall() if number not in there])

    def file_numbers(self):
        """{address: id} also of those that are gone, a file keeps its number"""
        return dict(self.db.execute('SELECT address, id FROM file'))

    def _update_robots(self, robots, now):
        seen = (robots['state'], robots['status'], robots['text'])
        if seen != self.db.execute('SELECT state, status, text FROM robots_txt ORDER BY time DESC LIMIT 1').fetchone():
            self.db.execute('INSERT OR REPLACE INTO robots_txt VALUES (?, ?, ?, ?)', (now, *seen))

    def _update_problems(self, problems, now):
        known = {key for key, in self.db.execute('SELECT key FROM problem WHERE solved_on IS NULL')}
        for key, item in problems.items():
            values = (item['severity'], item['n'], item['text'], item.get('example'))
            if key in known:
                self.db.execute('UPDATE problem SET severity = ?, count = ?, text = ?, example = ? WHERE key = ? AND solved_on IS NULL', (*values, key))
            else:
                self.db.execute('INSERT OR REPLACE INTO problem VALUES (?, ?, NULL, ?, ?, ?, ?)', (key, now, *values))
        self.db.executemany('UPDATE problem SET solved_on = ? WHERE key = ? AND solved_on IS NULL', [(now, key) for key in known - set(problems)])

    def _add_run(self, data, changes, now, seconds):
        pages = ('new', 'removed', 'moved', 'updated')
        has_news = changes is None or any(changes.values())
        last = self.db.execute('SELECT max(time) FROM report_run').fetchone()[0]
        if has_news or now - last >= DAY:
            counts = [changes[what].total if changes else 0 for what in pages]
            severities = [item['severity'] for item in data['problems'].values()]
            self.db.execute('INSERT OR REPLACE INTO report_run VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)',
                            (now, data['total'], *counts, len(severities), severities.count('security'), len(data['files']), seconds, int(changes is None)))
        if changes:
            add = 'INSERT INTO event (time, kind, url, detail) VALUES (?, ?, ?, ?)'
            for what in ('new', 'removed', 'updated'):
                self.db.executemany(add, ((now, what, url, None) for url in changes[what]))
            self.db.executemany(add, ((now, 'moved', old, new) for old, new in changes['moved']))
            self.db.executemany(add, ((now, 'broken', url, why) for url, why in changes.get('broken', [])))
            self.db.executemany(add, ((now, 'works', url, None) for url in changes.get('works', [])))
            self.db.executemany(add, ((now, 'security', None, text) for text in changes['security']))
            self.db.executemany(add, ((now, 'site', None, text) for text in changes['other']))

    def _forget_the_oldest(self):
        # count(*) reads the whole table, so only look when there can be too many
        newest, oldest = self.db.execute('SELECT max(id), min(id) FROM event').fetchone()
        if newest and newest - oldest >= MAX_EVENTS:
            self.db.execute('DELETE FROM event WHERE id <= ?', (newest - MAX_EVENTS,))
        row = self.db.execute('SELECT gone_on FROM page WHERE gone_on IS NOT NULL ORDER BY gone_on DESC LIMIT 1 OFFSET ?', (MAX_GONE,)).fetchone()
        if row:
            self.db.execute('DELETE FROM page WHERE gone_on <= ?', row)
