"""Writing retail_sales on PostgreSQL.

One day of one store is the unit of change. It is replaced whole inside one transaction -- the old
rows deleted, the new ones inserted, the summaries rebuilt from them -- and committed only if the
digest of what is now in the database equals the digest of what was read from True5, and the
summaries add up to the movements. Anything else rolls the day back and fails the run.

The driver is pg8000, which is pure Python. psycopg2 ships a compiled DLL, and on the first machine
this ran on Windows Application Control refused to load it ("An Application Control policy has
blocked this file") -- a branch server locked down the same way would stop the agent dead, and
asking for the policy to be lifted is not ours to ask.
"""
from __future__ import annotations

import contextlib
import json
import re
from pathlib import Path

from model import (DOC, DOC_LINE, INVOICE, ITEM_CODE, LINE, PAYMENT, PRICE, RETURN, SALE, SHIFT,
                   STOCK, SUPPLIER_BALANCE, SUPPLIER_BRANCH_BALANCE, DayDigest, DocDigest, columns)

SCHEMA = Path(__file__).resolve().parent / 'schema.sql'

# Rows per INSERT. pg8000 has no execute_values, and one statement per row would make the first
# load of ~630k lines crawl; 16 columns x 500 rows stays well under PostgreSQL's parameter limit.
INSERT_ROWS = 500


class Mismatch(Exception):
    """What landed in PostgreSQL is not what was read from True5."""


# --------------------------------------------------------------------------- connection

def _parse_dsn(dsn):
    """libpq-style 'host=... port=... dbname=... user=... password=...' to pg8000 arguments.

    Kept in libpq form so config.ini reads the same as every other PostgreSQL connection string.
    """
    pairs = dict(part.split('=', 1) for part in dsn.split())
    kwargs = {'user': pairs.get('user') or None, 'database': pairs.get('dbname', 'postgres')}
    if pairs.get('password'):
        kwargs['password'] = pairs['password']
    port = int(pairs.get('port', 5432))
    host = pairs.get('host', 'localhost')
    if host.startswith('/'):
        kwargs['unix_sock'] = f'{host}/.s.PGSQL.{port}'
    else:
        kwargs['host'], kwargs['port'] = host, port
    return kwargs


def _open(kwargs):
    """Try every address the host name resolves to, the way libpq does.

    pg8000 takes only the first. On the first Windows machine 'localhost' resolved to ::1 first,
    something else was listening there, and every connection was reset before PostgreSQL -- on
    127.0.0.1 -- was ever asked, while Odoo (libpq) moved on to the next address and worked.
    """
    import socket

    import pg8000.dbapi
    if 'unix_sock' in kwargs:
        return pg8000.dbapi.connect(**kwargs)
    addresses = []
    for *_, sockaddr in socket.getaddrinfo(kwargs['host'], kwargs['port'], type=socket.SOCK_STREAM):
        if sockaddr[0] not in addresses:
            addresses.append(sockaddr[0])
    last = None
    for address in addresses:
        try:
            return pg8000.dbapi.connect(**{**kwargs, 'host': address})
        except pg8000.dbapi.InterfaceError as exc:   # nothing usable at that address
            last = exc
    raise last


def connect(dsn):
    """Connect, creating the database on first use so a new machine needs no manual setup."""
    import pg8000.dbapi
    kwargs = _parse_dsn(dsn)
    try:
        return _open(kwargs)
    except pg8000.dbapi.DatabaseError as exc:
        # 3D000 = invalid_catalog_name: the database itself is missing, nothing else.
        if '3D000' not in str(exc):
            raise
    name = kwargs['database']
    admin = _open({**kwargs, 'database': 'postgres'})
    admin.autocommit = True
    admin.cursor().execute(f'CREATE DATABASE "{name}"')
    admin.close()
    return _open(kwargs)


@contextlib.contextmanager
def transaction(cnx):
    cur = cnx.cursor()
    try:
        yield cur
        cnx.commit()
    except BaseException:
        cnx.rollback()
        raise


def apply_schema(cnx):
    # pg8000 runs one statement per execute, so the file is split -- after the comments are
    # dropped, because some of them contain semicolons.
    text = re.sub(r'--[^\n]*', '', SCHEMA.read_text(encoding='utf-8'))
    with transaction(cnx) as cur:
        for statement in text.split(';'):
            if statement.strip():
                cur.execute(statement)


def _insert(cur, table, cols, rows, suffix=''):
    one = '(' + ', '.join(['%s'] * len(cols)) + ')'
    for start in range(0, len(rows), INSERT_ROWS):
        chunk = rows[start:start + INSERT_ROWS]
        cur.execute(f"INSERT INTO {table} ({', '.join(cols)}) VALUES "
                    + ', '.join([one] * len(chunk)) + suffix,
                    [value for row in chunk for value in row])


# --------------------------------------------------------------------------- runs

def start_run(cnx, source):
    with transaction(cnx) as cur:
        cur.execute("INSERT INTO sync_run (source) VALUES (%s) RETURNING run_id", (source,))
        return cur.fetchone()[0]


def finish_run(cnx, run_id, status, checks=None, changed=None, deleted=None, message=None,
               docs_changed=None, stock_rows=None, price_rows=None, supplier_rows=None):
    cnx.rollback()  # a failed day leaves the transaction aborted
    with transaction(cnx) as cur:
        cur.execute(
            "UPDATE sync_run SET finished_at = now(), status = %s, checks = CAST(%s AS jsonb), "
            "days_changed = %s, days_deleted = %s, message = %s, docs_changed = %s, stock_rows = %s, "
            "price_rows = %s, supplier_rows = %s WHERE run_id = %s",
            (status, json.dumps(checks) if checks is not None else None, changed, deleted,
             message, docs_changed, stock_rows, price_rows, supplier_rows, run_id))


def digests(cnx):
    cur = cnx.cursor()
    cur.execute("SELECT business_day, sto_id, digest, invoices, lines, payments FROM day_digest")
    found = {(d, s): (dg, i, l, p) for d, s, dg, i, l, p in cur.fetchall()}
    cnx.commit()
    return found


def stored_months(cnx):
    """The True5 month tables the mirror holds sales from."""
    cur = cnx.cursor()
    cur.execute("SELECT DISTINCT month FROM invoice")
    found = sorted(row[0] for row in cur.fetchall())
    cnx.commit()
    return found


# --------------------------------------------------------------------------- reference

def _upsert(cur, table, cols, keys, rows, keep=()):
    """Insert or update, leaving the hand-set columns in `keep` alone."""
    if not rows:
        return
    updates = ', '.join(f'{c} = EXCLUDED.{c}' for c in cols if c not in keys and c not in keep)
    _insert(cur, table, cols, rows,
            f" ON CONFLICT ({', '.join(keys)}) DO UPDATE SET {updates}")


def refresh_reference(cnx, stores, items, item_classes, cashiers, safes, shifts, units=()):
    """Names and classifications change in True5 and are taken as they are now. Rows are never
    deleted: a sale line keeps pointing at its item even after True5 retires it."""
    with transaction(cnx) as cur:
        _upsert(cur, 'store', ['sto_id', 'name', 'branch_id'], ['sto_id'], stores)
        _upsert(cur, 'item', ['item_id', 'name', 'sector_id', 'dept_id', 'category_id',
                              'supplier_id', 'tax_id', 'status', 'deleted'], ['item_id'], items)
        _upsert(cur, 'item_class', ['level', 'class_id', 'code', 'name'], ['level', 'class_id'],
                item_classes)
        _upsert(cur, 'unit', ['unit_id', 'name'], ['unit_id'], list(units))
        _upsert(cur, 'cashier', ['user_id', 'name'], ['user_id'], cashiers)
        _upsert(cur, 'safe', ['safe_id', 'name', 'safe_type'], ['safe_id'], safes)
        _upsert(cur, 'shift', columns(SHIFT), ['ps_id'], shifts)


def refresh_suppliers(cnx, suppliers):
    """Supplier names, which only the receipts screens use. Apart from the reference above, which
    the sales need: a surprise in True5's supplier table belongs to the stock side and must not stop
    the sales."""
    with transaction(cnx) as cur:
        _upsert(cur, 'supplier', ['supp_id', 'name', 'status'], ['supp_id'], list(suppliers))


# --------------------------------------------------------------------------- one day

_FACT_TABLES = ('invoice', 'invoice_line', 'payment',
                'sales_day_store', 'sales_day_hour', 'sales_day_item', 'sales_day_unit')

# Each statement takes (day, store) for every %s pair, in order.
_SUMMARIES = (
    f"""INSERT INTO sales_day_store
        SELECT i.business_day, i.sto_id,
               count(*) FILTER (WHERE doc_type = {SALE}),
               count(*) FILTER (WHERE doc_type = {SALE} AND status = 99),
               count(*) FILTER (WHERE doc_type = {RETURN}),
               coalesce(sum(net_value) FILTER (WHERE doc_type = {SALE}), 0),
               coalesce(sum(net_value) FILTER (WHERE doc_type = {RETURN}), 0),
               coalesce(sum(net_value) FILTER (WHERE doc_type = {SALE}), 0)
                 - coalesce(sum(net_value) FILTER (WHERE doc_type = {RETURN}), 0),
               max(p.cash), max(p.card), max(p.other)
        FROM invoice i,
             (SELECT coalesce(sum(value) FILTER (WHERE pay_type = 0), 0) AS cash,
                     coalesce(sum(value) FILTER (WHERE pay_type = 1), 0) AS card,
                     coalesce(sum(value) FILTER (WHERE pay_type IS DISTINCT FROM 0
                                                   AND pay_type IS DISTINCT FROM 1), 0) AS other
              FROM payment WHERE business_day = %s AND sto_id = %s) p
        WHERE i.business_day = %s AND i.sto_id = %s
        GROUP BY i.business_day, i.sto_id""",
    f"""INSERT INTO sales_day_hour
        SELECT business_day, sto_id, extract(hour FROM sold_at)::smallint,
               count(*) FILTER (WHERE doc_type = {SALE}),
               coalesce(sum(net_value) FILTER (WHERE doc_type = {SALE}), 0),
               coalesce(sum(net_value) FILTER (WHERE doc_type = {RETURN}), 0)
        FROM invoice WHERE business_day = %s AND sto_id = %s
        GROUP BY 1, 2, 3""",
    f"""INSERT INTO sales_day_item
        SELECT business_day, sto_id, item_id, unit_id,
               coalesce(sum(qty) FILTER (WHERE doc_type = {SALE}), 0),
               coalesce(sum(net_value) FILTER (WHERE doc_type = {SALE}), 0),
               coalesce(sum(qty) FILTER (WHERE doc_type = {RETURN}), 0),
               coalesce(sum(net_value) FILTER (WHERE doc_type = {RETURN}), 0)
        FROM invoice_line WHERE business_day = %s AND sto_id = %s
        GROUP BY 1, 2, 3, 4""",
    f"""INSERT INTO sales_day_unit
        SELECT business_day, sto_id, unit_id,
               count(*) FILTER (WHERE doc_type = {SALE}),
               coalesce(sum(qty) FILTER (WHERE doc_type = {SALE}), 0),
               coalesce(sum(net_value) FILTER (WHERE doc_type = {SALE}), 0),
               coalesce(sum(qty) FILTER (WHERE doc_type = {RETURN}), 0),
               coalesce(sum(net_value) FILTER (WHERE doc_type = {RETURN}), 0)
        FROM invoice_line WHERE business_day = %s AND sto_id = %s
        GROUP BY 1, 2, 3""",
)

# Each summary against the movements it was built from. Exact: same rows, same arithmetic.
_SUMMARY_CHECK = f"""
SELECT
  (SELECT coalesce(sum(net_value) FILTER (WHERE doc_type = {SALE}), 0) FROM invoice
     WHERE business_day = %s AND sto_id = %s),
  (SELECT coalesce(sum(sales_value), 0) FROM sales_day_store WHERE business_day = %s AND sto_id = %s),
  (SELECT coalesce(sum(sales_value), 0) FROM sales_day_hour  WHERE business_day = %s AND sto_id = %s),
  (SELECT coalesce(sum(net_value) FILTER (WHERE doc_type = {SALE}), 0) FROM invoice_line
     WHERE business_day = %s AND sto_id = %s),
  (SELECT coalesce(sum(sales_value), 0) FROM sales_day_item  WHERE business_day = %s AND sto_id = %s),
  (SELECT coalesce(sum(sales_value), 0) FROM sales_day_unit  WHERE business_day = %s AND sto_id = %s),
  (SELECT coalesce(sum(qty) FILTER (WHERE doc_type = {SALE}), 0) FROM invoice_line
     WHERE business_day = %s AND sto_id = %s),
  (SELECT coalesce(sum(sold_qty), 0) FROM sales_day_unit WHERE business_day = %s AND sto_id = %s),
  (SELECT coalesce(sum(value), 0) FROM payment WHERE business_day = %s AND sto_id = %s),
  (SELECT coalesce(sum(cash_value + card_value + other_value), 0) FROM sales_day_store
     WHERE business_day = %s AND sto_id = %s)
"""


def _delete_day(cur, day, sto):
    for table in _FACT_TABLES + ('day_digest',):
        cur.execute(f"DELETE FROM {table} WHERE business_day = %s AND sto_id = %s", (day, sto))  # nosec B608 # names from constant tuples; values are params


# Cast to the column's own type: compared as text, month (char(5)) cannot use the primary key and
# every replaced day read the whole table.
_DELETE_KEYS = ("DELETE FROM {table} WHERE (month, sth_id) IN "
                "(SELECT * FROM unnest(CAST(%s AS char(5)[]), CAST(%s AS bigint[])))")


def _delete_keys(cur, tables, *row_lists):
    """Delete the documents these rows belong to from wherever they are filed now.

    A document whose day (or store) changed in True5 still sits under its old one, which is written
    later in the same run, or removed only after every write: inserting it under the new day would
    clash on its key. The old day's digest no longer matches once the document leaves it, so that
    day is rewritten or removed in the same run, or by the next one if this run stops first."""
    keys = sorted({(row[0], row[1]) for rows in row_lists for row in rows})
    if not keys:
        return
    months, ids = [k[0] for k in keys], [k[1] for k in keys]
    for table in tables:
        cur.execute(_DELETE_KEYS.format(table=table), (months, ids))


def _read_back(cur, day, sto):
    found = DayDigest()
    for tag, shape, table in (('invoice', INVOICE, 'invoice'), ('line', LINE, 'invoice_line'),
                              ('payment', PAYMENT, 'payment')):
        cur.execute(f"SELECT {', '.join(columns(shape))} FROM {table} "
                    f"WHERE business_day = %s AND sto_id = %s", (day, sto))  # nosec B608 # names from constant tuples; values are params
        for row in cur.fetchall():
            found.add(tag, tuple(row))
    return found


def replace_day(cnx, run_id, day, sto, invoices, lines, payments, expected):
    with transaction(cnx) as cur:
        _delete_day(cur, day, sto)
        _delete_keys(cur, ('invoice_line', 'payment', 'invoice'), invoices, lines, payments)
        for table, shape, rows in (('invoice', INVOICE, invoices), ('invoice_line', LINE, lines),
                                   ('payment', PAYMENT, payments)):
            _insert(cur, table, columns(shape), rows)
        for sql in _SUMMARIES:
            cur.execute(sql, (day, sto) * (sql.count('%s') // 2))

        cur.execute(_SUMMARY_CHECK, (day, sto) * 10)
        inv, store, hour, line, item, unit, qty, unit_qty, paid, store_paid = cur.fetchone()
        if not (inv == store == hour and line == item == unit and qty == unit_qty
                and paid == store_paid):
            raise Mismatch(f"{day} store {sto}: summaries do not add up to the movements "
                           f"(invoices {inv}, store {store}, hours {hour}; lines {line}, "
                           f"items {item}, units {unit}; quantity {qty}, by unit {unit_qty}; "
                           f"payments {paid}, store {store_paid})")

        found = _read_back(cur, day, sto)
        if not found.same_as(expected):
            raise Mismatch(f"{day} store {sto}: written {found} is not read {expected}")

        cur.execute("INSERT INTO day_digest (business_day, sto_id, invoices, lines, payments, "
                    "digest, run_id) VALUES (%s, %s, %s, %s, %s, %s, %s)",
                    (day, sto, found.invoices, found.lines, found.payments, found.digest, run_id))


def remove_day(cnx, day, sto):
    """A day that no longer exists in True5 -- its documents moved or were deleted there."""
    with transaction(cnx) as cur:
        _delete_day(cur, day, sto)


# --------------------------------------------------------------------------- stock documents

def doc_digests(cnx):
    cur = cnx.cursor()
    cur.execute("SELECT doc_day, sto_id, digest, docs, lines FROM doc_digest")
    found = {(d, s): (dg, n, l) for d, s, dg, n, l in cur.fetchall()}
    cnx.commit()
    return found


_DOC_SUMMARY = """
INSERT INTO stock_doc_day_store
SELECT d.doc_day, d.sto_id, d.doc_type, count(*),
       count(*) FILTER (WHERE d.entered_at::date = d.doc_day),
       coalesce(max(l.n), 0),
       coalesce(sum(d.net_value), 0)
FROM stock_doc d
LEFT JOIN (SELECT doc_type, count(*) AS n FROM stock_doc_line
           WHERE doc_day = %s AND sto_id = %s GROUP BY doc_type) l ON l.doc_type = d.doc_type
WHERE d.doc_day = %s AND d.sto_id = %s
GROUP BY d.doc_day, d.sto_id, d.doc_type
"""

_DOC_SUMMARY_CHECK = """
SELECT (SELECT coalesce(sum(net_value), 0) FROM stock_doc WHERE doc_day = %s AND sto_id = %s),
       (SELECT coalesce(sum(net_value), 0) FROM stock_doc_day_store WHERE doc_day = %s AND sto_id = %s),
       (SELECT count(*) FROM stock_doc_line WHERE doc_day = %s AND sto_id = %s),
       (SELECT coalesce(sum(lines), 0) FROM stock_doc_day_store WHERE doc_day = %s AND sto_id = %s)
"""


def _delete_doc_day(cur, day, sto):
    for table in ('stock_doc', 'stock_doc_line', 'stock_doc_day_store', 'doc_digest'):
        cur.execute(f"DELETE FROM {table} WHERE doc_day = %s AND sto_id = %s", (day, sto))  # nosec B608 # names from constant tuples; values are params


def replace_doc_day(cnx, run_id, day, sto, docs, lines, expected):
    """The stock documents of one day in one store, replaced whole and proven like a sales day."""
    with transaction(cnx) as cur:
        _delete_doc_day(cur, day, sto)
        # The date on a document is typed by hand in True5 and can be moved to an earlier day.
        _delete_keys(cur, ('stock_doc_line', 'stock_doc'), docs)
        _insert(cur, 'stock_doc', columns(DOC), docs)
        _insert(cur, 'stock_doc_line', columns(DOC_LINE), lines)
        cur.execute(_DOC_SUMMARY, (day, sto, day, sto))
        cur.execute(_DOC_SUMMARY_CHECK, (day, sto) * 4)
        value, summary_value, line_count, summary_lines = cur.fetchone()
        if value != summary_value or line_count != summary_lines:
            raise Mismatch(f"{day} store {sto}: document summary does not add up "
                           f"(value {value} / {summary_value}, lines {line_count} / {summary_lines})")
        found = DocDigest()
        for tag, shape, table in (('doc', DOC, 'stock_doc'), ('doc_line', DOC_LINE, 'stock_doc_line')):
            cur.execute(f"SELECT {', '.join(columns(shape))} FROM {table} WHERE doc_day = %s AND sto_id = %s",  # nosec B608 # names from constant tuples; values are params
                        (day, sto))
            for row in cur.fetchall():
                found.add(tag, tuple(row))
        if not found.same_as(expected):
            raise Mismatch(f"{day} store {sto}: written documents {found} are not read {expected}")
        cur.execute("INSERT INTO doc_digest (doc_day, sto_id, docs, lines, digest, run_id) "
                    "VALUES (%s, %s, %s, %s, %s, %s)", (day, sto, found.docs, found.lines, found.digest, run_id))


def remove_doc_day(cnx, day, sto):
    with transaction(cnx) as cur:
        _delete_doc_day(cur, day, sto)


# --------------------------------------------------------------------------- stock and prices now

def _replace_table(cur, table, shape, rows):
    cur.execute(f"DELETE FROM {table}")  # nosec B608 # names from constant tuples; values are params
    _insert(cur, table, columns(shape), rows)
    cur.execute(f"SELECT count(*) FROM {table}")  # nosec B608 # names from constant tuples; values are params
    if cur.fetchone()[0] != len(rows):
        raise Mismatch(f"{table}: {len(rows)} rows read, a different number written")


# The stock history's line for one backup day. The value below zero is kept positive: what is missing.
_STOCK_DAY_SUMMARY = """
INSERT INTO stock_day_store
SELECT %s, sto_id,
       count(*) FILTER (WHERE balance > 0),
       coalesce(sum(balance * coalesce(avg_cost, 0)) FILTER (WHERE balance > 0), 0),
       count(*) FILTER (WHERE balance > 0 AND coalesce(avg_cost, 0) <= 0),
       count(*) FILTER (WHERE balance < 0),
       coalesce(sum(-balance * coalesce(avg_cost, 0)) FILTER (WHERE balance < 0), 0)
FROM stock_item GROUP BY sto_id
"""


def refresh_stock(cnx, rows, snap_day):
    """True5's balances as they are in this backup, and that day's line in the stock history.

    Replaced whole: a store and item that left COM_STO_ITEMS leaves stock_item too. Committed only
    if the row count and the sum of every balance equal what was read.
    """
    expected = sum((r[2] or 0) for r in rows)
    with transaction(cnx) as cur:
        _replace_table(cur, 'stock_item', STOCK, rows)
        cur.execute("SELECT coalesce(sum(balance), 0) FROM stock_item")
        if cur.fetchone()[0] != expected:
            raise Mismatch(f"stock_item: balances add up to something other than the {expected} read")
        cur.execute("DELETE FROM stock_day_store WHERE snap_day = %s", (snap_day,))
        cur.execute(_STOCK_DAY_SUMMARY, (snap_day,))


def refresh_prices(cnx, rows):
    with transaction(cnx) as cur:
        _replace_table(cur, 'item_price', PRICE, rows)


# --------------------------------------------------------------------------- supplier balances

# The figures checked after the write: every one a sum the screens read.
_BALANCE_SUMS = ('start_balance', 'debit', 'credit', 'purchases', 'purchase_returns')

# The history's lines for one backup day: one per supplier, its companies summed.
_SUPPLIER_DAY_SUMMARY = """
INSERT INTO supplier_balance_day
SELECT %s, supp_id, coalesce(sum(start_balance), 0), coalesce(sum(debit), 0), coalesce(sum(credit), 0),
       coalesce(sum(purchases), 0), coalesce(sum(purchase_returns), 0)
FROM supplier_balance GROUP BY supp_id
"""


def _sums(cur, table, where='', args=()):
    cur.execute(f"SELECT {', '.join(f'coalesce(sum({c}), 0)' for c in _BALANCE_SUMS)} FROM {table} {where}", args)  # nosec B608 # names from constant tuples; values are params
    return tuple(cur.fetchone())


def _read_sums(shape, rows):
    names = columns(shape)
    return tuple(sum((r[names.index(c)] or 0) for r in rows) for c in _BALANCE_SUMS)


def refresh_supplier_balances(cnx, rows, branch_rows, snap_day):
    """True5's supplier balances as they are in this backup, per company and per branch, and that
    day's lines in their history. Replaced whole, like the stock: a supplier that left COM_SUPPLIERS
    leaves the mirror too. Committed only if the row counts, and the sums of every figure the screens
    read, equal what was read -- and the history's day adds up to the table it was built from."""
    with transaction(cnx) as cur:
        for table, shape, found in (('supplier_balance', SUPPLIER_BALANCE, rows),
                                    ('supplier_branch_balance', SUPPLIER_BRANCH_BALANCE, branch_rows)):
            _replace_table(cur, table, shape, found)
            written, read = _sums(cur, table), _read_sums(shape, found)
            if written != read:
                raise Mismatch(f"{table}: written {dict(zip(_BALANCE_SUMS, written))} is not "
                               f"read {dict(zip(_BALANCE_SUMS, read))}")
        cur.execute("DELETE FROM supplier_balance_day WHERE snap_day = %s", (snap_day,))
        cur.execute(_SUPPLIER_DAY_SUMMARY, (snap_day,))
        day = _sums(cur, 'supplier_balance_day', 'WHERE snap_day = %s', (snap_day,))
        if day != _sums(cur, 'supplier_balance'):
            raise Mismatch(f"supplier_balance_day {snap_day}: does not add up to supplier_balance")


def refresh_item_codes(cnx, rows):
    with transaction(cnx) as cur:
        _replace_table(cur, 'item_code', ITEM_CODE, rows)
