"""A draft payslip whose deductions are more than the month pays says so: a 6,000 wage less a typed 8,000 deduction printed a net of -2,000.00 with nothing on
the screen, and only confirming refused it."""
from odoo.exceptions import UserError
from odoo.tests import tagged

from .test_payroll_end_to_end import PayrollCase


@tagged('post_install', '-at_install')
class TestNegativeNetWarning(PayrollCase):

    def test_a_net_below_zero_is_told_on_the_draft_and_refused_on_confirm(self):
        payslip = self._payslip(self._employee(wage=6000.0))
        self.env['retail.payslip.adjustment'].create({
            'payslip_id': payslip.id, 'kind': 'deduction', 'amount': 8000.0,
            'reason': "Staging test: more than the month pays."})
        payslip.compute_sheet()
        self.assertLess(payslip.retail_net_amount, 0.0)

        arch = payslip.get_views([(False, 'form')])['views']['form']['arch']
        self.assertIn("Net pay is below zero", arch)
        self.assertIn("not retail_net_refused", arch)
        self.assertTrue(payslip.retail_net_refused)

        with self.assertRaisesRegex(UserError, "more than this month pays"):
            payslip.action_payslip_done()
