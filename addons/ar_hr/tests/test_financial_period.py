from datetime import date

from odoo.tests import tagged

from odoo.addons.ar_hr.tests.common import RetailHrCase


@tagged('post_install', '-at_install')
class TestFinancialPeriod(RetailHrCase):

    def test_before_the_20th_belongs_to_the_window_ending_this_month(self):
        date_from, date_to = self.env['res.company']._retail_financial_month(date(2026, 9, 10))
        self.assertEqual(date_from, date(2026, 8, 21))
        self.assertEqual(date_to, date(2026, 9, 20))

    def test_the_20th_itself_still_belongs_to_the_window_ending_today(self):
        date_from, date_to = self.env['res.company']._retail_financial_month(date(2026, 9, 20))
        self.assertEqual(date_from, date(2026, 8, 21))
        self.assertEqual(date_to, date(2026, 9, 20))

    def test_the_21st_has_already_rolled_into_the_next_window(self):
        date_from, date_to = self.env['res.company']._retail_financial_month(date(2026, 9, 21))
        self.assertEqual(date_from, date(2026, 9, 21))
        self.assertEqual(date_to, date(2026, 10, 20))

    def test_crosses_the_new_year_cleanly(self):
        date_from, date_to = self.env['res.company']._retail_financial_month(date(2027, 1, 5))
        self.assertEqual(date_from, date(2026, 12, 21))
        self.assertEqual(date_to, date(2027, 1, 20))
