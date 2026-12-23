"""The weekly report to the owner, on the made-up chain of
retail_smart_sales/tests/common.py plus the week of 26 September - 2 October and the days it is
compared with (27 August - 2 September):

    Zayed (2) 500 on 27 August and 1,000 on 30 September: up on the days compared
    Giza (3) 400 on 27 August and 200 on 1 October: down
The backup is whole up to Saturday 3 October, so that Friday's week is the one due on that Saturday.
"""
from datetime import date, datetime
from unittest.mock import patch

import psycopg2

from odoo.exceptions import UserError
from odoo.tests import tagged

from odoo.addons.retail_reports.wizards.retail_report_sales import (
    CRONS, WEEK_CRON, WEEK_SENT_PARAM, WEEK_TOLD_PARAM,
)
from odoo.addons.retail_smart_sales.tests.common import D_OCT, SalesMirrorCase
from odoo.addons.retail_smart_sales.tests.test_core import sell

FRIDAY = date(2026, 10, 2)
WEEK = {'report_kind': 'weekly', 'date_from': date(2026, 9, 26), 'date_to': FRIDAY}


@tagged('post_install', '-at_install')
class TestWeeklySales(SalesMirrorCase):

    @classmethod
    def _fill(cls):
        super()._fill()
        cnx = psycopg2.connect(cls.dsn)
        cur = cnx.cursor()
        for sth, (day, sto, qty) in enumerate([(date(2026, 8, 27), 2, 50), (date(2026, 8, 27), 3, 40),
                                               (date(2026, 9, 30), 2, 100), (date(2026, 10, 1), 3, 20)], 7000):
            sell(cur, cls.sink, sth, day, sto, 500, qty, 10, 8)
        cnx.commit()
        cnx.close()

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.Wizard = cls.env['retail.report.sales']
        cls.admin = cls.env.ref('base.user_admin')

    def setUp(self):
        super().setUp()
        Params = self.env['ir.config_parameter'].sudo()
        Params.set_param(WEEK_SENT_PARAM, False)
        Params.set_param(WEEK_TOLD_PARAM, False)

    def _at(self, day, hour, minute=15):
        tz = self.env['ar.daily.attendance']._local_timezone()
        moment = datetime(day.year, day.month, day.day, hour, minute, tzinfo=tz)
        return patch.object(type(self.Wizard), '_retail_now', lambda self: moment)

    def _weekly(self):
        chats = self.env['discuss.channel'].sudo().search([
            ('channel_type', '=', 'chat'), ('channel_member_ids.partner_id', '=', self.admin.partner_id.id)])
        return self.env['ir.attachment'].sudo().search([
            ('res_model', '=', 'discuss.channel'), ('res_id', 'in', chats.ids), ('mimetype', '=', 'application/pdf'),
            ('name', 'ilike', FRIDAY.isoformat())])

    # ------------------------------------------------------------------ what it says

    def test_the_week_on_one_sheet(self):
        sheet = self.Wizard.create(WEEK)._sheet_values()
        cards = {card['label']: card for card in sheet['cards']}
        best, weakest = sheet['cards'][1], sheet['cards'][2]
        self.assertEqual((best['value'], best['delta_tone']), ('زايد', 'ok'))
        self.assertEqual((weakest['value'], weakest['delta_tone']), ('الجيزة', 'bad'))
        self.assertEqual(len(cards), 8)
        rows = {row['name']: row for row in sheet['groups'][0]['rows']}
        self.assertEqual(rows['زايد']['net'], 1000)
        self.assertEqual(rows['الجيزة']['net'], 200)
        self.assertEqual([c['key'] for c in sheet['columns']], ['name', 'net', 'growth', 'returns_pct',
                                                                  'returns_normal'])
        self.assertTrue(sheet['notes'])
        html, _type = self.env['ir.actions.report']._render_qweb_html(
            'retail_reports.action_report_sales', self.Wizard.create(WEEK).ids)
        self.assertIn('زايد'.encode(), html)

    # ------------------------------------------------------------------ sent once, when whole

    def test_saturday_sends_the_week_once(self):
        before = len(self._weekly())
        with self._at(D_OCT, 10):
            told = self.Wizard._cron_retail_sales_weekly()
        self.assertIn(self.admin, told)
        self.assertEqual(len(self._weekly()), before + 1)
        self.assertEqual(self.env['ir.config_parameter'].sudo().get_param(WEEK_SENT_PARAM), FRIDAY.isoformat())
        with self._at(D_OCT, 11):
            self.assertFalse(self.Wizard._cron_retail_sales_weekly())
        with self._at(date(2026, 10, 6), 9):
            self.assertFalse(self.Wizard._cron_retail_sales_weekly())
        self.assertEqual(len(self._weekly()), before + 1)

    def test_it_waits_for_the_friday_whole(self):
        before = len(self._weekly())
        Sales = type(self.env['retail.smart.sales'])
        with self._at(D_OCT, 10), patch.object(Sales, '_complete_through', lambda self: date(2026, 10, 1)):
            self.assertFalse(self.Wizard._cron_retail_sales_weekly())
            with self.assertRaises(UserError):
                self.Wizard.with_user(self.admin).action_send_weekly_now()
        self.assertEqual(len(self._weekly()), before)
        self.assertFalse(self.env['ir.config_parameter'].sudo().get_param(WEEK_SENT_PARAM))
        # The backup brings Friday in later that day: the next run sends it.
        with self._at(D_OCT, 16):
            self.assertTrue(self.Wizard._cron_retail_sales_weekly())
        self.assertEqual(len(self._weekly()), before + 1)

    def test_before_ten_it_is_still_the_week_before(self):
        due = self.Wizard._retail_week_due
        tz = self.env['ar.daily.attendance']._local_timezone()
        self.assertEqual(due(datetime(2026, 10, 3, 9, 0, tzinfo=tz)), date(2026, 9, 25))
        self.assertEqual(due(datetime(2026, 10, 3, 10, 0, tzinfo=tz)), FRIDAY)
        self.assertEqual(due(datetime(2026, 10, 2, 23, 0, tzinfo=tz)), date(2026, 9, 25))
        self.assertEqual(due(datetime(2026, 10, 3, 9, 0, tzinfo=tz), scheduled=False), FRIDAY)

    def test_send_now_and_its_button(self):
        with self._at(D_OCT, 9):
            result = self.Wizard.with_user(self.admin).action_send_weekly_now()
        self.assertEqual(result['sent'], result['recipients'])
        self.assertFalse(self.env['ir.config_parameter'].sudo().get_param(WEEK_SENT_PARAM))
        self.assertEqual(self.env['retail.smart.sales']._printing_options()['week_method'],
                         'action_send_weekly_now')

    def test_the_cron_is_made_once(self):
        self.assertIn(WEEK_CRON, CRONS)
        self.assertTrue(self.env.ref(WEEK_CRON))
