"""Sitemap & robots.txt Monitor for changedetection.io"""

PROCESSOR_NAME = 'sitemap_robots_monitor'


# Translation marker for extraction
def _(x): return x
name = _('Sitemap & robots.txt Monitor')
processor_description = name
description = _('New, removed and moved pages of a whole site, sitemap and robots.txt problems, and which AI and search engines can read it')
del _
processor_weight = -40
list_badge_text = "Sitemap"

supports_visual_selector = False
supports_browser_steps = False
supports_text_filters_and_triggers = True
supports_text_filters_and_triggers_elements = False
supports_request_type = True  # The proxy, and for checking the pages also the browser


def __getattr__(attribute):
    # changedetection.io looks here for the Watch class of this processor. Imported when asked for: this package is
    # loaded while changedetection.io loads its plugins, before its own model can be.
    if attribute == 'Watch':
        from .watch import Watch
        return Watch
    raise AttributeError(f"module {__name__!r} has no attribute {attribute!r}")
