"""Items True5 holds twice under one name, counted as one once approved (review/merges.py): offered
by name and unit size, never applied before the administrator says so, and never written to True5."""
import psycopg2

from odoo import Command
from odoo.exceptions import AccessError
from odoo.tests import tagged
from odoo.tests.common import new_test_user

from odoo.addons.retail_smart_sales.models.core.sections import _drill

from .common import D_OCT, SalesMirrorCase
from .test_acceptance import PERIODS, FiguresAddUp, G8ChainCase
from .test_core import sell


@tagged('post_install', '-at_install')
class TestMerges(SalesMirrorCase):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cnx = psycopg2.connect(cls.dsn)
        cur = cnx.cursor()
        # The same oil typed in twice (a ta marbuta typed as a ha in one), and its carton: a family, not
        # a duplicate. And a ghee typed in twice word for word, a space more in one: a 100% match.
        cur.execute("INSERT INTO item (item_id, name, sector_id, dept_id) VALUES "
                    "(9900, 'زيت ذرة كريستال 1 لتر', 2, 31), (9901, 'زيت ذره كريستال 1 لتر', 2, 31), "
                    "(9902, 'زيت ذرة كريستال 1 لتر', 2, 31), "
                    "(9903, 'سمنة الهانم 1 كجم', 2, 31), (9904, 'سمنة  الهانم 1 كجم', 2, 31)")
        cur.execute("INSERT INTO item_code (ic_id, item_id, code, code_type, unit_id, unit_factor) VALUES "
                    "(990, 9900, '99001', 0, 1, 1), (991, 9901, '99002', 0, 1, 1), (992, 9902, '99003', 0, 1, 12), "
                    "(993, 9903, '99004', 0, 1, 1), (994, 9904, '99005', 0, 1, 1)")
        sell(cur, cls.sink, 9900, D_OCT, 2, 9900, 3, 80, 60)
        sell(cur, cls.sink, 9901, D_OCT, 3, 9901, 2, 80, 60)
        # Five of one and three of the other on the same shelf.
        cur.execute("INSERT INTO stock_item (sto_id, item_id, balance, avg_cost) VALUES (2, 9900, 5, 60), (2, 9901, 3, 60)")
        cnx.commit()
        cnx.close()
        cls.Merge = cls.env['retail.sales.merge']

    def search(self, term):
        found = self.env['retail.smart.sales'].search_items(term, {'period': 'month', 'branch_ids': []})
        return [r for g in found['groups'] if g['kind'] == 'name' for r in g['rows']]

    def test_the_same_name_in_the_same_size_is_offered_and_waits(self):
        self.assertGreaterEqual(self.Merge._retail_sync_merges()['new'], 1)
        merge = self.Merge.search([('key', '=', '9900,9901')])
        self.assertEqual((merge.state, merge.main_item_id), ('pending', 9900))
        # Waiting changes nothing: two cards, each its own sales.
        self.assertEqual(len([r for r in self.search('كريستال') if r['item_id'] in (9900, 9901)]), 2)

    def test_the_same_name_word_for_word_is_approved_at_once(self):
        """The ghee's two names
        are one word for word: approved by OdooBot, saying why. The oil's are a letter apart: waiting."""
        counts = self.Merge._retail_sync_merges()
        ghee = self.Merge.search([('key', '=', '9903,9904')])
        self.assertEqual((ghee.state, ghee.decided_by), ('approved', self.env.ref('base.user_root')))
        self.assertIn('word for word', ghee.message_ids[0].body)
        self.assertEqual(self.Merge.search([('key', '=', '9900,9901')]).state, 'pending')
        self.assertEqual(counts['approved'], 1)
        # Rejected, it stays rejected: a refresh approves only what waits.
        ghee.action_reject()
        self.assertEqual(self.Merge._retail_sync_merges()['approved'], 0)
        self.assertEqual(ghee.state, 'rejected')

    def test_an_approved_merge_is_one_product_in_smart_sales_only(self):
        self.Merge._retail_sync_merges()
        self.Merge.search([('key', '=', '9900,9901')]).action_approve()
        oil = [r for r in self.search('كريستال') if r['item_id'] in (9900, 9901)]
        self.assertEqual(len(oil), 1)
        self.assertEqual((oil[0]['item_id'], oil[0]['sales'], oil[0]['merged']), (9900, 400.0, 2))
        # The analysis reads both as one, and its invoices hold both items' lines.
        drill = self.drill(_drill('item', item_id=9901, stores=None, start='2026-10-01', end='2026-10-31'))
        facts = {f['key']: f['value'] for f in drill['facts']}
        self.assertEqual((facts['net'], facts['balance']), (400.0, 8.0))
        self.assertEqual({r['drill']['params']['item_id'] for r in drill['rows'] if r['drill']}, {9900})
        lines = [line for r in drill['rows'] if r['drill'] for line in self.drill(r['drill'])['rows']]
        self.assertEqual(len(lines), 2)
        # Every other page reads them merged too: one row on the items page.
        by_value = self.section(self.page('items'), 'by_value')['rows']
        oil = [r for r in by_value if r['name'] == 'زيت ذرة كريستال 1 لتر']
        self.assertEqual(len(oil), 1)
        self.assertNotIn('زيت ذره كريستال 1 لتر', [r['name'] for r in by_value])
        # The best products count them once.
        best = self.section(self.page('best'), 'best_items')['rows']
        self.assertEqual(sum(1 for r in best if r['name'] == 'زيت ذرة كريستال 1 لتر'), 1)
        # The merge is read, never written: the mirror itself still holds both items.
        cnx = psycopg2.connect(self.dsn)
        cur = cnx.cursor()
        cur.execute("SELECT count(*) FROM item WHERE item_id IN (9900, 9901)")
        self.assertEqual(cur.fetchone()[0], 2)
        cnx.close()
        # Rejected, they are two again.
        self.Merge.search([('key', '=', '9900,9901')]).action_reject()
        self.assertEqual(len([r for r in self.search('كريستال') if r['item_id'] in (9900, 9901)]), 2)

    def test_a_merge_adds_up_only_the_items_it_touches(self):
        """The merged views added up the whole table in every statement that read it, whatever it
        asked for -- 584,000 day lines for 40 offers' items, 5 s, and the owner's page 70 s
. Only the merged items' rows reach the GROUP BY now; every other
        row is read from the table as it is."""
        self.Merge._retail_sync_merges()
        self.Merge.search([('key', '=', '9900,9901')]).action_approve()

        def fed_to_a_sum(plan):
            nodes = [plan]
            for node in nodes:
                nodes += node.get('Plans', [])
            return max([child['Actual Rows'] * child['Actual Loops'] for node in nodes
                        if node['Node Type'] == 'Aggregate' for child in node.get('Plans', [])], default=0)

        cnx = psycopg2.connect(self.dsn)
        mirror = cnx.cursor()
        with self.env['retail.smart.sales']._cursor() as cur:
            for table in ('sales_day_item', 'stock_item'):
                mirror.execute(f"SELECT count(*), count(*) FILTER (WHERE item_id IN (9900, 9901)) FROM {table}")
                rows, merged = mirror.fetchone()
                self.assertGreater(rows, merged, table)
                cur.execute(f"EXPLAIN (ANALYZE, FORMAT JSON) SELECT s.* FROM unnest(ARRAY[500, 9900]) AS o(item) "
                            f"JOIN {table} s ON s.item_id = o.item")
                self.assertLessEqual(fed_to_a_sum(cur.fetchone()[0][0]['Plan']), merged, table)
            # And the merged item is still one row of both, five and three on the same shelf.
            cur.execute("SELECT balance FROM stock_item WHERE sto_id = 2 AND item_id IN (9900, 9901)")
            self.assertEqual(cur.fetchall(), [(8.0,)])
        cnx.close()

    def test_the_decisions_page_gathers_what_waits_for_the_administrator(self):
        self.Merge._retail_sync_merges()
        page = self.page('decisions')
        merges = next(k for k in page['kpis'] if k['key'] == 'merges')
        waiting = self.Merge.search_count([('state', '=', 'pending'), ('still_found', '=', True)])
        self.assertEqual((merges['value'], merges['action']), (waiting, 'retail_smart_sales.action_retail_sales_merge'))
        row = next(r for r in self.section(page, 'waiting')['rows']
                   if r['action']['res_model'] == 'retail.sales.merge' and r['name'] == 'زيت ذرة كريستال 1 لتر')
        self.assertEqual(row['sales'], 400.0)
        # Decided, it leaves the page at once: the page is never kept.
        self.Merge.search([]).action_reject()
        self.assertEqual(next(k for k in self.page('decisions')['kpis'] if k['key'] == 'merges')['value'], 0)

    def test_only_the_administrator_decides(self):
        ceo = new_test_user(self.env, login='gss_merge_ceo', groups='base.group_user,ar_hr.group_ceo')
        with self.assertRaises(AccessError):
            self.env['retail.smart.sales'].with_user(ceo).get_page('decisions', {'period': 'month'})


@tagged('post_install', '-at_install')
class TestMergedFiguresAddUp(FiguresAddUp, G8ChainCase):
    """Every page and every drill read through the merged views (core/db.py) still add up to what
    they open: the oil and the cheese of the acceptance chain merged, the oil shown."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.env['retail.sales.merge'].create({
            'key': '600,710', 'name': 'زيت', 'main_item_id': 600, 'state': 'approved',
            'member_ids': [Command.create({'item_id': 600}), Command.create({'item_id': 710})]})

    def test_every_figure_adds_up_with_two_items_merged(self):
        self.assertEqual(self.env['retail.sales.merge']._merge_map(), {600: 600, 710: 600})
        with self.env['retail.smart.sales']._cursor() as cur:
            cur.execute("SELECT count(*) FROM item WHERE item_id IN (600, 710)")
            self.assertEqual(cur.fetchone()[0], 1)
            # A line is one row merged or not, read in one scan: as a UNION ALL the planner lost the
            # table's statistics and the pages passed the timeout under 373 merges.
            cur.execute("SELECT pg_get_viewdef('invoice_line'::regclass)")
            self.assertNotIn('UNION', cur.fetchone()[0].upper())
            cur.execute("SELECT count(*), count(*) FILTER (WHERE item_id = 600), "
                        "count(*) FILTER (WHERE orig_item_id = 710) FROM invoice_line")
            merged = cur.fetchone()
            cur.execute("SELECT count(*), count(*) FILTER (WHERE item_id IN (600, 710)), "
                        "count(*) FILTER (WHERE item_id = 710) FROM public.invoice_line")
            self.assertEqual(merged, cur.fetchone())
        self.take_every_figure_apart(PERIODS[:2])
