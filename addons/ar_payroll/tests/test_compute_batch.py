"""A batch of payslips computes each one on its own: 130 took five minutes,
because deleting one payslip's lines made every other payslip's month figures compute again.
Whatever the speed, a payslip computed in a batch must come out exactly as it does alone."""
from datetime import date

from odoo.tests import tagged

from .test_payroll_end_to_end import PayrollCase


@tagged('post_install', '-at_install')
class TestComputeBatch(PayrollCase):

    def _nets(self, payslips):
        return {slip.id: dict((line.code, line.total) for line in slip.line_ids)
                for slip in payslips}

    def test_a_batch_comes_out_as_each_payslip_alone(self):
        payslips = self.env['hr.payslip']
        for n, wage in enumerate((5200.0, 6000.0, 7120.0, 8000.0)):
            employee = self._employee(wage=wage, insured=bool(n % 2), insurance_wage=wage)
            self._day(employee, date(2026, 8, 25), 'deduction', 0.5 * n)
            payslips |= self._payslip(employee)

        payslips.compute_sheet()
        together = self._nets(payslips)
        for slip in payslips:
            slip.compute_sheet()
        alone = self._nets(payslips)

        self.assertEqual(together, alone)
        self.assertTrue(all(lines.get('NET') for lines in together.values()))
