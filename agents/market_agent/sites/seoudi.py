"""Seoudi -- its terms of use not confirmed yet, so it is not read (config.ini).

Seen from a browser, before any run of the agent:
  * robots.txt (Cloudflare-managed) allows `/` for every agent it does not name, with the content
    signal `search=yes, ai-train=no`; price comparison is neither. It names /sitemap.xml: one flat
    sitemap of about 22,800 addresses, products at /en/<slug> (/en/milka-white-chocolate-100-g).
  * The product page the server sends carries a JSON-LD Product **with no name and no price**: the
    site asks for a store first (/en/select-store) and draws the price for that store. So the
    probe is expected to say «no_name» or «no_price». Even `render = browser` shows no price until a
    store is picked, and picking one is a click the agent does not make. Until that is settled,
    Seoudi's prices come by sheet.
"""
from .sitemap import SitemapSite


class Seoudi(SitemapSite):
    code = 'seoudi'
    name = 'Seoudi'
    product_pattern = r'^/en/[^/]+-[^/]+/?$'
