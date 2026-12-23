"""A weekly rest day worked is paid as overtime or given back as a day off, and the payslip shows
one of the two: the overtime leaves it with HR's choice, the day off costs nothing, and overtime a
confirmed payslip settled can no longer become a day off."""
from datetime import date, datetime

from odoo.exceptions import UserError
from odoo.tests import new_test_user, tagged

from .test_payroll_end_to_end import PayrollCase

REST, DAY_OFF = date(2026, 8, 25), date(2026, 9, 1)


@tagged('post_install', '-at_install')
class TestRestCompensationPay(PayrollCase):

    def setUp(self):
        super().setUp()
        self.employee = self._employee(wage=6000.0)
        self.hr = new_test_user(self.env, login='rc_comp_pay_hr',
                                groups='base.group_user,hr.group_hr_user')
        self.env['retail.branch.policy'].search(
            [('department_id', '=', self.branch.id)]).unlink()
        self.env['retail.branch.policy'].create(
            {'department_id': self.branch.id, 'shift_policy': 'roster'})
        self.worked = self.env['hr.attendance'].create({
            'employee_id': self.employee.id, 'retail_shift_day': REST,
            'check_in': datetime(2026, 8, 25, 6, 0), 'check_out': datetime(2026, 8, 25, 14, 0)})
        self.worked.with_user(self.hr)._retail_overtime_rest_day_request("Worked his rest")
        self.worked.retail_overtime_state = 'approved'

    def test_the_payslip_pays_the_money_or_gives_the_day(self):
        payslip = self._payslip(self.employee)
        self.assertGreater(payslip.retail_overtime_amount, 0.0)
        whole = self._lines(payslip)['BASIC']

        self.worked.with_user(self.hr).action_rest_compensation()
        leave = self.env['hr.leave'].create({
            'employee_id': self.employee.id, 'request_date_from': DAY_OFF,
            'request_date_to': DAY_OFF,
            'holiday_status_id': self.env.ref('ar_leave.leave_type_rest_compensation').id})
        leave.action_approve()
        self.env['retail.shift.roster'].create({
            'employee_id': self.employee.id, 'date': DAY_OFF,
            'shift_type_id': self.env.ref('ar_attendance.shift_morning_9_6').id})
        self.Day._cron_build_days(employee_ids=self.employee.ids, date_from=DAY_OFF,
                                  date_to=DAY_OFF)
        day = self.Day.search([('employee_id', '=', self.employee.id), ('date', '=', DAY_OFF)])
        self.assertEqual((day.state, day.deduction_days), ('leave', 0.0))

        payslip.unlink()
        payslip = self._payslip(self.employee)
        lines = self._lines(payslip)
        self.assertEqual(payslip.retail_overtime_amount, 0.0)
        self.assertAlmostEqual(lines['BASIC'], whole)
        self.assertAlmostEqual(lines['NET'], whole, msg="no deduction for the day off")

    def test_overtime_a_confirmed_payslip_paid_stays_money(self):
        payslip = self._payslip(self.employee)
        payslip.action_payslip_done()
        with self.assertRaises(UserError):
            self.worked.with_user(self.hr).action_rest_compensation()
        self.assertEqual(self.worked.retail_overtime_state, 'approved')
        self.assertEqual(self.worked.retail_payslip_id, payslip)
