"""Prices read with CSS selectors, for a shop whose pages carry no schema.org data.

Two ways, both from the page as the browser drew it, with Scrapling's parser:
  * a product page (Kheir Zaman): its section of config.ini names where the name and the price are
    (`name_css`, `price_css`, optionally `was_css` for the price before a discount and
    `barcode_css`). The first element each selector finds is the page's own product: a «related
    products» row further down repeats the same classes.
  * the product cards of a category page (El Fergany, `card_css`): every card gives a name and a
    price, and the same selectors are read inside each card. No product page is fetched: one
    category page prices a whole shelf.

What is read goes through the same checks as schema.org data (schema_org._product): one price, in
pounds, never 0. The pages state no currency, so pounds are assumed: these are Egyptian shops.
"""
from __future__ import annotations

import re
import urllib.parse
from collections import Counter
from dataclasses import replace

from .schema_org import CURRENCY, ProductPage, Skipped, _price, _product

# A figure in a price's text, Arabic digits read as Western ones: whatever word the shop writes for
# pounds beside it («جنية» on El Fergany, «جم», «ج.م», «EGP»), the figure is the price.
FIGURE = re.compile(r'\d+(?:[.,]\d+)?')
_DIGITS = str.maketrans('٠١٢٣٤٥٦٧٨٩٫', '0123456789.')
# Text that reads as a price in pounds: «7.99 جم», «12.50 ج.م», «EGP 35».
PRICE_TEXT = re.compile(r'(?:\d[\d٠-٩.,٫]*\s*(?:ج\.?م\.?|جنيه|EGP|LE)\b|(?:EGP|LE)\s*\d)', re.I)


def _selector(body, url):
    try:
        from scrapling.parser import Selector
    except ImportError as exc:
        raise Skipped('no_parser', f'name_css / price_css need Scrapling: pip install scrapling ({exc})') from None
    return Selector(content=body, url=url or '')


def _first(node, selector):
    if not selector:
        return None
    found = node.css(selector)
    if not found:
        return None
    text = ' '.join(str(found[0].get_all_text(separator=' ', strip=True)).split())
    return text or None


def _amount(text):
    """The one figure in a price's text; None with none, Skipped with two (a price before and after
    a discount in one element is no price to guess between)."""
    if not text:
        return None
    found = FIGURE.findall(text.translate(_DIGITS).replace(',', ''))
    if len(found) > 1:
        raise Skipped('several_prices', f'{len(found)} figures in {text!r}')
    return found[0] if found else None


def _was(text, price):
    """The price before the discount, kept only when it reads as a price above the price paid."""
    try:
        was = _price(_amount(text))
    except Skipped:
        return None
    return was if was is not None and was > price else None


def _found(node, name_css, price_css, was_css=None, barcode_css=None) -> ProductPage:
    name, price = _first(node, name_css), _amount(_first(node, price_css))
    if not name:
        raise Skipped('no_name', f'nothing at name_css {name_css!r}')
    if not price:
        raise Skipped('no_price', f'nothing at price_css {price_css!r}')
    data = {'name': name, 'offers': {'price': price, 'priceCurrency': CURRENCY}}
    barcode = _first(node, barcode_css)
    if barcode:
        data['gtin'] = barcode
    found = _product(data, 'css')
    was = _was(_first(node, was_css), found.price)
    return found if was is None else replace(found, regular_price=was)


def parse(body: bytes, url: str, name_css: str, price_css: str, barcode_css: str = None,
          was_css: str = None) -> ProductPage:
    """The product page's product by its selectors, or Skipped saying why not."""
    return _found(_selector(body, url), name_css, price_css, was_css, barcode_css)


def cards(body: bytes, url: str, card_css: str, name_css: str, price_css: str, was_css: str = None):
    """[(product page address or None, ProductPage)] of every card on a category page that gives one
    price; a card that does not is left out (an advert, a «sold out» tile)."""
    page = _selector(body, url)
    out = []
    for card in page.css(card_css):
        try:
            found = _found(card, name_css, price_css, was_css)
        except Skipped:
            continue
        link = card.css('a::attr(href)')
        href = str(link[0]) if link else None
        out.append((urllib.parse.urljoin(url, href) if href else None, found))
    return out


def hint(body: bytes, url: str = None, top=6):
    """The classes of the elements that show a price, most common first, for the owner to send back
    after a first probe: what price_css and card_css should be on a site nobody has read yet."""
    page = _selector(body, url)
    seen = Counter()
    for node in page.css('*'):
        own = ' '.join(str(t) for t in node.css('::text'))
        if PRICE_TEXT.search(own):
            classes = (node.attrib.get('class') or '').split()
            seen[f"{node.tag}.{'.'.join(classes)}" if classes else node.tag] += 1
    return [f'{name} ×{count}' for name, count in seen.most_common(top)]
