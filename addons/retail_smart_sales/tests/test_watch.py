"""The alerts said at once besides the returns rate, on the made-up chain of
tests/common.py plus, on the eight Saturdays before 3 October (the last complete day):

    Zayed (2) sells 20,000 each of them; on 3 October it sells about 2,200: a sharp drop
    Giza (3) sells 5,000 each of them: under the floor, whatever it sells on 3 October
    Maadi (5) sells 20,000 each of them and has no figures on 3 October: a missing backup, never
                 a drop
    cashier 70 rings up one Reva at its price each of them, and 20 at 80 on 3 October (the
                 day's price is 105): 500 EGP given up against a normal of nothing
    cashier 71 the same, but 4 at 75 on 3 October: 120 EGP, under the money floor
    rice (800) sells 20,000 in Zayed on 1 October and has nothing left: out and still asked for,
                 1,429 EGP a day; the chain's other out items sell a few pounds a day
"""
from datetime import date, timedelta
from unittest.mock import patch

import psycopg2

from odoo.tests import tagged

from odoo.addons.retail_smart_sales.models.features import watch
from odoo.addons.retail_smart_sales.models.review import board
from odoo.addons.retail_smart_sales.models.review.board import TOLD_PARAM, WATCHED

from .common import D_OCT, SalesMirrorCase
from .test_core import sell

DAY = {'period': 'custom', 'date_from': D_OCT.isoformat(), 'date_to': D_OCT.isoformat()}


@tagged('post_install', '-at_install')
class TestWatch(SalesMirrorCase):

    @classmethod
    def _fill(cls):
        super()._fill()
        cnx = psycopg2.connect(cls.dsn)
        cur = cnx.cursor()
        cur.execute("INSERT INTO store VALUES (5, 'مخزن المعادي', 1)")
        # Maadi's sugar is in stock: its days without figures are a missing backup, not an empty shelf.
        cur.execute("INSERT INTO stock_item (sto_id, item_id, balance, avg_cost, last_sale_at) "
                    "VALUES (5, 500, 1000, 8, '2026-09-26')")
        cur.execute("INSERT INTO cashier VALUES (70, 'سعيد كامل'), (71, 'هالة سمير')")
        cur.execute("INSERT INTO item (item_id, name, sector_id, dept_id) VALUES (800, 'أرز مصري', 2, 31)")
        sth = 5000
        for week in range(1, 9):
            day = D_OCT - timedelta(days=7 * week)
            for sto, value in ((2, 20000), (3, 5000), (5, 20000)):
                sell(cur, cls.sink, sth, day, sto, 500, value // 10, 10, 8)
                sth += 1
            for cashier in (70, 71):
                sell(cur, cls.sink, sth, day, 2, 22773, 1, 145, 90, cashier=cashier)
                sth += 1
        sell(cur, cls.sink, sth, D_OCT, 2, 22773, 20, 80, 90, cashier=70)
        sell(cur, cls.sink, sth + 1, D_OCT, 2, 22773, 4, 75, 90, cashier=71)
        sell(cur, cls.sink, sth + 2, date(2026, 10, 1), 2, 800, 100, 200, 150)
        cnx.commit()
        cnx.close()

    def setUp(self):
        super().setUp()
        self.Board = self.env['retail.sales.review']
        self.Board.search([]).unlink()
        for kind in WATCHED:
            self.env['ir.config_parameter'].sudo().set_param(TOLD_PARAM % kind, False)
        self.admin = self.env.ref('base.user_admin')

    def told(self):
        channels = self.env['discuss.channel'].sudo().search([('channel_member_ids.partner_id', '=',
                                                                self.admin.partner_id.id)])
        return self.env['mail.message'].sudo().search([
            ('model', '=', 'discuss.channel'), ('res_id', 'in', channels.ids),
            ('author_id', '=', self.env.ref('base.partner_root').id)], order='id')

    def keys(self, kind):
        return self.Board.search([('kind', '=', kind)]).mapped('key')

    # ------------------------------------------------------------------ past the thresholds only

    def test_each_alert_once_past_its_thresholds(self):
        before = self.told()
        self.Board._retail_sync_reviews(kinds=WATCHED)
        # Zayed alone: Giza is under the floor and Maadi has no figures on the day.
        self.assertEqual(self.keys('sales_drop'), [f"2:{D_OCT}"])
        self.assertEqual(self.keys('discount_spike'), [f"70:{D_OCT}"])
        spike = self.Board.search([('kind', '=', 'discount_spike')])
        self.assertEqual(round(spike.amount), 500)
        self.assertEqual(spike.action_open_rows()['params']['page'], 'discounts')
        drop = self.Board.search([('kind', '=', 'sales_drop')])
        self.assertEqual(drop.action_open_rows()['params']['page'], 'owner')
        self.assertIn('زايد', drop.name)
        lines = self.told() - before
        bodies = ' '.join(lines.mapped('body'))
        # One message a kind with something to say: the drop, the cashier and the rice.
        self.assertEqual(len(lines), 3)
        self.assertIn('سعيد كامل', bodies)
        self.assertNotIn('هالة سمير', bodies)
        self.assertIn('أرز مصري', bodies)
        self.assertNotIn('زيت عباد', bodies)
        self.assertNotIn('المعادي', bodies)
        self.assertNotIn('الجيزة', bodies)
        # The daily sync and the half-hourly watch read the same day: nothing new, nothing said again.
        self.Board._retail_sync_reviews()
        self.Board._cron_retail_watch()
        self.assertEqual(len(self.told() - before), 3)
        self.assertEqual(len(self.keys('sales_drop')), 1)

    def test_nothing_under_the_thresholds(self):
        before = self.told()
        with patch.object(watch, 'DROP_SHARE', 0.05), patch.object(watch, 'DISCOUNT_MIN', 1000), \
                patch.object(board, 'OUT_MIN_A_DAY', 10 ** 6):
            self.Board._retail_sync_reviews(kinds=WATCHED)
        self.assertFalse(self.keys('sales_drop') + self.keys('discount_spike'))
        self.assertFalse(self.told() - before)
        # The reorder cards are still filed: only the chat line has a floor.
        self.assertTrue(self.keys('reorder'))

    def test_no_normal_no_alert(self):
        with patch.object(watch, 'NORMAL_MIN_WEEKS', 9):
            self.Board._retail_sync_reviews(kinds=('sales_drop', 'discount_spike'))
        self.assertFalse(self.keys('sales_drop') + self.keys('discount_spike'))

    def test_a_message_lists_the_top_ones_only(self):
        before = self.told()
        with patch.object(board, 'TELL_TOP', 0):
            self.Board._retail_sync_reviews(kinds=('sales_drop',))
        line = self.told() - before
        self.assertEqual(len(line), 1)
        self.assertNotIn('زايد', line.body)
        self.assertIn('1', line.body)

    def test_the_watch_reads_a_day_once(self):
        self.Board._cron_retail_watch()
        self.assertEqual(self.keys('discount_spike'), [f"70:{D_OCT}"])
        with patch.object(type(self.env['retail.smart.sales']), '_discounts_vs_normal',
                          side_effect=AssertionError("read again")):
            self.Board._cron_retail_watch()

    def test_a_past_day_is_read_once_a_sync(self):
        """The weeks before a single day are the same for every page, language and branch until the
        next sync: read once, and read again after it."""
        Sales = type(self.env['retail.smart.sales'])
        sales = self.env['retail.smart.sales']
        day = D_OCT - timedelta(days=7)
        with sales._cursor() as cur:
            first = sales._given_up_by_cashier(cur, day)
        self.assertIn(70, first)
        with patch.object(Sales, '_day_priced', side_effect=AssertionError("read again")), sales._cursor() as cur:
            self.assertEqual(sales._given_up_by_cashier(cur, day), first)
        cnx = psycopg2.connect(self.dsn)
        cnx.cursor().execute("INSERT INTO sync_run (status, finished_at) VALUES ('ok', now())")
        cnx.commit()
        cnx.close()
        with patch.object(Sales, '_day_priced', wraps=sales._day_priced) as read, sales._cursor() as cur:
            self.assertEqual(sales._given_up_by_cashier(cur, day), first)
        self.assertEqual(read.call_count, 1, "the next sync reads the day again")

    # ------------------------------------------------------------------ Zaki says the same on the page

    def test_zaki_on_a_single_day(self):
        owner = self.page('owner', **DAY)
        zayed = next(r for r in self.section(owner, 'branches')['rows'] if r['name'] == 'زايد')
        self.assertTrue(zayed['dropped'])
        self.assertEqual(zayed['tones'].get('net'), 'bad')
        said = [n['text'] for n in self.section(owner, 'top')['items']]
        self.assertTrue([t for t in said if 'زايد' in t and '20,' in t])
        discounts = self.page('discounts', **DAY)
        said = [n['text'] for n in self.section(discounts, 'advice')['items']]
        self.assertTrue([t for t in said if 'سعيد كامل' in t])
        self.assertFalse([t for t in said if 'هالة سمير' in t])
        # A longer period has its own comparison: no weekday normal on it.
        week = self.page('owner', period='custom', date_from=(D_OCT - timedelta(days=6)).isoformat(),
                         date_to=D_OCT.isoformat())
        self.assertFalse([r for r in self.section(week, 'branches')['rows'] if r.get('dropped')])
