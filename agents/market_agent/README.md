# Retail Chain market-price agent

Collects competitors' prices once a night into `retail_market`, a PostgreSQL database of their own
beside `retail_sales` (the database pos_sync_agent writes), in tables named `market_*`
([`schema.sql`](schema.sql)). Smart Sales links them to our items and shows the gaps on «مقارنة أسعار
المنافسين» ([`docs/reference/28-retail-smart-sales.md`](../docs/reference/28-retail-smart-sales.md)).
This agent only collects; it never matches or compares.

The sites: **El Fergany**, **Carrefour**, **Metro**, **Kheir Zaman** and **Seoudi**; **Hyper One** waits for its
terms of use to be confirmed. A competitor with no site at all is added by hand in Odoo with a sheet of its prices («+ Add a competitor» on the
comparison page). What each site looked like from a browser is in its module under
[`sites/`](sites/). **None of this has run from the branch machine yet**: each site is probed (`--probe`)
before it is enabled.

## Its own database

The prices are not True5's, and `retail_sales` is dropped and rebuilt from True5 when its tables
change. So they live in `retail_market`, and `postgres_fdw` shows them inside `retail_sales` under
the same names: Odoo reads one database as before, and the agent sees our item codes (`item_code`) the
same way. [`deploy/server/setup_market_database.sh`](../deploy/server/setup_market_database.sh) does it
once on the server (moving the prices already there and keeping the old tables renamed `old_market_*`),
and again with `--refresh` after `schema.sql` adds a column or `retail_sales` is rebuilt. Then
config.ini's `[target] dsn` names `dbname=retail_market`. Locally, before the split, `retail_sales`
itself still works.

## Nothing is read from a site until its terms allow it or its owner does

Every site ships with `enabled = false`. A site is read only when config.ini enables it, records
**either** who confirmed its terms of use allow automated reading and when (`terms_confirmed_by`,
`terms_confirmed_on`) **or** the permission its owner gave (`permission`: who, when, how), gives its
`base_url`, names our `contact`, and its adapter is built. A site that may not be read is recorded on
each run with the reason, which the Smart Sales page shows.

A site whose terms forbid automated reading is refused as `forbidden_by_terms` and stays a manual price sheet.

## How it behaves on a site

- **It says who it is**: `PriceCheck/1.0 (+<contact>)`, the contact from config.ini, on every
  request -- the browser's included. It uses no proxy, solves no captcha or Cloudflare challenge and never
  tries to get round an anti-bot system.
- **Once a night**; `delay_seconds` (2) between pages, or a longer Crawl-delay robots.txt asks; at most
  `daily_pages` (1000) pages a site a day, sitemaps and category pages included -- the products linked to
  ours first, the rest of the catalogue a little each day.
- **robots.txt first**, read on every run; a path it disallows is never fetched. A missing robots.txt
  (404, 410) allows everything, as the standard says; one that cannot be read stops the site. A shop is
  the same site with or without `www.`.
- **A block is the answer**: a 403, a challenge page (captcha, «checking your browser»), or a 429 / 503 that
  does not name a short Retry-After (2 minutes at most, waited out once) stops that site for the rest of the
  day with the reason on the run (`blocked`). It is not worked round; the next run that day does not even
  ask. The Smart Sales page then shows that site's prices as stale, with the reason.

## Scrapling, for the sites drawn by JavaScript

El Fergany and Kheir Zaman send an empty page and draw their products in the browser. For them
(`render = browser`) the agent uses [Scrapling](https://scrapling.readthedocs.io/)'s browser
([`fetch.Browser`](fetch.py)), with everything in it that would hide us turned off: our own User-Agent,
no made-up Google referer, no Cloudflare solving, no canvas noise, no proxy, one try. It only runs the
page's JavaScript; the page as drawn is read like any other. Its parser reads the sites with no schema.org
data by CSS selectors ([`sites/css.py`](sites/css.py)): a product page's name and price, or every
product card of a category page (`card_css`: El Fergany, whose category pages are its whole reading).
`choose` in config.ini makes the clicks that pick a branch on the first page (El Fergany: governorate,
city, «مدينة نصر - القاهرة», save). Every other site is read over plain HTTP, Scrapling or not.
Scrapling is installed apart (`requirements-scrapling.txt`, then `scrapling install`): if it is refused on
a machine, only those two sites stop, with the reason.

## The price before a discount, and the area

A price the site or the sheet shows struck through before an offer is kept beside the price paid
(`market_price.regular_price`; schema.org's StrikethroughPrice, `was_css`, a sheet's `was` / «قبل الخصم»
column). Each competitor's `area` in config.ini -- the branch or delivery area its site was read for --
is kept on `market_competitor.area` and shown beside its prices.

## How a chain's site is read: its sitemap and its schema.org product data

One adapter, [`sites/sitemap.py`](sites/sitemap.py) with [`sites/schema_org.py`](sites/schema_org.py),
serves every chain; a site's module only sets its address pattern ([`sites/carrefour.py`](sites/carrefour.py)
and the others), and config.ini may override it.

- **Discovery, through the sitemap.** The sitemaps robots.txt lists (`Sitemap:`), else `/sitemap.xml`;
  sitemap indexes are followed, and gzip ones read. Only addresses that look like product pages are kept:
  by default a path with `/p/`, `/product/`, `/products/` or `/item/`, otherwise the site's
  `product_pattern`, and only under its `language_path` when it has one (Carrefour: `/mafegy/ar/`, one
  language is enough). **Every address goes through robots.txt**: one it disallows (Carrefour's
  `*productid=*`, `*search=*`, `*.html`...) is never fetched and not even kept. Each sitemap is read again
  a week later at most, ten at most a night.
- **Parsing, from the page's standard product data.** The schema.org `Product` in the page as the server
  sends it: JSON-LD (`<script type="application/ld+json">`, inside `@graph` and arrays too), else microdata
  (`itemprop`), else Open Graph `product:price:amount`. Its name (with its brand when the name leaves it
  out), `offers.price` in EGP only, availability, barcode (`gtin13`, `gtin`, `gtin8/12/14`, a check digit
  that fails is dropped), `sku`, and size (`size`, else read off the name by Smart Sales' own pack-size
  reader). The product key is the barcode, else the sku, else the page's path. **A page that does not
  state one plain price is skipped with the reason, never written as 0**: `no_price`, `not_egp`,
  `several_prices`, `several_products` (a related-products carousel marked up too), `no_product_data` (the
  price is drawn later by JavaScript: stop and ask, a private API is not covered by the terms of pages).
- **Which 200 pages a day.** First the product pages already linked to our items -- their barcode is one
  of our item codes in the same database -- read longest ago first. What is left: the sitemaps that are
  due, then pages never read, then the ones read longest ago, in the order they were read. That order is
  kept in `market_page` and `market_sitemap`, so night after night the walk goes on through the whole
  catalogue where it stopped, instead of reading the same first 200 again. A page read today is not read
  again that day. A link the administrator approved by name in Odoo is out of the agent's sight: that
  product is refreshed when the rotation comes round to it.
- **A page gone (404) or unparsable** is recorded with its result and the night goes on; a block stops
  the site for the day, keeping what was priced before it.

### `--probe`: checking a site before enabling it

```powershell
python agent.py --probe seoudi
```

The same rules as a run -- everything the gate asks except `enabled` (so Carrefour stays refused without
a `permission`), robots.txt, the delay, a block earlier today, what is left of the day's pages -- within 8
pages, and **nothing is written**. It prints robots.txt's delay and sitemaps, each sitemap it read (an
index of how many, how many product pages robots.txt allows and how many it does not), then up to three
product pages, each with what was read:

```
https://.../p/12345
    json-ld: <name> | 72.50 EGP | barcode 06221007015130 | sku 12345 | size 1000 ml | InStock | key 06221007015130
```

or why not (`skipped, no_price: ...`). It exits 0 when at least one page gave a price. What to check on
the first probe of each site is in its module: whether the default address pattern finds its product
pages (else set `product_pattern` / `language_path` from the addresses printed), whether the page carries
the price at all, and whether the price depends on the delivery area or branch.

## Where a price comes from, said on the screen

A delivery app's price often runs above the shelf price, so every price carries its kind and the page
labels it: the chain's own site (`site`), a delivery app (`app`, a site with `kind = delivery_app`), a staff
shelf check (`staff`) or any other list (`file`), and the branch or area it was read for.

## The sheet

Until a site is enabled, prices come from a sheet staff fill in from the shelves, CSV or XLSX, one price
a row: `competitor` (code, name or alias from config.ini), `product`, `size` (as printed), `price` (VAT
in), and optionally `was` (the price before an offer), `barcode`, `date` and `source` (`staff`, the default,
or `file`). Arabic headers work too (المنافس، الصنف، الحجم، السعر، قبل الخصم، الباركود، التاريخ، المصدر). A
competitor that is not in config.ini is added in Odoo instead, with its own sheet. Drop it in `inbox\`: the nightly run reads
it and moves it to `inbox\imported\`. One bad row (an unknown competitor, a price that is not one, a
barcode whose check digit fails, a date in the future) and nothing of the file is written: it goes to
`inbox\rejected\` with a `.errors.txt` naming each line. A product's barcode, when the sheet gives one,
links it to our item at once; without one, Odoo suggests a link by name and size and the administrator
approves it.

A price history is kept: one price a product a day, never overwritten. Importing a sheet twice changes
nothing.

## Install on the branch machine, beside pos_sync_agent

```powershell
cd market_agent
pip install -r requirements.txt
pip install -r requirements-scrapling.txt   # for El Fergany and Kheir Zaman (their pages are drawn by JavaScript)
scrapling install                      # its browser; not on PATH? run Python's Scripts\scrapling.exe install
copy config.example.ini config.ini     # [target] dsn: dbname=retail_market; [collect] contact
python agent.py collect --dry-run      # which site would be read and why not; sheets in the inbox checked
python agent.py --probe fergany        # before enabling a site: what its pages give; writes nothing
python agent.py import survey.xlsx     # one sheet by hand: written, left where it is
python agent.py collect                # what the nightly task runs
powershell -ExecutionPolicy Bypass -File install_task.ps1   # as administrator: every night at [task] at
```

`market_agent` must sit next to `pos_sync_agent`: it connects through pos_sync_agent's `sink.py`, and its task
reads config.ini with pos_sync_agent's `watch_lib.ps1`. When `retail_sales` is on the server, the same
tunnel serves both (pos_sync_agent's tunnel task keeps it open). Logs are in `logs\agent.log`; a second run
while one is going exits 75.

**Dropping `retail_sales`** to change the True5 tables (pos_sync_agent README) no longer touches this
history once it lives in `retail_market`: run `setup_market_database.sh --refresh` after the rebuild so
`retail_sales` shows the market tables again. Before the split, dump them first:
`pg_dump -t 'market_*' retail_sales > market.sql`.

## Enabling a site

1. Read its terms of use. If they allow automated reading: `terms_confirmed_by`, `terms_confirmed_on`. If
   they forbid it, it stays a sheet -- unless its owner gives permission: who, when and how in
   `permission` (as for Carrefour).
2. `base_url` and `[collect] contact`. Leave `enabled = false`.
3. `python agent.py --probe <site>` from the branch machine. No product page found: set `product_pattern`
   (and `language_path`, or `listing_pattern` for a site with no sitemap) from the addresses it printed,
   and probe again. Pages drawn by JavaScript: `render = browser`; a drawn page with no schema.org data
   prints the classes of what shows a price, for `card_css` / `name_css` / `price_css` / `was_css` (El
   Fergany's first probe is exactly that). Check what the site's module lists.
4. Prices that match the shelf: `enabled = true`. A page that showed something unusual is worth saving as
   a fixture in `test_market.py`.

## Tests

```
python market_agent/test_market.py
```

No network: the sites are pages and robots.txt files built in the test -- sitemap indexes (plain and gzip),
product pages with JSON-LD, `@graph`, microdata only, Open Graph only, no price, a price in dollars, a
struck-through price, category pages and product cards -- and the walk is checked for robots.txt, the
rotation over days, linked pages first, category pages, the page budget and Retry-After. Scrapling's
browser is replaced by a stand-in that records what it was opened with (our name, no referer, no
challenge solving) and the branch picked on the first page; its parser runs for real where installed. These
are pages written to the standard, not saved from the real sites. The run tests use a real
PostgreSQL, as pos_sync_agent's do: `MARKET_TEST_DSN` (else `TRUE5_TEST_DSN`) points at one; set, a database
out of reach fails them, unset, they are skipped. CI runs them in the `agent` job.
