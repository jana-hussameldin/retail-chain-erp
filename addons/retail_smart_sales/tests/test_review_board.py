"""The review board (models/review/board.py) against the made-up chain of tests/common.py and a few
more rows in the last complete week (27 September - 3 October):

    returns the account 27, which sells nothing, takes back 50 at Giza on 2 October
    loss Giza's till on 2 October is counted 20 short
    odd 60 sugar on one line at Zayed on 2 October (with Reva at 84 under its cost of 90
              on the 3rd, already in the chain)
    reorder oil (600) sold at Giza on 2 October and none left, nor sold on the 3rd: out; sugar at
              the new store 9 with no balance row, sold on the 3rd: running out
    discount the chain's Reva at 84 by Mariam (63) at Zayed, the day's price 105: her own
"""
from datetime import date, datetime, timedelta
from unittest.mock import patch

import psycopg2

from odoo.exceptions import AccessError, UserError
from odoo.service.model import call_kw
from odoo.tests import HttpCase, tagged
from odoo.tests.common import new_test_user
from odoo.tools import mute_logger

from .common import D_OCT, SalesMirrorCase
from .test_core import sell
from .test_screen import PRELUDE

BOARD = 'odoo.addons.retail_smart_sales.models.review.board'
D_TWO = date(2026, 10, 2)
WEEK = date(2026, 9, 27)
SHORT_TILL = 931


def give_back(cur, sink, sth, day, sto, item, qty, price, cashier):
    """One return invoice of one line, and the day's summaries for its store rebuilt."""
    month, net = f'{day:%y_%m}', qty * price
    cur.execute("INSERT INTO invoice (month, sth_id, doc_type, status, sto_id, cashier_id, doc_no, sold_at, "
                "business_day, total_value, net_value) VALUES (%s, %s, 17, 1, %s, %s, %s, %s, %s, %s, %s)",
                (month, sth, sto, cashier, str(sth), datetime.combine(day, datetime.min.time()) + timedelta(hours=15),
                 day, net, net))
    cur.execute("INSERT INTO invoice_line (month, sth_id, line_no, business_day, sto_id, doc_type, item_id, unit_id, "
                "qty, unit_factor, price, cost, net_value) VALUES (%s, %s, 1, %s, %s, 17, %s, 1, %s, 1, %s, 90, %s)",
                (month, sth, day, sto, item, qty, price, net))
    cur.execute("INSERT INTO payment VALUES (%s, %s, 1, %s, %s, 17, 0, %s)", (month, sth, day, sto, -net))
    for table in ('sales_day_store', 'sales_day_hour', 'sales_day_item', 'sales_day_unit'):
        cur.execute(f"DELETE FROM {table} WHERE business_day = %s AND sto_id = %s", (day, sto))
    for sql in sink._SUMMARIES:
        cur.execute(sql, (day, sto) * (sql.count('%s') // 2))


@tagged('post_install', '-at_install')
class TestReviewBoard(SalesMirrorCase):

    EXPECTED = {  # (kind, key): money at stake
        ('returns', 'cashier:27'): 50, ('discount', 'cashier:63'): 42, ('odd', 'below_cost:2'): 12,
        ('odd', 'big_qty:2'): 600, ('loss', 'cash_short:3'): 20, ('reorder', '3:600'): 6,
        ('reorder', '9:500'): 2,
    }

    @classmethod
    def _fill(cls):
        super()._fill()
        cnx = psycopg2.connect(cls.dsn)
        cur = cnx.cursor()
        sell(cur, cls.sink, 930, D_TWO, 2, 500, 60, 10, 8)
        sell(cur, cls.sink, SHORT_TILL, D_TWO, 3, 600, 4, 20, 15)
        cur.execute("UPDATE shift SET actual_cash = calc_cash - 20 WHERE ps_id = %s", (SHORT_TILL,))
        give_back(cur, cls.sink, 932, D_TWO, 3, 22773, 1, 50, 27)
        cnx.commit()
        cnx.close()

    def setUp(self):
        super().setUp()
        self.Board = self.env['retail.sales.review']
        self.Board.search([]).unlink()

    def sync(self):
        return self.Board._retail_sync_reviews()

    def card(self, kind, key, **extra):
        return self.Board.search([('kind', '=', kind), ('key', '=', key)] + [(k, '=', v) for k, v in extra.items()])

    def alerts(self, without=()):
        """The alerts of the newest backup, as the sync reads them, less the (kind, key)s in `without`."""
        Sales = self.env['retail.smart.sales']
        with Sales._cursor() as cur:
            alerts, read = self.Board._retail_review_alerts(cur)
        return [a for a in alerts if (a['kind'], a['key']) not in without], read

    # ------------------------------------------------------------------ filling the board

    def test_a_card_for_every_alert_the_pages_raise(self):
        counts = self.sync()
        cards = self.Board.search([])
        self.assertEqual({(c.kind, c.key): round(c.amount) for c in cards}, self.EXPECTED)
        self.assertEqual(counts, {'opened': len(self.EXPECTED), 'refreshed': 0, 'gone': 0})
        for card in cards:
            with self.subTest(card=card.key):
                self.assertEqual((card.state, card.still_open), ('todo', True))
                self.assertEqual((card.first_seen, card.last_seen), (D_OCT, D_OCT))
                self.assertTrue(card.name)
                self.assertFalse(card.reviewed_by or card.closed_by)
        # The control pages read the last complete week, reorder its speed window.
        self.assertEqual(self.card('loss', 'cash_short:3').facts['start'], WEEK.isoformat())
        self.assertEqual(self.card('reorder', '3:600').facts['start'], (D_OCT - timedelta(days=13)).isoformat())
        self.assertIn('محمد ربيع', self.card('returns', 'cashier:27').name)
        self.assertIn('without selling', self.card('returns', 'cashier:27').name)
        self.assertIn('مريم حسن', self.card('discount', 'cashier:63').name)
        self.assertIn('Sold below cost', self.card('odd', 'below_cost:2').name)
        self.assertIn('is out', self.card('reorder', '3:600').name)
        self.assertIn('runs out', self.card('reorder', '9:500').name)
        self.assertEqual(self.card('loss', 'cash_short:3').branch, 'الجيزة')

    def test_a_card_opens_the_rows_behind_its_figure(self):
        self.sync()
        Sales = self.env['retail.smart.sales']
        for kind, key in self.EXPECTED:
            card = self.card(kind, key)
            with self.subTest(card=key):
                action = card.action_open_rows()
                self.assertEqual(action['tag'], 'retail_smart_sales')
                self.assertEqual(action['params']['filters']['date_to'], D_OCT.isoformat())
                drill = action['params']['drill']
                self.assertTrue(Sales.drill(drill['kind'], drill['params'])['rows'])
                # The page it names is a Smart Sales page, and the tab it names one of its tabs.
                page = Sales.get_page(action['params']['page'], action['params']['filters'])
                if action['params']['tab']:
                    self.assertIn(action['params']['tab'], [t['id'] for t in page['tabs']])

    def test_a_second_sync_changes_nothing(self):
        self.sync()
        before = {c.id: (c.key, c.amount, c.state, c.still_open, c.last_seen) for c in self.Board.search([])}
        counts = self.sync()
        self.assertEqual(counts, {'opened': 0, 'refreshed': len(self.EXPECTED), 'gone': 0})
        self.assertEqual({c.id: (c.key, c.amount, c.state, c.still_open, c.last_seen)
                          for c in self.Board.search([])}, before)

    def test_moving_a_card_records_who_and_when_and_a_sync_never_moves_it_back(self):
        self.sync()
        reviewer = new_test_user(self.env, login='gss_review_one', groups='base.group_system')
        closer = new_test_user(self.env, login='gss_review_two', groups='base.group_system')
        discount, loss = self.card('discount', 'cashier:63'), self.card('loss', 'cash_short:3')
        discount.with_user(reviewer).action_mark_reviewed()
        self.assertEqual((discount.state, discount.reviewed_by), ('reviewed', reviewer))
        self.assertTrue(discount.reviewed_on)
        discount.with_user(closer).write({'state': 'closed', 'note': "Spoken to"})
        self.assertEqual((discount.reviewed_by, discount.closed_by), (reviewer, closer))
        # Straight to closed: the one who closed it reviewed it.
        loss.with_user(closer).action_close()
        self.assertEqual((loss.state, loss.reviewed_by, loss.closed_by), ('closed', closer, closer))
        returns = self.card('returns', 'cashier:27')
        returns.with_user(reviewer).action_mark_reviewed()
        returns.with_context(retail_review_sync=True).amount = 1

        self.sync()
        self.env.flush_all()
        self.env.cr.precommit.run()
        self.assertEqual((discount.state, discount.closed_by, discount.note), ('closed', closer, "Spoken to"))
        self.assertEqual((returns.state, returns.reviewed_by, returns.amount), ('reviewed', reviewer, 50))
        self.assertEqual(self.Board.search_count([]), len(self.EXPECTED))
        self.assertTrue(discount.message_ids.tracking_value_ids, "the chatter keeps who moved it")

        discount.with_user(reviewer).action_reopen()
        self.assertEqual(discount.state, 'todo')
        self.assertFalse(discount.reviewed_by or discount.closed_by or discount.closed_on)

    def test_who_reviewed_or_closed_is_never_typed_in(self):
        self.sync()
        card = self.card('discount', 'cashier:63')
        for field in ('reviewed_by', 'closed_by'):
            with self.subTest(field=field), self.assertRaises(UserError):
                card.write({field: self.env.uid})
        with self.assertRaises(UserError):
            card.write({'closed_on': datetime(2026, 10, 1)})

    def test_one_live_card_per_alert(self):
        self.sync()
        with self.assertRaises(psycopg2.errors.UniqueViolation), self.cr.savepoint(), mute_logger('odoo.sql_db'):
            self.Board.create({'kind': 'discount', 'key': 'cashier:63', 'subject': 'x'})

    # ------------------------------------------------------------------ a closed card

    def test_a_closed_alert_still_raised_is_the_same_occurrence(self):
        self.sync()
        card = self.card('discount', 'cashier:63')
        card.action_close()
        self.sync()
        self.assertEqual(self.card('discount', 'cashier:63'), card)
        self.assertEqual((card.state, card.still_open), ('closed', True))

    def test_an_alert_that_went_away_and_came_back_is_a_new_card(self):
        self.sync()
        card = self.card('discount', 'cashier:63')
        card.action_close()
        alerts, read = self.alerts(without={('discount', 'cashier:63')})
        self.assertEqual(self.Board._retail_file_reviews(alerts, read)['gone'], 1)
        self.assertFalse(card.still_open)
        reviewed = self.card('loss', 'cash_short:3')
        reviewed.action_mark_reviewed()
        self.sync()
        cards = self.card('discount', 'cashier:63')
        self.assertEqual(len(cards), 2)
        new = cards - card
        self.assertEqual((new.state, new.still_open, card.state), ('todo', True, 'closed'))
        # A card that was not closed keeps its place, wherever its alert went in between.
        self.assertEqual(self.card('loss', 'cash_short:3'), reviewed)
        self.assertEqual(reviewed.state, 'reviewed')

    def test_an_alert_raised_by_days_after_the_close_is_a_new_card(self):
        self.sync()
        card = self.card('loss', 'cash_short:3')
        card.action_close()
        # Closed on 26 September: all of the week to 3 October came after it.
        self.env.flush_all()
        self.env.cr.execute("UPDATE retail_sales_review SET closed_on = '2026-09-26 10:00' WHERE id = %s",
                            (card.id,))
        self.env.invalidate_all()
        self.sync()
        self.assertEqual(len(self.card('loss', 'cash_short:3')), 2)
        self.assertEqual(len(self.card('loss', 'cash_short:3', state='todo')), 1)

    def test_a_kind_that_could_not_be_read_keeps_its_cards(self):
        self.sync()
        alerts, read = self.alerts()
        counts = self.Board._retail_file_reviews([a for a in alerts if a['kind'] != 'odd'], read - {'odd'})
        self.assertEqual(counts['gone'], 0)
        self.assertTrue(all(self.Board.search([('kind', '=', 'odd')]).mapped('still_open')))

    def test_nothing_is_filed_while_the_agent_writes_the_mirror(self):
        cnx = psycopg2.connect(self.dsn)
        cnx.autocommit = True
        cnx.cursor().execute("INSERT INTO sync_run (status) VALUES ('running') RETURNING run_id")
        run = cnx.cursor()
        try:
            self.assertIsNone(self.sync())
            self.assertFalse(self.Board.search([]))
            action = call_kw(self.Board, 'action_refresh_reviews', [[]], {})
            self.assertEqual(action['params']['type'], 'warning')
        finally:
            run.execute("DELETE FROM sync_run WHERE status = 'running'")
            cnx.close()

    # ------------------------------------------------------------------ bounds, access and screens

    def test_a_sync_opens_at_most_the_largest_alerts_of_each_kind(self):
        with patch(f'{BOARD}.REVIEW_TOP', 1):
            self.sync()
        for kind in ('odd', 'reorder'):
            self.assertEqual(self.Board.search_count([('kind', '=', kind)]), 1)
        self.assertTrue(self.card('odd', 'big_qty:2'))
        self.assertTrue(self.card('reorder', '3:600'))
        # A card already on the board is refreshed whatever its rank; the rest wait for a place.
        self.sync()
        self.assertEqual(self.Board.search_count([]), len(self.EXPECTED))

    def test_the_board_is_the_administrator_s_alone(self):
        self.sync()
        for groups in ('base.group_user', 'base.group_user,base.group_erp_manager'):
            user = new_test_user(self.env, login=f'gss_review_{len(groups)}', groups=groups)
            with self.subTest(groups=groups):
                with self.assertRaises(AccessError):
                    self.Board.with_user(user).search([])
                with self.assertRaises(AccessError):
                    call_kw(self.Board.with_user(user), 'action_refresh_reviews', [[]], {})
        self.assertFalse(self.env.ref('retail_smart_sales.menu_smart_sales_review').with_user(user)
                         ._filter_visible_menus())

    def test_the_refresh_button_and_the_cron_fill_the_board(self):
        action = call_kw(self.Board, 'action_refresh_reviews', [[]], {})
        self.assertEqual(action['params']['type'], 'success')
        self.assertEqual(action['params']['next']['tag'], 'soft_reload')
        self.assertEqual(self.Board.search_count([]), len(self.EXPECTED))
        self.Board.search([]).unlink()
        cron = self.env.ref('retail_smart_sales.cron_sync_reviews')
        self.assertTrue(cron.active)
        self.assertEqual(cron.user_id, self.env.ref('base.user_root'))
        self.Board.with_user(cron.user_id)._cron_retail_sync_reviews()
        self.assertEqual(self.Board.search_count([]), len(self.EXPECTED))

    def test_the_kanban_opens_with_every_column(self):
        self.sync()
        self.card('loss', 'cash_short:3').action_close()
        action = self.env.ref('retail_smart_sales.action_retail_sales_review')
        self.assertEqual(action.view_mode.split(',')[0], 'kanban')
        views = self.Board.get_views([(False, 'kanban'), (False, 'list'), (False, 'form'), (False, 'search')])
        self.assertIn('default_group_by="state"', views['views']['kanban']['arch'])
        # The kanban asks with read_group_expand, which opens a column for every stage.
        board = self.Board.with_context(read_group_expand=True).web_read_group(
            [], ['state'], auto_unfold=True, unfold_read_specification={'name': {}, 'amount': {}, 'kind': {}})
        groups = {g['state']: g for g in board['groups']}
        self.assertEqual(set(groups), {'todo', 'reviewed', 'closed'})
        self.assertEqual(groups['reviewed']['__count'], 0)
        self.assertEqual(groups['closed']['__count'], 1)
        self.assertTrue(all(r['name'] for r in groups['todo']['__records']))


@tagged('post_install', '-at_install')
class TestReviewBoardScreen(SalesMirrorCase, HttpCase):

    def test_a_card_opens_its_page_on_its_days_with_its_rows(self):
        Board = self.env['retail.sales.review']
        Board.search([]).unlink()
        Board._retail_sync_reviews()
        card = Board.search([('kind', '=', 'discount'), ('key', '=', 'cashier:63')])
        self.assertTrue(card)
        action = self.env.ref('retail_smart_sales.action_retail_sales_review')
        code = """(async () => {
            %s
            try {
                const open = await until("the card's form", () => $("button[name=action_open_rows]"));
                open.click();
                await until("the rows behind the card", () => $(".gss_drill_body tbody tr"));
                await settled();
                check("one level of rows", crumbs() === 1);
                check("the page reads the card's days, not the month", scope().includes("2026-09-27"));
                check("the rows are listed", $$(".gss_drill_body tbody tr").length > 0);
                console.log("test successful");
            } catch (error) {
                console.error(error.message);
            }
        })();""" % PRELUDE
        self.browser_js(f'/odoo/action-{action.id}/{card.id}', code, login='admin', timeout=90)
