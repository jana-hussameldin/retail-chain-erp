"""Late, but the full day worked: the lateness is not charged.

Late past the grace, the full day worked (9 hours, 8 for the accountants) and the shift not left
early: no permission balance, no warning, no quarter day, the minutes late still recorded. The time
after the shift that made the lateness up is not overtime as well: only the time beyond the full
day is (shift 10-19, in 10:30, out 19:30 is no overtime; out 20:00 is 30 minutes)."""
from datetime import date

from odoo.tests import tagged

from .common import RetailAttendanceCase
from .test_overtime import TestOvertime

DAY = date(2026, 3, 2)


@tagged('post_install', '-at_install')
class TestLateMadeUp(RetailAttendanceCase):
    # TestOvertime's fixtures, borrowed rather than inherited so its tests do not run twice.
    _branch = TestOvertime._branch
    _policy = TestOvertime._policy
    _roster = TestOvertime._roster
    _attendance = TestOvertime._attendance
    _branch_employee = TestOvertime._branch_employee

    def setUp(self):
        super().setUp()
        self.branches_root = self.env.ref('ar_hr.branches_department')
        self.employee, self.department = self._branch_employee()
        self.shift_10_19 = self.env['retail.shift.type'].create({
            'name': 'Made Up 10-19', 'code': 'MADEUP_%s' % self.employee.id,
            'shift_family': 'fixed', 'hour_from': 10.0, 'hour_to': 19.0,
            'effective_date': '2024-01-01'})
        self.Day = self.env['retail.attendance.day']

    def _worked(self, check_in, check_out, shift=None, employee=None):
        employee = employee or self.employee
        self._roster(employee, DAY, shift or self.shift_10_19)
        attendance = self._attendance(employee, DAY, check_in, check_out)
        self.Day._cron_build_days(employee_ids=employee.ids, date_from=DAY, date_to=DAY)
        attendance._retail_calculate_overtime()
        day = self.Day.search([('employee_id', '=', employee.id), ('date', '=', DAY)])
        return day, attendance

    def test_in_late_out_late_by_as_much_charges_nothing_and_pays_no_overtime(self):
        day, attendance = self._worked(10.5, 19.5)
        self.assertEqual((day.late_minutes, day.late_arrival), (30, True), "the fact stays")
        self.assertTrue(day.late_forgiven)
        self.assertEqual((day.state, day.excess_minutes, day.deduction_days), ('ok', 0, 0.0))
        self.assertEqual((day.permission_minutes_charged, day.violation_sequence), (0, 0))
        self.assertEqual(day.motammem_minutes, 0)
        self.assertFalse(day.full_day_present, "nothing deducted, nothing for HR to waive")
        self.assertIn("so the lateness is not charged",
                      day.with_context(lang='en_US').explanation)
        self.assertEqual((attendance.retail_overtime_minutes,
                          attendance.retail_overtime_hours), (0, 0.0))
        self.assertIn("made up the lateness",
                      attendance.with_context(lang='en_US').retail_overtime_explanation)

    def test_overtime_counts_only_the_time_beyond_the_full_day(self):
        day, attendance = self._worked(10.5, 20.0)
        self.assertTrue(day.late_forgiven)
        self.assertEqual(attendance.retail_overtime_minutes, 30)

    def test_short_of_the_full_day_the_lateness_is_charged_as_before(self):
        day, attendance = self._worked(10.5, 19.0)                 # 8:30 worked
        self.assertFalse(day.late_forgiven)
        self.assertEqual(day.excess_minutes, 30)
        self.assertNotEqual(day.state, 'ok')
        self.assertEqual(attendance.retail_overtime_minutes, 0)

    def test_a_long_day_that_left_before_the_end_is_not_covered(self):
        """Shift 09-19, in 09:30, out 18:40: 9:10 worked, but the end is still short."""
        long_shift = self.env['retail.shift.type'].create({
            'name': 'Made Up 09-19', 'code': 'MADEUP10_%s' % self.employee.id,
            'shift_family': 'fixed', 'hour_from': 9.0, 'hour_to': 19.0,
            'effective_date': '2024-01-01'})
        day, _attendance = self._worked(9.5, 18 + 40 / 60, shift=long_shift)
        self.assertFalse(day.late_forgiven)
        self.assertEqual((day.excess_minutes, day.motammem_minutes), (30, 20))

    def test_an_accountant_needs_eight_hours(self):
        accountant = self._employee("Made Up Accountant", department_id=self.department.id,
                                    job_id=self.env['hr.job'].create({
                                        'name': "Made Up Accountant Job",
                                        'retail_full_day_hours': 8}).id)
        accountant.sudo().write({'wage': 9000.0})
        day, attendance = self._worked(11.0, 19.5, employee=accountant)    # 8:30 worked
        self.assertTrue(day.late_forgiven)
        self.assertEqual(day.excess_minutes, 0)
        self.assertEqual(attendance.retail_overtime_minutes, 30)

    def test_a_day_on_time_keeps_its_overtime(self):
        day, attendance = self._worked(10.0, 20.0)
        self.assertFalse(day.late_forgiven)
        self.assertEqual(attendance.retail_overtime_minutes, 60)

    def test_an_hr_decision_still_decides(self):
        day, _attendance = self._worked(10.5, 19.5)
        day.sudo().write({'hr_decision': 'present', 'hr_decision_reason': "Seen by HR"})
        self.Day._cron_build_days(employee_ids=self.employee.ids, date_from=DAY, date_to=DAY)
        self.assertFalse(day.late_forgiven)
