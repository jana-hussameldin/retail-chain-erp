from odoo.exceptions import UserError
from odoo.tests import tagged

from odoo.addons.ar_attendance.tests.common import RetailAttendanceCase


@tagged('post_install', '-at_install')
class TestForgottenPunchReview(RetailAttendanceCase):
    """The queue HR works through before a month is closed.

    A day with one scan and no check-out carries a deduction nobody chose: a reader that missed
    the second tap, or somebody who walked out without touching it. 46 of the 597 days in the
    live database are these. The screen exists so that they are answered on purpose, by a person
    who says why, instead of being settled by a close nobody re-read.

    August 2026 in Cairo is UTC+3, so a punch stored at 06:00 UTC is 09:00 on the wall.
    """

    def setUp(self):
        super().setUp()
        self.branch = self._department(name="Forgotten Branch")
        self.device = self._device(department=self.branch, serial_number='FORGOT0001')
        self.employee = self._employee(name="Forgetful", badge=False)
        self.employee.department_id = self.branch
        self._enrol(self.device, 'F1', self.employee)

        self.shift = self.env['retail.shift.type'].create({
            'name': 'Forgot 09-17', 'code': 'FORGOT_%s' % self.employee.id,
            'shift_family': 'fixed', 'hour_from': 9.0, 'hour_to': 17.0,
            'effective_date': '2024-01-01',
        })
        self.env['retail.branch.policy'].search(
            [('department_id', '=', self.branch.id)]).unlink()
        self.policy = self.env['retail.branch.policy'].create({
            'department_id': self.branch.id,
            'shift_policy': 'fixed',
            'fixed_shift_type_id': self.shift.id,
            'rest_dayofweek': '4',
        })
        self.Punch = self.env['retail.attendance.punch']
        self.Day = self.env['retail.attendance.day']

    # ------------------------------------------------------------ helpers

    def _forgot(self, date='2026-08-05', at='06:00:00'):
        """One scan and no partner: the case the whole screen is about."""
        punch = self._punch(self.device, 'F1', when='%s %s' % (date, at))
        self.Punch._cron_build_attendances(employee_ids=self.employee.ids)
        self.Day._cron_build_days(employee_ids=self.employee.ids)
        return punch

    def _worked(self, date, in_utc, out_utc):
        self._punch(self.device, 'F1', when='%s %s' % (date, in_utc))
        self._punch(self.device, 'F1', when='%s %s' % (date, out_utc))
        self.Punch._cron_build_attendances(employee_ids=self.employee.ids)
        self.Day._cron_build_days(employee_ids=self.employee.ids)

    def _day(self, date):
        return self.Day.search([('employee_id', '=', self.employee.id), ('date', '=', date)])

    def _hr(self, login='forgot.hr'):
        return self._user_in('hr.group_hr_user', login)

    # ------------------------------------------------------------ what the screen shows

    def test_the_queue_lists_the_forgotten_day(self):
        self._forgot()

        action = self.env.ref('ar_attendance.action_attendance_day_forgotten')
        listed = self.Day.search(
            [('missing_punch', '=', True), ('is_closed', '=', False),
             ('employee_id', '=', self.employee.id)])

        self.assertEqual(action.res_model, 'retail.attendance.day')
        self.assertEqual(listed, self._day('2026-08-05'))

    def test_the_scan_that_exists_is_shown(self):
        """Every 'actual' field on the day is empty, which is why the day is here at all. Without
        the scan time the screen states a deduction and says nothing about what happened."""
        punch = self._forgot()

        day = self._day('2026-08-05')

        self.assertEqual(day.unpaired_scan_time, punch.punch_time)
        self.assertEqual(day.unpaired_scan_count, 1)

    def test_an_ordinary_day_reports_no_orphan_scan(self):
        self._worked('2026-08-05', '06:00:00', '14:00:00')

        day = self._day('2026-08-05')

        self.assertFalse(day.missing_punch)
        self.assertFalse(day.unpaired_scan_time)
        self.assertEqual(day.unpaired_scan_count, 0)

    # ------------------------------------------------------------ answering one

    def test_confirming_opens_the_wizard_on_the_scans_of_that_day(self):
        punch = self._forgot()

        action = self._day('2026-08-05').with_user(self._hr()).action_confirm_by_hand()

        self.assertEqual(action['res_model'], 'retail.manual.attendance.wizard')
        self.assertEqual(action['context']['active_ids'], punch.ids)

    def test_confirming_the_day_clears_the_deduction(self):
        """The whole point of the screen. Two forgotten days, so the second one costs a quarter
        of a day rather than being the free first warning, and then that one is answered."""
        self._forgot('2026-08-05')
        self._forgot('2026-08-06')
        day = self._day('2026-08-06')
        self.assertEqual(day.deduction_days, 0.25)

        hr = self._hr()
        action = day.with_user(hr).action_confirm_by_hand()
        wizard = self.env['retail.manual.attendance.wizard'].with_user(hr).with_context(
            **action['context']).create({
                'check_in': '2026-08-06 06:00:00',
                'check_out': '2026-08-06 14:00:00',
                'note': "Reader missed the check-out; the branch manager confirmed the hours.",
                # Not the employee's fault: HR unticks what one scan ticks by itself.
                'counts_as_forgotten': False,
            })
        # HR's word applies at once (it waited for the General Manager before).
        wizard.action_confirm()

        day.invalidate_recordset()
        self.assertFalse(day.missing_punch, "the day is still filed as a forgotten punch")
        self.assertEqual(day.deduction_days, 0.0, "the deduction survived the confirmation")
        self.assertFalse(day.unpaired_scan_time, "the scan is still counted as unpaired")

    def test_a_plain_user_cannot_confirm(self):
        """The authority check lives on the punches. Reaching it from the day must not skip it."""
        self._forgot()

        with self.assertRaises(UserError):
            self._day('2026-08-05').with_user(
                self._user_in('base.group_user', 'forgot.plain')).action_confirm_by_hand()

    def test_a_day_with_nothing_left_to_confirm_says_so(self):
        self._worked('2026-08-05', '06:00:00', '14:00:00')
        day = self._day('2026-08-05')
        day.missing_punch = True   # the state the screen would have been opened on

        with self.assertRaises(UserError):
            day.with_user(self._hr()).action_confirm_by_hand()

    def test_a_closed_month_is_not_reopened_through_this_door(self):
        """Closing is what fixes a figure. A screen that could edit around it would make the
        close mean nothing."""
        self._forgot()
        close = self.env['retail.attendance.month.close'].create({
            'date_from': '2026-08-01', 'date_to': '2026-08-31',
            'department_id': self.branch.id,
        })
        close.with_user(self._user_in('ar_hr.group_ceo', 'forgot.closer')).action_close()

        day = self._day('2026-08-05')
        self.assertTrue(day.is_closed)
        with self.assertRaises(UserError):
            day.with_user(self._hr()).action_confirm_by_hand()

    # ------------------------------------------------------------ the button beside it

    def test_recalculating_one_day_actually_rebuilds_it(self):
        """Regression. The rebuild filters attendance on check_in between two dates, and a date
        becomes midnight, so asking for one day meant "a check-in at exactly 00:00:00" and that
        is no record at all. The button reported success and did nothing."""
        self._worked('2026-08-05', '06:00:00', '14:00:00')

        summary = self._day('2026-08-05').action_rebuild()

        self.assertGreaterEqual(summary['days'], 1, "the rebuild found no day to rebuild")
        self.assertGreaterEqual(summary['employees'], 1)

    def test_hr_can_press_recalculate(self):
        """Nobody holds write on the days -- the system writes them -- so the button, run as the
        user, refused HR and the branch manager alike. Reading the day is what it needs."""
        self._worked('2026-08-05', '06:00:00', '14:00:00')

        summary = self._day('2026-08-05').with_user(self._hr()).action_rebuild()

        self.assertGreaterEqual(summary['days'], 1)
