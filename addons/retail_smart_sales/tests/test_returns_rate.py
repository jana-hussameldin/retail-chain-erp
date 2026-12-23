"""A branch's returns rate against its own normal, and the alert said at once,
on the made-up chain of tests/common.py plus the eight Saturdays before 3 October:

    Zayed (2) each of those Saturdays sells 10,000 and takes back 100: normal 1%. On 3 October it
                sells 10,000 more and takes back 400: 410 of 10,288, 3.99%
    Giza (3) the same normal, but 3 October sells only 105 and takes back 50: a quiet day, never
                an alert whatever its rate
"""
from datetime import date, timedelta
from unittest.mock import patch

import psycopg2

from odoo.tests import tagged
from odoo.tests.common import new_test_user

from odoo.addons.retail_smart_sales.models.features import control
from odoo.addons.retail_smart_sales.models.review.board import TOLD_PARAM

from .common import D_OCT, SalesMirrorCase
from .test_core import sell
from .test_review_board import give_back

DAY = {'period': 'custom', 'date_from': D_OCT.isoformat(), 'date_to': D_OCT.isoformat()}
ZAYED_KEY = f"2:{D_OCT}"


@tagged('post_install', '-at_install')
class TestReturnsRate(SalesMirrorCase):

    @classmethod
    def _fill(cls):
        super()._fill()
        cnx = psycopg2.connect(cls.dsn)
        cur = cnx.cursor()
        sth = 3000
        for week in range(1, 9):
            day = D_OCT - timedelta(days=7 * week)
            for sto in (2, 3):
                sell(cur, cls.sink, sth, day, sto, 500, 1000, 10, 8)
                give_back(cur, cls.sink, sth + 1, day, sto, 500, 10, 10, 63)
                sth += 2
        sell(cur, cls.sink, sth, D_OCT, 2, 500, 1000, 10, 8)
        give_back(cur, cls.sink, sth + 1, D_OCT, 2, 500, 40, 10, 63)
        give_back(cur, cls.sink, sth + 2, D_OCT, 3, 500, 5, 10, 63)
        cnx.commit()
        cnx.close()

    def setUp(self):
        super().setUp()
        self.Board = self.env['retail.sales.review']
        self.Board.search([]).unlink()
        self.env['ir.config_parameter'].sudo().set_param(TOLD_PARAM % 'returns_rate', False)
        self.admin = self.env.ref('base.user_admin')

    def told(self, user):
        """The lines OdooBot posted in `user`'s chats."""
        channels = self.env['discuss.channel'].sudo().search([('channel_member_ids.partner_id', '=',
                                                                user.partner_id.id)])
        return self.env['mail.message'].sudo().search([
            ('model', '=', 'discuss.channel'), ('res_id', 'in', channels.ids),
            ('author_id', '=', self.env.ref('base.partner_root').id)])

    def branch(self, page, name):
        return next(r for r in self.section(page, 'branches')['rows'] if r['name'] == name)

    # ------------------------------------------------------------------ the figures

    def test_the_normal_is_the_branch_own_same_weekdays(self):
        page = self.page('returns', **DAY)
        zayed, giza = self.branch(page, 'زايد'), self.branch(page, 'الجيزة')
        self.assertEqual((zayed['share'], zayed['normal'], zayed['above']), (3.99, 1.0, True))
        self.assertEqual(zayed['tones'], {'share': 'bad'})
        self.assertIsNone(zayed['drills']['normal'])
        # Giza's 3 October: 50 back of 105 sold, far above its 1%, but too small a day to say anything.
        self.assertEqual((giza['normal'], giza['above'], giza['tones']), (1.0, False, {}))
        rate = self.kpi(page, 'rate')
        self.assertEqual(rate['value'], round(460 / (10288 + 105 + 30) * 100, 2))
        self.assertIn('1.0%', rate['sub'])
        self.assertEqual(rate['tone'], 'bad')
        owner = self.page('owner', **DAY)
        row = next(r for r in self.section(owner, 'branches')['rows'] if r['name'] == 'زايد')
        self.assertEqual((row['returns_pct'], row['returns_normal'], row['tones']['returns_pct']), (3.99, 1.0, 'bad'))
        self.assertIsNone(row['drills']['returns_normal'])

    def test_above_only_past_both_margins(self):
        for constant, value in (('RATE_TIMES', 4.0), ('RATE_POINTS', 3.0), ('RATE_MIN_GROSS', 20000),
                                ('NORMAL_MIN_WEEKS', 9)):
            with self.subTest(constant=constant), patch.object(control, constant, value):
                self.assertFalse(self.branch(self.page('returns', **DAY), 'زايد')['above'])

    def test_zaki_names_the_branch_with_both_rates(self):
        notes = self.section(self.page('returns', **DAY), 'advice')['items']
        said = [n for n in notes if 'زايد' in n['text'] and 'normal' in n['text']]
        self.assertEqual(len(said), 1)
        self.assertIn('4.0%', said[0]['text'])
        self.assertIn('1.0%', said[0]['text'])
        self.assertFalse([n for n in notes if 'الجيزة' in n['text'] and 'normal' in n['text']])

    # ------------------------------------------------------------------ said at once, once

    def test_a_card_and_a_line_to_each_administrator_once(self):
        before = len(self.told(self.admin))
        self.Board._retail_sync_reviews(kinds=('returns_rate',))
        cards = self.Board.search([('kind', '=', 'returns_rate')])
        self.assertEqual(cards.mapped('key'), [ZAYED_KEY])
        self.assertEqual(round(cards.amount), 410)
        self.assertIn('زايد', cards.name)
        self.assertEqual(cards.action_open_rows()['params']['page'], 'returns')
        lines = self.told(self.admin)
        self.assertEqual(len(lines), before + 1)
        self.assertIn('زايد', lines[0].body)
        self.assertNotIn('الجيزة', lines[0].body)
        # The daily sync and the next watches read the same day: no second card, no second line.
        self.Board._retail_sync_reviews()
        self.Board._cron_retail_watch_returns_rate()
        self.assertEqual(len(self.Board.search([('kind', '=', 'returns_rate')])), 1)
        self.assertEqual(len(self.told(self.admin)), before + 1)

    def test_a_card_closed_is_not_raised_again_nor_said_again(self):
        self.Board._retail_sync_reviews(kinds=('returns_rate',))
        self.Board.search([('kind', '=', 'returns_rate')]).action_close()
        before = len(self.told(self.admin))
        self.Board._retail_sync_reviews(kinds=('returns_rate',))
        self.assertEqual(self.Board.search_count([('kind', '=', 'returns_rate'), ('state', '!=', 'closed')]), 0)
        self.assertEqual(len(self.told(self.admin)), before)

    def test_nobody_but_an_administrator_is_told(self):
        clerk = new_test_user(self.env, login='gss_rate_clerk', groups='base.group_user')
        self.Board._retail_sync_reviews(kinds=('returns_rate',))
        self.assertTrue(self.told(self.admin))
        self.assertFalse(self.told(clerk))


@tagged('post_install', '-at_install')
class TestReturnsNormalOfAMonth(SalesMirrorCase):
    """Zayed takes back 1% of 10,000 a day from April to June, and 2.2% every day of July. The whole
    of July is set against the weeks before it: none of its own days may lift its normal."""

    @classmethod
    def _fill(cls):
        super()._fill()
        cnx = psycopg2.connect(cls.dsn)
        cur = cnx.cursor()
        day, sth = date(2026, 4, 1), 5000
        while day <= date(2026, 7, 31):
            sell(cur, cls.sink, sth, day, 2, 500, 1000, 10, 8)
            give_back(cur, cls.sink, sth + 1, day, 2, 500, 22 if day.month == 7 else 10, 10, 63)
            day, sth = day + timedelta(days=1), sth + 2
        cnx.commit()
        cnx.close()

    def test_a_month_s_normal_is_read_before_the_month(self):
        start, end = date(2026, 7, 1), date(2026, 7, 31)
        Sales = self.env['retail.smart.sales']
        with Sales._cursor() as cur:
            totals = Sales._store_totals(cur, start, end, [2])
            zayed = Sales._returns_vs_normal(cur, start, end, [2], totals)[0][2]
        self.assertEqual((zayed['rate'], zayed['normal'], zayed['above']), (2.2, 1.0, True),
                         "the month's own days lifted its normal")
