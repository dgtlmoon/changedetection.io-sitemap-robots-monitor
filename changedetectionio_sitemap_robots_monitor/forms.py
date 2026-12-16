"""The settings tab. Fields called processor_config_* are saved by changedetection.io in {processor}.json of the watch."""
import re

from changedetectionio.plugin_api import StringListField, WatchEditForm
from flask_babel import lazy_gettext as _l
from wtforms import BooleanField, IntegerField, RadioField, ValidationError, validators

from .settings import DEFAULTS, line_to_regex


def valid_filter_lines(form, field):
    for line in field.data or []:
        try:
            line_to_regex(line)
        except re.error as e:
            raise ValidationError(f"{line} is not a valid regular expression: {e}") from e


def number(label, default, highest, lowest=0):
    return IntegerField(label, default=default, render_kw={'style': 'width: 5em;'},
                        validators=[validators.Optional(), validators.NumberRange(min=lowest, max=highest)])


class processor_settings_form(WatchEditForm):
    processor_config_max_changes = number(_l('Show this many sitemap changes in the change report'), DEFAULTS['max_changes'], 1000)
    processor_config_include = StringListField(_l('Only these pages'), [valid_filter_lines], render_kw={'rows': 3, 'placeholder': '/blog/*'})
    processor_config_exclude = StringListField(_l('Not these pages'), [valid_filter_lines], render_kw={'rows': 3, 'placeholder': '*/tag/*'})
    processor_config_ignore_query = BooleanField(_l('Ignore everything after the ? in an address'), default=False)
    processor_config_track_robots = BooleanField(_l('Tell me when robots.txt or who can read the site changes'), default=True)
    processor_config_track_problems = BooleanField(_l('Tell me when there is a new problem, or one is solved'), default=True)
    processor_config_track_lastmod = BooleanField(_l('Tell me when the "last modified" date of a page changes'), default=False)
    processor_config_confirm_drop_percent = number(_l('Check again first when more than this % of the pages is gone'), DEFAULTS['confirm_drop_percent'], 100)
    processor_config_check_urls = BooleanField(_l('Check that the pages work'), default=DEFAULTS['check_urls'])
    processor_config_check_urls_which = RadioField(_l('Which pages'), default=DEFAULTS['check_urls_which'], choices=[
        ('changed', _l('Only new and removed pages')),
        ('rolling', _l('New and removed pages, then a few others at each check of the sitemap')),
        ('all', _l('All pages, once a day')),
    ])
    processor_config_check_urls_max = number(_l('Open this many pages in one go'), DEFAULTS['check_urls_max'], 500, lowest=1)
    processor_config_check_urls_report = RadioField(_l('Pages that stopped working, or work again'), default=DEFAULTS['check_urls_report'], choices=[
        ('batch', _l('Report them as they are checked in each batch')),
        ('end', _l('Report changes after all URLs are checked')),
    ])
    processor_config_check_urls_plain = BooleanField(_l('Use plain requests for checking pages?'), default=DEFAULTS['check_urls_plain'])

    def extra_tab_content(self):
        return _l('Sitemap & Robots.txt')

    def extra_form_template(self):
        # changedetection.io has the templates of all plugins and itself in one list, so the directory must be ours alone
        return 'sitemap_robots_monitor/edit-extras.html'
