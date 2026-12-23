"""A product page's price from the public, standard product data shops publish for search engines.

Most shop platforms put a schema.org Product in the page as the server sends it, for Google's
shopping results: JSON-LD (`<script type="application/ld+json">`), or microdata (`itemprop`)
on older themes; some add Open Graph `product:price:amount`. Reading those, in that order, is
what lets one adapter serve every chain without a selector written for any of them, and keeps
working when a shop redraws its pages, since the data is kept stable for the search engines.

A page gives a price only when it states one plainly: one product, one price, in pounds. Two
products (a carousel of «related» ones marked up too), two different prices, a price in another
currency, or none at all, and the page is skipped with that reason -- never written as 0, never
guessed. Only the standard library: html.parser and json.
"""
from __future__ import annotations

import importlib.util
import json
import re
from dataclasses import dataclass
from decimal import ROUND_HALF_UP, Decimal, InvalidOperation
from html.parser import HTMLParser
from pathlib import Path

from .base import gtin

_DIGITS = str.maketrans('٠١٢٣٤٥٦٧٨٩۰۱۲۳۴۵۶۷۸۹٫', '01234567890123456789.')
# As a sheet's (file_import.MAX_PRICE): above this, a barcode or an id sits in the price field.
MAX_PRICE = Decimal('100000')
CURRENCY = 'EGP'
# A microdata price is sometimes the text shown, «120.75 ج.م», rather than a content attribute.
_POUNDS = re.compile(r'^(?:EGP|LE|L\.E\.?|ج\.?م\.?|جنيه)\s*|\s*(?:EGP|LE|L\.E\.?|ج\.?م\.?|جنيه)$', re.I)
# A brand given as a code rather than a name: lower-case Latin words joined by underscores.
_BRAND_CODE = re.compile(r'[a-z0-9]+(?:_[a-z0-9]+)+')
GTIN_FIELDS = ('gtin13', 'gtin', 'gtin8', 'gtin12', 'gtin14', 'ean')
# Elements with no end tag: an itemprop on one of them has its value in an attribute.
_VOID = frozenset({'area', 'base', 'br', 'col', 'embed', 'hr', 'img', 'input', 'link', 'meta', 'source',
                   'track', 'wbr'})


def _load_pack_size():
    """Smart Sales' own pack-size reader (core/market.py), which already knows «1 لتر» = «1000 مل»
    and «6 × 200 مل». Loaded from its file, not imported: its package pulls in Odoo. None when the
    agent's copy of the repository does not carry it; a page's size then stays as the page gives it."""
    path = (Path(__file__).resolve().parents[2] / 'addons' / 'retail_smart_sales' / 'models' / 'core'
            / 'market.py')
    if not path.exists():
        return None
    spec = importlib.util.spec_from_file_location('_smart_sales_market', path)
    module = importlib.util.module_from_spec(spec)
    try:
        spec.loader.exec_module(module)
    except Exception:  # noqa: BLE001 -- a size is a nicety; its absence must not stop a run
        return None
    return module.pack_size


pack_size = _load_pack_size()


@dataclass(frozen=True)
class ProductPage:
    name: str
    price: Decimal
    currency: str | None          # as the page states it; None when it does not
    barcode: str | None = None    # gtin: 14 digits
    sku: str | None = None
    brand: str | None = None
    size_text: str | None = None
    availability: str | None = None
    how: str = 'json-ld'          # json-ld, microdata, open-graph or css
    # The price before a discount, when the page states one above the price paid.
    regular_price: Decimal | None = None


class Skipped(Exception):
    """The page gives no price we can take; the message says why."""

    def __init__(self, reason, detail=''):
        super().__init__(f'{reason}: {detail}' if detail else reason)
        self.reason = reason


# --------------------------------------------------------------------------- reading the page

class _Page(HTMLParser):
    """JSON-LD scripts, Open Graph meta, and microdata items, in one pass."""

    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.ld, self.meta, self.items = [], {}, []
        self._script = None
        self._scopes = []                  # open microdata items
        self._open = []                    # (tag, item it opened or None, capture or None)
        self._captures = []

    def handle_starttag(self, tag, attrs):
        a = {k: (v or '') for k, v in attrs}
        if tag == 'script' and a.get('type', '').strip().lower() == 'application/ld+json':
            self._script = []
        if tag == 'meta':
            key = (a.get('property') or a.get('name') or '').strip().lower()
            if key and 'content' in a:
                self.meta.setdefault(key, a['content'].strip())
        props = a.get('itemprop', '').split()
        opened = capture = None
        if 'itemscope' in a:
            opened = {'@type': a.get('itemtype', '').split()[0] if a.get('itemtype', '').split() else ''}
            if props and self._scopes:
                for prop in props:
                    self._scopes[-1].setdefault(prop, []).append(opened)
            else:
                self.items.append(opened)
            self._scopes.append(opened)
        elif props and self._scopes:
            value = next((a[k] for k in ('content', 'href', 'src', 'datetime', 'value') if k in a), None)
            if value is not None or tag in _VOID:
                for prop in props:
                    self._scopes[-1].setdefault(prop, []).append((value or '').strip())
            else:
                capture = (self._scopes[-1], props, [])
                self._captures.append(capture)
        if tag in _VOID:
            if opened is not None:
                self._scopes.pop()
            return
        self._open.append((tag, opened, capture))

    def handle_startendtag(self, tag, attrs):
        self.handle_starttag(tag, attrs)
        if tag not in _VOID:
            self.handle_endtag(tag)

    def handle_data(self, data):
        if self._script is not None:
            self._script.append(data)
        for _scope, _props, parts in self._captures:
            parts.append(data)

    def handle_endtag(self, tag):
        if tag == 'script' and self._script is not None:
            self.ld.append(''.join(self._script))
            self._script = None
        if not any(t == tag for t, _o, _c in self._open):
            return
        # Real pages leave tags open: closing an outer one closes what was left open inside it.
        while self._open:
            t, opened, capture = self._open.pop()
            if capture is not None:
                scope, props, parts = capture
                self._captures.remove(capture)
                for prop in props:
                    scope.setdefault(prop, []).append(' '.join(''.join(parts).split()))
            if opened is not None and self._scopes and self._scopes[-1] is opened:
                self._scopes.pop()
            if t == tag:
                break


def _decode(body: bytes) -> str:
    try:
        return body.decode('utf-8')
    except UnicodeDecodeError:
        return body.decode('cp1256', 'replace')


def _json(text):
    try:
        return json.loads(text)
    except ValueError:
        # A theme that wraps its JSON in an HTML comment or a CDATA section.
        stripped = re.sub(r'^\s*(<!--|//\s*<!\[CDATA\[)|(-->|//\s*\]\]>)\s*$', '', text)
        try:
            return json.loads(stripped)
        except ValueError:
            return None


def _is_product(obj):
    kinds = obj.get('@type')
    kinds = kinds if isinstance(kinds, list) else [kinds]
    return any(isinstance(k, str) and k.rsplit('/', 1)[-1].rsplit('#', 1)[-1] == 'Product' for k in kinds)


def _walk(node):
    """Every dict in a JSON-LD document: top level, arrays, @graph, and nested values."""
    if isinstance(node, list):
        for n in node:
            yield from _walk(n)
    elif isinstance(node, dict):
        yield node
        for value in node.values():
            if isinstance(value, (dict, list)):
                yield from _walk(value)


def _microdata(item):
    """A microdata item as the JSON-LD shape: each property's first value, nested items alike."""
    out = {'@type': item.get('@type', '')}
    for prop, values in item.items():
        if prop == '@type':
            continue
        first = values[0]
        out[prop] = _microdata(first) if isinstance(first, dict) else first
    return out


def _products_microdata(items):
    found = []
    for item in items:
        stack = [item]
        while stack:
            node = stack.pop()
            if _is_product({'@type': node.get('@type', '')}):
                found.append(_microdata(node))
            for values in node.values():
                if isinstance(values, list):
                    stack += [v for v in values if isinstance(v, dict)]
    return found


# --------------------------------------------------------------------------- one Product

def _text(value):
    if isinstance(value, dict):
        value = value.get('name') or value.get('@value') or value.get('value')
    if isinstance(value, list):
        value = value[0] if value else None
    if value is None:
        return None
    text = ' '.join(str(value).split())
    return text or None


def _price(value):
    if value is None or isinstance(value, bool):
        return None
    text = str(value).translate(_DIGITS).replace(',', '').replace('\u00a0', '').strip()
    text = _POUNDS.sub('', text.strip())
    if not text:
        return None
    try:
        price = Decimal(text)
    except InvalidOperation:
        raise Skipped('bad_price', f'{value!r} is not a number') from None
    if price <= 0:
        return None
    if price > MAX_PRICE:
        raise Skipped('bad_price', f'{price} is not a shelf price')
    return price.quantize(Decimal('0.01'), ROUND_HALF_UP)


def _offers(obj):
    """(price, currency, availability) of every offer the product states."""
    found = []
    offers = obj.get('offers')
    for offer in offers if isinstance(offers, list) else [offers] if offers else []:
        if not isinstance(offer, dict):
            continue
        currency = _text(offer.get('priceCurrency'))
        spec = offer.get('priceSpecification')
        spec = spec[0] if isinstance(spec, list) and spec else spec
        price = offer.get('price')
        if price in (None, '') and isinstance(spec, dict):
            price, currency = spec.get('price'), currency or _text(spec.get('priceCurrency'))
        availability = _text(offer.get('availability'))
        if price in (None, '') and offer.get('lowPrice') not in (None, ''):
            # An AggregateOffer is one price only when its lowest and highest are the same.
            low, high = _price(offer.get('lowPrice')), _price(offer.get('highPrice') or offer.get('lowPrice'))
            if low != high:
                raise Skipped('several_prices', f'from {low} to {high}')
            price = low
        nested = offer.get('offers')
        if price in (None, '') and nested:
            found += _offers({'offers': nested})
            continue
        found.append((_price(price), currency, availability))
    return [f for f in found if f[0] is not None]


def _regular(obj):
    """The price before a discount: an offer's priceSpecification of type StrikethroughPrice or
    ListPrice, as Google's merchant data marks the struck-through price."""
    offers = obj.get('offers')
    for offer in offers if isinstance(offers, list) else [offers] if offers else []:
        specs = offer.get('priceSpecification') if isinstance(offer, dict) else None
        for spec in specs if isinstance(specs, list) else [specs] if specs else []:
            kind = str(spec.get('priceType') or '').rsplit('/', 1)[-1] if isinstance(spec, dict) else ''
            if kind in ('StrikethroughPrice', 'ListPrice'):
                try:
                    return _price(spec.get('price'))
                except Skipped:
                    return None
    return None


def _size(obj, name):
    size = _text(obj.get('size'))
    if not size:
        weight = obj.get('weight')
        if isinstance(weight, dict) and weight.get('value') not in (None, ''):
            size = _text(f"{weight.get('value')} {weight.get('unitText') or weight.get('unitCode') or ''}")
    if not size and pack_size and name:
        found = pack_size(name)
        size = found.label() if found else None
    return size


def _product(obj, how) -> ProductPage:
    name = _text(obj.get('name'))
    if not name:
        raise Skipped('no_name', f'the {how} Product has no name')
    offers = _offers(obj)
    if not offers and obj.get('price') not in (None, ''):
        offers = [(_price(obj.get('price')), _text(obj.get('priceCurrency')), _text(obj.get('availability')))]
        offers = [o for o in offers if o[0] is not None]
    if not offers:
        raise Skipped('no_price', f'the {how} Product states no price')
    ours = [o for o in offers if (o[1] or CURRENCY).upper() == CURRENCY]
    if not ours:
        raise Skipped('not_egp', f'priced in {", ".join(sorted({o[1] for o in offers}))}, not {CURRENCY}')
    prices = sorted({o[0] for o in ours})
    if len(prices) > 1:
        raise Skipped('several_prices', ', '.join(str(p) for p in prices))
    price, currency, availability = ours[0]
    barcode = None
    for field in GTIN_FIELDS:
        try:
            barcode = gtin(_text(obj.get(field)))
        except ValueError:
            continue
        if barcode:
            break
    brand = _text(obj.get('brand'))
    if brand and _BRAND_CODE.fullmatch(brand):
        # Carrefour's brand is its own code, no word of the product's name.
        brand = None
    if brand and brand.lower() not in name.lower():
        # Our item names carry the brand; a site that keeps it apart would otherwise share fewer
        # words with ours when Smart Sales suggests a link by name.
        name = f'{brand} {name}'
    availability = availability.rsplit('/', 1)[-1] if availability else None
    regular = _regular(obj)
    return ProductPage(name, price, currency, barcode, _text(obj.get('sku')), brand, _size(obj, name),
                       availability, how, regular if regular and regular > price else None)


def _one(products, url, how):
    if len(products) > 1:
        # A «related products» carousel marked up as well: only the page's own product counts.
        own = [p for p in products if url and url.rstrip('/') in (str(p.get('url') or '').rstrip('/'),
                                                                   str(p.get('@id') or '').split('#')[0].rstrip('/'))]
        if len(own) != 1:
            raise Skipped('several_products', f'{len(products)} {how} Products on the page')
        products = own
    return _product(products[0], how)


def parse(body: bytes, url: str = None) -> ProductPage:
    """The page's one product and its price in pounds, or Skipped saying why not.

    JSON-LD first, then microdata, then Open Graph: the first that yields a price wins; when
    none does, the reason the first one gave is the one reported."""
    page = _Page()
    page.feed(_decode(body))
    page.close()
    reasons = []

    products = [n for doc in page.ld for n in _walk(_json(doc)) if _is_product(n)]
    if products:
        try:
            return _one(products, url, 'json-ld')
        except Skipped as exc:
            reasons.append(exc)
    products = _products_microdata(page.items)
    if products:
        try:
            return _one(products, url, 'microdata')
        except Skipped as exc:
            reasons.append(exc)
    meta = page.meta
    amount = meta.get('product:price:amount') or meta.get('og:price:amount')
    if amount:
        try:
            return _product({'name': meta.get('og:title'),
                             'offers': {'price': amount,
                                        'priceCurrency': meta.get('product:price:currency')
                                        or meta.get('og:price:currency'),
                                        'availability': meta.get('product:availability')},
                             'sku': meta.get('product:retailer_item_id'),
                             'brand': meta.get('product:brand')}, 'open-graph')
        except Skipped as exc:
            reasons.append(exc)
    if reasons:
        raise reasons[0]
    raise Skipped('no_product_data', 'no schema.org Product (JSON-LD or microdata) and no Open Graph price')
