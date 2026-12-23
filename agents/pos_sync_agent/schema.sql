-- retail_sales: the sales mirror of True5, in its own PostgreSQL database.
--
-- Separate from the Odoo database on purpose: millions of sales rows do not weigh on the HR
-- database or its backups, Odoo reads it with a read-only user, and if anything here ever goes
-- wrong the whole database is dropped and re-pulled without touching Odoo.
--
-- Every statement is idempotent, so the agent applies this file on every run and an upgrade is
-- just a new statement at the bottom.
--
-- Money columns copy True5's own types exactly: numeric(15,5) for values, numeric(17,7) for the
-- unit price and cost. Anything coarser would round silently, and float is never acceptable here.
-- Timestamps are Cairo wall-clock time exactly as True5 stores it -- no time zone, no conversion --
-- so a DST change cannot shift a sale into the neighbouring hour.

-- ------------------------------------------------------------------ reference (small, refreshed each run)

CREATE TABLE IF NOT EXISTS store (
    sto_id      smallint PRIMARY KEY,
    name        text,
    branch_id   smallint,
    -- Set by hand once, never overwritten by a refresh: True5 has no column that says which store
    -- is a selling branch, the head-office warehouse or the transfer buffer.
    kind        text,
    odoo_branch text
);

CREATE TABLE IF NOT EXISTS item (
    item_id     integer PRIMARY KEY,
    name        text,
    sector_id   integer,   -- ITEMS.IS3_ID
    dept_id     integer,   -- ITEMS.IS2_ID
    category_id integer,   -- ITEMS.IS1_ID
    supplier_id integer,   -- ITEMS.IS4_ID
    tax_id      integer,   -- ITEMS.IS5_ID
    status      smallint,
    deleted     smallint
);

-- piece / weight (kg) / box / carton. Every sale line so far has a unit factor of 1: an item is
-- sold in its own unit, so quantities add up within a unit and never across units.
CREATE TABLE IF NOT EXISTS unit (
    unit_id smallint PRIMARY KEY,
    name    text
);

CREATE TABLE IF NOT EXISTS item_class (
    level    text    NOT NULL,   -- sector | dept | category | supplier | tax
    class_id integer NOT NULL,
    code     text,
    name     text,
    PRIMARY KEY (level, class_id)
);

-- Only the id and the name. USERS also holds USER_PW, and nothing in this database may ever carry it.
CREATE TABLE IF NOT EXISTS cashier (
    user_id integer PRIMARY KEY,
    name    text
);

CREATE TABLE IF NOT EXISTS safe (
    safe_id   smallint PRIMARY KEY,
    name      text,
    safe_type smallint,
    -- Set by hand once: True5 ties a safe to its branch only through the safe's name.
    sto_id    smallint
);

-- ------------------------------------------------------------------ movements

CREATE TABLE IF NOT EXISTS shift (
    ps_id        integer PRIMARY KEY,
    safe_id      smallint,
    start_at     timestamp,
    end_at       timestamp,
    status       smallint,          -- 2 = still open; True5 writes the total only on closing
    true5_total  numeric(15,5),
    calc_cash    numeric(15,5),
    actual_cash  numeric(15,5),
    -- The sales day is the day the shift started: a shift opened at 17:00 on the 3rd and closed at
    -- 01:00 on the 4th belongs to the 3rd, and keeps belonging to it after it closes.
    business_day date NOT NULL
);

-- True5 restarts STH_ID every month (258,799 documents, 74,301 distinct ids), so a document is
-- only ever identified by the month and the id together.
CREATE TABLE IF NOT EXISTS invoice (
    month        char(5)  NOT NULL,     -- 'YY_MM', the suffix of the True5 table it came from
    sth_id       bigint   NOT NULL,
    doc_type     smallint NOT NULL,     -- SSTT_ID: 51 point of sale, 17 sales return
    status       smallint,              -- on a sale, 99 = later returned (and a 17 exists for it)
    sto_id       smallint NOT NULL,
    ps_id        integer,
    cashier_id   integer,               -- CREATE_USER_ID
    doc_no       text,
    sold_at      timestamp NOT NULL,    -- STH_DOC_DATE, the time at the till
    business_day date NOT NULL,         -- the start day of the shift
    total_value  numeric(15,5),         -- before tax
    net_value    numeric(15,5),         -- after tax and discounts, what the customer paid
    head_disc    numeric(15,5),
    line_disc    numeric(15,5),
    line_tax     numeric(15,5),
    head_tax     numeric(15,5),
    PRIMARY KEY (month, sth_id)
);

-- business_day, sto_id and doc_type are copied from the invoice in the same transaction, so the
-- department and item screens never join 780k lines to 258k invoices. The day digest covers them,
-- so a copy that drifted from its invoice would be caught.
CREATE TABLE IF NOT EXISTS invoice_line (
    month        char(5)  NOT NULL,
    sth_id       bigint   NOT NULL,
    line_no      integer  NOT NULL,
    business_day date     NOT NULL,
    sto_id       smallint NOT NULL,
    doc_type     smallint NOT NULL,
    item_id      integer  NOT NULL,
    unit_id      smallint NOT NULL,
    qty          numeric(15,5),
    unit_factor  numeric(15,5),
    price        numeric(17,7),
    cost         numeric(17,7),
    disc_value   numeric(15,5),
    head_disc    numeric(15,5),
    tax_value    numeric(15,5),
    head_tax     numeric(15,5),
    net_value    numeric(15,5),
    PRIMARY KEY (month, sth_id, line_no)
);

CREATE TABLE IF NOT EXISTS payment (
    month        char(5)  NOT NULL,
    sth_id       bigint   NOT NULL,
    line_no      integer  NOT NULL,
    business_day date     NOT NULL,
    sto_id       smallint NOT NULL,
    doc_type     smallint NOT NULL,
    pay_type     smallint,              -- STP_TYPE: 0 cash, 1 card; any other is the day's other_value
    value        numeric(15,5),
    PRIMARY KEY (month, sth_id, line_no)
);

-- ------------------------------------------------------------------ daily summaries
-- Rebuilt from the movements inside the transaction that replaces the day, and checked against
-- them before commit. The screens read these; every number opens the movements behind it.

CREATE TABLE IF NOT EXISTS sales_day_store (
    business_day   date     NOT NULL,
    sto_id         smallint NOT NULL,
    sales_count    integer  NOT NULL,   -- doc 51, every status
    returned_count integer  NOT NULL,   -- doc 51 with status 99
    return_count   integer  NOT NULL,   -- doc 17
    sales_value    numeric(15,5) NOT NULL,
    return_value   numeric(15,5) NOT NULL,
    net_sales      numeric(15,5) NOT NULL,   -- sales_value - return_value: True5's own shift total
    cash_value     numeric(15,5) NOT NULL,
    card_value     numeric(15,5) NOT NULL,
    PRIMARY KEY (business_day, sto_id)
);

CREATE TABLE IF NOT EXISTS sales_day_hour (
    business_day date     NOT NULL,
    sto_id       smallint NOT NULL,
    hour         smallint NOT NULL,     -- of sold_at, Cairo wall clock
    sales_count  integer  NOT NULL,
    sales_value  numeric(15,5) NOT NULL,
    return_value numeric(15,5) NOT NULL,
    PRIMARY KEY (business_day, sto_id, hour)
);

-- Quantities are only ever summed within one unit: two cartons and five pieces are not seven.
CREATE TABLE IF NOT EXISTS sales_day_item (
    business_day date     NOT NULL,
    sto_id       smallint NOT NULL,
    item_id      integer  NOT NULL,
    unit_id      smallint NOT NULL,
    sold_qty     numeric(15,5) NOT NULL,
    sales_value  numeric(15,5) NOT NULL,
    returned_qty numeric(15,5) NOT NULL,
    return_value numeric(15,5) NOT NULL,
    PRIMARY KEY (business_day, sto_id, item_id, unit_id)
);

-- The end-of-day count per branch: how many pieces, kilos, boxes and cartons went out.
CREATE TABLE IF NOT EXISTS sales_day_unit (
    business_day date     NOT NULL,
    sto_id       smallint NOT NULL,
    unit_id      smallint NOT NULL,
    sale_lines   integer  NOT NULL,
    sold_qty     numeric(15,5) NOT NULL,
    sales_value  numeric(15,5) NOT NULL,
    returned_qty numeric(15,5) NOT NULL,
    return_value numeric(15,5) NOT NULL,
    PRIMARY KEY (business_day, sto_id, unit_id)
);

-- ------------------------------------------------------------------ control

CREATE TABLE IF NOT EXISTS sync_run (
    run_id       serial PRIMARY KEY,
    started_at   timestamptz NOT NULL DEFAULT now(),
    finished_at  timestamptz,
    source       text,                  -- server/database, and the backup file when there is one
    status       text NOT NULL DEFAULT 'running',   -- running | ok | rejected | failed
    checks       jsonb,
    days_changed integer,
    days_deleted integer,
    message      text
);

CREATE TABLE IF NOT EXISTS day_digest (
    business_day date     NOT NULL,
    sto_id       smallint NOT NULL,
    invoices     integer  NOT NULL,
    lines        integer  NOT NULL,
    payments     integer  NOT NULL,
    digest       text     NOT NULL,     -- order-independent sha256 over every row of the day
    run_id       integer  NOT NULL,
    PRIMARY KEY (business_day, sto_id)
);

-- ------------------------------------------------------------------ indexes
-- Every screen filters by a period and a set of branches, so those lead. The INCLUDE columns let
-- the common totals come from the index alone. The same leading pair serves the delete that
-- replaces a day.

CREATE INDEX IF NOT EXISTS invoice_day_store_type ON invoice (business_day, sto_id, doc_type)
    INCLUDE (status, net_value, sold_at, cashier_id);
CREATE INDEX IF NOT EXISTS invoice_cashier_day ON invoice (cashier_id, business_day)
    INCLUDE (doc_type, status, net_value);
CREATE INDEX IF NOT EXISTS invoice_shift ON invoice (ps_id);
-- Smart Sales finds a receipt by the first digits of its number (search_items): a prefix LIKE
-- reads an index only in this operator class, whatever the database's collation.
CREATE INDEX IF NOT EXISTS invoice_doc_no ON invoice (doc_no text_pattern_ops);

CREATE INDEX IF NOT EXISTS invoice_line_day_store ON invoice_line (business_day, sto_id)
    INCLUDE (item_id, unit_id, doc_type, qty, net_value, cost);
CREATE INDEX IF NOT EXISTS invoice_line_item_day ON invoice_line (item_id, business_day);

CREATE INDEX IF NOT EXISTS payment_day_store ON payment (business_day, sto_id)
    INCLUDE (pay_type, value);

CREATE INDEX IF NOT EXISTS shift_day_safe ON shift (business_day, safe_id);

-- ------------------------------------------------------------------ stock documents (2026-10-12)
-- Every type in model.STOCK_DOC_TYPES -- purchases, purchase returns, transfers out and in, and the
-- adjustments (store to store, stock-in and stock-out notes, count and value settlements): what came
-- in and went out of a store other than through the till. Same month-and-id key as an invoice.
-- Replaced a day and store at a time like the sales, behind their own digest.

CREATE TABLE IF NOT EXISTS supplier (
    supp_id integer PRIMARY KEY,
    name    text,
    status  smallint
);

CREATE TABLE IF NOT EXISTS stock_doc (
    month       char(5)  NOT NULL,
    sth_id      bigint   NOT NULL,
    doc_type    smallint NOT NULL,
    status      smallint,              -- on a transfer out, 99 = received at the other end
    sto_id      smallint NOT NULL,
    supp_id     integer,
    doc_no      text,
    doc_at      timestamp NOT NULL,    -- STH_DOC_DATE, the date on the document
    doc_day     date     NOT NULL,
    entered_at  timestamp,             -- CREATE_DATE: when it was typed into True5
    user_id     integer,
    total_value numeric(15,5),
    net_value   numeric(15,5),
    ref_id      bigint,                -- STH_ID_REF: the document this one answers, if any
    PRIMARY KEY (month, sth_id)
);

CREATE TABLE IF NOT EXISTS stock_doc_line (
    month       char(5)  NOT NULL,
    sth_id      bigint   NOT NULL,
    line_no     integer  NOT NULL,
    doc_day     date     NOT NULL,
    sto_id      smallint NOT NULL,
    doc_type    smallint NOT NULL,
    item_id     integer  NOT NULL,
    unit_id     smallint NOT NULL,
    qty         numeric(15,5),
    unit_factor numeric(15,5),
    price       numeric(17,7),
    cost        numeric(17,7),
    net_value   numeric(15,5),
    to_sto      smallint,              -- the receiving store on a transfer line
    PRIMARY KEY (month, sth_id, line_no)
);

-- How many documents of each kind a store recorded in a day, and how many were typed in on the day
-- they carry: a receipt typed in late is the first sign of one never typed in at all.
CREATE TABLE IF NOT EXISTS stock_doc_day_store (
    doc_day          date     NOT NULL,
    sto_id           smallint NOT NULL,
    doc_type         smallint NOT NULL,
    docs             integer  NOT NULL,
    entered_same_day integer  NOT NULL,
    lines            integer  NOT NULL,
    net_value        numeric(15,5) NOT NULL,
    PRIMARY KEY (doc_day, sto_id, doc_type)
);

CREATE TABLE IF NOT EXISTS doc_digest (
    doc_day date     NOT NULL,
    sto_id  smallint NOT NULL,
    docs    integer  NOT NULL,
    lines   integer  NOT NULL,
    digest  text     NOT NULL,
    run_id  integer  NOT NULL,
    PRIMARY KEY (doc_day, sto_id)
);

CREATE INDEX IF NOT EXISTS stock_doc_day_store_type ON stock_doc (doc_day, sto_id, doc_type)
    INCLUDE (net_value, entered_at, supp_id);
CREATE INDEX IF NOT EXISTS stock_doc_supplier ON stock_doc (supp_id, doc_day);
CREATE INDEX IF NOT EXISTS stock_doc_line_day_store ON stock_doc_line (doc_day, sto_id)
    INCLUDE (item_id, unit_id, doc_type, qty, net_value);
CREATE INDEX IF NOT EXISTS stock_doc_line_item_day ON stock_doc_line (item_id, doc_day);

-- ------------------------------------------------------------------ stock and prices, as they are now
-- Not movements: True5's own current state, replaced whole on every run in one transaction and
-- checked against what was read (row count and the sum of the balances) before commit.

CREATE TABLE IF NOT EXISTS stock_item (
    sto_id          smallint NOT NULL,
    item_id         integer  NOT NULL,
    balance         numeric(19,7),
    avg_cost        numeric(19,7),
    order_level     numeric(19,7),
    low_level       numeric(19,7),
    high_level      numeric(19,7),
    last_pur_price  numeric(19,7),
    last_pur_at     timestamp,
    last_sale_price numeric(19,7),
    last_sale_at    timestamp,         -- CSI_LAST_SALES_PRICE_DATE: what "stagnant for N days" counts from
    PRIMARY KEY (sto_id, item_id)
);
CREATE INDEX IF NOT EXISTS stock_item_item ON stock_item (item_id);

-- One row per store for each day a snapshot was taken, so stock value and the negatives have a
-- history even though stock_item only ever holds today.
CREATE TABLE IF NOT EXISTS stock_day_store (
    snap_day       date     NOT NULL,
    sto_id         smallint NOT NULL,
    items_in_stock integer  NOT NULL,
    stock_value    numeric(19,7) NOT NULL,
    no_cost_items  integer  NOT NULL,
    negative_items integer  NOT NULL,
    negative_value numeric(19,7) NOT NULL,
    PRIMARY KEY (snap_day, sto_id)
);

-- Every price True5 holds, with its date: the newest row for an item and unit is its price today,
-- the older ones its history. sto_id 0 is every store; a row for one store overrides it there.
CREATE TABLE IF NOT EXISTS item_price (
    cip_id      integer  PRIMARY KEY,
    item_id     integer  NOT NULL,
    unit_id     smallint,
    factor      numeric(19,7),
    price_type  smallint,
    price       numeric(19,7),
    min_price   numeric(19,7),
    max_price   numeric(19,7),
    price_date  timestamp,
    sto_id      smallint,
    modified_at timestamp,
    modified_by integer,
    created_by  integer
);
CREATE INDEX IF NOT EXISTS item_price_item_date ON item_price (item_id, unit_id, price_date);

ALTER TABLE sync_run ADD COLUMN IF NOT EXISTS docs_changed integer;
ALTER TABLE sync_run ADD COLUMN IF NOT EXISTS stock_rows integer;
ALTER TABLE sync_run ADD COLUMN IF NOT EXISTS price_rows integer;

-- A payment that is neither cash (0) nor card (1) -- a wallet, InstaPay, credit -- is counted here
-- (2026-10-12): left out, the day's payments no longer added up to its store line, the day was
-- refused, and every later day with it. checks.py warns when one appears.
ALTER TABLE sales_day_store ADD COLUMN IF NOT EXISTS other_value numeric(15,5) NOT NULL DEFAULT 0;

-- ------------------------------------------------------------------ supplier balances (owner, 2026-10-15)
-- What True5 holds against each supplier as it is now: COM_SUPPLIERS (one row per company and
-- supplier) and brh_suppliers (the same per True5 branch: brh_id is branches.brh_id, which
-- store.branch_id = STORES.sto_brch_id points at). Replaced whole on every run after the supplier
-- names, and checked against what was read. Debit and credit are copied as True5 keeps them, never
-- netted: which side is the supplier's is read in Odoo, where it can be checked against a supplier's
-- statement. True5 keeps no due dates (no payment terms are defined), so there are none here.

CREATE TABLE IF NOT EXISTS supplier_balance (
    cp_id            integer PRIMARY KEY,   -- COM_SUPPLIERS.CP_ID
    com_id           smallint,
    supp_id          integer NOT NULL,      -- supplier.supp_id
    start_balance    numeric(15,5),         -- CP_START_BALANCE: the opening balance
    debit            numeric(15,5),         -- CP_DB_BALANCE: every debit posted to the account
    credit           numeric(15,5),         -- CP_CR_BALANCE: every credit posted to the account
    purchases        numeric(15,5),         -- CP_TOT_PURS
    purchase_returns numeric(15,5),         -- CP_TOT_RPURS
    paper_in         numeric(15,5),         -- CP_PAPER_IN: cheques and notes received
    paper_out        numeric(15,5),         -- CP_PAPER_OUT: cheques and notes given
    credit_limit     numeric(15,5),
    ac_id            integer,               -- the supplier's account in True5's chart
    aging_id         smallint               -- as_id: aging_schedule
);
CREATE INDEX IF NOT EXISTS supplier_balance_supplier ON supplier_balance (supp_id);

CREATE TABLE IF NOT EXISTS supplier_branch_balance (
    bp_id            integer PRIMARY KEY,   -- brh_suppliers.bp_id
    com_id           smallint,
    supp_id          integer NOT NULL,
    brh_id           smallint NOT NULL,
    start_balance    numeric(15,5),
    debit            numeric(15,5),
    credit           numeric(15,5),
    purchases        numeric(15,5),
    purchase_returns numeric(15,5),
    paper_in         numeric(15,5),
    paper_out        numeric(15,5)
);
CREATE INDEX IF NOT EXISTS supplier_branch_balance_supplier ON supplier_branch_balance (supp_id, brh_id);

-- One row per supplier for each day a snapshot was taken, the figures summed over its companies, so
-- what is owed has a history although supplier_balance only ever holds the newest backup's.
CREATE TABLE IF NOT EXISTS supplier_balance_day (
    snap_day         date    NOT NULL,
    supp_id          integer NOT NULL,
    start_balance    numeric(19,5) NOT NULL,
    debit            numeric(19,5) NOT NULL,
    credit           numeric(19,5) NOT NULL,
    purchases        numeric(19,5) NOT NULL,
    purchase_returns numeric(19,5) NOT NULL,
    PRIMARY KEY (snap_day, supp_id)
);

ALTER TABLE sync_run ADD COLUMN IF NOT EXISTS supplier_rows integer;

-- ------------------------------------------------------------------ item codes (the barcode / main code from ITEM_CODES)
-- Almost 1:1 with items (23,842 codes for 23,726 items). code_type 0 is the main barcode.

CREATE TABLE IF NOT EXISTS item_code (
    ic_id       bigint   PRIMARY KEY,
    item_id     integer  NOT NULL,
    code        text,
    code_type   smallint,
    unit_id     smallint,
    unit_factor numeric(19,7)
);
CREATE INDEX IF NOT EXISTS item_code_item ON item_code (item_id);
CREATE INDEX IF NOT EXISTS item_code_code ON item_code (code);

-- ------------------------------------------------------------------ vacuumed after every sync
-- Each sync replaces a few days of these tables, a sliver of them, so PostgreSQL's defaults (a
-- table vacuumed once a fifth of it changed) left stock_doc_line unvacuumed for a week on
-- production (2026-11-16 to 11-24): its newest days, the ones every screen reads, were not marked
-- visible, and an index-only read went to the table for each row (10 million heap fetches in one
-- statement of the stagnant page). Vacuumed and analysed once a sync's share has changed, they stay
-- index-only and their statistics follow the new days.
ALTER TABLE shift SET (autovacuum_vacuum_scale_factor = 0.02, autovacuum_vacuum_insert_scale_factor = 0.01,
    autovacuum_analyze_scale_factor = 0.02);
ALTER TABLE invoice SET (autovacuum_vacuum_scale_factor = 0.02, autovacuum_vacuum_insert_scale_factor = 0.01,
    autovacuum_analyze_scale_factor = 0.02);
ALTER TABLE invoice_line SET (autovacuum_vacuum_scale_factor = 0.02, autovacuum_vacuum_insert_scale_factor = 0.01,
    autovacuum_analyze_scale_factor = 0.02);
ALTER TABLE payment SET (autovacuum_vacuum_scale_factor = 0.02, autovacuum_vacuum_insert_scale_factor = 0.01,
    autovacuum_analyze_scale_factor = 0.02);
ALTER TABLE sales_day_store SET (autovacuum_vacuum_scale_factor = 0.02, autovacuum_vacuum_insert_scale_factor = 0.01,
    autovacuum_analyze_scale_factor = 0.02);
ALTER TABLE sales_day_hour SET (autovacuum_vacuum_scale_factor = 0.02, autovacuum_vacuum_insert_scale_factor = 0.01,
    autovacuum_analyze_scale_factor = 0.02);
ALTER TABLE sales_day_item SET (autovacuum_vacuum_scale_factor = 0.02, autovacuum_vacuum_insert_scale_factor = 0.01,
    autovacuum_analyze_scale_factor = 0.02);
ALTER TABLE sales_day_unit SET (autovacuum_vacuum_scale_factor = 0.02, autovacuum_vacuum_insert_scale_factor = 0.01,
    autovacuum_analyze_scale_factor = 0.02);
ALTER TABLE stock_doc SET (autovacuum_vacuum_scale_factor = 0.02, autovacuum_vacuum_insert_scale_factor = 0.01,
    autovacuum_analyze_scale_factor = 0.02);
ALTER TABLE stock_doc_line SET (autovacuum_vacuum_scale_factor = 0.02, autovacuum_vacuum_insert_scale_factor = 0.01,
    autovacuum_analyze_scale_factor = 0.02);
ALTER TABLE stock_doc_day_store SET (autovacuum_vacuum_scale_factor = 0.02, autovacuum_vacuum_insert_scale_factor = 0.01,
    autovacuum_analyze_scale_factor = 0.02);
