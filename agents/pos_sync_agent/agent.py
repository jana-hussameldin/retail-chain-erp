#!/usr/bin/env python3
"""Retail Chain True5 sales agent.

Reads a restored copy of the True5 database (SQL Server) and mirrors its sales into the separate
retail_sales database (PostgreSQL), one day of one store at a time, proving each day before it
is committed. The design and the rules behind every query are in
docs/reference/27-true5-sales.md.

    python agent.py check run the controls on True5 and report; writes nothing
    python agent.py sync controls, then bring retail_sales up to date
    python agent.py sync --dry-run controls and the list of days that would change
    python agent.py verify re-check retail_sales on its own against True5's shift totals
    python agent.py explain time the dashboard queries on retail_sales

This first version runs on one machine: True5 restored locally, retail_sales on the local
PostgreSQL. Restoring the backup itself and posting to the server come in later steps.
"""
from __future__ import annotations

import argparse
import configparser
import contextlib
import logging
import logging.handlers
import os
import re
import sys
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

import checks  # noqa: E402
import sink  # noqa: E402
import source  # noqa: E402
from model import DAY_POS, DOC, DOC_LINE, INVOICE, LINE, PAYMENT, STORE_POS, DayDigest, DocDigest  # noqa: E402

DEFAULT_CONFIG = HERE / 'config.ini'
LOG_DIR = HERE / 'logs'
LOCK_FILE = HERE / 'agent.lock'

# Days fetched together on the second pass. Large enough to keep the number of queries down,
# small enough that a first full load never holds more than about a week of lines in memory.
DAYS_PER_FETCH = 7

# The exit code when another agent command holds the lock (EX_TEMPFAIL). Not 0: watch.ps1 marks
# the backup synced on 0, and this sync never ran -- non-zero, it tries again on its next round.
BUSY = 75

# A day and store that is no longer in True5 is deleted from the mirror. One at a time is a shift
# whose documents moved; more than seven day/store pairs at once, across the chain, is an older
# backup restored or True5 clearing its history, and deleting them would lose that history for good.
MAX_REMOVED = 7

_log = logging.getLogger('retail.true5')


# --------------------------------------------------------------------------- configuration

def load_config(path: Path):
    if not path.exists():
        raise SystemExit(f"No config at {path}.\nCopy config.example.ini to config.ini and fill it in.")
    parser = configparser.ConfigParser()
    # utf-8-sig: Notepad writes a byte-order mark, which configparser reports as
    # "File contains no section headers".
    parser.read(path, encoding='utf-8-sig')
    for section in ('source', 'target'):
        if section not in parser:
            raise SystemExit(f"{path} has no [{section}] section.")
    src, tgt = parser['source'], parser['target']
    settings = {
        'driver': src.get('driver', 'ODBC Driver 18 for SQL Server').strip(),
        'server': src.get('server', r'localhost\SQLEXPRESS').strip(),
        'database': src.get('database', '').strip(),
        'dsn': tgt.get('dsn', '').strip(),
    }
    for name in ('database', 'dsn'):
        if not settings[name]:
            raise SystemExit(f"{path}: '{name}' is required.")
    return settings


# --------------------------------------------------------------------------- the run

def _report(results):
    width = max(len(c.name) for c in results)
    for c in results:
        mark = 'PASS' if c.passed else ('FAIL' if c.hard else 'WARN')
        detail = c.error or f"{c.ok:,} of {c.total:,}"
        _log.info("  %s  %-*s  %s", mark, width, c.name, detail)
        for month, sth_id, doc_no, sto, net, against in c.documents or ():
            _log.info("        invoice %s (%s/%s) store %s: net %s, %s", doc_no, month, sth_id, sto, net, against)


def _key(shape, row):
    return row[DAY_POS[shape]], row[STORE_POS[shape]]


def read_digests(cnx, month_list, held=None):
    """First pass: every sale and return in True5, folded into one digest per day and store.

    Streams the rows and keeps only the digests, so memory does not grow with the history. `held`,
    {(month, STH_ID): None} of invoices to hold back, gets the day and store each one is sold under.
    """
    found = {}
    for tag, shape, rows in (('invoice', INVOICE, source.invoices(cnx, month_list)),
                             ('line', LINE, source.lines(cnx, month_list)),
                             ('payment', PAYMENT, source.payments(cnx, month_list))):
        count = 0
        for row in rows:
            found.setdefault(_key(shape, row), DayDigest()).add(tag, row)
            if held and tag == 'invoice' and (row[0], row[1]) in held:
                held[(row[0], row[1])] = _key(shape, row)
            count += 1
        _log.info("read %s %s rows", f'{count:,}', tag)
    return found


def _changed(source_digests, target_digests):
    changed = sorted(k for k, d in source_digests.items()
                     if target_digests.get(k) != (d.digest, d.invoices, d.lines, d.payments))
    removed = sorted(k for k in target_digests if k not in source_digests)
    return changed, removed


def _held_back(held, named):
    """What the run says of the invoices it held back, or None: each day and store kept as the mirror
    has it, and the invoices that hold it, until True5 is corrected and a later backup brings them."""
    if not held:
        return None
    parts = []
    for key in sorted({key for key in held.values() if key}):
        docs = [named[doc] for doc, at in sorted(held.items()) if at == key]
        parts.append(f"{key[0]} store {key[1]}: " + ', '.join(
            f"invoice {doc[2]} ({doc[0]}/{doc[1]}) fails {name}: net {doc[4]}, {doc[5]}" for name, doc in docs))
    unsold = [named[doc][1] for doc, at in sorted(held.items()) if not at]
    if unsold:
        parts.append('not read as a sale: ' + ', '.join(f"invoice {doc[2]} ({doc[0]}/{doc[1]})" for doc in unsold))
    return f"held back until True5 is corrected: {'; '.join(parts)}"


def removal_refused(removed, month_list, stored_months):
    """Why the days missing from this read must not be deleted without a person's yes, or None.

    A month whose tables are missing from the backup (renamed, archived, a half-made backup) makes
    every one of its days look deleted in True5."""
    gone = sorted(set(stored_months) - set(month_list))
    if gone:
        return f"month(s) {', '.join(gone)} in retail_sales but not in True5"
    if len(removed) > MAX_REMOVED:
        return f"{len(removed)} day/store no longer in True5 (more than {MAX_REMOVED})"
    return None


def snapshot_day(days, today):
    """The day the stock snapshot belongs to: the last day sold in this backup, not today -- the
    copy can be hours old. A shift dated after today (a till's clock, a typed date) is not it: it
    would hold every later snapshot on one line of the stock history, in the future."""
    return max((day for day in days if day <= today), default=today)


def write_days(cnx, pg, run_id, month_list, keys, expected):
    """Second pass: fetch the changed days again and replace them one day and store at a time."""
    days = sorted({day for day, _ in keys})
    wanted = set(keys)
    done = 0
    for start in range(0, len(days), DAYS_PER_FETCH):
        chunk = set(days[start:start + DAYS_PER_FETCH])
        grouped = {}
        for slot, shape, rows in ((0, INVOICE, source.invoices(cnx, month_list, chunk)),
                                  (1, LINE, source.lines(cnx, month_list, chunk)),
                                  (2, PAYMENT, source.payments(cnx, month_list, chunk))):
            for row in rows:
                key = _key(shape, row)
                if key in wanted:
                    grouped.setdefault(key, ([], [], []))[slot].append(row)
        for key in sorted(k for k in wanted if k[0] in chunk):
            invoices, lines, payments = grouped.get(key, ([], [], []))
            sink.replace_day(pg, run_id, key[0], key[1], invoices, lines, payments, expected[key])
            done += 1
        _log.info("written %s of %s day/store", done, len(keys))


def read_doc_digests(cnx, month_list):
    """The stock documents' first pass: one digest per day and store, as for the sales.

    A document with no date has no day to be written under; it is left out and counted, not
    allowed to fail the run after the sales were already written."""
    found = {}
    for tag, shape, rows in (('doc', DOC, source.docs(cnx, month_list)),
                             ('doc_line', DOC_LINE, source.doc_lines(cnx, month_list))):
        count = undated = 0
        for row in rows:
            key = _key(shape, row)
            if key[0] is None:
                undated += 1
                continue
            found.setdefault(key, DocDigest()).add(tag, row)
            count += 1
        _log.info("read %s %s rows", f'{count:,}', tag)
        if undated:
            _log.warning("%s %s rows have no date and were left out", undated, tag)
    return found


def _one_per_store_item(rows):
    """COM_STO_ITEMS should hold one row per store and item; the soft check reports a second one,
    and only the first is kept, so the balances can still be written."""
    kept, seen = [], set()
    for row in rows:
        if (row[0], row[1]) not in seen:
            seen.add((row[0], row[1]))
            kept.append(row)
    if len(kept) != len(rows):
        _log.warning("%s duplicate store/item rows in COM_STO_ITEMS left out", len(rows) - len(kept))
    return kept


def _changed_docs(source_digests, target_digests):
    changed = sorted(k for k, d in source_digests.items() if target_digests.get(k) != d.key())
    removed = sorted(k for k in target_digests if k not in source_digests)
    return changed, removed


def write_doc_days(cnx, pg, run_id, month_list, keys, expected):
    days = sorted({day for day, _ in keys})
    wanted = set(keys)
    done = 0
    for start in range(0, len(days), DAYS_PER_FETCH):
        chunk = set(days[start:start + DAYS_PER_FETCH])
        grouped = {}
        for slot, shape, rows in ((0, DOC, source.docs(cnx, month_list, chunk)),
                                  (1, DOC_LINE, source.doc_lines(cnx, month_list, chunk))):
            for row in rows:
                key = _key(shape, row)
                if key in wanted:
                    grouped.setdefault(key, ([], []))[slot].append(row)
        for key in sorted(k for k in wanted if k[0] in chunk):
            docs, lines = grouped.get(key, ([], []))
            sink.replace_doc_day(pg, run_id, key[0], key[1], docs, lines, expected[key])
            done += 1
    _log.info("written %s day/store of stock documents", done)


def sync_stock_side(cnx, pg, run_id, month_list, snap_day):
    """Every stock document (model.STOCK_DOC_TYPES: receipts, purchase returns, transfers and the
    adjustments); then the balances and prices as they are now, the supplier names and what each
    supplier is owed."""
    expected = read_doc_digests(cnx, month_list)
    changed, removed = _changed_docs(expected, sink.doc_digests(pg))
    _log.info("%s day/store of stock documents, %s changed, %s no longer in True5",
              len(expected), len(changed), len(removed))
    write_doc_days(cnx, pg, run_id, month_list, changed, expected)
    for day, sto in removed:
        sink.remove_doc_day(pg, day, sto)
    stock = _one_per_store_item(source.stock_items(cnx))
    sink.refresh_stock(pg, stock, snap_day)
    prices = source.item_prices(cnx)
    sink.refresh_prices(pg, prices)
    _log.info("stock: %s rows as of %s; prices: %s rows", f'{len(stock):,}', snap_day, f'{len(prices):,}')
    # Last: only the receipts' supplier names need it, and the balances and prices above must not
    # wait on it.
    sink.refresh_suppliers(pg, source.suppliers(cnx))
    # And after the names, what is owed to each supplier: read by the suppliers page alone, so a
    # surprise in COM_SUPPLIERS or brh_suppliers stops nothing written before it.
    balances = source.supplier_balances(cnx)
    sink.refresh_supplier_balances(pg, balances, source.supplier_branch_balances(cnx), snap_day)
    _log.info("supplier balances: %s rows as of %s", f'{len(balances):,}', snap_day)
    codes = source.item_codes(cnx)
    sink.refresh_item_codes(pg, codes)
    _log.info("item codes: %s rows", f'{len(codes):,}')
    return len(changed) + len(removed), len(stock), len(prices), len(balances)


def run(settings, command, dry_run=False, accept_removals=False):
    label = f"{settings['server']}/{settings['database']}"
    _log.info("=== %s start: source %s ===", command, label)
    cnx = source.connect(settings['driver'], settings['server'], settings['database'])
    month_list = source.months(cnx)
    if not month_list:
        _log.error("no STO_TRANS_HEADER_YY_MM tables in %s", label)
        return 1
    _log.info("months: %s", ', '.join(month_list))

    results = checks.run(cnx, month_list, _log)
    _report(results)
    failed = [c for c in results if c.hard and not c.passed]
    # A few invoices that fail a control on their own are held back with their day and store, and
    # everything else is written (checks.py); anything else that fails stops the run.
    held = {(doc[0], doc[1]): None for c in failed if c.holdable for doc in c.documents}
    named = {(doc[0], doc[1]): (c.name, doc) for c in failed if c.holdable for doc in c.documents}
    if command == 'sync':
        failed = [c for c in failed if not c.holdable]

    if command == 'check':
        _log.info("=== check end: %s hard control(s) failed ===", len(failed))
        return 1 if failed else 0

    pg = sink.connect(settings['dsn'])
    sink.apply_schema(pg)
    run_id = None if dry_run else sink.start_run(pg, label)
    summary = [c.as_dict() for c in results]

    if failed:
        message = 'hard control failed: ' + '; '.join(c.name for c in failed)
        _log.error("%s -- nothing written", message)
        if run_id:
            sink.finish_run(pg, run_id, 'rejected', summary, 0, 0, message)
        return 1

    try:
        started = time.monotonic()
        expected = read_digests(cnx, month_list, held)
        changed, removed = _changed(expected, sink.digests(pg))
        _log.info("%s day/store in True5, %s changed, %s no longer in True5",
                  len(expected), len(changed), len(removed))
        held_message = _held_back(held, named)
        if held_message:
            changed = [key for key in changed if key not in set(held.values())]
            _log.warning("%s", held_message)
            # The screens read the held days from here, to say which branch's day is short.
            summary = [c.as_dict(held) for c in results]
        refused = None if accept_removals else removal_refused(removed, month_list, sink.stored_months(pg))
        if refused:
            message = 'deletion refused: ' + refused
            _log.error("%s -- nothing written; once understood, `sync --accept-removals` deletes them", message)
            if run_id:
                sink.finish_run(pg, run_id, 'rejected', summary, 0, 0, message)
            return 1
        if dry_run:
            for key in changed[:20]:
                _log.info("    would write %s store %s", *key)
            _log.info("=== dry run end: nothing written ===")
            return 0

        sink.refresh_reference(pg, source.stores(cnx), source.items(cnx), source.item_classes(cnx),
                               source.cashiers(cnx), source.safes(cnx), source.shifts(cnx),
                               source.units(cnx))
        write_days(cnx, pg, run_id, month_list, changed, expected)
        for day, sto in removed:
            sink.remove_day(pg, day, sto)
        snap_day = snapshot_day((day for day, _ in expected), datetime.now().date())
        # The sales are committed by now: a failure on the stock side is reported on this run
        # but does not mark the sales as failed, and the screens show the stock's own date.
        stock_message = None
        try:
            docs, stock_rows, price_rows, supplier_rows = sync_stock_side(cnx, pg, run_id, month_list, snap_day)
        except Exception as exc:  # noqa: BLE001
            _log.error("stock side failed: %s: %s", type(exc).__name__, exc)
            docs = stock_rows = price_rows = supplier_rows = None
            stock_message = f"stock side failed: {type(exc).__name__}: {exc}"
        message = '; '.join(m for m in (held_message, stock_message) if m) or None
        sink.finish_run(pg, run_id, 'ok', summary, len(changed), len(removed), message=message,
                        docs_changed=docs, stock_rows=stock_rows, price_rows=price_rows,
                        supplier_rows=supplier_rows)
        _log.info("=== sync end: %s changed, %s removed, %s document day/store, %.0fs ===",
                  len(changed), len(removed), docs, time.monotonic() - started)
        # Non-zero so the scheduled task tries again, as for any other failure.
        return 1 if stock_message else 0
    except Exception as exc:
        _log.error("%s: %s", type(exc).__name__, exc)
        if run_id:
            sink.finish_run(pg, run_id, 'failed', summary, message=f"{type(exc).__name__}: {exc}")
        return 1


# --------------------------------------------------------------------------- explain

# The screens build their SQL inside Odoo (retail_smart_sales), which this machine does not have, so
# these are copies of each query's shape: the same tables, joins, filters and grouping, with the window
# a screen opens on. A screen query that changes shape is changed here too. The price a line was sold
# under (sql.day_price and _day_priced there): every sale line joined to its invoice and looked up, for
# each line, on item_price_item_date -- the newest price of its item and unit saved at or before the
# moment it was sold, the chain's or its store's own. The heaviest SQL the screens run, behind the
# discounts, our products and the lines drill. A line is read through own_item_rows there, which says
# which item each row really is when an approved merge shows two as one; on the mirror itself, with no
# merge views, that is simply item_id, but the shape is the screens' so the plan read here is theirs.
# The offer test (`points`) counts the tills and branches at a price within OFFER_DAYS of each day, over
# one row a day, price, cashier and branch.
_OWN_ITEM = ("(SELECT o.*, coalesce(o.orig_own, o.item_id) AS own_item_id "
             "FROM (SELECT NULL::int AS orig_item_id) unmerged CROSS JOIN LATERAL "
             "(SELECT *, orig_item_id AS orig_own FROM {table} WHERE true {where}) o)")
_PRICED = """WITH priced AS (
    SELECT l.month, l.sth_id, l.business_day, l.sto_id, l.item_id, l.unit_id, l.qty, i.cashier_id,
           l.net_value / nullif(l.qty, 0) AS paid, day_price.price AS list_price
    FROM """ + _OWN_ITEM.format(table='invoice_line', where='') + """ l
    JOIN invoice i ON i.month = l.month AND i.sth_id = l.sth_id
    LEFT JOIN LATERAL (
        SELECT p.price FROM public.item_price p
        WHERE p.item_id = l.own_item_id AND p.unit_id = l.unit_id AND p.price_date <= i.sold_at
              AND p.price IS NOT NULL AND (p.sto_id IS NULL OR p.sto_id = 0 OR p.sto_id = l.sto_id)
        ORDER BY p.price_date DESC, p.cip_id DESC LIMIT 1) day_price ON true
    WHERE l.business_day BETWEEN %(a)s AND %(b)s AND l.doc_type = 51 AND l.qty > 0 {items})
"""
# Under the price of its day: by 0.5 a unit, or 2% of a cheap item's price (sql.below_price).
_BELOW = "paid < list_price - least(0.5, list_price * 0.02)"
_POINTS = """,
under AS MATERIALIZED (
    SELECT DISTINCT item_id, unit_id, business_day, round(paid, 2) AS paid_at, cashier_id, sto_id
    FROM priced WHERE """ + _BELOW + """),
points AS (
    SELECT a.item_id, a.unit_id, a.business_day, a.paid_at,
           count(DISTINCT b.cashier_id) >= 3 OR count(DISTINCT b.sto_id) >= 2 AS offer
    FROM (SELECT DISTINCT item_id, unit_id, business_day, paid_at FROM under) a
    JOIN under b ON b.item_id = a.item_id AND b.unit_id = a.unit_id AND b.paid_at = a.paid_at
         AND b.business_day BETWEEN a.business_day - 6 AND a.business_day + 6
    GROUP BY 1, 2, 3, 4)
"""

_SCREEN_QUERIES = (
    ('sales per branch, 30 days',
     "SELECT sto_id, sum(net_sales) FROM sales_day_store WHERE business_day BETWEEN %(a)s AND %(b)s "
     "GROUP BY sto_id"),
    ('sales by hour, 30 days',
     "SELECT hour, sum(sales_value) FROM sales_day_hour WHERE business_day BETWEEN %(a)s AND %(b)s "
     "GROUP BY hour"),
    ('top 20 items, 30 days',
     "SELECT item_id, sum(sales_value) v FROM sales_day_item WHERE business_day BETWEEN %(a)s AND %(b)s "
     "GROUP BY item_id ORDER BY v DESC LIMIT 20"),
    ('sales by department, 30 days',
     "SELECT i.dept_id, sum(s.sales_value - s.return_value) FROM sales_day_item s "
     "JOIN item i ON i.item_id = s.item_id WHERE s.business_day BETWEEN %(a)s AND %(b)s GROUP BY i.dept_id"),
    ('one branch-day, its invoices',
     "SELECT month, sth_id, sold_at, net_value FROM invoice WHERE business_day = %(b)s AND sto_id = %(s)s "
     "AND doc_type = 51"),
    ('returns per cashier, 30 days',
     "SELECT cashier_id, count(*) FILTER (WHERE doc_type = 17), sum(net_value) FILTER (WHERE doc_type = 17) "
     "FROM invoice WHERE business_day BETWEEN %(a)s AND %(b)s GROUP BY cashier_id"),
    ('one branch-day, pieces/kilos/boxes/cartons',
     "SELECT u.name, s.sold_qty, s.sales_value FROM sales_day_unit s JOIN unit u USING (unit_id) "
     "WHERE s.business_day = %(b)s AND s.sto_id = %(s)s"),
    ('receipts per branch, 30 days',
     "SELECT sto_id, doc_type, sum(docs), sum(entered_same_day), sum(net_value) FROM stock_doc_day_store "
     "WHERE doc_day BETWEEN %(a)s AND %(b)s GROUP BY 1, 2"),
    ('stagnant 30/60/90 per branch',
     "SELECT sto_id, CASE WHEN last_sale_at IS NULL THEN 'never' "
     "WHEN last_sale_at < CAST(%(b)s AS date) - 90 THEN '90' WHEN last_sale_at < CAST(%(b)s AS date) - 60 "
     "THEN '60' WHEN last_sale_at < CAST(%(b)s AS date) - 30 THEN '30' ELSE 'active' END, "
     "count(*), sum(balance * coalesce(avg_cost, 0)) FROM stock_item WHERE balance > 0 GROUP BY 1, 2"),
    ('one item, its price today',
     "SELECT DISTINCT ON (unit_id) unit_id, price, price_date FROM item_price "
     "WHERE item_id = %(i)s AND (sto_id IS NULL OR sto_id = 0) "
     "ORDER BY unit_id, price_date DESC NULLS LAST, cip_id DESC"),
    ('one item, its lines over 30 days',
     "SELECT business_day, sto_id, sum(qty), sum(net_value) FROM invoice_line "
     "WHERE item_id = %(i)s AND business_day BETWEEN %(a)s AND %(b)s GROUP BY 1, 2"),
    ('discounts: price points, 30 days',
     _PRICED.format(items='') + _POINTS + "SELECT item_id, unit_id, paid_at, count(*), bool_or(offer) "
     "FROM points GROUP BY 1, 2, 3 ORDER BY 4 DESC LIMIT 60"),
    ('lines drill: one item under its price',
     _PRICED.format(items='AND l.item_id = %(i)s') + "SELECT count(*), coalesce(sum((list_price - paid) * qty), 0) "
     "FROM priced WHERE " + _BELOW),
    ('margin drill: one department by item',
     "SELECT l.item_id, sum(l.net_value - coalesce(l.tax_value, 0) - coalesce(l.head_tax, 0)), "
     "sum(l.qty * coalesce(l.cost, 0)), count(*) FILTER (WHERE coalesce(l.cost, 0) <= 0 OR l.cost > l.price) "
     "FROM invoice_line l JOIN item i ON i.item_id = l.item_id "
     "WHERE i.dept_id = (SELECT dept_id FROM item WHERE item_id = %(i)s) "
     "AND l.business_day BETWEEN %(a)s AND %(b)s AND l.doc_type = 51 GROUP BY 1 ORDER BY 2 DESC"),
    ('invoices per department, 30 days',
     "SELECT i.dept_id, count(DISTINCT (l.month, l.sth_id)), sum(l.net_value) FROM invoice_line l "
     "JOIN item i ON i.item_id = l.item_id WHERE l.business_day BETWEEN %(a)s AND %(b)s AND l.doc_type = 51 "
     "GROUP BY 1 ORDER BY 2 DESC LIMIT 20"),
    ('runs out within 3 days, 14 days speed',
     "WITH sold AS (SELECT sto_id, item_id, sum(CASE WHEN doc_type = 17 THEN -1 ELSE 1 END * qty "
     "* coalesce(unit_factor, 1)) / 14.0 AS per_day FROM invoice_line "
     "WHERE business_day BETWEEN %(w)s AND %(b)s AND doc_type IN (51, 17) GROUP BY 1, 2) "
     "SELECT s.sto_id, s.item_id, s.per_day, st.balance FROM sold s "
     "LEFT JOIN stock_item st ON st.sto_id = s.sto_id AND st.item_id = s.item_id "
     "WHERE s.per_day > 0 AND greatest(coalesce(st.balance, 0), 0) / s.per_day <= 3 "
     "ORDER BY greatest(coalesce(st.balance, 0), 0) / s.per_day LIMIT 300"),
    ('bought together, 30 days',
     "WITH top AS (SELECT item_id, count(DISTINCT (month, sth_id)) AS n FROM invoice_line "
     "WHERE business_day BETWEEN %(a)s AND %(b)s AND doc_type = 51 GROUP BY 1 ORDER BY 2 DESC LIMIT 40), "
     "l AS (SELECT DISTINCT month, sth_id, item_id FROM invoice_line WHERE business_day BETWEEN %(a)s AND %(b)s "
     "AND doc_type = 51 AND item_id IN (SELECT item_id FROM top)) "
     "SELECT a.item_id, b.item_id, count(*) FROM l a JOIN l b ON a.month = b.month AND a.sth_id = b.sth_id "
     "AND a.item_id < b.item_id GROUP BY 1, 2 ORDER BY 3 DESC LIMIT 30"),
)
_MOVEMENTS = {'invoice', 'invoice_line', 'payment'}

# A CTE read again for every row of another table is how the price spans once took a one-month
# drill past the screens' 20 s statement timeout (docs/reference/28). On a small mirror it is still
# fast, so it is caught by its shape, not its time.
MAX_CTE_LOOPS = 1000


def _nodes(plan):
    yield plan
    for child in plan.get('Plans', []):
        yield from _nodes(child)


def _cte_loops(plan):
    return max((n.get('Actual Loops', 0) for n in _nodes(plan) if n['Node Type'] == 'CTE Scan'), default=0)


def explain(settings):
    pg = sink.connect(settings['dsn'])
    pg.autocommit = True
    cur = pg.cursor()
    # Fresh statistics and visibility map, as after any real load, so the planner can choose
    # index-only scans the way it will in production.
    cur.execute("VACUUM ANALYZE")
    cur.execute("SELECT max(business_day) FROM sales_day_store")
    last = cur.fetchone()[0]
    if not last:
        _log.error("retail_sales is empty -- run sync first")
        return 1
    cur.execute("SELECT sto_id FROM sales_day_store WHERE business_day = %s "
                "ORDER BY net_sales DESC LIMIT 1", (last,))
    sto = cur.fetchone()[0]
    cur.execute("SELECT item_id FROM sales_day_item GROUP BY item_id ORDER BY sum(sales_value) DESC LIMIT 1")
    item = cur.fetchone()[0]
    params = {'a': last - timedelta(days=29), 'b': last, 's': sto, 'i': item, 'w': last - timedelta(days=13)}

    slow = 0
    for name, sql in _SCREEN_QUERIES:
        names = re.findall(r'%\((\w+)\)s', sql)
        cur.execute("EXPLAIN (ANALYZE, BUFFERS, FORMAT JSON) " + re.sub(r'%\(\w+\)s', '%s', sql),
                    tuple(params[n] for n in names))
        plan = cur.fetchone()[0][0]
        ms = plan['Execution Time']
        seq = sorted({n.get('Relation Name') for n in _nodes(plan['Plan'])
                      if n['Node Type'] == 'Seq Scan' and n.get('Relation Name') in _MOVEMENTS})
        loops = _cte_loops(plan['Plan'])
        ok = ms < 1000 and loops <= MAX_CTE_LOOPS
        slow += not ok
        _log.info("  %s  %-38s %8.1f ms%s%s", 'PASS' if ok else 'SLOW', name, ms,
                  f"   seq scan on {', '.join(seq)}" if seq else '',
                  f"   a CTE read {loops:,} times" if loops > MAX_CTE_LOOPS else '')
    _log.info("=== explain end: %s query(ies) over one second or reading a CTE row by row ===", slow)
    return 1 if slow else 0


# --------------------------------------------------------------------------- verify

def verify(settings):
    """Check retail_sales on its own, against True5's figures it carries with it.

    Independent of the run that wrote it: every closed shift's total as True5 recorded it must
    equal the sales minus returns now stored against that shift, and every summary must add up to
    the movements.
    """
    pg = sink.connect(settings['dsn'])
    rows = (
        ('closed shift = True5 total',
         "SELECT count(*), count(*) FILTER (WHERE abs(s.true5_total - coalesce(x.v, 0)) < 0.005) "
         "FROM shift s LEFT JOIN (SELECT ps_id, sum(CASE WHEN doc_type = 51 THEN net_value "
         "ELSE -net_value END) AS v FROM invoice GROUP BY ps_id) x ON x.ps_id = s.ps_id "
         "WHERE coalesce(s.status, 0) <> 2 AND s.business_day >= (SELECT min(business_day) FROM invoice)"),
        ('day/store summary = invoices',
         "SELECT count(*), count(*) FILTER (WHERE d.net_sales = coalesce(x.v, 0)) FROM sales_day_store d "
         "LEFT JOIN (SELECT business_day, sto_id, sum(CASE WHEN doc_type = 51 THEN net_value "
         "ELSE -net_value END) AS v FROM invoice GROUP BY 1, 2) x USING (business_day, sto_id)"),
        ('day/store has a digest',
         "SELECT count(*), count(g.digest) FROM sales_day_store d "
         "LEFT JOIN day_digest g USING (business_day, sto_id)"),
        ('document summary = documents',
         "SELECT count(*), count(*) FILTER (WHERE s.net_value = coalesce(x.v, 0)) FROM stock_doc_day_store s "
         "LEFT JOIN (SELECT doc_day, sto_id, doc_type, sum(net_value) AS v FROM stock_doc GROUP BY 1, 2, 3) x "
         "USING (doc_day, sto_id, doc_type)"),
        # Rounded as the column rounds it: a kilo balance times a seven-place cost has more places
        # than stock_value (numeric(19,7)) keeps.
        ('stock history = stock now (last day)',
         "SELECT count(*), count(*) FILTER (WHERE h.stock_value = round(coalesce(x.v, 0), 7)) FROM stock_day_store h "
         "LEFT JOIN (SELECT sto_id, sum(balance * coalesce(avg_cost, 0)) FILTER (WHERE balance > 0) AS v "
         "FROM stock_item GROUP BY sto_id) x USING (sto_id) "
         "WHERE h.snap_day = (SELECT max(snap_day) FROM stock_day_store)"),
        ('supplier history = balances now',
         "SELECT count(*), count(*) FILTER (WHERE h.start_balance = coalesce(x.s, 0) AND h.debit = coalesce(x.d, 0) "
         "AND h.credit = coalesce(x.c, 0)) FROM supplier_balance_day h "
         "LEFT JOIN (SELECT supp_id, sum(start_balance) AS s, sum(debit) AS d, sum(credit) AS c "
         "FROM supplier_balance GROUP BY supp_id) x USING (supp_id) "
         "WHERE h.snap_day = (SELECT max(snap_day) FROM supplier_balance_day)"),
    )
    failed = 0
    cur = pg.cursor()
    for name, sql in rows:
        cur.execute(sql)
        total, ok = cur.fetchone()
        failed += ok != total
        _log.info("  %s  %-30s %s of %s", 'PASS' if ok == total else 'FAIL', name,
                  f'{ok:,}', f'{total:,}')
    cur.execute("SELECT run_id, status, finished_at, days_changed FROM sync_run ORDER BY run_id DESC LIMIT 1")
    _log.info("last run: %s", cur.fetchone())
    _log.info("=== verify end: %s failed ===", failed)
    return 1 if failed else 0


# --------------------------------------------------------------------------- entry point

@contextlib.contextmanager
def single_instance():
    """Refuse to run while another copy is running -- two copies would replace the same days.

    An OS lock on an open handle rather than a marker file: the OS releases it when the process
    ends, even on a crash or a power cut, where a marker file would block every later run.
    """
    handle = open(LOCK_FILE, 'a+b')
    try:
        if os.name == 'nt':
            import msvcrt
            # msvcrt locks from the current position, and append mode opens at the end, whose
            # length changes with the pid the last run wrote: every copy must lock the same byte.
            handle.seek(0)
            try:
                msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
            except OSError:
                yield False
                return
        else:
            import fcntl
            try:
                fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except OSError:
                yield False
                return
        handle.seek(0)
        handle.truncate()
        handle.write(f"{os.getpid()} {datetime.now(timezone.utc).isoformat()}".encode())
        handle.flush()
        try:
            yield True
        finally:
            if os.name == 'nt':
                import msvcrt
                handle.seek(0)
                with contextlib.suppress(OSError):
                    msvcrt.locking(handle.fileno(), msvcrt.LK_UNLCK, 1)
    finally:
        handle.close()


def setup_logging(verbose=False):
    LOG_DIR.mkdir(parents=True, exist_ok=True)
    _log.setLevel(logging.DEBUG if verbose else logging.INFO)
    fmt = logging.Formatter('%(asctime)s  %(levelname)-7s  %(message)s', '%Y-%m-%d %H:%M:%S')
    rotating = logging.handlers.RotatingFileHandler(
        LOG_DIR / 'agent.log', maxBytes=2_000_000, backupCount=10, encoding='utf-8')
    rotating.setFormatter(fmt)
    _log.addHandler(rotating)
    console = logging.StreamHandler(sys.stdout)
    console.setFormatter(fmt)
    _log.addHandler(console)


def main(argv=None):
    parser = argparse.ArgumentParser(description="Mirror True5 sales into retail_sales.")
    parser.add_argument('command', choices=('check', 'sync', 'verify', 'explain'))
    parser.add_argument('--config', type=Path, default=DEFAULT_CONFIG)
    parser.add_argument('--dry-run', action='store_true',
                        help="sync: run the controls and list the changed days, write nothing")
    parser.add_argument('--accept-removals', action='store_true',
                        help="sync: delete the days no longer in True5 even when they are many or "
                             "a whole month")
    parser.add_argument('--verbose', action='store_true')
    args = parser.parse_args(argv)

    setup_logging(args.verbose)
    settings = load_config(args.config)
    with single_instance() as acquired:
        if not acquired:
            _log.info("another run is already in progress; leaving it to finish")
            return BUSY
        if args.command == 'explain':
            return explain(settings)
        if args.command == 'verify':
            return verify(settings)
        return run(settings, args.command, dry_run=args.dry_run, accept_removals=args.accept_removals)


if __name__ == '__main__':
    sys.exit(main())
