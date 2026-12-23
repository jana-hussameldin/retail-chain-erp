"""The sources of competitor prices: one module a competitor's site, and the sheet import.

The sheet import (file_import.py) works for every competitor, and any competitor can be added by
hand in Odoo with a sheet of its own. The sites, chosen with the owner on
El Fergany (a direct competitor, its Nasr City branch), Carrefour, Metro, Kheir Zaman and
Seoudi; Hyper One waits for its site to answer. Spinneys, Talabat Mart, Breadfast, BIM and Kazyon
were dropped that day. All are thin settings of one generic adapter (sitemap.py): product pages
found through the site's public sitemap (or, with no sitemap, its category pages), priced from the
schema.org Product data the page carries for search engines (schema_org.py), or by the selectors
its section names (css.py), on a product page or on a category page's product cards. El Fergany
and Kheir Zaman draw their pages with JavaScript and are read through Scrapling's browser. Each
module says what was seen on the site from a browser. None of it has run from the
branch machine yet.

ENABLING A SITE, IN THIS ORDER
  1. Read its terms of use. If they allow automated reading, who read them and when go in config.ini
     (terms_confirmed_by, terms_confirmed_on). If they forbid it, the site stays off -- its prices
     come in through a staff-made sheet -- unless its owner gives permission: who, when and how go in
     `permission`.
  2. Put its address in config.ini (base_url) and the contact in [collect], leave enabled = false,
     and run `python agent.py --probe <site>` on the branch machine: robots.txt, the sitemap, and
     three product pages as read (name, price, barcode, size) or why not. Nothing is written.
  3. If the probe finds no product page, set product_pattern (and language_path, or listing_pattern
     for a shop with no sitemap) in its section from the addresses the probe printed. If the pages
     are found but carry no price because JavaScript draws it, set render = browser, and name_css /
     price_css if the drawn page has no schema.org data.
  4. Check what its module says to check (the delivery area, the language), save one probed page
     as a fixture in test_market.py if it showed anything unusual, then set enabled = true.
"""
from .base import Offer, Site, gtin, key_of
from .carrefour import Carrefour
from .fergany import Fergany
from .hyperone import HyperOne
from .kheirzaman import KheirZaman
from .metro import Metro
from .seoudi import Seoudi
from .sitemap import SitemapSite

SITES = {site.code: site for site in (Fergany, Carrefour, Metro, KheirZaman, Seoudi, HyperOne)}

__all__ = ['Offer', 'Site', 'SITES', 'SitemapSite', 'gtin', 'key_of']
