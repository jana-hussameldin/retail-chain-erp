"""Metro Markets -- its terms, read, say nothing against reading the site.

metro-markets.com's Terms and Conditions cover orders, delivery, payment and data, with
no clause on automated access. They note that "the range and prices of Groceries may differ
depending on the delivery location". Who read them and when go in config.ini (terms_confirmed_by,
terms_confirmed_on).

Seen from a browser, before any run of the agent:
  * robots.txt allows everything and names no sitemap, and /sitemap.xml is a 404. So the site is
    walked from its home page through its category pages (`listing_pattern`: /categoryl1/<name>/<id>
    and the deeper levels), which link to the products.
  * A product page is /product/<slug>/<id> and the server sends it whole (no JavaScript needed), with
    Open Graph `product:price:amount` / `product:price:currency` and JSON-LD.
"""
from .sitemap import SitemapSite


class Metro(SitemapSite):
    code = 'metro'
    name = 'Metro Markets'
    product_pattern = r'^/product/[^/]+/\d+/?$'
    listing_pattern = r'^/categoryl\d/'
