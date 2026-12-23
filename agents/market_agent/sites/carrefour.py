"""Carrefour Egypt -- read only when config.ini records the permission or the confirmed terms.

If its terms of use forbid automated collection, the adapter stays `forbidden_by_terms` and the site
is priced from a manual sheet instead. Check the terms again before enabling it on a new deployment.

Seen from a browser, before any run of the agent:
  * robots.txt names https://www.carrefouregypt.com/sitemap.xml, an index of products0..2_ar/_en.xml
    (about 9,600 Arabic product addresses in products0_ar alone), and disallows search, listing paging
    (`*search=*`, `*keyword=*`, `*productid=*`, `*currentPage=*`), `*.html`, `*.aspx*` and the other
    MAF countries -- none of which is ever fetched.
  * A product page is /mafegy/ar/<category>/<slug>/p/<id>, and the page as the server sends it carries
    a JSON-LD Product: name, sku, `offers.price` in EGP, availability. **No gtin**: the key is the
    sku, so a product is linked to ours by name and size, with the administrator's approval.
  * Arabic is kept: our item names are Arabic, so a name suggestion finds more words in common.
  * The price is the one for the delivery area the site picks when none is chosen (Maadi - Cairo when
    looked at). Compare a few with the shelf after the first probe.
"""
from .sitemap import SitemapSite


class Carrefour(SitemapSite):
    code = 'carrefour'
    name = 'Carrefour Egypt'
    language_path = '/mafegy/ar/'
    product_pattern = r'/p/[^/]+/?$'
