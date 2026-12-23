"""The review of, fixed (owner's decisions the same day): every screen that reads the
mirror says a statement timeout in words, the search reads the invoices only for a number and its
sales over a bounded window, a line whose item is missing from the item list counts the same on a
page and in its drill, and a drill sent a value it cannot read says so instead of a server error.

The made-up chain of tests/common.py, plus one line:

    3 Oct Zayed sells an item the item list does not hold (NOWHERE), 1 at 10
"""
import contextlib
from datetime import timedelta
from unittest.mock import patch

import psycopg2

from odoo.exceptions import UserError
from odoo.tests import tagged

from .common import D_OCT, LAST, SalesMirrorCase
from .test_audit_fixes import NOWHERE, _line, en

PERIOD = {'start': '2026-10-01', 'end': LAST.isoformat()}


def _cancelled(*args, **kwargs):
    raise psycopg2.extensions.QueryCanceledError("canceling statement due to statement timeout")


class _Spy:
    """A mirror cursor that keeps every statement it runs, with its arguments."""

    def __init__(self, cur, seen):
        self._cur, self._seen = cur, seen

    def execute(self, statement, args=None):
        self._seen.append((statement, args))
        return self._cur.execute(statement, args)

    def __getattr__(self, name):
        return getattr(self._cur, name)


@tagged('post_install', '-at_install')
class TestRobustness(SalesMirrorCase):

    @classmethod
    def _fill(cls):
        super()._fill()
        cnx = psycopg2.connect(cls.dsn)
        cur = cnx.cursor()
        _line(cur, 950, D_OCT, 2, 51, NOWHERE, 1, 10, 8, 0, 0, 950)
        for table in ('sales_day_store', 'sales_day_hour', 'sales_day_item', 'sales_day_unit'):
            cur.execute(f"DELETE FROM {table} WHERE business_day = %s AND sto_id = 2", (D_OCT,))
        for statement in cls.sink._SUMMARIES:
            cur.execute(statement, (D_OCT, 2) * (statement.count('%s') // 2))
        cnx.commit()
        cnx.close()

    def _statements(self, call):
        """(what `call` returned, every statement it ran on the mirror)."""
        sales = self.env['retail.smart.sales']
        original = type(sales)._cursor
        seen = []

        @contextlib.contextmanager
        def spied(self):
            with original(self) as cur:
                yield _Spy(cur, seen)

        with patch.object(type(sales), '_cursor', spied):
            return call(sales), seen

    # ------------------------------------------------------------------ the statement timeout

    def test_a_timeout_reads_in_words_on_every_screen(self):
        sales = self.env['retail.smart.sales']
        calls = {
            'get_page': ('_period', lambda: sales.get_page('owner', {'period': 'month'})),
            'search_items': ('_period', lambda: sales.search_items('سكر', {'period': 'month'})),
            'get_alerts': ('_last_days', lambda: sales.get_alerts({})),
            'check_invoice': ('_cashier_names', lambda: sales.check_invoice({'day': D_OCT.isoformat(),
                                                                             'doc_no': '7'})),
            'drill': ('_drill_lines', lambda: sales.drill('lines', PERIOD)),
        }
        for name, (method, call) in calls.items():
            with self.subTest(name):
                with patch.object(type(sales), method, _cancelled), self.assertRaises(UserError) as raised:
                    call()
                self.assertIn("takes too long", str(raised.exception))

    # ------------------------------------------------------------------ the search

    def test_a_name_search_reads_no_invoice(self):
        found, seen = self._statements(lambda sales: sales.search_items('سكر', {'period': 'month'}))
        self.assertTrue(found['groups'])
        self.assertFalse([s for s, _a in seen if 'FROM invoice ' in s],
                         "a name is never an invoice number: the whole invoice table was read for it")

    def test_a_number_finds_its_invoice_in_either_digits(self):
        sales = self.env['retail.smart.sales']
        for term in ('950', '٩٥٠'):
            found = sales.search_items(term, {'period': 'month'})
            invoices = next((g['rows'] for g in found['groups'] if g['kind'] == 'invoice'), [])
            self.assertEqual([r['name'] for r in invoices], ['950'], term)

    def test_the_search_reads_a_bounded_window(self):
        from ..models.core.model import SEARCH_DAYS
        _found, seen = self._statements(lambda sales: sales.search_items('سكر', {
            'period': 'custom', 'date_from': '2025-01-01', 'date_to': LAST.isoformat()}))
        windows = [args for s, args in seen if 'sales_day_item' in s and isinstance(args, dict) and 'start' in args]
        self.assertTrue(windows)
        for args in windows:
            self.assertGreaterEqual(args['start'], args['end'] - timedelta(days=SEARCH_DAYS - 1),
                                    "a year's search added up a year of sales on every key pressed")

    def test_an_invoice_number_is_found_through_an_index(self):
        cnx = psycopg2.connect(self.dsn)
        try:
            cur = cnx.cursor()
            # The test mirror is a few rows, which a sequential scan reads faster: the plan must still
            # be able to use the index.
            cur.execute("SET enable_seqscan = off")
            cur.execute("EXPLAIN SELECT month, sth_id FROM invoice WHERE doc_no LIKE '95%'")
            plan = ' '.join(row[0] for row in cur.fetchall())
        finally:
            cnx.close()
        self.assertIn('invoice_doc_no', plan)

    # ------------------------------------------------------------------ the open shifts

    def test_the_open_shifts_say_what_they_sold(self):
        found, seen = self._statements(lambda sales: sales.drill('shifts', {'open': True}))
        last = [r for r in found['rows'] if r['day'] == LAST.isoformat()]
        self.assertEqual([(r['invoices'], r['net']) for r in last], [(1, 1000.0)])
        shifts = next(s for s, _a in seen if 'FROM shift s' in s)
        self.assertNotIn('FROM invoice GROUP BY', ' '.join(shifts.split()),
                         "every invoice of the mirror was added up for the few shifts still open")

    # ------------------------------------------------------------------ an item not in the item list

    def test_no_department_on_the_profit_page_is_what_its_drill_adds_up_to(self):
        page = self.page('profit')
        depts = self.section(page, 'departments')['rows']
        none = next((r for r in depts if r['name'] == en("No department")), None)
        self.assertIsNotNone(none, "a line whose item is not in the item list was left out of the departments")
        items = self.drill(none['drill'])
        self.assertAlmostEqual(sum(r['margin'] for r in items['rows']), none['margin'], delta=1)
        self.assertAlmostEqual(sum(r['ex_tax'] for r in depts),
                               sum(r['ex_tax'] for r in self.section(page, 'branches')['rows']), delta=len(depts))

    def test_a_branch_department_bar_opens_what_it_counts(self):
        branch = self.env['retail.smart.sales'].drill('branch', {'sto_id': 2, **PERIOD})
        for bar in branch['bars']:
            items = self.drill(bar['drill'])
            self.assertAlmostEqual(sum(r['net'] for r in items['rows']), bar['value'], delta=1, msg=bar['label'])

    # ------------------------------------------------------------------ values a drill cannot read

    def test_a_value_a_drill_cannot_read_is_said_in_words(self):
        sales = self.env['retail.smart.sales']
        bad = [
            ('item', {'item_id': 500, 'unit_id': 'x', **PERIOD}),
            ('dept_items', {'dept_id': 'x', **PERIOD}),
            ('dept_items', {'dept_id': 31, 'unit_id': 'x', **PERIOD}),
            ('margin_items', {'dept_id': 'x', **PERIOD}),
            ('invoices', {'item_ids': ['x'], **PERIOD}),
            ('docs', {'doc_types': ['x']}),
            ('stock_items', {'filter': 'in_stock', 'item_ids': ['x']}),
            ('stock_items', {'filter': 'idle', 'days': 'x'}),
            ('stock_items', {'filter': 'stagnant', 'bucket': '30', 'snap': 'x'}),
        ]
        for kind, params in bad:
            with self.subTest(kind=kind, params=params), self.assertRaises(UserError):
                sales.drill(kind, params)
        with self.assertRaises(UserError):
            sales.get_page('owner', {'period': 'custom', 'date_from': 'x', 'date_to': '2026-10-01'})
        # The same drills read as before with values they can.
        self.assertIsNotNone(sales.drill('stock_items', {'filter': 'idle', 'days': '30'}))
        self.assertTrue(sales.drill('item', {'item_id': 500, 'unit_id': '1', **PERIOD})['rows'])
