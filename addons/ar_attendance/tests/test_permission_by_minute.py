"""The permission balance charged by the minute.

From the financial month that began on 21 September 2026 a lateness takes its own minutes out of
the 240: seventeen minutes late is seventeen minutes, not an hour. When the balance has less left
than the lateness, it gives what it has and only the rest is a violation -- ten left and seventeen
late is ten taken and a seven-minute warning. The days before stay on the hour they were judged by.

September and October 2026 in Cairo are UTC+3, so a punch stored at 06:17 UTC is 09:17 on the wall.
"""
from odoo.tests import tagged

from odoo.addons.ar_attendance.tests.common import RetailAttendanceCase


@tagged('post_install', '-at_install')
class TestPermissionByMinute(RetailAttendanceCase):

    def setUp(self):
        super().setUp()
        self.branch = self._department(name="Minute Branch")
        self.device = self._device(department=self.branch, serial_number='MINUTE0001')
        self.employee = self._employee(name="Minute Subject", badge=False)
        self.employee.department_id = self.branch
        self._enrol(self.device, 'M1', self.employee)
        shift = self.env['retail.shift.type'].create({
            'name': 'Minute Test 09-17', 'code': 'MINTEST_%s' % self.employee.id,
            'shift_family': 'fixed', 'hour_from': 9.0, 'hour_to': 17.0,
            'effective_date': '2024-01-01',
        })
        self.env['retail.branch.policy'].search(
            [('department_id', '=', self.branch.id)]).unlink()
        # Friday is the rest day; none of the dates below falls on one.
        self.policy = self.env['retail.branch.policy'].create({
            'department_id': self.branch.id, 'shift_policy': 'fixed',
            'fixed_shift_type_id': shift.id, 'rest_dayofweek': '4',
        })
        self.Day = self.env['retail.attendance.day']

    def _worked(self, date, in_utc, out_utc='14:00:00'):
        self._punch(self.device, 'M1', when='%s %s' % (date, in_utc))
        self._punch(self.device, 'M1', when='%s %s' % (date, out_utc))
        self.env['retail.attendance.punch']._cron_build_attendances(
            employee_ids=self.employee.ids)

    def _judge(self):
        self.Day._cron_build_days(employee_ids=self.employee.ids)

    def _day(self, date):
        return self.Day.search([('employee_id', '=', self.employee.id), ('date', '=', date)])

    def test_a_new_branch_charges_by_the_minute_from_the_start_of_that_month(self):
        self.assertEqual(str(self.policy.permission_minutes_from), '2026-09-21')

    def test_seventeen_minutes_late_takes_seventeen_minutes(self):
        self._worked('2026-09-22', '06:17:00')    # 09:17

        self._judge()

        day = self._day('2026-09-22')
        self.assertEqual((day.state, day.permission_minutes_charged, day.permission_balance_left),
                         ('permission', 17, 223))
        self.assertEqual(day.permission_uncovered_minutes, 0)

    def test_the_day_before_the_change_still_took_an_hour(self):
        # 20 September closes the month that was paid on the hour; it is judged as it was.
        self._worked('2026-09-20', '06:17:00')

        self._judge()

        day = self._day('2026-09-20')
        self.assertEqual((day.state, day.permission_minutes_charged), ('permission', 60))

    def test_ten_left_and_seventeen_late_takes_the_ten_and_warns_for_the_seven(self):
        self.policy.permission_balance_minutes = 10
        self._worked('2026-09-22', '06:17:00')

        self._judge()

        day = self._day('2026-09-22')
        self.assertEqual(day.state, 'warning')
        self.assertTrue(day.permission_used)
        self.assertEqual((day.permission_minutes_charged, day.permission_uncovered_minutes,
                          day.permission_balance_left), (10, 7, 0))
        self.assertEqual(day.excess_minutes, 17, "the lateness itself is still seventeen minutes")
        self.assertEqual(day.deduction_days, 0.0)
        self.assertIn("10", day.explanation)
        self.assertIn("7", day.explanation)

    def test_with_nothing_left_the_whole_lateness_is_the_violation(self):
        self.policy.permission_balance_minutes = 10
        self._worked('2026-09-22', '06:17:00')    # ten taken, seven warned
        self._worked('2026-09-23', '06:20:00')    # nothing left: twenty minutes, second violation

        self._judge()

        day = self._day('2026-09-23')
        self.assertEqual(day.state, 'deduction')
        self.assertFalse(day.permission_used)
        self.assertEqual((day.permission_minutes_charged, day.permission_uncovered_minutes),
                         (0, 0))
        self.assertEqual((day.violation_sequence, day.deduction_days), (2, 0.25))

    def test_a_short_balance_is_measured_on_the_minutes_it_could_not_cover(self):
        # The violation is the part left uncovered. Seventy minutes late with sixty left is ten
        # minutes of violation -- under the hour, a quarter -- not seventy, which would be a half.
        # The first violation, judged with no balance: an early leave no longer is one (it is
        # «المتمم»), so a lateness with nothing to cover it stands in for it.
        self.policy.permission_balance_minutes = 0
        self._worked('2026-09-22', '06:30:00')                 # 30 late: the warning
        self._judge()
        self.policy.permission_balance_minutes = 60
        self._worked('2026-09-23', '07:10:00')                 # 70 late, 60 left
        self.Day._cron_build_days(employee_ids=self.employee.ids, date_from='2026-09-23')

        first, second = self._day('2026-09-22'), self._day('2026-09-23')
        self.assertEqual((first.state, first.permission_minutes_charged), ('warning', 0))
        self.assertEqual(second.state, 'deduction')
        self.assertEqual((second.permission_minutes_charged, second.permission_uncovered_minutes),
                         (60, 10))
        self.assertEqual((second.deduction_step, second.deduction_days), ('quarter', 0.25))

    def test_a_request_approved_in_advance_is_charged_the_minutes_actually_taken(self):
        request = self.env['retail.attendance.permission'].create({
            'employee_id': self.employee.id, 'date': '2026-09-22', 'kind': 'late',
            'minutes': 45, 'reason': "Hospital appointment"})
        request.sudo().write({'state': 'approved'})
        self._worked('2026-09-22', '06:30:00')    # asked for 45, came 30 minutes late

        self._judge()

        day = self._day('2026-09-22')
        self.assertTrue(day.permission_requested)
        self.assertEqual((day.permission_minutes_charged, day.permission_balance_left), (30, 210))

    def test_the_request_form_previews_the_minutes_asked_for(self):
        request = self.env['retail.attendance.permission'].new({
            'employee_id': self.employee.id, 'date': '2026-09-22', 'kind': 'late',
            'minutes': 45})

        self.assertEqual((request.retail_balance_before, request.retail_balance_after),
                         (240, 195))
