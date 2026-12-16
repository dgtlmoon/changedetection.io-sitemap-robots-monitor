"""What changedetection.io calls. Loaded at startup in every installation, so the heavy imports are elsewhere."""
import re
from urllib.parse import urlsplit

from changedetectionio.plugin_api import hookimpl
from loguru import logger

from . import PROCESSOR_NAME

# sitemap.xml, sitemap_index.xml, wp-sitemap.xml, sitemap-products-1.xml.gz ..
SUITS_US = re.compile(r'robots\.txt|[\w.-]*sitemap[\w.-]*\.(xml|txt)(\.gz)?', re.IGNORECASE)


@hookimpl
def register_processor():
    try:
        from . import description, list_badge_text, name, processor, processor_weight
    except ImportError as e:
        logger.error(f"Sitemap Monitor needs a newer changedetection.io: {e}")
        return None
    return {
        'processor_name': PROCESSOR_NAME,
        'processor_module': processor,
        'processor_class': processor.perform_site_check,
        'metadata': {'name': name, 'description': description, 'processor_weight': processor_weight, 'list_badge_text': list_badge_text},
    }


@hookimpl
def processor_for_url(url, datastore):
    """When somebody adds .../sitemap.xml or .../robots.txt this is what they want. "source:" in front of it is for who wants only the text"""
    try:
        # Typed without http://, then "localhost:8080/" would have "localhost" as its scheme
        parts = urlsplit(url if '://' in url or url.lower().startswith('source:') else f'http://{url}')
    except ValueError:
        return None
    if parts.scheme.lower() in ('http', 'https') and SUITS_US.fullmatch(parts.path.rpartition('/')[2]):
        return PROCESSOR_NAME


@hookimpl
def watch_list_extra_text(watch):
    if watch.get('processor') == PROCESSOR_NAME:
        from . import status
        return status.get(watch).get('text') or None


@hookimpl
def recheck_seconds_override(watch, datastore, seconds):
    """A large site is read in parts and its pages are opened in batches, the next one doesn't wait for the normal time"""
    if watch.get('processor') == PROCESSOR_NAME:
        from . import status
        status.set_normal_seconds(watch, seconds)
        next_part = status.get(watch).get('open')
        if next_part:
            return min(seconds, next_part) if seconds else next_part


@hookimpl
def watch_history_tabs(watch, datastore, page):
    if watch.get('processor') == PROCESSOR_NAME:
        from . import analyses
        return analyses.tab(watch)


@hookimpl
def register_mcp_tools():
    from . import mcp_tools
    return mcp_tools.all_tools()
