"""One check: read (a part of) the site's sitemaps, compare with last time, make the report.

The report then goes through the normal text processing, so "ignore text", triggers and conditions work on it.
"""
import asyncio
import functools
import os
import time

from changedetectionio.plugin_api import ProcessorException, UnchangedSinceLastCheck, set_watch_minitext_status, text_difference_detection_processor
from loguru import logger

from . import PROCESSOR_NAME, checks, compare, crawler, report, settings, status, store


class perform_site_check(text_difference_detection_processor):
    # What run_changedetection() has to save when this check gave a new list
    _to_save = None
    _report = None
    site = round = None

    async def call_browser(self, preferred_proxy_id=None):
        await self.validate_url_is_fetchable()
        self.started = time.monotonic()
        self.settings = settings.with_defaults(self.get_extra_watch_config(f'{PROCESSOR_NAME}.json'))
        self.url = self.watch.link.removeprefix('source:').strip()
        self.watch.ensure_data_dir_exists()
        try:
            await self._read_and_compare()
        except BaseException:
            self._close()
            raise

    def _path(self, name):
        return store.path_of(self.watch.data_dir, name)

    async def _read_and_compare(self):
        config_key = settings.config_key(self.url, self.settings)
        now = int(time.time())
        previous = self._load_previous(config_key)
        request_timeout = self.datastore.data['settings']['requests'].get('timeout') or 45
        self.round, current = store.Round.open(self._path(store.ROUND), 'state')
        if not self.round and self._is_only_for_pages(previous, now):
            await self._next_batch(previous, request_timeout, now)
            return
        if not crawler.is_usable(current, config_key, now):
            if self.round:
                self.round.close()
            self.round = store.Round.new(self._path(store.ROUND))
            current = crawler.new_round(self.url, config_key, now, remembered=previous['robots']['sitemaps'] if previous else None,
                                        numbers=self.site.file_numbers() if self.site else None)

        reader = crawler.Crawler(current, self.round, settings.UrlFilter(self.settings), fetch=self.fetch_url, request_timeout=request_timeout,
                                 max_time=settings.max_time_batch() - (time.monotonic() - self.started),
                                 max_files=settings.max_files(), max_urls=settings.max_urls(), progress=self._progress)
        try:
            if not await reader.run():
                await asyncio.to_thread(self._save_part, current, reader.status_text())
                return
            crawler.result_or_error(current)
        except crawler.SiteUnreachable as e:
            store.delete(self._path(store.ROUND))
            self._set_status(status.get(self.watch).get('text', '') if previous else '')
            raise ProcessorException(message=report.mask(str(e)), url=self.url) from e
        await self._finish(current, previous, reader, request_timeout, now)

    def _load_previous(self, config_key):
        """What was known after the last check, None when this is the first or there is nothing that can be compared"""
        self.site, previous = store.Site.open(self._path(store.SITE), 'data')
        if self.site and (previous['url'] != self.url or not self.watch.history_n):
            self.site.close()
            self.site = None
        if not self.site or previous['config_key'] != config_key:
            return None  # Other filters: a new starting point, but what we know of the pages stays
        return {**previous, 'store': self.site, 'urls': self.site.urls}

    async def _finish(self, current, previous, reader, request_timeout, now):
        self._progress("Comparing")
        new = await asyncio.to_thread(compare.build, self.round, current, previous, now)
        new.update(config_key=current['config_key'], url=self.url)
        changes = await asyncio.to_thread(compare.compare, previous, new, self.settings) if previous else None

        limit = self.settings['confirm_drop_percent']
        if previous and limit and not previous.get('drop_seen') and compare.dropped_percent(previous, changes) >= limit:
            # Half a sitemap is mostly a mistake that is over in a minute. Look again before saying so
            self._to_save = {'drop_seen': compare.to_save({**previous, 'drop_seen': True})}
            self._status = ("Many pages are gone from the sitemap, checking again", status.NEXT_PART_SECONDS)
            return

        state = checks.new_state((previous or {}).get('page_checks'))
        new.update(page_checks=state, read_on=now)
        site = self.site if previous else None
        found = await self._open_pages(site, new, changes or {}, request_timeout, reader.seconds_left, now)
        broken = checks.broken_urls(site, found, new['urls'])
        if changes and (self._tell_now(state, now) or not compare.is_empty(changes)):
            changes.update(checks.take_what_is_to_tell(state))

        new['sections_seen'] = sorted({*(previous or {}).get('sections_seen', []), *new['sections']})[:5000]
        has_news = not previous or not compare.is_empty(changes)
        new['last_change'] = now if has_news else previous['last_change']
        if has_news:
            self._report = report.render(report.mask(self.url), new, changes, self.settings, first=not previous, broken=broken, gone=found['gone'],
                                         days_quiet=(now - previous['last_change']) // 86400 if previous else 0)
        self._to_save = {'data': new, 'changes': changes, 'now': now, 'opened': found['opened']}
        self._note_status(new, broken, found, now)

    # --- opening the pages, in batches ---

    def _is_only_for_pages(self, previous, now):
        """The next batch of pages, that the scheduler sent because we asked for it. "Recheck" by a person always reads the sitemaps"""
        return (previous and settings.check_mode(self.settings) != 'off' and 'scheduled_at' in (self.queued_metadata or {})
                and bool(status.get(self.watch).get('open')) and not previous.get('drop_seen')
                and now - previous.get('read_on', 0) < status.normal_seconds(self.watch))

    async def _next_batch(self, previous, request_timeout, now):
        new = {**previous, 'page_checks': checks.new_state(previous['page_checks'])}
        state, changes = new['page_checks'], None
        found = await self._open_pages(self.site, new, {}, request_timeout,
                                       lambda: settings.max_time_batch() - (time.monotonic() - self.started), now)
        broken = checks.broken_urls(self.site, found, new['urls'])
        if any(state['to_tell'].values()) and self._tell_now(state, now):
            changes = {**compare.no_changes(), **checks.take_what_is_to_tell(state)}
            new['last_change'] = now
            self._report = report.render(report.mask(self.url), new, changes, self.settings, broken=broken)
        self._to_save = {'data': new, 'changes': changes, 'now': now, 'opened': found['opened'], 'only_pages': True}
        self._note_status(new, broken, found, now)

    def _tell_now(self, state, now):
        """Every report is a notification, so some want only one, when all pages had their turn"""
        return self.settings['check_urls_report'] == 'batch' or not checks.seconds_to_next_batch(state, settings.check_mode(self.settings), None, now)

    async def _open_pages(self, site, new, changes, request_timeout, seconds_left, now):
        state, mode = new['page_checks'], settings.check_mode(self.settings)
        if mode == 'off':
            new['page_checks'] = checks.new_state()
            return {'broken': [], 'works': [], 'gone': {}, 'opened': [], 'no_browser': None}
        workers = int(os.getenv('FETCH_WORKERS') or self.datastore.data['settings']['requests'].get('workers') or 1)
        at_once = checks.slots.take(workers, wanted=min(workers, self.settings['check_urls_max']))
        try:
            found = await checks.run(site, state, new['urls'], changes, mode, self.settings['check_urls_max'], at_once=at_once, started=now,
                                     fetch=functools.partial(self.fetch_url, with_watch_fetcher=not self.settings['check_urls_plain']),
                                     request_timeout=request_timeout, seconds_left=seconds_left, progress=self._progress)
        finally:
            checks.slots.give_back(at_once)
        checks.remember(state, found)
        return found

    def _note_status(self, new, broken, found, now):
        state = new['page_checks']
        text = self._summary(new, broken, state, found['no_browser'])
        if state['round'] and state['blocked_until'] <= time.time():
            before = self.site.opened_since(state['round']) if self.site else 0
            text += f", {min(before + len(found['opened']), new['total']):,} of them checked"
        self._status = (text, checks.seconds_to_next_batch(state, settings.check_mode(self.settings), found['no_browser'], time.time()) or 0)

    @staticmethod
    def _summary(new, broken, page_checks, no_browser=None):
        problems, security = report.problem_count(new, broken)
        text = f"{new['total']:,} URLs"
        if problems:
            text += f", {problems} {'problem' if problems == 1 else 'problems'}{' (security)' if security else ''}"
        if page_checks['blocked_until'] > time.time():
            text += ", the site blocks opening its pages or is down, trying again later"
        if no_browser:
            text += ", the pages were not checked, no browser"
        return text

    def run_changedetection(self, watch, force_reprocess=False):
        if not watch:
            raise Exception("Watch no longer exists.")
        if self._to_save is None:
            raise UnchangedSinceLastCheck()  # Only a part was read
        try:
            if not self._report:
                self._save()
                raise UnchangedSinceLastCheck()

            self.fetcher.content = self._report
            self.fetcher.headers = {'content-type': 'text/plain; charset=utf-8'}
            self.fetcher.status_code = 200
            self._refuse_when_cleared()
            result = super().run_changedetection(watch=watch, force_reprocess=force_reprocess)
            # After it: when it fails, the next check finds the same changes again
            self._save()
            return result
        except store.ClearedMeanwhile as e:
            logger.info(f"Sitemap Monitor: history of {self.watch_uuid} was cleared during the check, starting again next time")
            raise UnchangedSinceLastCheck() from e
        finally:
            self._close()

    def _refuse_when_cleared(self):
        for database in (self.site, self.round):
            if database:
                database.refuse_when_cleared()

    def _close(self):
        for database in (self.site, self.round):
            if database:
                database.close()

    def _save(self):
        self._refuse_when_cleared()
        if 'drop_seen' in self._to_save:
            self.site.put('data', self._to_save['drop_seen'])
        elif self._to_save.pop('only_pages', False):
            self.site.update_pages(**self._to_save, seconds=round(time.monotonic() - self.started))
            self.site.put('data', compare.to_save(self._to_save['data']))
        else:
            self.site = self.site or store.Site.new(self._path(store.SITE))
            self.site.update(self.round, **self._to_save, seconds=round(time.monotonic() - self.started))
            self.site.put('data', compare.to_save(self._to_save['data']))
        self.site.db.commit()
        self._close()
        store.delete(self._path(store.ROUND))
        self._set_status(*self._status)

    def _save_part(self, current, text):
        try:
            self._refuse_when_cleared()
        except store.ClearedMeanwhile:
            return
        self.round.save('state', current)
        self._close()
        self._set_status(text, is_open=status.NEXT_PART_SECONDS)

    def _set_status(self, text, is_open=0):
        status.put(self.watch, text, is_open)

    def _progress(self, text):
        watch = self.datastore.data['watching'].get(self.watch_uuid)
        if watch:
            set_watch_minitext_status(watch, text)
