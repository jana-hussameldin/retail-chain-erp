"""One adapter for every chain's own site: product pages found through its sitemap, priced from the
schema.org product data in each page (schema_org.py).

A shop lists its product pages in sitemap.xml for the search engines, and robots.txt usually names
it (`Sitemap:`). Nothing here is particular to one chain: a site module only says where the shop is
and what its product addresses look like (carrefour.py, metro.py, ...), and config.ini may
override both once the first --probe from the branch machine has shown them.

WHICH PAGES A DAY (within daily_pages, every page counted: sitemaps too)
  1. The product pages already linked to our items -- their barcode is one of our item codes --
     oldest read first. The comparison needs only those, so they come before anything new.
  2. What is left goes to discovery: the sitemaps due again (each read at most once a week, the
     shop's own index first, those named «product» next), then product pages never read, then those
     read longest ago, in the order they were read. That order persists in retail_sales (market_page,
     market_sitemap), so day after day the walk goes on through the whole catalogue where it left
     off instead of reading the same first 200 again.
A page already read today is not read again that day. Every address goes through robots.txt
first: one it disallows is never fetched, and is not even kept from the sitemap.

A SHOP WITH NO SITEMAP (Metro, Kheir Zaman) names `listing_pattern` instead: its home page and the
category pages that match it are read like sitemaps, once a week each. Their links to product pages
join the rotation, and their links to more category pages are read on later nights.
A shop whose prices are drawn by JavaScript sets `render = browser`: its product and category pages
are read through Scrapling's browser (fetch.Browser), its robots.txt and sitemaps still over HTTP. A
page with no schema.org data is read by the selectors its section names (`name_css`, `price_css`:
css.py), when it names them.

A SHOP PRICED ON ITS CATEGORY PAGES (El Fergany: `card_css`): every product card of a category page
gives a name and a price, so no product page is read and the category pages are the night's whole
reading -- each due every day, not every week, since they are where the prices are.
"""
from __future__ import annotations

import gzip
import io
import itertools
import re
import urllib.error
import urllib.parse
import xml.etree.ElementTree as ET  # nosec B405 # parses only after read_sitemap refuses a DTD
from dataclasses import dataclass
from datetime import date
from html.parser import HTMLParser

import fetch

from . import css
from .base import Offer, Site, key_of
from .schema_org import Skipped, parse

# Product pages: a path segment like /p/, /product/, /products/ or /item/ followed by the product.
# A shop whose addresses look otherwise sets product_pattern (its module, or config.ini).
DEFAULT_PATTERN = r'/(?:p|product|products|item|items)/[^/]+'
PRODUCT_WORDS = ('p', 'product', 'products', 'item', 'items')
# A sitemap changes slowly; reading each once a week keeps the budget for product pages.
SITEMAP_DAYS = 7
# Sitemaps (or category pages) read in one day at most, so that a shop with hundreds of them still
# leaves pages to price.
SITEMAPS_A_DAY = 30
# A page no sitemap has listed for this long has left the catalogue: out of the rotation.
LISTED_DAYS = 3 * SITEMAP_DAYS
# The sitemap protocol's own ceiling for one file, uncompressed: a bigger gzip is not a sitemap.
SITEMAP_BYTES = 50 * 1024 * 1024


@dataclass
class Page:
    url: str
    product_key: str | None = None
    listed_on: date | None = None
    last_fetched: date | None = None
    last_result: str | None = None
    message: str | None = None
    availability: str | None = None
    # The order pages were read in, across runs: the rotation takes the lowest first, so the walk
    # goes on exactly where it stopped, even when a night's pages wrap round the catalogue.
    seq: int | None = None
    linked: bool = False


def _names(text):
    """A config.ini list: names apart by commas, spaces or lines."""
    return frozenset(name.lower() for name in re.split(r'[\s,]+', text or '') if name)


def category_of(url, prefix=''):
    """The category a product address names, the segment before the product's own:
    /mafegy/ar/<category>/<slug>/p/<id>. `prefix` is the shop's own path (its `language`), never a
    category: /mafegy/ar/p/<id> names none, where it read «mafegy». An address that
    names none is of one category."""
    path = urllib.parse.urlsplit(url).path
    if prefix and path.startswith(prefix):
        path = path[len(prefix):]
    parts = [part for part in path.split('/') if part]
    for n, part in enumerate(parts):
        if part.lower() in PRODUCT_WORDS and n >= 2:
            return parts[n - 2]
    return ''


@dataclass
class SitemapFile:
    url: str
    last_read: date | None = None
    last_result: str | None = None
    root: bool = False


class CrawlState:
    """What the agent knows of one site's pages: loaded from retail_sales before a run
    (store.load_crawl), changed by the run, saved after it (store.save_crawl). A probe uses an
    empty one and saves nothing."""

    def __init__(self, pages=(), sitemaps=()):
        self.pages = {p.url: p for p in pages}
        self.sitemaps = {s.url: s for s in sitemaps}
        self.changed, self.changed_sitemaps = set(), set()
        self.seq = max((p.seq or 0 for p in self.pages.values()), default=0)

    def linked(self, today):
        todo = [p for p in self.pages.values() if p.linked and p.last_fetched != today]
        return sorted(todo, key=lambda p: (p.seq is not None, p.seq or 0, p.url))

    def rotation(self, today, is_product, category=category_of):
        """The pages never read, a category at a time in turn, then the oldest read. In the order
        of the sitemap a whole category came first: Carrefour's first 83 pages, over two nights,
        were all plugs and adaptors, none of them a grocery to compare."""
        todo = [p for p in self.pages.values()
                if not p.linked and p.last_fetched != today and p.listed_on
                and (today - p.listed_on).days <= LISTED_DAYS and is_product(p.url)]
        by_category = {}
        for page in sorted((p for p in todo if p.seq is None), key=lambda p: p.url):
            by_category.setdefault(category(page.url), []).append(page)
        never = [page for turn in itertools.zip_longest(*by_category.values()) for page in turn if page]
        return never + sorted((p for p in todo if p.seq is not None), key=lambda p: (p.seq, p.url))

    def listed(self, urls, today):
        for url in urls:
            page = self.pages.setdefault(url, Page(url))
            page.listed_on = today
            self.changed.add(url)

    def result(self, url, result, today=None, message=None, product_key=None, availability=None):
        page = self.pages.setdefault(url, Page(url))
        if today:
            self.seq += 1
            page.last_fetched, page.seq = today, self.seq
        page.last_result, page.message = result, message
        if product_key:
            page.product_key = product_key
        if result == 'ok':
            page.availability = availability
        self.changed.add(url)

    def add_sitemap(self, url, root=False):
        found = self.sitemaps.setdefault(url, SitemapFile(url))
        found.root = found.root or root

    def due_sitemaps(self, today, days=SITEMAP_DAYS):
        due = [s for s in self.sitemaps.values()
               if s.last_read is None or (today - s.last_read).days >= days]
        return sorted(due, key=lambda s: (not s.root, 'product' not in s.url.lower(), s.last_read is not None,
                                          s.last_read or date.min, s.url))

    def sitemap_read(self, url, today, result):
        found = self.sitemaps.setdefault(url, SitemapFile(url))
        found.last_read, found.last_result = today, result
        self.changed_sitemaps.add(url)


def read_sitemap(body: bytes):
    """('index', child sitemaps) or ('urlset', page addresses); gzip or plain. ValueError when it
    is neither."""
    if body[:2] == b'\x1f\x8b':
        with gzip.GzipFile(fileobj=io.BytesIO(body)) as unzipped:
            body = unzipped.read(SITEMAP_BYTES + 1)
        if len(body) > SITEMAP_BYTES:
            raise ValueError('larger than a sitemap may be')
    # A sitemap never carries a DTD, and without one there is no entity to expand: a site's
    # sitemap cannot blow up or reach out through the parser.
    if b'<!DOCTYPE' in body.upper():
        raise ValueError('a sitemap with a DTD is not read')
    try:
        root = ET.fromstring(body)  # nosec B314 # no DTD, checked above
    except ET.ParseError as exc:
        raise ValueError(f'not XML ({exc})') from None
    kind = root.tag.rsplit('}', 1)[-1]
    if kind not in ('sitemapindex', 'urlset'):
        raise ValueError(f'<{kind}> is not a sitemap')
    locs = []
    for entry in root:
        for child in entry:
            if child.tag.rsplit('}', 1)[-1] == 'loc' and (child.text or '').strip():
                locs.append(child.text.strip())
    return ('index' if kind == 'sitemapindex' else 'urlset'), locs


class _Links(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.hrefs = []

    def handle_starttag(self, tag, attrs):
        if tag == 'a':
            href = dict(attrs).get('href')
            if href:
                self.hrefs.append(href)


def links(body: bytes, url: str):
    """The addresses a page links to, absolute, without their #fragment, each once in page order."""
    found = _Links()
    found.feed(body.decode('utf-8', 'replace'))
    found.close()
    seen = {}
    for href in found.hrefs:
        if href.startswith(('mailto:', 'tel:', 'javascript:')):
            continue
        seen.setdefault(urllib.parse.urldefrag(urllib.parse.urljoin(url, href))[0], None)
    return list(seen)


class SitemapSite(Site):
    """The generic adapter. A subclass sets code, name, and where it differs from the default,
    product_pattern and language_path; config.ini's own product_pattern / language_path win."""

    built = True
    product_pattern = DEFAULT_PATTERN
    # A path prefix every product address must start with, for a shop that lists each product once
    # a language: one language is enough, and the budget is not spent reading every product twice.
    language_path = None
    # Category pages read for their links when the shop has no sitemap; None: it has one.
    listing_pattern = None
    # True: pages through the browser (render = browser in config.ini).
    render = False
    name_css = price_css = was_css = barcode_css = card_css = None

    def __init__(self, settings=None):
        super().__init__(settings)
        s = self.settings
        self.pattern = re.compile(s.get('product_pattern') or self.product_pattern)
        self.language = s.get('language_path') or self.language_path
        listing = s.get('listing_pattern') or self.listing_pattern
        self.listing = re.compile(listing) if listing else None
        self.render = (s.get('render') or ('browser' if self.render else '')) in ('browser', 'all')
        self.name_css = s.get('name_css') or self.name_css
        self.price_css = s.get('price_css') or self.price_css
        self.was_css = s.get('was_css') or self.was_css
        self.barcode_css = s.get('barcode_css') or self.barcode_css
        self.card_css = s.get('card_css') or self.card_css
        # The categories worth reading, and those never (config.ini categories / skip_categories),
        # as product addresses name them (`category_of`): the owner wants the products we sell, not
        # Carrefour's air fryers.
        self.categories = _names(s.get('categories'))
        self.skip_categories = _names(s.get('skip_categories'))

    def start_urls(self, base_url):
        return [urllib.parse.urljoin(base_url, '/sitemap.xml')]

    def is_product(self, url):
        path = urllib.parse.urlsplit(url).path
        if self.language and not path.startswith(self.language):
            return False
        if not self.pattern.search(path):
            return False
        category = self.category_of(url).lower()
        if self.categories and category not in self.categories:
            return False
        return category not in self.skip_categories

    def category_of(self, url):
        """The category of a product address of this shop (module `category_of`)."""
        return category_of(url, self.language)

    def is_listing(self, url, base_url=None):
        if not self.listing:
            return False
        parts = urllib.parse.urlsplit(url)
        if base_url and url.rstrip('/') == base_url.rstrip('/'):
            return True
        return bool(self.listing.search(parts.path + (f'?{parts.query}' if parts.query else '')))

    def roots(self, fetcher):
        listed = fetcher.sitemaps()
        if listed:
            return listed
        return [fetcher.base_url] if self.listing else self.start_urls(fetcher.base_url)

    # ----------------------------------------------------------------------- one page

    def offer(self, url, found, today):
        key = found.barcode or found.sku or urllib.parse.urlsplit(url).path
        return Offer(self.code, key, found.name, found.price, today, found.size_text, found.barcode, url,
                     regular_price=found.regular_price)

    def parse_page(self, body, url):
        """schema.org data first; the site's selectors only when the page has none to give."""
        try:
            return parse(body, url)
        except Skipped as exc:
            if not self.price_css or exc.reason not in ('no_product_data', 'no_price', 'no_name'):
                raise
        return css.parse(body, url, self.name_css, self.price_css, self.barcode_css, self.was_css)

    def read_product(self, fetcher, url, today):
        """(offer or None, result, message) of one product page; Blocked and network failures are
        raised: they stop the site, a page that is gone or unparsable does not."""
        try:
            body = fetcher.fetch(url, render=self.render)
        except urllib.error.HTTPError as exc:
            return None, f'http_{exc.code}', f'{url} answered {exc.code}'
        try:
            found = self.parse_page(body, url)
        except Skipped as exc:
            return None, exc.reason, str(exc)
        except Exception as exc:  # noqa: BLE001 -- one odd page must not stop the walk
            return None, 'parse_error', f'{type(exc).__name__}: {exc}'
        return self.offer(url, found, today), 'ok', found

    def read_sitemap_file(self, fetcher, state, sitemap, today, offers=None):
        """Reads one sitemap: an index adds its children, a list its product pages. A summary.
        A category page of a card shop adds the prices on its cards to `offers`."""
        summary = {'url': sitemap.url, 'kind': None, 'listed': 0, 'products': 0, 'disallowed': 0, 'error': None}
        if not fetcher.allowed(sitemap.url):
            state.sitemap_read(sitemap.url, today, 'disallowed')
            summary['error'] = 'robots.txt does not allow it, or it is on another host'
            return summary
        if self.is_listing(sitemap.url, fetcher.base_url):
            return self.read_listing(fetcher, state, sitemap, today, summary, offers)
        try:
            kind, locs = read_sitemap(fetcher.fetch(sitemap.url))
        except urllib.error.HTTPError as exc:
            state.sitemap_read(sitemap.url, today, f'http_{exc.code}')
            summary['error'] = f'answered {exc.code}'
            return summary
        except ValueError as exc:
            state.sitemap_read(sitemap.url, today, 'unreadable')
            summary['error'] = str(exc)
            return summary
        summary['kind'], summary['listed'] = kind, len(locs)
        if kind == 'index':
            for loc in locs:
                state.add_sitemap(loc)
        else:
            products = [u for u in locs if self.is_product(u)]
            allowed = [u for u in products if fetcher.allowed(u)]
            summary['products'], summary['disallowed'] = len(allowed), len(products) - len(allowed)
            state.listed(allowed, today)
        state.sitemap_read(sitemap.url, today, 'ok')
        return summary

    def card_offers(self, body, url, today):
        """The offers on a category page's product cards (css.cards), keyed by the product's own
        address when its card links one, else by its name and size."""
        out = []
        for link, found in css.cards(body, url, self.card_css, self.name_css, self.price_css, self.was_css):
            key = urllib.parse.urlsplit(link).path if link else key_of(found.name, found.size_text)
            out.append(Offer(self.code, key, found.name, found.price, today, found.size_text, found.barcode, link,
                             regular_price=found.regular_price))
        return out

    def read_listing(self, fetcher, state, page, today, summary, offers=None):
        """A category page standing in for a sitemap: its product links join the rotation, its links
        to other category pages are read on a later night. A card shop's prices are read off it."""
        try:
            body = fetcher.fetch(page.url, render=self.render)
        except urllib.error.HTTPError as exc:
            state.sitemap_read(page.url, today, f'http_{exc.code}')
            summary['error'] = f'answered {exc.code}'
            return summary
        found = links(body, page.url)
        if self.card_css:
            try:
                priced = self.card_offers(body, page.url, today)
            except Skipped as exc:
                priced, summary['error'] = [], str(exc)
            summary['cards'] = priced
            if offers is not None:
                offers.update((o.product_key, o) for o in priced)
        # A card shop's product pages are never read: its cards gave their prices already.
        products = [] if self.card_css else [u for u in found if self.is_product(u)]
        if (self.render or self.card_css) and not products and not summary.get('cards') and not summary['error']:
            # A drawn page that gave nothing: what shows a price on it, for the selectors to be set.
            try:
                summary['hint'] = css.hint(body, page.url)
            except Skipped:
                pass
        allowed = [u for u in products if fetcher.allowed(u)]
        more = [u for u in found if u not in products and self.is_listing(u) and fetcher.allowed(u)]
        for url in more:
            state.add_sitemap(url)
        state.listed(allowed, today)
        summary.update(kind='listing', listed=len(found), products=len(allowed),
                       disallowed=len(products) - len(allowed))
        state.sitemap_read(page.url, today, 'ok')
        return summary

    # ----------------------------------------------------------------------- a night's run

    def collect(self, fetcher, state, today):
        """(offers, status, message) of one night within fetcher's budget; `state` is changed in
        place for the agent to save. A block ('blocked') or a network failure ('stopped') ends the
        night for this site, keeping what was read before it."""
        offers, counts, summaries = {}, {}, []

        def room():
            return fetcher.pages < fetcher.budget

        def product(page, tier):
            if not fetcher.allowed(page.url):
                counts['disallowed'] = counts.get('disallowed', 0) + 1
                state.result(page.url, 'disallowed', message='robots.txt does not allow it')
                return
            offer, result, detail = self.read_product(fetcher, page.url, today)
            counts[tier] = counts.get(tier, 0) + 1
            counts[result] = counts.get(result, 0) + 1
            if offer:
                offers[offer.product_key] = offer
                state.result(page.url, 'ok', today, product_key=offer.product_key, availability=detail.availability)
            else:
                state.result(page.url, result, today, message=detail)

        status, stop, read = 'ok', None, 0
        # A card shop's prices are on its category pages: each read every day, as many as the budget
        # allows, where a sitemap is read once a week and ten a night.
        days, most = (1, None) if self.card_css else (SITEMAP_DAYS, SITEMAPS_A_DAY)
        try:
            for page in state.linked(today):
                if not room():
                    break
                product(page, 'linked')
            for root in self.roots(fetcher):
                state.add_sitemap(root, root=True)
            while room() and (most is None or read < most):
                due = [s for s in state.due_sitemaps(today, days) if s.last_read != today]
                if not due:
                    break
                summaries.append(self.read_sitemap_file(fetcher, state, due[0], today, offers))
                read += 1
            for page in state.rotation(today, self.is_product, self.category_of):
                if not room():
                    break
                product(page, 'discovery')
        except fetch.Blocked as exc:
            # The pages priced before the block are kept: each was read whole, on its own.
            status, stop = 'blocked', str(exc)
        except (fetch.Refused, urllib.error.URLError, OSError) as exc:
            status, stop = 'stopped', f'{type(exc).__name__}: {exc}'

        parts = [stop] if stop else []
        parts += [f"{counts.get('linked', 0)} linked page(s), {counts.get('discovery', 0)} new or oldest, "
                 f"{read} sitemap(s)" + (f", {sum(len(s.get('cards') or ()) for s in summaries)} card price(s)"
                                          if self.card_css else '')]
        results = {k: v for k, v in counts.items() if k not in ('linked', 'discovery', 'disallowed')}
        if results:
            parts.append(', '.join(f'{v} {k}' for k, v in sorted(results.items())))
        if counts.get('disallowed'):
            parts.append(f"{counts['disallowed']} page(s) robots.txt does not allow, skipped")
        failed = [s for s in summaries if s['error']]
        if failed:
            parts.append('; '.join(f"sitemap {s['url']}: {s['error']}" for s in failed[:3]))
        if not room():
            parts.append(f'the daily budget of {fetcher.budget} pages is spent')
        return list(offers.values()), status, '; '.join(parts)

    # ----------------------------------------------------------------------- the owner's check

    def probe(self, fetcher, today, products=3, sitemaps=5):
        """(lines saying what the site gives, pages priced): its sitemaps, then up to `products`
        product pages, each with what was read or why not. Nothing is saved; fetch.Blocked
        propagates."""
        state, lines, priced = CrawlState(), [], 0
        roots = self.roots(fetcher)
        listed = fetcher.sitemaps()
        lines.append(f"robots.txt read: {fetcher.delay:.0f} s between pages; sitemaps it lists: "
                     f"{', '.join(listed) if listed else 'none, so ' + roots[0] + ' is tried'}")
        lines.append(f"product addresses: {self.pattern.pattern}"
                     + (f", under {self.language}" if self.language else ''))
        for root in roots:
            state.add_sitemap(root, root=True)
        read = 0
        while read < sitemaps and len(state.pages) < products and fetcher.pages < fetcher.budget:
            if self.card_css and priced >= products:
                break
            due = [s for s in state.due_sitemaps(today) if s.last_read != today]
            if not due:
                break
            s = self.read_sitemap_file(fetcher, state, due[0], today)
            read += 1
            if s['error']:
                lines.append(f"sitemap {s['url']}: {s['error']}")
            elif self.card_css and s['kind'] == 'listing':
                cards = s.get('cards') or []
                priced += len(cards)
                lines.append(f"category page {s['url']}: {len(cards)} card(s) priced, {s['listed']} link(s)")
                for o in cards[:products]:
                    lines.append(f"    css: {o.name} | {o.price} EGP"
                                 + (f" (was {o.regular_price})" if o.regular_price else '') + f" | key {o.product_key}")
                if not cards and s.get('hint'):
                    lines.append("    no card found with card_css; the elements showing a price on this page: "
                                 + ', '.join(s['hint']))
                elif not cards:
                    lines.append("    no card found with card_css, and nothing on the page reads as a price")
            elif s['kind'] == 'index':
                lines.append(f"sitemap {s['url']}: an index of {s['listed']} sitemap(s)")
            else:
                lines.append(f"sitemap {s['url']}: {s['listed']} address(es), {s['products']} product page(s) "
                             f"robots.txt allows, {s['disallowed']} it does not")
                if s.get('hint'):
                    lines.append("    the elements showing a price on this page: " + ', '.join(s['hint']))
        if self.card_css:
            return lines, priced
        pages = list(state.pages.values())[:products]
        if not pages:
            lines.append("no product page found: look at the sitemap's addresses and set product_pattern "
                         "(and language_path) in config.ini")
        for page in pages:
            if fetcher.pages >= fetcher.budget:
                lines.append(f"{page.url}: not read, the probe's {fetcher.budget} pages are spent")
                continue
            offer, result, detail = self.read_product(fetcher, page.url, today)
            if offer:
                priced += 1
                lines.append(f"{page.url}\n    {detail.how}: {detail.name} | {detail.price} "
                             f"{detail.currency or '(currency not stated)'} | barcode {offer.barcode or '-'} | "
                             f"sku {detail.sku or '-'} | size {detail.size_text or '-'} | "
                             f"{detail.availability or 'availability not stated'} | key {offer.product_key}")
            else:
                lines.append(f"{page.url}\n    skipped, {detail}")
        return lines, priced
