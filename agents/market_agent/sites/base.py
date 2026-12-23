"""What every source of competitor prices hands the agent, and what a site adapter must provide.

A source yields Offers. The agent alone writes them to retail_sales, fetches pages for a site
(fetch.py: robots.txt, the delay, the daily page budget) and decides whether a site may be read at
all (agent.py: enabled, terms confirmed, built). An adapter only knows where a site's prices are.
"""
from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import date
from decimal import Decimal

_DIGITS = str.maketrans('٠١٢٣٤٥٦٧٨٩۰۱۲۳۴۵۶۷۸۹', '01234567890123456789')


@dataclass(frozen=True)
class Offer:
    competitor_id: str
    product_key: str
    name: str
    price: Decimal
    observed_on: date
    size_text: str | None = None
    barcode: str | None = None       # gtin of it: 14 digits, or None
    url: str | None = None
    # A sheet's own: 'staff' (a shelf check) or 'file'. A site's offers take the site's kind.
    source: str | None = None
    # The price before the competitor's discount, when it shows one struck through: `price` is then
    # an offer, not its everyday price.
    regular_price: Decimal | None = None


def gtin(code) -> str | None:
    """A valid GTIN-8/12/13/14 as 14 digits, None when there is no code; ValueError when the code
    is there but its check digit fails -- a typed barcode one digit off is somebody else's product."""
    if code is None:
        return None
    if isinstance(code, float) and code.is_integer():
        # Excel keeps a long number as a float: 6221007015130.0
        code = int(code)
    digits = str(code).translate(_DIGITS).strip()
    if not digits:
        return None
    if not digits.isdigit() or len(digits) not in (8, 12, 13, 14):
        raise ValueError(f'barcode {code!r} is not 8, 12, 13 or 14 digits')
    body, check = digits[:-1], int(digits[-1])
    total = sum(int(d) * (3 if i % 2 == 0 else 1) for i, d in enumerate(reversed(body)))
    if (10 - total % 10) % 10 != check:
        raise ValueError(f'barcode {code!r}: the check digit is wrong')
    return digits.zfill(14)


def key_of(name: str, size_text: str | None) -> str:
    """A product key from its name and size as typed, the same however the spaces and case fall."""
    text = f"{name} {size_text or ''}".translate(_DIGITS).lower()
    return ' '.join(re.sub(r'[^\w.]+', ' ', text).split())


class Site:
    """One competitor's own site. A subclass sets the attributes and, once the site has been looked
    at from the branch machine and its terms allow it, implements the two methods.

    `built` stays False until then: the agent reports the site as not built and fetches nothing
    from it, even when config.ini enables it.
    """

    code = None                       # the [site:<code>] section in config.ini
    name = None
    built = False
    # True for a site whose terms of use, once read, forbid automated collection (Carrefour, see its
    # module): the agent refuses it whatever config.ini enables, unless `permission` is recorded.
    forbidden_by_terms = False

    def __init__(self, settings=None):
        # The site's section of config.ini, for what it may override (sitemap.py).
        self.settings = settings or {}

    def start_urls(self, base_url: str) -> list[str]:
        """The first pages to read on a run: the category or listing pages that carry prices."""
        raise NotImplementedError(f'{self.code}: start_urls is not written yet')

    def parse(self, url: str, body: bytes, today: date) -> tuple[list[Offer], list[str]]:
        """The offers on one fetched page, and the further pages it leads to (the next page of the
        listing). Only pages on the same site are followed, and only those robots.txt allows."""
        raise NotImplementedError(f'{self.code}: parse is not written yet')
