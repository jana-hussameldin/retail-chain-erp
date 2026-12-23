"""A deduction recorded as anything but a penalty is its own figure, not a penalty: a 300 «other» from Deductions and Advances printed as "Penalties" on the
payroll sheet and under "Attendance Deductions" on the Payslips Report, while the Payroll Sheet
already put it under other charges."""
from datetime import date

from odoo.tests import tagged

from .test_payroll_end_to_end import MONTH_FROM, MONTH_TO, PayrollCase


@tagged('post_install', '-at_install')
class TestRecordedDeductionsColumn(PayrollCase):

    def _charge(self, employee, reason_type, amount):
        charge = self.Charge.sudo().create({
            'employee_id': employee.id, 'charge_type': 'deduction', 'reason_type': reason_type,
            'reason': "Staging test.", 'amount': amount, 'date': date(2026, 9, 1)})
        charge.state = 'approved'
        return charge

    def test_other_is_not_a_penalty_and_the_total_is_unchanged(self):
        employee = self._employee(wage=6000.0)
        self._charge(employee, 'other', 300.0)
        self._charge(employee, 'penalty', 100.0)
        payslip = self._payslip(employee)
        payslip.compute_sheet()
        self.assertAlmostEqual(self._lines(payslip)['PEN'], -400.0, msg="one line, as before")
        payslip.action_payslip_done()

        figures = payslip._retail_report_figures()
        self.assertAlmostEqual(figures['penalties'], 100.0)
        self.assertAlmostEqual(figures['recorded_deductions'], 300.0)
        self.assertAlmostEqual(figures['gross'] - figures['deductions'], figures['net'])

        report = self.env['retail.salary.charge.report'].create({
            'date_from': MONTH_FROM, 'date_to': MONTH_TO})
        totals = report._payroll_values()['totals']
        self.assertAlmostEqual(totals['penalties'], 100.0)
        self.assertAlmostEqual(totals['recorded_deductions'], 300.0)
        action = self.env.ref('ar_payroll.action_report_salary_charge_monthly')
        html = action._render_qweb_html(action.report_name, report.ids)[0].decode()
        self.assertIn("Other recorded deductions", html)

    def test_only_penalties_stay_penalties(self):
        employee = self._employee(wage=6000.0)
        self._charge(employee, 'penalty', 250.0)
        payslip = self._payslip(employee)
        payslip.action_payslip_done()
        figures = payslip._retail_report_figures()
        self.assertAlmostEqual(figures['penalties'], 250.0)
        self.assertEqual(figures['recorded_deductions'], 0.0)
