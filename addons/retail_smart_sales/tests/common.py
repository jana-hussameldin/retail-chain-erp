"""A real retail_sales for the tests, built by the agent's own schema and summary statements.

The mirror is a PostgreSQL database of its own, written by the agent in pos_sync_agent/. A figure here
is computed exactly as it will be on the server. The Reports app reuses this case for its sales
sheets, so both read the same made-up chain:

    store 2 زايد (linked) store 3 الجيزة (linked) store 9 مخزن جديد (not linked, October only)
    1 Sep store 2 sells 100, store 3 sells 50
    15 Sep store 2 sells 300 and its till is counted 50 short; store 3 sells a cheese once at a
             carton's cost (12 times the price) and once at its own, and the account 27, which sells
             nothing anywhere, returns 105 there. No other till is counted: True5 copied the figure.
    3 Oct store 2 sells 120 and 168 of Reva at 84 (the day's price is 105) and takes back 10;
             store 3 sells 105 of Reva; store 9 sells 30
    4 Oct store 2 sells 1,000 on a shift still open: the backup's last, partial day
    prices Reva 145 from 15 July, 105 from 1 October and saved again at 105 on the 3rd; sugar
             10 from August and 12 from 5 October, after the backup: today's price is not the day's
    owed Pepsico (40) 1,300 over two companies' rows, Juhayna (41) 700.50, Almarai (42) paid 250 ahead
"""
import re
import sys
import uuid
from datetime import date, datetime, timedelta
from decimal import Decimal
from pathlib import Path
from unittest.mock import patch

import psycopg2

from odoo.tests.common import TransactionCase, tagged
from odoo.tools import config

AGENT = Path(__file__).resolve().parents[3] / 'agents' / 'pos_sync_agent'
# The competitor prices' collector writes its own tables beside the mirror's (market_agent/schema.sql).
MARKET = AGENT.parent / 'market_agent'

D_SEP, D_MID, D_OCT = date(2026, 9, 1), date(2026, 9, 15), date(2026, 10, 3)
LAST = date(2026, 10, 4)          # the backup's last day, still open

# day, store, doc type, item, qty, price, cost, cashier, hour
SALES = [
    (D_SEP, 2, 51, 500, 10, '10', 8, 63, 12), (D_SEP, 3, 51, 500, 5, '10', 8, 63, 12),
    (D_MID, 2, 51, 500, 30, '10', 8, 63, 9),
    (D_MID, 3, 51, 700, 1, '10', 120, 63, 20), (D_MID, 3, 17, 22773, 1, '105', 90, 27, 20),
    (D_OCT, 2, 51, 500, 12, '10', 8, 63, 12), (D_OCT, 2, 51, 22773, 2, '84', 90, 63, 12),
    (D_OCT, 2, 17, 500, 1, '10', 8, 63, 13),
    (D_OCT, 3, 51, 22773, 1, '105', 90, 63, 18), (D_OCT, 9, 51, 500, 3, '10', 8, 63, 18),
    (LAST, 2, 51, 500, 100, '10', 8, 63, 12),
    (D_MID, 3, 51, 700, 1, '10', 8, 63, 21),
]
SHORT_SHIFT, SHORT_BY = 3, 50


COMPETITORS = (('carrefour', 'Carrefour Egypt'), ('seoudi', 'Seoudi'), ('spinneys', 'Spinneys Egypt'))


def fill_market(cur, prices, competitors=COMPETITORS):
    """Competitor prices as market_agent writes them, every site off and a staff sheet imported:
    `prices` is [(competitor, product key, name, size, barcode, day, price[, source])]."""
    cur.execute("INSERT INTO market_run (status, finished_at) VALUES ('ok', now()) RETURNING run_id")
    run_id = cur.fetchone()[0]
    for code, name in competitors:
        cur.execute("INSERT INTO market_competitor (competitor_id, name, site_enabled, updated_at) "
                    "VALUES (%s, %s, false, now()) ON CONFLICT DO NOTHING", (code, name))
        cur.execute("INSERT INTO market_run_source (run_id, competitor_id, source, status) VALUES (%s, %s, 'site', "
                    "'disabled')", (run_id, code))
    for competitor, key, name, size, barcode, day, price, *source in prices:
        cur.execute("INSERT INTO market_product VALUES (%s, %s, %s, %s, %s, NULL, %s, %s) ON CONFLICT DO NOTHING",
                    (competitor, key, name, size, barcode, day, day))
        cur.execute("INSERT INTO market_price VALUES (%s, %s, %s, %s, %s, %s)",
                    (competitor, key, day, price, source[0] if source else 'staff', run_id))


def admin_dsn(dbname):
    parts = {'dbname': dbname, 'user': config.get('db_user'), 'password': config.get('db_password'),
             'host': config.get('db_host'), 'port': config.get('db_port')}
    return ' '.join(f"{k}={v}" for k, v in parts.items() if v)


# Tagged once here, and inherited by every class built on it, so the server can leave them all out
# by the tag (deploy/server/apply_release.sh) instead of by a list of names. The list missed the
# first class added after it was written -- TestWeeklySales -- and failed the staging run of. Odoo
# unions a subclass's own tags with the inherited ones.
@tagged('sales_mirror')
class SalesMirrorCase(TransactionCase):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        if not (AGENT / 'schema.sql').exists() or not (MARKET / 'schema.sql').exists():
            # Not a skip: Odoo counts a class skipped in setUpClass as neither failed nor run, so a
            # release bundle without the agent (staging ships addons alone) read "0 failed"
            # while not one sales test ran.
            raise RuntimeError(f"pos_sync_agent or market_agent not found beside {AGENT}: the Smart Sales tests need "
                               "their schema.sql and sink.py; run them in CI or locally, not on the server")
        sys.path.insert(0, str(AGENT))
        import sink  # the agent's writer: its schema and its summary statements, not a copy of them
        cls.sink = sink
        cls.dbname = f"gss_test_{uuid.uuid4().hex[:8]}"
        admin = psycopg2.connect(admin_dsn('postgres'))
        admin.autocommit = True
        admin.cursor().execute(f'CREATE DATABASE "{cls.dbname}"')
        admin.close()
        # A class cleanup, not tearDownClass: unittest skips tearDownClass when setUpClass fails after
        # this point (a fill that no longer matches the schema), and each run left a database behind.
        cls.addClassCleanup(cls._drop_mirror)
        cls.dsn = admin_dsn(cls.dbname)
        cls._fill()
        cls.env['retail.sales.store'].search([]).unlink()  # a database used before keeps its own links
        cls.env['retail.sales.store'].create([
            {'sto_id': 2, 'name': 'مخزن زايد', 'kind': 'branch', 'department_id': cls._dept('زايد').id},
            {'sto_id': 3, 'name': 'مخزن الجيزة', 'kind': 'branch', 'department_id': cls._dept('الجيزة').id},
        ])
        cls.startClassPatcher(patch(
            'odoo.addons.retail_smart_sales.models.core.model.RetailSmartSales._dsn', lambda self: cls.dsn))

    @classmethod
    def _drop_mirror(cls):
        admin = psycopg2.connect(admin_dsn('postgres'))
        admin.autocommit = True
        # FORCE: a connection the failed class left open would otherwise keep the database alive.
        admin.cursor().execute(f'DROP DATABASE IF EXISTS "{cls.dbname}" WITH (FORCE)')
        admin.close()

    @classmethod
    def _dept(cls, name):
        return cls.env['hr.department'].create({'name': name})

    @classmethod
    def _fill(cls):
        cnx = psycopg2.connect(cls.dsn)
        cur = cnx.cursor()
        for folder in (AGENT, MARKET):
            schema = re.sub(r'--[^\n]*', '', (folder / 'schema.sql').read_text(encoding='utf-8'))
            for statement in schema.split(';'):
                if statement.strip():
                    cur.execute(statement)
        cur.execute("INSERT INTO store VALUES (2, 'مخزن زايد', 1), (3, 'مخزن الجيزة', 1), (9, 'مخزن جديد', 1)")
        cur.execute("INSERT INTO item (item_id, name, sector_id, dept_id) VALUES "
                    "(22773, 'ريفا بطاطس درجة تانيه', 1, 30), (500, 'سكر', 2, 31), (700, 'جبنة شيدر كرتونة', 2, 31), "
                    "(600, 'زيت عباد', 2, 31)")
        cur.execute("INSERT INTO item_code (ic_id, item_id, code, code_type, unit_id, unit_factor) VALUES "
                    "(1, 22773, '6281001234567', 0, 1, 1), (2, 500, '6281009876543', 0, 1, 1), "
                    "(3, 700, '6281005555555', 0, 1, 1), (4, 600, '6281006666666', 0, 1, 1)")
        cur.execute("INSERT INTO item_class VALUES ('dept', 30, '30', 'مجمد'), ('dept', 31, '31', 'طعام'), "
                    "('sector', 1, '1', 'مجمدات'), ('sector', 2, '2', 'غذائي')")
        cur.execute("INSERT INTO unit VALUES (1, 'قطعة')")
        cur.execute("INSERT INTO cashier VALUES (63, 'مريم حسن'), (27, 'محمد ربيع')")
        cur.execute("INSERT INTO supplier VALUES (40, 'بيبسيكو', 1)")
        # Reva is saved again at 105 on the day it sells (a line must find one span, not two),
        # and sugar goes up to 12 after the backup's last day: today's price is not the day's.
        cur.execute("INSERT INTO item_price (cip_id, item_id, unit_id, price, price_date, sto_id) VALUES "
                    "(1, 22773, 1, 145, '2026-07-15', 0), (2, 22773, 1, 105, '2026-10-01', 0), "
                    "(3, 22773, 1, 999, NULL, 0), (4, 500, 1, 10, '2026-08-01', 0), (5, 700, 1, 10, '2026-08-01', 0), "
                    "(6, 22773, 1, 105, '2026-10-03', 0), (7, 500, 1, 12, '2026-10-05', 0)")
        for n, (day, sto, dt, item, qty, price, cost, cashier, hour) in enumerate(SALES, 1):
            month = f'{day:%y_%m}'
            net = Decimal(price) * qty
            cash = net if dt == 51 else -net
            cur.execute("INSERT INTO shift (ps_id, safe_id, start_at, status, business_day, calc_cash, actual_cash) "
                        "VALUES (%s, 1, %s, %s, %s, %s, %s)",
                        (n, datetime.combine(day, datetime.min.time()), 2 if day == LAST else 1, day, cash,
                         cash - SHORT_BY if n == SHORT_SHIFT else cash))
            sold_at = datetime.combine(day, datetime.min.time()) + timedelta(hours=hour)
            cur.execute("INSERT INTO invoice (month, sth_id, doc_type, status, sto_id, ps_id, cashier_id, doc_no, "
                        "sold_at, business_day, total_value, net_value) "
                        "VALUES (%s, %s, %s, 1, %s, %s, %s, %s, %s, %s, %s, %s)",
                        (month, n, dt, sto, n, cashier, str(n), sold_at, day, net, net))
            cur.execute("INSERT INTO invoice_line (month, sth_id, line_no, business_day, sto_id, doc_type, item_id, "
                        "unit_id, qty, unit_factor, price, cost, net_value) "
                        "VALUES (%s, %s, 1, %s, %s, %s, %s, 1, %s, 1, %s, %s, %s)",
                        (month, n, day, sto, dt, item, qty, price, cost, net))
            cur.execute("INSERT INTO payment VALUES (%s, %s, 1, %s, %s, %s, 0, %s)",
                        (month, n, day, sto, dt, -net if dt == 17 else net))
        cur.execute("SELECT DISTINCT business_day, sto_id FROM invoice")
        for day, sto in cur.fetchall():
            for sql in cls.sink._SUMMARIES:
                cur.execute(sql, (day, sto) * (sql.count('%s') // 2))

        # Receipts: one typed in on its day, one three days late, a transfer still open since
        # September and one received, a stock-out note and a count settlement.
        docs = [  # month, id, type, status, store, supplier, day, entered, value
            ('26_10', 1, 2, 1, 2, 40, D_OCT, D_OCT, '1000'),
            ('26_10', 2, 2, 1, 3, 40, D_OCT, D_OCT + timedelta(days=3), '400'),
            ('26_09', 3, 15, 1, 2, None, D_SEP, D_SEP, '250'),
            ('26_10', 4, 15, 99, 2, None, D_OCT, D_OCT, '80'),
            ('26_10', 5, 10, 1, 2, None, D_OCT, D_OCT, '60'),
            ('26_10', 6, 19, 1, 3, None, D_OCT, D_OCT, '-35'),
        ]
        for month, sth, dt, status, sto, supp, day, entered, value in docs:
            at = datetime.combine(day, datetime.min.time())
            cur.execute("INSERT INTO stock_doc (month, sth_id, doc_type, status, sto_id, supp_id, doc_no, doc_at, "
                        "doc_day, entered_at, net_value) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)",
                        (month, sth, dt, status, sto, supp, f'P{sth}', at, day,
                         datetime.combine(entered, datetime.min.time()), value))
            cur.execute("INSERT INTO stock_doc_line (month, sth_id, line_no, doc_day, sto_id, doc_type, item_id, "
                        "unit_id, qty, price, cost, net_value) VALUES (%s, %s, 1, %s, %s, %s, 500, 1, 10, 8, 8, %s)",
                        (month, sth, day, sto, dt, value))
        cur.execute("SELECT DISTINCT doc_day, sto_id FROM stock_doc")
        for day, sto in cur.fetchall():
            cur.execute(cls.sink._DOC_SUMMARY, (day, sto, day, sto))

        # The shelf on the backup's day: sugar selling in store 2, the same sugar unsold for 100
        # days in store 3, Reva below zero in store 2 and never sold in store 3, oil last sold
        # 45 days ago, and cheese in stock without a cost.
        stock = [  # store, item, balance, cost, last sale
            (2, 500, 40, 8, LAST), (2, 22773, -3, 90, D_OCT), (3, 500, 100, 8, LAST - timedelta(days=100)),
            (3, 22773, 5, 90, None), (2, 600, 10, 20, LAST - timedelta(days=45)), (3, 700, 4, 0, None),
        ]
        for sto, item, balance, cost, last in stock:
            cur.execute("INSERT INTO stock_item (sto_id, item_id, balance, avg_cost, last_sale_at) "
                        "VALUES (%s, %s, %s, %s, %s)",
                        (sto, item, balance, cost, datetime.combine(last, datetime.min.time()) if last else None))
        cur.execute(cls.sink._STOCK_DAY_SUMMARY, (LAST,))

        # What True5 holds against the suppliers on the backup's day: Pepsico owed 500 + 2,000 bought
        # on account - 1,200 paid and sent back, in two companies' rows; Juhayna, not bought from in
        # these months, 700.50; Almarai paid 250 ahead (100 + 50 - 400).
        cur.execute("INSERT INTO supplier VALUES (41, 'جهينة', 1), (42, 'المراعي', 1)")
        cur.execute("INSERT INTO supplier_balance (cp_id, com_id, supp_id, start_balance, debit, credit, purchases, "
                    "purchase_returns, credit_limit) VALUES (1, 1, 40, 500, 1000, 1500, 1500, 150, 5000), "
                    "(4, 2, 40, 0, 200, 500, 500, 0, NULL), (2, 1, 41, 0, 0, 700.5, 700.5, 0, NULL), "
                    "(3, 1, 42, 100, 400, 50, 50, 0, NULL)")
        cur.execute("INSERT INTO supplier_branch_balance (bp_id, com_id, supp_id, brh_id, start_balance, debit, credit) "
                    "VALUES (1, 1, 40, 1, 500, 1000, 1500)")
        cur.execute(cls.sink._SUPPLIER_DAY_SUMMARY, (LAST,))
        cur.execute("INSERT INTO sync_run (status, finished_at) VALUES ('ok', now())")
        cnx.commit()
        cnx.close()

    # ------------------------------------------------------------------ helpers

    def page(self, page, part=None, **filters):
        return self.env['retail.smart.sales'].get_page(page, {'period': 'month', **filters}, part=part)

    def drill(self, drill, offset=0):
        return self.env['retail.smart.sales'].drill(drill['kind'], drill['params'], offset)

    @staticmethod
    def kpi(page, key):
        return next(k for k in page['kpis'] if k['key'] == key)

    @staticmethod
    def section(page, key):
        return next(s for s in page['sections'] if s['key'] == key)
