"""Reads one sitemap file: XML <urlset> and <sitemapindex>, plain text, each also gzipped. No network in here.

The file is written by the site that is watched, so: no DTD, no entities, no network, a limit on the size after
decompression, and the elements are let go of while reading (a 50 MB sitemap must not become 500 MB of memory).

https://www.sitemaps.org/protocol.html
"""
import io
import re
import zlib
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from urllib.parse import urlsplit

from .problems import ERROR, WARNING, Problems

# From the protocol, for one file
MAX_BYTES = 52_428_800
MAX_ENTRIES = 50_000
MAX_LOC_LENGTH = 2_048

NS_SITEMAP = 'http://www.sitemaps.org/schemas/sitemap/0.9'
NS_NEWS = 'http://www.google.com/schemas/sitemap-news/0.9'
NS_IMAGE = 'http://www.google.com/schemas/sitemap-image/1.1'
NS_VIDEO = 'http://www.google.com/schemas/sitemap-video/1.1'
NS_XHTML = 'http://www.w3.org/1999/xhtml'

CHANGEFREQ = {'always', 'hourly', 'daily', 'weekly', 'monthly', 'yearly', 'never'}
# Tags that Google no longer uses
DROPPED = {NS_IMAGE: {'caption', 'geo_location', 'title', 'license'}, NS_VIDEO: {'category', 'gallery_loc', 'price', 'tvshow'}}

_W3C_DATE = re.compile(r'^\d{4}(-\d{2}(-\d{2}(T\d{2}:\d{2}(:\d{2}(\.\d+)?)?(Z|[+-]\d{2}:\d{2}))?)?)?$')


class NotASitemap(Exception):
    """The content can't be used as a sitemap, str() says what it is. kind: html, feed, empty, too_large, broken, other"""
    def __init__(self, message, kind='other'):
        self.kind = kind
        super().__init__(message)


@dataclass
class Sitemap:
    kind: str  # 'urls' or 'index'
    entries: list = field(default_factory=list)  # [(address, lastmod or None)] as in the file, without what isn't a URL
    problems: Problems = field(default_factory=Problems)


def gunzip(content, max_bytes=MAX_BYTES):
    """Content that is gzipped is unpacked, up to max_bytes. Others are returned as they are."""
    if not content.startswith(b'\x1f\x8b'):
        return content
    out = bytearray()
    while content.startswith(b'\x1f\x8b'):
        # One file can be several gzip parts after another
        unpack = zlib.decompressobj(wbits=31)
        try:
            out += unpack.decompress(content, max_bytes + 1 - len(out))
        except zlib.error as e:
            raise NotASitemap(f"The gzip file is damaged ({e})", kind='broken') from e
        if len(out) > max_bytes:
            raise NotASitemap(f"Larger than {max_bytes // 1024 // 1024} MB unpacked, the limit for a sitemap", kind='too_large')
        if not unpack.eof:
            raise NotASitemap("The gzip file is cut off", kind='broken')
        content = unpack.unused_data
    return bytes(out)


# Copied along with the address: zero width spaces, marks for the direction of text, soft hyphen
_INVISIBLE = re.compile('[\u00ad\u200b-\u200f\u202a-\u202e\u2060\ufeff]')


def parse_lastmod(value):
    """As a datetime with a timezone, None when it isn't a date that the protocol allows"""
    if not value or not _W3C_DATE.match(value):
        return None
    try:
        if len(value) <= 10:
            year, month, day = ([int(p) for p in value.split('-')] + [1, 1])[:3]
            return datetime(year, month, day, tzinfo=timezone.utc)
        # fromisoformat() of Python 3.10 knows no Z, and only 3 or 6 digits of a second
        return datetime.fromisoformat(re.sub(r'\.\d+', '', value.replace('Z', '+00:00')))
    except ValueError:
        return None


def is_web_url(url):
    try:
        parts = urlsplit(url)
        return parts.scheme.lower() in ('http', 'https') and bool(parts.hostname) and not re.search(r'\s', url)
    except ValueError:
        return False


def parse(content, now=None):
    """bytes of a file -> Sitemap. Raises NotASitemap."""
    content = gunzip(content)
    if len(content) > MAX_BYTES:
        raise NotASitemap(f"Larger than {MAX_BYTES // 1024 // 1024} MB, the limit for a sitemap", kind='too_large')
    text_start = content.lstrip(b'\xef\xbb\xbf \t\r\n')
    if not text_start:
        raise NotASitemap("The file is empty", kind='empty')
    start = text_start[:2000].lower()
    if start.startswith(b'<!doctype html') or b'<html' in start:
        raise NotASitemap("This is an HTML page, not a sitemap", kind='html')
    if start.startswith(b'<') or content[:2] in (b'\xff\xfe', b'\xfe\xff'):
        return _parse_xml(content, text_start, now or datetime.now(timezone.utc))
    return _parse_text(content)


def _parse_text(content):
    try:
        lines = [line.strip() for line in content.decode('utf-8-sig').splitlines() if line.strip()]
    except UnicodeDecodeError:
        raise NotASitemap("Not a sitemap, and not text") from None
    if not is_web_url(lines[0]):
        raise NotASitemap("Not a sitemap: no XML, and no list of URLs")
    result = Sitemap(kind='urls')
    for line in lines:
        if is_web_url(line):
            result.entries.append((line, None))
        else:
            result.problems.add(ERROR, 'text_line', "{n} lines of the text sitemap are not a URL", example=line[:200])
    _check_size(result)
    return result


def _parse_xml(content, text_start, now):
    from lxml import etree

    result = Sitemap(kind='urls')
    problems = result.problems
    if text_start is not content and content.lstrip(b'\xef\xbb\xbf') != text_start:
        # An XML parser refuses that, Google doesn't: "Leading whitespace"
        problems.add(WARNING, 'leading_space', "Empty space before the start of the XML")
    if content[:2] not in (b'\xff\xfe', b'\xfe\xff'):
        content = text_start
    else:
        problems.add(ERROR, 'encoding', "The file is not UTF-8")

    root = None
    entry_tag = None
    nested = False
    lastmods = {}
    alternates = {}
    try:
        for event, element in etree.iterparse(io.BytesIO(content), events=('start', 'end'), resolve_entities=False,
                                              no_network=True, load_dtd=False, remove_comments=True, remove_pis=True):
            if root is None:
                root = element
                name = etree.QName(element).localname.lower()
                if element.getroottree().docinfo.internalDTD is not None:
                    raise NotASitemap("The file has a DOCTYPE, which does not belong in a sitemap", kind='broken')
                if name in ('rss', 'feed', 'rdf'):
                    raise NotASitemap("This is an RSS or Atom feed, not an XML sitemap", kind='feed')
                if name not in ('urlset', 'sitemapindex'):
                    raise NotASitemap(f"This is XML, but not a sitemap (it starts with <{name[:40]}>)")
                result.kind = 'index' if name == 'sitemapindex' else 'urls'
                entry_tag = 'sitemap' if result.kind == 'index' else 'url'
                if etree.QName(element).namespace != NS_SITEMAP:
                    problems.add(ERROR, 'namespace', f'The namespace is missing or wrong, it has to be xmlns="{NS_SITEMAP}"')
                continue
            if event != 'end' or etree.QName(element).localname != entry_tag:
                continue
            parent = element.getparent()
            if parent is not root:
                # <urlset><urlset><url>.., some large sites have that
                if parent.getparent() is not root or parent.tag != root.tag:
                    continue
                nested = True

            _read_entry(element, result, now, lastmods, alternates)
            element.clear()
            while element.getprevious() is not None:
                del parent[0]
    except etree.XMLSyntaxError as e:
        where = f" at line {e.lineno}" if e.lineno else ""
        raise NotASitemap(f"The XML is broken or cut off{where}", kind='broken') from e
    if root is None:
        raise NotASitemap("The XML is broken", kind='broken')

    if nested:
        problems.add(ERROR, 'nested_root', f"A <{etree.QName(root).localname}> is inside another one, search engines may not read it")
    if not result.entries:
        problems.add(ERROR, 'empty', "The sitemap has no URLs")
    _check_size(result)
    if result.kind == 'urls':
        _check_lastmods(lastmods, len(result.entries), problems)
        _check_alternates(alternates, problems)
    return result


def _check_size(result):
    if len(result.entries) > MAX_ENTRIES:
        result.problems.add(ERROR, 'too_many', f"More than {MAX_ENTRIES:,} URLs in one file, search engines can refuse it")


def _name(element):
    """(namespace or '', name) of an element, ('', '') of a comment"""
    if not isinstance(element.tag, str):
        return '', ''
    namespace, _, name = element.tag.rpartition('}')
    return namespace.lstrip('{'), name


def _child_text(element, name):
    """(how many of these, text of the first)"""
    # <image:loc> is not the address of the page. No namespace, or a wrong one, is told once and read all the same
    ours = (NS_SITEMAP, '', _name(element)[0])
    found = [c for c in element if _name(c)[1] == name and _name(c)[0] in ours]
    return len(found), (found[0].text or '').strip() if found else ''


def _read_entry(element, result, now, lastmods, alternates):
    problems = result.problems
    how_many, loc = _child_text(element, 'loc')
    line = f"line {element.sourceline}"
    if not loc:
        problems.add(ERROR, 'loc_missing', "{n} entries have no address (<loc>)", example=line)
        return
    if how_many > 1:
        problems.add(ERROR, 'loc_twice', "{n} entries have more than one <loc>", example=loc)
        if result.kind == 'index':
            # Clearly two sitemaps, read them all
            result.entries += [(other, None) for c in element if _name(c)[1] == 'loc'
                               and is_web_url(other := (c.text or '').strip()) and other != loc]
    if _INVISIBLE.search(loc):
        problems.add(ERROR, 'loc_invisible', "{n} addresses have an invisible character in them, so they go to a page that is not there", example=loc)
        loc = _INVISIBLE.sub('', loc)
    if not is_web_url(loc):
        problems.add(ERROR, 'loc_invalid', "{n} addresses are not a full URL", example=loc[:200])
        return
    if len(loc) >= MAX_LOC_LENGTH:
        problems.add(ERROR, 'loc_long', f"{{n}} addresses are {MAX_LOC_LENGTH:,} characters or longer", example=loc[:200])

    _, lastmod = _child_text(element, 'lastmod')
    if lastmod:
        when = parse_lastmod(lastmod)
        if when is None:
            problems.add(ERROR, 'lastmod_invalid', "{n} <lastmod> dates are not valid (like 2026-12-31 or 2026-12-31T10:00:00Z)",
                         example=f"{lastmod[:60]!r} of {loc}")
            lastmod = ''
        else:
            if when > now + timedelta(days=1):
                problems.add(WARNING, 'lastmod_future', "{n} <lastmod> dates are in the future", example=f"{lastmod} of {loc}")
            day = lastmod[:10]
            lastmods[day] = lastmods.get(day, 0) + 1
    result.entries.append((loc, lastmod or None))
    if result.kind == 'index':
        return

    _, changefreq = _child_text(element, 'changefreq')
    if changefreq and changefreq.lower() not in CHANGEFREQ:
        problems.add(ERROR, 'changefreq', "{n} <changefreq> values are not allowed", example=repr(changefreq[:60]))
    _, priority = _child_text(element, 'priority')
    if priority:
        try:
            ok = 0.0 <= float(priority) <= 1.0
        except ValueError:
            ok = False
        if not ok:
            problems.add(ERROR, 'priority', "{n} <priority> values are not between 0.0 and 1.0", example=repr(priority[:60]))

    if len(element) > 1:
        _check_extensions(element, loc, problems, now, alternates)


def _check_extensions(element, loc, problems, now, alternates):
    images = 0
    for child in element:
        if not isinstance(child.tag, str):
            continue
        namespace, _, name = child.tag.rpartition('}')
        namespace = namespace.lstrip('{')
        if namespace == NS_XHTML and name == 'link' and child.get('rel') == 'alternate' and child.get('hreflang'):
            # Only for files of a size where remembering them all is fine
            if len(alternates) < 10_000 or loc in alternates:
                alternates.setdefault(loc, set()).add((child.get('href') or '').strip())
        elif namespace == NS_IMAGE and name == 'image':
            images += 1
            parts = {c.tag.rpartition('}')[2] for c in child if isinstance(c.tag, str)}
            if 'loc' not in parts:
                problems.add(ERROR, 'image_loc', "{n} images have no <image:loc>", example=loc)
            if parts & DROPPED[NS_IMAGE]:
                problems.add(WARNING, 'image_dropped', "{n} images use tags that Google no longer reads", example=f"<image:{sorted(parts & DROPPED[NS_IMAGE])[0]}>")
        elif namespace == NS_NEWS and name == 'news':
            found = {c.tag.rpartition('}')[2]: (c.text or '').strip() for c in child.iter() if isinstance(c.tag, str)}
            missing = [tag for tag in ('name', 'language', 'publication_date', 'title') if not found.get(tag)]
            if missing:
                problems.add(ERROR, 'news_missing', "{n} news articles miss a required tag", example=f"<news:{missing[0]}> of {loc}")
            published = parse_lastmod(found.get('publication_date'))
            if found.get('publication_date') and published is None:
                problems.add(ERROR, 'news_date', "{n} news articles have a date that is not valid", example=f"{found['publication_date'][:60]!r} of {loc}")
            elif published and published < now - timedelta(days=3):
                problems.add(WARNING, 'news_old', "{n} news articles are older than 2 days and should not be marked as news", example=loc)
        elif namespace == NS_VIDEO and name == 'video':
            parts = {c.tag.rpartition('}')[2]: (c.text or '').strip() for c in child if isinstance(c.tag, str)}
            missing = [tag for tag in ('thumbnail_loc', 'title', 'description') if not parts.get(tag)]
            if not parts.get('content_loc') and not parts.get('player_loc'):
                missing.append('content_loc')
            if missing:
                problems.add(ERROR, 'video_missing', "{n} videos miss a required tag", example=f"<video:{missing[0]}> of {loc}")
            if set(parts) & DROPPED[NS_VIDEO]:
                problems.add(WARNING, 'video_dropped', "{n} videos use tags that Google no longer reads", example=f"<video:{sorted(set(parts) & DROPPED[NS_VIDEO])[0]}>")
    if images > 1000:
        problems.add(ERROR, 'image_many', "{n} pages have more than 1,000 images", example=loc)


def _check_lastmods(lastmods, total, problems):
    dated = sum(lastmods.values())
    if dated >= 20 and dated >= total * 0.9 and max(lastmods.values()) >= dated * 0.9:
        # No example with the date in it, it would be a change every day
        problems.add(WARNING, 'lastmod_same', "Nearly all pages have the same <lastmod> date, search engines ignore dates like that")


def _check_alternates(alternates, problems):
    """Google ignores the languages of a page when the page in the other language doesn't point back"""
    for loc, others in alternates.items():
        for other in others:
            if other != loc and other in alternates and loc not in alternates[other]:
                problems.add(WARNING, 'hreflang_return', "{n} language versions do not point back to each other, Google ignores them then",
                             example=f"{other} does not list {loc}")
                break
