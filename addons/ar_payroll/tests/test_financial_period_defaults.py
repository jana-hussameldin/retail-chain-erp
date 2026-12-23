"""Every screen that opens on "this month" -- the payslip, the monthly deductions and advances
report, the monthly attendance close, and both dashboards -- has to open on the same days. The
report, ar_attendance and the dashboards cover their own; this is the payslip's."""
from datetime import date

from freezegun import freeze_time

from odoo.tests import TransactionCase, tagged


@tagged('post_install', '-at_install')
class TestFinancialPeriodDefaults(TransactionCase):

    def test_a_new_payslip_defaults_to_the_financial_month(self):
        # Read inside the frozen day: a new record works its defaults out when they are read.
        with freeze_time('2026-09-10'):
            payslip = self.env['hr.payslip'].new({})
            self.assertEqual((payslip.date_from, payslip.date_to),
                             (date(2026, 8, 21), date(2026, 9, 20)))
