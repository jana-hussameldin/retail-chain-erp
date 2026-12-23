"""The month somebody comes back in is paid from the return date only (HR's change list, item 10,
test 8). The return itself is ar_hr's test_employee_return.

Daily wage 6,000 / 30 = 200; the cycle is 21 August to 20 September 2026."""
from datetime import date

from odoo.tests import tagged

from .test_payroll_end_to_end import MONTH_FROM, MONTH_TO, PayrollCase


@tagged('post_install', '-at_install')
class TestEmployeeReturnPayslip(PayrollCase):

    def test_the_month_of_return_is_paid_from_the_return_date(self):
        employee = self._employee(wage=6000.0)
        self.env['hr.departure.wizard'].with_context(
            active_ids=employee.ids, employee_termination=True).create({
                'employee_ids': [(6, 0, employee.ids)],
                'departure_reason_id': self.env.ref('ar_hr.departure_reason_salary').id,
                'departure_date': date(2026, 6, 30), 'set_date_end': True,
            }).action_register_departure()
        request = self.env['retail.employee.return'].create(
            {'employee_id': employee.id, 'return_date': date(2026, 9, 11)})
        request.action_hr_approve()

        payslip = self._payslip(employee, MONTH_FROM, MONTH_TO)

        self.assertEqual(payslip.contract_id.contract_date_start, date(2026, 9, 11))
        self.assertEqual(payslip.retail_paid_working_days, 10, "11 to 20 September")
        self.assertAlmostEqual(self._lines(payslip)['BASIC'], 200.0 * 10)

    def test_the_month_they_left_in_stays_off_the_payroll_sheet_after_the_return(self):
        """Their final settlement paid that month. The return clears the leaving date from the
        file, which must not put the payslip back on the month's sheets."""
        employee = self._employee(wage=6000.0)
        payslip = self._payslip(employee, MONTH_FROM, MONTH_TO)
        self.env['hr.departure.wizard'].with_context(
            active_ids=employee.ids, employee_termination=True).create({
                'employee_ids': [(6, 0, employee.ids)],
                'departure_reason_id': self.env.ref('ar_hr.departure_reason_salary').id,
                'departure_date': date(2026, 9, 5), 'set_date_end': True,
            }).action_register_departure()
        self.assertEqual(payslip._retail_paid_by_settlement(), payslip)
        request = self.env['retail.employee.return'].create(
            {'employee_id': employee.id, 'return_date': date(2026, 9, 21)})
        request.action_hr_approve()
        following = self._payslip(employee, date(2026, 9, 21), date(2026, 10, 20))

        self.assertFalse(employee.departure_date)
        self.assertEqual((payslip | following)._retail_paid_by_settlement(), payslip)
