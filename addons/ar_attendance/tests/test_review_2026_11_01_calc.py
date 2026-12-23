"""The attendance calculation findings of the review of.

AC1 a short day with no shift is charged outside the lateness ladder, so it is no earlier lateness
AC2 the nine-hour rule on a day with no shift leaves a half-day errand or a permission to HR
AC3 overtime past the shift end is measured in real time across the clock change
"""
from datetime import date, datetime

from odoo.tests import tagged

from odoo.addons.ar_attendance.tests.common import RetailAttendanceCase
from odoo.addons.ar_attendance.tests.test_absence import AbsenceSetup


@tagged('post_install', '-at_install')
class TestNoShiftDayOnTheLadder(AbsenceSetup, RetailAttendanceCase):
    """AC1 and AC2. Cairo is UTC+3 in August: 06:00 UTC is 09:00 local."""

    def setUp(self):
        super().setUp()
        # No balance, so a lateness goes straight to the ladder instead of the permission.
        self.policy.permission_balance_minutes = 0
        self.unset_day = '2026-08-04'

    def _scans(self, day, start, end):
        self._punch(self.device, 'D1', when='%s %s' % (day, start))
        self._punch(self.device, 'D1', when='%s %s' % (day, end))
        self.Punch._cron_build_attendances(employee_ids=self.employee.ids)

    def _day_on(self, day):
        return self.Day.search([('employee_id', '=', self.employee.id), ('date', '=', day)])

    def test_a_short_day_with_no_shift_stays_off_the_ladder(self):
        # A short day with no shift is «المتمم», never a step of the ladder.
        self._scans(self.unset_day, '06:00:00', '14:00:00')        # 09:00-17:00, an hour short
        self._roster()
        self._scans(self.day, '06:40:00', '14:00:00')              # 40 minutes late
        self._evaluate()

        short = self._day_on(self.unset_day)
        self.assertEqual((short.shift_source, short.state), ('unset', 'ok'))
        self.assertEqual((short.motammem_minutes, short.deduction_days), (60, 0.0))
        late = self._day()
        self.assertEqual(late.violation_sequence, 1, "the short day is no violation before it")
        self.assertEqual((late.state, late.deduction_days), ('warning', 0.0))

    def test_a_half_day_errand_on_a_day_with_no_shift_goes_to_hr(self):
        self.env['retail.attendance.mission'].create({
            'employee_id': self.employee.id, 'date_from': self.unset_day,
            'date_to': self.unset_day, 'mission_type': 'half', 'half_period': 'first_half',
            'destination': "Bank", 'reason': "Deposit"})
        self._scans(self.unset_day, '10:00:00', '14:30:00')        # 13:00-17:30 after the errand
        self._evaluate()

        record = self._day_on(self.unset_day)
        self.assertEqual(record.state, 'review')
        self.assertEqual(record.deduction_days, 0.0)

    def test_an_approved_permission_on_a_day_with_no_shift_goes_to_hr(self):
        self.env['retail.attendance.permission'].create({
            'employee_id': self.employee.id, 'date': self.unset_day, 'kind': 'late',
            'reason': "Hospital appointment"})
        self._scans(self.unset_day, '07:00:00', '14:00:00')        # 10:00-17:00
        self._evaluate()

        record = self._day_on(self.unset_day)
        self.assertEqual(record.state, 'review')
        self.assertEqual(record.deduction_days, 0.0)


@tagged('post_install', '-at_install')
class TestOvertimeAcrossTheClockChange(RetailAttendanceCase):
    """AC3. The shift is 09:00-18:00; the check-out is after midnight on the night the clocks
    change, so the wall clock and real time disagree by an hour."""

    def setUp(self):
        super().setUp()
        branch = self._department("DST Branch",
                                  parent_id=self.env.ref('ar_hr.branches_department').id)
        self.env['retail.branch.policy'].create({'department_id': branch.id,
                                                     'shift_policy': 'roster'})
        self.employee = self._employee("DST Worker", department_id=branch.id)
        self.employee.sudo().write({'wage': 9000.0})
        self.shift = self.env.ref('ar_attendance.shift_morning_9_6')

    def _overtime(self, day, check_in, check_out):
        self.env['retail.shift.roster'].create({
            'employee_id': self.employee.id, 'date': day, 'shift_type_id': self.shift.id})
        attendance = self.env['hr.attendance'].create({
            'employee_id': self.employee.id, 'check_in': check_in, 'check_out': check_out,
            'retail_shift_day': day})
        attendance._retail_calculate_overtime()
        return attendance

    def test_summer_time_ending_on_29_october_2026(self):
        # 18:00+03 is 15:00 UTC; 00:30 on the 30th is +02 by then, 22:30 UTC: 7h30 in real time,
        # though the wall clock says 6h30.
        attendance = self._overtime(date(2026, 10, 29), datetime(2026, 10, 29, 6, 0),
                                    datetime(2026, 10, 29, 22, 30))
        self.assertEqual(attendance.retail_overtime_minutes, 450)

    def test_summer_time_starting_on_24_april_2026(self):
        # 18:00+02 is 16:00 UTC; 01:30 on the 24th is +03, 22:30 UTC: 6h30 in real time, though
        # the wall clock says 7h30.
        attendance = self._overtime(date(2026, 4, 23), datetime(2026, 4, 23, 7, 0),
                                    datetime(2026, 4, 23, 22, 30))
        self.assertEqual(attendance.retail_overtime_minutes, 390)
