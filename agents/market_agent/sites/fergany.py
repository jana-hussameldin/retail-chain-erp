"""El Fergany -- a direct competitor, read from its branch at Nasr City.

Seen from a browser, before any run of the agent:
  * elfergany.com is a JavaScript app (Next.js): the server sends an empty shell and the browser
    draws the products. Hence `render = browser` (Scrapling's browser, fetch.Browser).
  * Its terms page (/terms-conditions) opened with no text that day; nothing in it to quote.
    /robots.txt and /sitemap.xml answer with the app's own page (200, HTML), so no path is
    disallowed and there is no sitemap: the site is walked through its category pages
    (/categories/<slug>), linked from the home page.
  * Nothing is shown before a branch is picked: governorate, city, branch, then «save», in a
    location dialog of three <select> (#Government, #City, #Branches). config.ini's `choose` makes
    those picks in the browser on the first page; the session keeps them for the rest of the night.
    The branch chosen with the owner is «مدينة نصر - القاهرة», beside our own Nasr City branch.
  * The browser loads the lists and the prices from El Fergany's own API. The agent never calls
    that API: it reads only the pages as they are drawn.

Seen from the branch machine (fergany_look.py, the agent's own browser):
  * The branch dialog (`.beanches-box`) is open when a page loads, over the «التوصيل من» link; its
    three lists are the page's second copy of #Government / #City / #Branches, and each fills once
    the one before is picked. Saved with `button.branch-btn`. On the home page the app banner lies
    over that button, so it is clicked from inside the page (fetch.Browser._choose).
  * Before a branch is picked every card is faded (`opacity-50`) and says «غير متوفر حاليا»; after,
    «أضف للسلة».
  * A card: `div.product-box-two` > a[href=/<slug>] ... `.product-name` and
    `.product-price .regular-price` («26.99 جنية» -- «جنية», which css.py reads like any word for
    the pound). A card on offer was not seen yet: `was_css` waits for one.
"""
from .sitemap import SitemapSite


class Fergany(SitemapSite):
    code = 'fergany'
    name = 'El Fergany'
    render = True
    listing_pattern = r'^/categories/[^/#?]+'
    # No product page is read (card shop); this only keeps product links off the category list.
    product_pattern = r'^/products?/'
