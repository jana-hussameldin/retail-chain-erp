"""Official holidays and the balance earned on them.

The internal regulation: working an official holiday, having it as the rest day, or being on leave
over it earns a day. Head office is closed for it and earns nothing -- except when the holiday is
its Friday. A day off from the balance cannot take more than was earned.
"""
from freezegun import freeze_time

from odoo.exceptions import ValidationError
from odoo.tests import tagged

from odoo.addons.ar_attendance.tests.common import RetailAttendanceCase
from odoo.addons.ar_attendance.tests.test_absence import AbsenceSetup

FRIDAY = '2026-08-07'
TODAY = '2026-10-21 12:00:00'


@tagged('post_install', '-at_install')
class TestPublicHoliday(AbsenceSetup, RetailAttendanceCase):

    def setUp(self):
        super().setUp()
        self.employee.sudo().hire_date = '2020-01-01'
        self.Holiday = self.env['retail.public.holiday']

    def _holiday(self, day=None):
        day = day or self.day
        return self.Holiday.create({'name': "Holiday", 'date_from': day, 'date_to': day})

    def _earned(self):
        return self.employee._retail_holiday_earned(2026)

    def _work_the_day(self):
        self._punch(self.device, 'D1', when='%s 06:00:00' % self.day)
        self._punch(self.device, 'D1', when='%s 14:00:00' % self.day)
        self.Punch._cron_build_attendances(employee_ids=self.employee.ids)

    def _compensation(self, day):
        return self.env['hr.leave'].create({
            'employee_id': self.employee.id,
            'holiday_status_id': self.env.ref('ar_leave.leave_type_holiday_compensation').id,
            'request_date_from': day, 'request_date_to': day,
        })

    # ------------------------------------------------------------------ the calendar

    def test_a_holiday_is_a_time_off_for_everybody_on_the_calendar(self):
        holiday = self._holiday()
        leave = holiday.calendar_leave_id
        self.assertTrue(leave)
        self.assertFalse(leave.resource_id)
        self.assertFalse(leave.calendar_id)

        holiday.active = False
        self.assertFalse(leave.exists())

    # ------------------------------------------------------------------ a branch

    def test_working_a_holiday_earns_a_day(self):
        self._holiday()
        self._roster()
        self._work_the_day()
        self._evaluate()

        self.assertEqual(self._earned(), 1.0)
        # The balance is this year's, and the holiday is in 2026.
        with freeze_time(TODAY):
            self.assertEqual(self.employee.retail_holiday_balance, 1.0)

    def test_a_holiday_on_the_rest_day_earns_a_day(self):
        self._holiday()
        self._roster(is_rest=True, shift_type_id=False)
        self._evaluate()

        self.assertEqual(self._earned(), 1.0)

    def test_a_holiday_the_branch_rostered_and_nobody_came_earns_nothing(self):
        self._holiday()
        self._roster()
        self._evaluate()

        self.assertEqual(self._day().state, 'absent', "the shops open on a holiday")
        self.assertEqual(self._earned(), 0.0)

    def test_leave_over_a_holiday_earns_a_day(self):
        self._roster()
        leave = self.env['hr.leave'].with_context(leave_skip_state_check=True).create({
            'employee_id': self.employee.id,
            'holiday_status_id': self.env.ref('ar_leave.leave_type_annual').id,
            'request_date_from': self.day, 'request_date_to': self.day,
        })
        leave.action_approve()
        if leave.state != 'validate':
            leave.action_validate()
        self._holiday()
        self._evaluate()

        self.assertEqual(self._day().state, 'leave')
        self.assertEqual(self._earned(), 1.0)

    def test_a_holiday_before_the_hire_date_earns_nothing(self):
        self._holiday()
        self._roster(is_rest=True, shift_type_id=False)
        self.employee.sudo().hire_date = '2026-09-01'

        self.assertEqual(self._earned(), 0.0)

    # ------------------------------------------------------------------ head office

    def test_head_office_is_closed_for_a_holiday_and_earns_nothing(self):
        self.policy.write({'shift_policy': 'fixed', 'fixed_shift_type_id': self.shift.id})
        self.env['ir.config_parameter'].sudo().set_param(
            'ar_attendance.fixed_shift_absence_from', '2026-08-01')
        self._holiday()
        self._evaluate()

        self.assertNotEqual(self._day().state, 'absent')
        self.assertEqual(self._earned(), 0.0)

    def test_head_office_earns_a_day_when_the_holiday_is_its_friday(self):
        self.policy.write({'shift_policy': 'fixed', 'fixed_shift_type_id': self.shift.id,
                           'rest_dayofweek': '4'})
        self._holiday(FRIDAY)

        self.assertEqual(self._earned(), 1.0)

    # ------------------------------------------------------------------ the day off

    def test_a_day_off_from_the_balance_needs_a_day_earned(self):
        with self.assertRaises(ValidationError):
            self._compensation('2026-08-10')

    def test_a_day_off_from_the_balance_uses_it(self):
        self._holiday()
        self._roster(is_rest=True, shift_type_id=False)
        self._roster(date='2026-08-10')

        self._compensation('2026-08-10')

        with freeze_time(TODAY):
            self.assertEqual(self.employee.retail_holiday_used, 1.0)
            self.assertEqual(self.employee.retail_holiday_balance, 0.0)
        with self.assertRaises(ValidationError):
            self._compensation('2026-08-11')
