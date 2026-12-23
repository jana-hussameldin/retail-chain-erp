-- Competitor shelf prices, in retail_sales beside the True5 mirror (market_agent/).
--
-- Applied on every run, like pos_sync_agent/schema.sql: every statement is idempotent.
-- In the public schema under a market_ prefix, not a schema of its own: the Odoo reader's grants
-- (deploy/server/setup_smart_sales_reader.sh) cover the tables the agent's role creates in public,
-- so a new table here is readable by the screens with nothing granted by hand.
--
-- In production these tables live in a database of their own, retail_market (owner,
-- 2026-10-25), shown inside retail_sales under the same names through postgres_fdw
-- (link_databases.sql): the screens read them as before, and dropping retail_sales to rebuild
-- the True5 mirror no longer loses the price history. A column added here is seen there once
-- link_databases.sql is run again.
--
-- Prices are what the shopper pays, VAT in, in pounds with piastres: numeric(12,2).

-- One competitor, as config.ini states it on the latest run. kind: a chain's own site, or a
-- delivery app listing several chains (whose prices often run above the shelf's).
-- site_enabled: the site passes every check and is read. permission: what its owner allowed, who and
-- when, as config.ini records it.
CREATE TABLE IF NOT EXISTS market_competitor (
    competitor_id      text PRIMARY KEY,
    name               text NOT NULL,
    kind               text NOT NULL DEFAULT 'chain' CHECK (kind IN ('chain', 'delivery_app')),
    site_enabled       boolean NOT NULL,
    terms_confirmed_on date,
    permission         text,
    updated_at         timestamptz NOT NULL
);
-- Where its prices are from: the branch or delivery area its site was set to (config.ini `area`),
-- shown beside each price, since a chain's prices differ from one area to another.
ALTER TABLE market_competitor ADD COLUMN IF NOT EXISTS area text;

-- A product as that competitor shows it. product_key is whatever stays the same for it from one
-- day to the next: the site's own id, or for a sheet the barcode, else the name and size as typed.
CREATE TABLE IF NOT EXISTS market_product (
    competitor_id text NOT NULL REFERENCES market_competitor,
    product_key   text NOT NULL,
    name          text NOT NULL,
    size_text     text,
    -- A valid GTIN, 14 digits with leading zeros, or NULL: the sheet's check refuses a barcode
    -- whose check digit fails, so a typo never matches somebody else's product.
    barcode       text CHECK (barcode IS NULL OR barcode ~ '^[0-9]{14}$'),
    url           text,
    first_seen    date NOT NULL,
    last_seen     date NOT NULL,
    PRIMARY KEY (competitor_id, product_key)
);
CREATE INDEX IF NOT EXISTS market_product_barcode ON market_product (barcode) WHERE barcode IS NOT NULL;

CREATE TABLE IF NOT EXISTS market_run (
    run_id      serial PRIMARY KEY,
    started_at  timestamptz NOT NULL DEFAULT now(),
    finished_at timestamptz,
    status      text NOT NULL DEFAULT 'running' CHECK (status IN ('running', 'ok', 'failed'))
);

-- What each source did on a run, a disabled site included: the screen says why no price arrived
-- from the newest run alone. source is 'site' or 'file'; a file names itself in file_name.
CREATE TABLE IF NOT EXISTS market_run_source (
    run_id        integer NOT NULL REFERENCES market_run,
    competitor_id text,
    source        text NOT NULL CHECK (source IN ('site', 'file')),
    file_name     text,
    status        text NOT NULL,
    pages         integer NOT NULL DEFAULT 0,
    prices_read   integer NOT NULL DEFAULT 0,
    prices_new    integer NOT NULL DEFAULT 0,
    message       text
);
CREATE INDEX IF NOT EXISTS market_run_source_run ON market_run_source (run_id);

-- Every price ever seen, one a product a day. Never updated: a second look on the same day keeps
-- the first, and a price history is these rows in date order. source says what kind of price it is,
-- for the screen to say so: 'site' the chain's own site, 'app' a delivery app, 'staff' a shelf check
-- by our staff, 'file' any other list -- a delivery app's price is not the shelf price.
CREATE TABLE IF NOT EXISTS market_price (
    competitor_id text NOT NULL,
    product_key   text NOT NULL,
    observed_on   date NOT NULL,
    price         numeric(12,2) NOT NULL CHECK (price > 0),
    source        text NOT NULL CHECK (source IN ('site', 'app', 'staff', 'file')),
    run_id        integer REFERENCES market_run,
    PRIMARY KEY (competitor_id, product_key, observed_on),
    FOREIGN KEY (competitor_id, product_key) REFERENCES market_product
);
-- The price before the competitor's discount when the site or the sheet shows one struck through:
-- `price` is then an offer.
ALTER TABLE market_price ADD COLUMN IF NOT EXISTS regular_price numeric(12,2)
    CHECK (regular_price IS NULL OR regular_price > price);

-- The product pages the agent knows on each chain's own site, found through its sitemap
-- (sites/sitemap.py): when a sitemap last listed it, when it was last read and with what result
-- (ok, no_price, not_egp, no_product_data, http_404, disallowed...). The night's order comes from
-- here: pages linked to our items first, oldest read first; then pages never read, then the
-- oldest, so the whole catalogue is walked over the days, not the same pages every night.
-- product_key is the market_product it gave, once one was priced.
CREATE TABLE IF NOT EXISTS market_page (
    competitor_id text NOT NULL,
    url           text NOT NULL,
    product_key   text,
    listed_on     date,
    last_fetched  date,
    last_result   text,
    message       text,
    availability  text,
    -- The order pages were read in, across runs: the lowest is read next.
    fetch_seq     bigint,
    PRIMARY KEY (competitor_id, url)
);

-- Each sitemap file of a site and when it was last read: none is read again within a week.
CREATE TABLE IF NOT EXISTS market_sitemap (
    competitor_id text NOT NULL,
    url           text NOT NULL,
    is_root       boolean NOT NULL DEFAULT false,
    last_read     date,
    last_result   text,
    PRIMARY KEY (competitor_id, url)
);
