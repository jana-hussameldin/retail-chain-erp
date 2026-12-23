"""No screen reads a movement table again for every row of another.

The stagnant page asked, for each store item, whether the store had received it in the last 30 days:
a subquery on stock_doc_line run once a row. Inside a sales cursor stock_doc_line is the merged view,
whose item cannot use an index, so each run read the store's month of documents: 5,500 runs a
statement, 76 s for the page, and the warm-up met the 20 s statement timeout on every pass. On this
made-up chain the same statement takes a millisecond, so the shape is what is checked, not the time
(as pos_sync_agent/agent.py `explain` does): every statement every page and stock drill runs is read
again under EXPLAIN ANALYZE, and a subquery that scans a movement table more than once fails it.
"""
import contextlib
from unittest.mock import patch

from odoo.tests import tagged

from ..models.core.db import _READS_ONLY, _SHARED, _SHARED_INNER
from ..models.core.model import PAGES
from ..models.core.sql import PURCHASE, STOCK_IN, TRANSFER_IN
from .common import SalesMirrorCase

# The tables that grow with every day of trade: read once a statement, never once a row.
MOVEMENTS = {'invoice', 'invoice_line', 'payment', 'stock_doc', 'stock_doc_line', 'sales_day_item'}


def _rereads(node, under_subplan=False):
    """[(table, times read)] of each movement table a subquery of `node` scanned more than once."""
    under_subplan = under_subplan or (node.get('Parent Relationship') == 'SubPlan' and node.get('Actual Loops', 0) > 1)
    found = []
    if under_subplan and node.get('Relation Name') in MOVEMENTS and node.get('Actual Loops', 0) > 1:
        found.append((node['Relation Name'], node['Actual Loops']))
    for child in node.get('Plans', []):
        found += _rereads(child, under_subplan)
    return found


class _Explaining:
    """A mirror cursor that reads every statement's plan, run, before running it as asked."""

    def __init__(self, cur, plans):
        self._cur, self._plans = cur, plans

    def execute(self, statement, args=None):
        if isinstance(statement, str) and _READS_ONLY.match(statement):
            self._cur.execute('EXPLAIN (ANALYZE, FORMAT JSON) ' + statement, args)
            self._plans.append((statement, self._cur.fetchone()[0][0]['Plan']))
        return self._cur.execute(statement, args)

    def __getattr__(self, name):
        return getattr(self._cur, name)


@tagged('post_install', '-at_install')
class TestQueryShape(SalesMirrorCase):

    def _plans(self, call):
        sales = self.env['retail.smart.sales']
        original, plans = type(sales)._cursor, []

        @contextlib.contextmanager
        def explaining(self):
            with original(self) as cur:
                yield _Explaining(cur, plans)

        with patch.object(type(sales), '_cursor', explaining):
            call(sales)
        return plans

    def _assert_read_once(self, name, call):
        plans = self._plans(call)
        self.assertTrue(plans, f"{name} ran no statement on the mirror")
        for statement, plan in plans:
            rereads = _rereads(plan)
            self.assertFalse(rereads, f"{name}: a subquery reads {rereads} once a row in\n{statement[:600]}")

    def test_no_page_reads_a_movement_table_once_a_row(self):
        for name in PAGES:
            with self.subTest(page=name):
                self._assert_read_once(name, lambda sales: sales.get_page(name, {'period': 'month'}))

    def test_the_stagnant_and_idle_lists_read_the_documents_once(self):
        drills = {'stagnant': {'filter': 'stagnant', 'bucket': 'all'}, 'never': {'filter': 'stagnant', 'bucket': 'never'},
                  'idle': {'filter': 'idle', 'days': 60}}
        for name, params in drills.items():
            with self.subTest(drill=name):
                self._assert_read_once(name, lambda sales: sales.drill('stock_items', params))

    def test_the_check_catches_the_stagnant_page_as_it_was(self):
        """The check itself, on the search the stagnant page ran: one read of
        stock_doc_line for each store item never sold, two on this chain."""
        def as_it_was(days):
            return (f"(coalesce(stock_item.last_pur_at >= CAST(%(snap)s AS date) - {int(days)}, false) OR EXISTS ("
                    f"SELECT 1 FROM stock_doc_line r WHERE r.sto_id = stock_item.sto_id "
                    f"AND r.item_id = ANY(stock_item.items) AND r.doc_type IN ({PURCHASE}, {STOCK_IN}, {TRANSFER_IN}) "
                    f"AND r.doc_day >= CAST(%(snap)s AS date) - {int(days)}))")

        model = type(self.env['retail.smart.sales'])
        with patch.object(model, '_received_since', staticmethod(as_it_was)):
            plans = self._plans(lambda sales: sales.get_page('stagnant', {'period': 'month'}))
        self.assertIn('stock_doc_line', {table for _s, plan in plans for table, _n in _rereads(plan)})

    def test_the_offer_test_looks_each_price_up_once(self):
        """The discounts page looked the period's lines' prices up twice, once for the offer test's
        days around the period and again for the period: `priced` is read
        from `around` now, so the block holds one price lookup, with a store chosen or not."""
        sales = self.env['retail.smart.sales']
        for stores in (None, [2]):
            ctes = sales._day_priced(stores, points=True)
            self.assertEqual(ctes.count('public.item_price p'), 1, stores)
            self.assertIn('FROM around WHERE business_day BETWEEN', ctes)
        self.assertEqual(sales._day_priced(None).count('public.item_price p'), 1)

    def test_every_offer_statement_reads_the_shared_table(self):
        """A statement that names anything of the classified block but `classified` runs the whole
        block itself (core/db.py `_SalesCursor._shared`). The discounts page's price points
        (features/control.py) joined `points` again: the block worked out a second time, and a nested
        loop over it, 269 s for the month. `classified` carries the point's
        cashiers and branches."""
        for name in PAGES:
            with self.subTest(page=name):
                for statement, _plan in self._plans(lambda sales: sales.get_page(name, {'period': 'month'})):
                    found = _SHARED.search(statement)
                    if found:
                        rest = statement[:found.start()] + statement[found.end():]
                        self.assertIsNone(_SHARED_INNER.search(rest), f"{name}: runs the block again in\n{rest[:600]}")
