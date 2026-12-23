"""Kheir Zaman -- its terms, read, say nothing against reading the site.

kheirzaman.com's terms cover orders, delivery and
liability, with no clause on automated access. Who read them and when go in config.ini.

Seen from a browser, before any run of the agent:
  * robots.txt allows everything and names no sitemap; /sitemap.xml answers with the app's own
    page. The site is a JavaScript app: the server sends an empty shell and the browser draws the
    products. Hence `render = browser` (Scrapling's browser, fetch.Browser) for its category and
    product pages.
  * Categories /category/<branch>/<id>/<name> link to products /product/<id>/<name>.
  * A product page carries no schema.org data, so its name and price are read by selector (css.py):
    the product's name is the page's first <h4>, its price the first `.price-holder .price-after`
. The «related products» row below repeats those classes, which is why the first
    one is taken.
  * Prices depend on the branch chosen: the first number in /category/1/... is the
    branch, and the same product showed 8.99 on the home page and 7.99 on its own page. Compare a
    few with the shelf after the first probe, and adjust the selectors in config.ini if the page has
    changed.
"""
from .sitemap import SitemapSite


class KheirZaman(SitemapSite):
    code = 'kheirzaman'
    name = 'Kheir Zaman'
    product_pattern = r'^/product/\d+/'
    listing_pattern = r'^/category/\d+/\d+/'
    render = True
    name_css = 'h4'
    price_css = '.price-holder .price-after::text'
