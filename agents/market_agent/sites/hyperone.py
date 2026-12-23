"""Hyper One -- its terms of use not confirmed yet, so it is not read (config.ini).

The generic sitemap + schema.org adapter (sitemap.py), never run against the site yet: nobody here
has seen it, so its product addresses are the default guess (/p/, /product/, /products/, /item/).
On the first --probe from the branch machine, check:
  * whether the site sells online with prices at all -- a probe that finds no product page in any
    sitemap, or only pages without a price, says it does not;
  * if it does, set `product_pattern` (and `language_path`) in config.ini from the addresses the
    probe's sitemap lines show, when the default finds none;
  * that a product page carries a JSON-LD (or microdata) Product with a price in EGP, and whether
    the price changes with the delivery area chosen.
"""
from .sitemap import SitemapSite


class HyperOne(SitemapSite):
    code = 'hyperone'
    name = 'Hyper One'
