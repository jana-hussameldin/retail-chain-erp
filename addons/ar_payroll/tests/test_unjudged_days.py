"""A day with no shift on the roster and no fingerprint is judged by nobody, so it deducts nothing.
On a leaver last seen on 30/10, his branch's roster stopped at 9/10, was paid the
whole of November. His payslip now waits until HR rosters those days or records the leave."""
from datetime import timedelta

from odoo.exceptions import UserError
from odoo.tests import tagged

from .test_payroll_end_to_end import MONTH_FROM, PayrollCase


@tagged('post_install', '-at_install')
class TestUnjudgedDays(PayrollCase):

    def test_a_day_with_no_shift_and_no_fingerprint_holds_the_payslip(self):
        employee = self._employee(wage=6000.0)
        day = MONTH_FROM + timedelta(days=3)
        self._day(employee, day, 'none')
        payslip = self._payslip(employee)

        with self.assertRaises(UserError) as caught:
            payslip.action_payslip_done()

        self.assertIn("no shift and no fingerprint", str(caught.exception))
        self.assertIn(day.strftime('%d/%m'), str(caught.exception))
        self.assertNotEqual(payslip.state, 'done')

    def test_somebody_not_asked_to_fingerprint_is_paid_as_before(self):
        """A supervisor who never fingerprints has every day unrostered and unscanned."""
        employee = self._employee(wage=6000.0)
        employee.retail_fingerprint_mode = 'none'
        self._day(employee, MONTH_FROM + timedelta(days=3), 'none')
        payslip = self._payslip(employee)

        payslip.action_payslip_done()

        self.assertEqual(payslip.state, 'done')
