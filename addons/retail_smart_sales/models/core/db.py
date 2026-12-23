"""The one door to retail_sales, the True5 mirror the agent writes (pos_sync_agent/).

A separate PostgreSQL database on purpose (docs/reference/27-true5-sales.md): millions of sales rows
stay out of the HR database and its backups. Odoo reads it as a read-only user; nothing in this
module can write to it, and every session it opens is declared read-only on top of that.

THE MERGED ITEMS
When the administrator approved items of one name to be counted as one, the session first lays a
temporary view over each table that names an item, under the table's own name: the items merged
show as the one they are shown as, the item list holds it once, and a day's sales and a store's
balance of them are added into one row. Every query of every page and drill then reads them merged
without a word of its own changed. A temporary view lives in this session alone and is gone when it
closes: nothing reaches the mirror, and True5 is never touched. PostgreSQL refuses even a temporary
view in a read-only transaction, so those few statements run first, before the session is declared
read-only for everything else; a mirror user without the right to them reads the items unmerged.

THE VAT IN TRUE5'S COST
Every cost is read without the VAT True5 booked into it, at the ratio measured for its rate on the
purchases (sql.COST_VAT_RATIOS). The session measures it on the first statement that reads a cost,
once a sync: the ratios are kept against the mirror and its newest sync run (_MEASURED), so every
page, drill and worker after it reads them without measuring again, until the agent's next run.
They are put into each statement as numbers (sql.cost_vat_measured): nothing is joined to the
lines, and the pages read as fast as they did on the fixed rate.

The connection string never lives in the Odoo database. It comes from odoo.conf
(retail_sales_dsn) or the environment (RETAIL_SALES_DSN), which deploy/.env feeds the
container the same way it feeds the terminals' comm keys.
"""
import contextlib
import hashlib
import logging
import os
import re

import psycopg2

from odoo.exceptions import UserError
from odoo.tools import config

from .sql import (COST_VAT_MARK, COST_VAT_RATIOS, FRESH, SHARED_BEGIN, SHARED_END, cost_vat_divisors,
                  cost_vat_measured)

_logger = logging.getLogger(__name__)


class SalesDataUnreachable(UserError):
    """The sales data cannot be read at all: no address for it on this server, or its database does
    not answer. The screen says so on a card of its own, keeps the figures it had, and tries again
    on its own."""


DSN_OPTION = 'retail_sales_dsn'
DSN_ENV = 'RETAIL_SALES_DSN'
# A screen that takes longer than this is a missing index, not a reason to hold a worker.
STATEMENT_TIMEOUT_MS = 20000
# The memory a sort or hash of the sales mirror may take before it spills to disk. The server's 16 MB
# wrote 40 MB of the discounts page's month of lines to disk and read it back; a screen runs a
# statement at a time, so a session never holds more than a few of these at once.
WORK_MEM = '64MB'
# numeric arrives as Decimal, which neither mixes with float arithmetic nor survives the JSON reply.
# Every figure here is shown to two decimals, so a float carries it without loss that matters.
_NUMERIC_AS_FLOAT = psycopg2.extensions.new_type(
    psycopg2.extensions.DECIMAL.values, 'RETAIL_SALES_NUMERIC',
    lambda value, cur: float(value) if value is not None else None)


def configured_dsn():
    return (config.get(DSN_OPTION) or os.environ.get(DSN_ENV) or '').strip()


# The tables that name an item. A summary has one row per its key, so the merged items' rows are added
# into one; a row of its own (a line, a price, a code) only takes the merged item's id.
MERGED_SUMS = {'sales_day_item': ('business_day', 'sto_id', 'item_id', 'unit_id'),
               'stock_item': ('sto_id', 'item_id')}
MERGED_ROWS = ('invoice_line', 'stock_doc_line', 'item_price', 'item_code')
# A sale is priced from its own item's prices, not from the merged item's one timeline: these two
# views also say which item each row really is.
KEEP_OWN_ITEM = ('invoice_line', 'item_price')
# A store's balance of the merged items: the quantities added, the newest dates and the prices that
# go with them, the cost weighed by what is on the shelf.
STOCK_ITEM_SUMS = {
    'balance': 'sum(balance)',
    'avg_cost': 'coalesce(sum(greatest(balance, 0) * avg_cost) / nullif(sum(greatest(balance, 0)), 0), max(avg_cost))',
    'last_pur_price': '(array_agg(last_pur_price ORDER BY last_pur_at DESC NULLS LAST))[1]',
    'last_pur_at': 'max(last_pur_at)',
    'last_sale_price': '(array_agg(last_sale_price ORDER BY last_sale_at DESC NULLS LAST))[1]',
    'last_sale_at': 'max(last_sale_at)',
}


def _merge_views(cur, pairs):
    """Temporary views over the item tables, under their own names, with every (item, shown as)
    of `pairs` merged (see the module docstring)."""
    members = [member for member, _main in pairs]
    tables = ('item', *MERGED_SUMS, *MERGED_ROWS)
    cur.execute("""SELECT table_name, column_name FROM information_schema.columns
                   WHERE table_schema = 'public' AND table_name = ANY(%s) ORDER BY table_name, ordinal_position""",
                (list(tables),))
    columns = {}
    for table, column in cur.fetchall():
        columns.setdefault(table, []).append(column)
    pairs_sql = cur.mogrify(', '.join(['(%s, %s)'] * len(pairs)), [v for pair in pairs for v in pair]).decode()
    cur.execute(f"CREATE TEMP VIEW rc_merged (member, main) AS VALUES {pairs_sql}")
    kept = cur.mogrify("%s", (members,)).decode()
    if 'item' in columns:
        cur.execute(f"CREATE TEMP VIEW item AS SELECT * FROM public.item WHERE item_id <> ALL({kept})")  # nosec B608 # SQL constants only; values are %(name)s params

    def joined(table):
        # A row of its own is one row merged or not: one scan of the table, its item read through the
        # merges. As a UNION ALL of the kept and the merged rows, the planner lost the table's
        # statistics, guessed a month's 190,000 lines at 1,700, and joined every line to every offer
        # point one by one: the owner, departments and discounts pages passed the statement timeout
        # once 373 merges were approved.
        cols = ', '.join('coalesce(m.main, t.item_id) AS item_id' if c == 'item_id' else f't.{c}'
                         for c in columns[table])
        if table in KEEP_OWN_ITEM:
            cols += ', t.item_id AS orig_item_id'
        return f"SELECT {cols} FROM public.{table} t LEFT JOIN rc_merged m ON m.member = t.item_id"

    for table in MERGED_ROWS:
        if table in columns:
            cur.execute(f"CREATE TEMP VIEW {table} AS {joined(table)}")
    # Only the items a merge touches are added up; every other row is one row of its key already
    # (the key is the table's primary key), and is passed through as it is. Added up whole, the view
    # grouped the table's 584,000 day lines (or 267,000 store items) in every statement that read
    # it, whatever it asked for: a filter on the item or the day could not reach the table below the
    # GROUP BY, its indexes went unused, and a statement asking for 40 offers' items took 5 s.
    mains = sorted({main for _member, main in pairs} - set(members))
    involved = cur.mogrify("%s", (sorted(set(members) | set(mains)),)).decode()
    natives = cur.mogrify("%s", (mains,)).decode()
    for table, key in MERGED_SUMS.items():
        if table not in columns:
            continue
        sums = STOCK_ITEM_SUMS if table == 'stock_item' else {}
        own = ', '.join(columns[table])
        moved = ', '.join('m.main' if c == 'item_id' else f't.{c}' for c in columns[table])
        select = ', '.join(c if c in key else f"{sums.get(c, f'sum({c})')} AS {c}" for c in columns[table])
        cur.execute(f"""CREATE TEMP VIEW {table} AS
            SELECT {own} FROM public.{table} WHERE item_id <> ALL({involved})
            UNION ALL
            SELECT {select} FROM (
                SELECT {own} FROM public.{table} WHERE item_id = ANY({natives})
                UNION ALL
                SELECT {moved} FROM public.{table} t JOIN rc_merged m ON t.item_id = m.member) x
            GROUP BY {', '.join(key)}""")  # nosec B608 # SQL constants only; values are %(name)s params


# {(the mirror, its newest finished sync run): {rate: ratio}}: the VAT in True5's cost as measured
# for that sync (see the module docstring), a few syncs' worth kept. A worker measures once a sync.
_MEASURED = {}
_MEASURED_KEPT = 4


# A statement that only reads: what the warm-up may answer from the reads it kept (`_SalesCursor`).
_READS_ONLY = re.compile(r'\s*(?:/\*.*?\*/\s*)*(?:SELECT|WITH)\b', re.IGNORECASE | re.DOTALL)
# The rows one pass of the warm-up keeps, all statements together; a statement past it is read again.
READS_KEPT_ROWS = 300000
# The block `_SalesCursor._shared` works out once a connection (sql.SHARED_BEGIN).
_SHARED = re.compile(re.escape(SHARED_BEGIN) + r'(.*?)' + re.escape(SHARED_END), re.S)
# The names the block defines besides `classified`: a statement that reads one of them itself (the
# control page joins `points`) needs the whole block, and is run as written.
_SHARED_INNER = re.compile(r'\b(?:weighed_item|weighed_unit|priced|around|under|points)\b')


class _Reads(dict):
    """{statement: (description, rows)}: what the cursors of one warm-up pass read (core/cache.py)."""

    rows = 0


class _SalesCursor(psycopg2.extensions.cursor):
    """A cursor that puts the measured VAT ratios into every statement reading a cost (`execute`),
    and, in the warm-up, answers a statement another language already read from `reads`.

    The warm-up works every page out in each language somebody reads in, and a page's figures are
    the same in all of them: only its words differ. The mirror is read-only and one sync is one
    set of figures, so a statement read once is the same rows the second and third time. Each
    language read them again, and the three passes of a sync passed the cron's 20 minutes
."""

    divisors = None
    reads = None
    # [description, rows, the next row] while the last statement is answered from `reads`.
    _answer = None
    # The temporary tables of shared blocks this connection has made (`_shared`), and whether it
    # may make them (`sales_cursor`, `_writes_nothing`).
    _made = None
    share = False
    # The approved merges this connection reads through (`sales_cursor`): another set is other rows.
    merges = ()

    def execute(self, query, vars=None):  # noqa: A002 -- psycopg2's own name
        self._answer = None
        # A reader rolling back to its savepoint takes the tables made since with it: made again
        # when next needed.
        if isinstance(query, str) and self._made and query.lstrip().upper().startswith('ROLLBACK'):
            self._made = set()
        if isinstance(query, str) and COST_VAT_MARK in query:
            query = cost_vat_measured(query, self._cost_vat())
        if (self.reads is None or not isinstance(query, str) or not _READS_ONLY.match(query)
                or query.startswith(FRESH)):
            return super().execute(self._shared(query, vars), vars)
        # Kept under the statement as written: the same in every connection of a warm-up pass,
        # where the table `_shared` names exists in one connection only.
        statement = self.mogrify(query, vars)
        kept = self.reads.get(statement)
        if kept is None:
            super().execute(self._shared(query, vars), vars)
            description = super().description
            kept = (description, super().fetchall() if description else [])
            if self.reads.rows + len(kept[1]) <= READS_KEPT_ROWS:
                self.reads[statement] = kept
                self.reads.rows += len(kept[1])
        # A new list: a reader may sort or extend what it was given.
        self._answer = [kept[0], list(kept[1]), 0]
        return None

    @property
    def description(self):
        return self._answer[0] if self._answer is not None else super().description

    def fetchone(self):
        if self._answer is None:
            return super().fetchone()
        _description, rows, at = self._answer
        if at >= len(rows):
            return None
        self._answer[2] = at + 1
        return rows[at]

    def fetchall(self):
        if self._answer is None:
            return super().fetchall()
        _description, rows, at = self._answer
        self._answer[2] = len(rows)
        return rows[at:]

    def _shared(self, query, vars):
        """`query` reading the whole chain's classified lines (sql.SHARED_BEGIN) from a temporary
        table, worked out the first time this connection meets that block with those days.

        The pages that tell an offer from a cashier's discount -- the discounts, control, items,
        our products, Zaki's watch -- each read the same block, every sale line of the period with
        its day's price and the offer test over the whole chain, and only summed it differently.
        The owner's page, which reads all of them, worked it out nine times: 41 of its 145 seconds
. The table holds exactly the rows the block gives, so a statement
        reads the same figures from it. The block's text with its values is the key: other days,
        other merges (the session's views) or another sync's divisors are another table.

        Only on a connection that may (`share`, set by `sales_cursor`): a temporary table cannot be
        made in a read-only transaction. Only for a statement that reads nothing of the block but
        `classified` (`_SHARED_INNER`). Anything that fails while making it leaves the statement to
        run as it was written."""
        if not self.share or not isinstance(query, str) or not isinstance(vars, dict):
            return query
        found = _SHARED.search(query)
        if not found or _SHARED_INNER.search(query[:found.start()] + query[found.end():]):
            return query
        block = self.mogrify(found.group(1), vars).decode()
        table = 'rc_classified_' + hashlib.sha1(block.encode(), usedforsecurity=False).hexdigest()[:20]  # nosemgrep: python.lang.security.insecure-hash-algorithms.insecure-hash-algorithm-sha1 -- a table name, not a secret
        if self._made is None:
            self._made = set()
        if table not in self._made and not self._make_shared(table, block):
            return query
        return f"{query[:found.start()]} classified AS (SELECT * FROM {table}) {query[found.end():]}"

    def _make_shared(self, table, block):
        """Make `table` in a savepoint of its own: inside a reader's savepoint (the advisor's, the
        review board's) as well as outside one, and a failure takes only the table with it."""
        cur = psycopg2.extensions.cursor
        cur.execute(self, "SAVEPOINT rc_shared")
        try:
            cur.execute(self, f"CREATE TEMP TABLE {table} AS WITH {block} SELECT * FROM classified")  # nosec B608 # SQL constants only; values are %(name)s params
            cur.execute(self, f"ANALYZE {table}")
        except psycopg2.extensions.QueryCanceledError:
            # Past the statement timeout, the statement itself would be too: said as it always was.
            cur.execute(self, "ROLLBACK TO SAVEPOINT rc_shared")
            raise
        except psycopg2.Error as exc:
            cur.execute(self, "ROLLBACK TO SAVEPOINT rc_shared")
            _logger.warning("Smart Sales: the classified lines are read in each statement: %s", exc)
            return False
        cur.execute(self, "RELEASE SAVEPOINT rc_shared")
        self._made.add(table)
        return True

    def _cost_vat(self):
        """{rate: ratio} of this sync (sql.COST_VAT_RATIOS): read once by the session, measured once
        by the worker. While no sync has finished, it is measured for this session alone."""
        if self.divisors is None:
            super().execute("SELECT max(run_id) FROM sync_run WHERE status <> 'running'")
            key = (self.connection.dsn, self.fetchone()[0])
            divisors = _MEASURED.get(key) if key[1] is not None else None
            if divisors is None:
                super().execute(COST_VAT_RATIOS)
                divisors = cost_vat_divisors(self.fetchall())
                if key[1] is not None:
                    if len(_MEASURED) >= _MEASURED_KEPT:
                        _MEASURED.clear()
                    _MEASURED[key] = divisors
            self.divisors = divisors
        return self.divisors


# {dsn: whether its role writes nothing}, asked once a worker (`_writes_nothing`).
_ROLE_READS_ONLY = {}


def _writes_nothing(cur, dsn):
    """Whether the connection's role may write nothing in the mirror: no superuser, no table it may
    insert into, change, empty or own, nothing it may create in a schema. Its own temporary tables
    are the one thing it can make. Asked once a worker for each mirror."""
    if dsn not in _ROLE_READS_ONLY:
        cur.execute("""
            SELECT NOT r.rolsuper AND NOT r.rolbypassrls
                   AND NOT EXISTS (
                       SELECT 1 FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace
                       WHERE c.relkind IN ('r', 'p', 'v', 'm', 'f')
                         AND n.nspname NOT IN ('pg_catalog', 'information_schema') AND n.nspname NOT LIKE 'pg_temp%'
                         AND n.nspname NOT LIKE 'pg_toast%'
                         AND (c.relowner = r.oid OR has_table_privilege(c.oid, 'INSERT, UPDATE, DELETE, TRUNCATE')))
                   AND NOT EXISTS (
                       SELECT 1 FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace
                       WHERE c.relkind = 'S' AND n.nspname NOT LIKE 'pg_temp%'
                         AND (c.relowner = r.oid OR has_sequence_privilege(c.oid, 'USAGE, UPDATE')))
                   AND NOT EXISTS (
                       SELECT 1 FROM pg_namespace n
                       WHERE n.nspname NOT IN ('pg_catalog', 'information_schema') AND n.nspname NOT LIKE 'pg_temp%'
                         AND n.nspname NOT LIKE 'pg_toast%' AND has_schema_privilege(n.oid, 'CREATE'))
            FROM pg_roles r WHERE r.rolname = current_user""")
        row = cur.fetchone()
        _ROLE_READS_ONLY[dsn] = bool(row and row[0])
    return _ROLE_READS_ONLY[dsn]


@contextlib.contextmanager
def sales_cursor(dsn, env, merges=None, reads=None):
    # The environment translates: the noon send runs as a cron, where a bare _ has no user language.
    _ = env._
    if not dsn:
        raise SalesDataUnreachable(_("The sales mirror is not configured: set retail_sales_dsn in "
                                     "odoo.conf or RETAIL_SALES_DSN in the server's environment."))
    try:
        cnx = psycopg2.connect(dsn, connect_timeout=5, application_name='odoo-smart-sales')
    except psycopg2.OperationalError as exc:
        # The driver's own words (a host, a user name, a password failure) are for the log: the
        # people reading this are the General Manager and senior management.
        _logger.warning("Smart Sales: the sales mirror cannot be reached: %s", str(exc).strip())
        raise SalesDataUnreachable(_("The sales data cannot be reached right now. Try again in a "
                                     "few minutes.")) from exc
    try:
        psycopg2.extensions.register_type(_NUMERIC_AS_FLOAT, cnx)
        cur = cnx.cursor(cursor_factory=_SalesCursor)
        cur.merges = tuple(merges or ())
        if merges:
            try:
                _merge_views(cur, merges)
                cnx.commit()
            except psycopg2.Error as exc:
                cnx.rollback()
                _logger.warning("Smart Sales: the merged items are read unmerged: %s", exc)
        # Read-only, unless the role itself may write nothing but its own temporary tables: then
        # the session may make the shared tables (`_SalesCursor._shared`) and can change nothing
        # else. A role that may write the mirror (a development machine's) stays read-only.
        cur.share = _writes_nothing(cur, dsn)
        cnx.commit()
        cnx.set_session(readonly=not cur.share)
        cur.execute("SET statement_timeout = %s", (STATEMENT_TIMEOUT_MS,))
        cur.execute("SET work_mem = %s", (WORK_MEM,))
        # The warm-up's reads (`_SalesCursor`), apart for each set of merges: they are other rows.
        if reads is not None:
            cur.reads = reads.setdefault(tuple(merges or ()), _Reads())
        yield cur
    except psycopg2.extensions.QueryCanceledError:
        # Every screen reads through here, so the timeout is said in words once for all of them: a
        # page, the search, Zaki's alerts and the receipt check showed the server's traceback.
        # A reader that catches it itself (the advisor's savepoints) does so before it gets here.
        raise UserError(_("This list takes too long to read for these days. Choose fewer days or one "
                          "branch and open it again.")) from None
    finally:
        cnx.rollback()
        cnx.close()
