"""The weekly rest worked: six days' work and one day's rest a week, and a week
of seven worked days means the rest was worked. Every hour of that day is overtime at the ordinary
rate, and it waits on the General Manager. HR can name the day when the run
cannot see seven, with the reason; the hours still come from the scans."""
from datetime import date, timedelta

from odoo.exceptions import UserError
from odoo.tests import tagged

from . import test_overtime as base
from .common import RetailAttendanceCase

SATURDAY = date(2026, 3, 7)
WEEK = [SATURDAY + timedelta(days=offset) for offset in range(7)]
TUESDAY, THURSDAY, FRIDAY = WEEK[3], WEEK[5], WEEK[6]


@tagged('post_install', '-at_install')
class TestOvertimeRestDay(RetailAttendanceCase):

    # The overtime tests' fixtures, borrowed by name rather than inherited: a subclass would run
    # every one of their tests a second time from here.
    _branch = base.TestOvertime._branch
    _policy = base.TestOvertime._policy
    _roster = base.TestOvertime._roster
    _attendance = base.TestOvertime._attendance
    _branch_employee = base.TestOvertime._branch_employee

    def setUp(self):
        super().setUp()
        self.branches_root = self.env.ref('ar_hr.branches_department')
        self.shift = self.env.ref('ar_attendance.shift_morning_9_6')  # 09:00-18:00

    def _week(self, employee, rest=TUESDAY, worked=WEEK, hours=(9.0, 17.0)):
        """A week rostered with one rest day, and attendance on the days in `worked`."""
        for day in WEEK:
            if day == rest:
                self.env['retail.shift.roster'].create(
                    {'employee_id': employee.id, 'date': day, 'is_rest': True})
            else:
                self._roster(employee, day)
        attendances = self.env['hr.attendance']
        for day in worked:
            attendances |= self._attendance(employee, day, *hours)
        attendances._retail_calculate_overtime()
        return {a.retail_shift_day: a for a in attendances}

    def test_seven_days_worked_makes_the_rest_day_overtime(self):
        employee, _dept = self._branch_employee()

        days = self._week(employee)

        rest = days[TUESDAY]
        self.assertTrue(rest.retail_overtime_rest_day)
        self.assertEqual(rest.retail_overtime_hours, 8.0, "every hour of the day, 09:00-17:00")
        self.assertEqual(rest.retail_overtime_state, 'proposed',
                         "straight to the operations manager, no branch step")
        self.assertFalse(any(days[day].retail_overtime_rest_day
                             for day in WEEK if day != TUESDAY), "one day per week")

    def test_the_rest_hour_is_an_ordinary_overtime_hour(self):
        # -- no rate of its own.
        employee, _dept = self._branch_employee()
        days = self._week(employee, worked=[day for day in WEEK if day != WEEK[2]])
        late = self._attendance(employee, WEEK[2], 9.0, 19.0)  # an hour past the shift end
        late._retail_calculate_overtime()
        self.assertEqual(late.retail_overtime_hours, 1.0)

        (late | days[TUESDAY])._retail_calculate_overtime()

        rest = days[TUESDAY]
        self.assertTrue(rest.retail_overtime_rest_day)
        self.assertEqual(rest.retail_overtime_rate, late.retail_overtime_rate)
        # To the piastre: the amount is money, rounded once, and the rate over a 30-day month
        # carries more places than that.
        self.assertAlmostEqual(rest.retail_overtime_amount,
                               rest.retail_overtime_hours * late.retail_overtime_rate,
                               places=2)

    def test_six_days_worked_is_an_ordinary_week(self):
        employee, _dept = self._branch_employee()

        days = self._week(employee, worked=[day for day in WEEK if day != TUESDAY])

        self.assertFalse(any(a.retail_overtime_rest_day for a in days.values()))

    def test_a_rest_moved_by_the_branch_pays_nothing(self):
        """The reason the count is of days worked and not of the roster: rest rostered on
        Tuesday, Tuesday worked, Thursday taken off instead. He had his rest."""
        employee, _dept = self._branch_employee()

        days = self._week(employee, worked=[day for day in WEEK if day != THURSDAY])

        self.assertFalse(days[TUESDAY].retail_overtime_rest_day)
        self.assertNotEqual(days[TUESDAY].retail_overtime_state, 'proposed')

    def test_a_week_with_no_rest_rostered_puts_it_on_the_friday(self):
        employee, _dept = self._branch_employee()

        days = self._week(employee, rest=None)

        self.assertTrue(days[FRIDAY].retail_overtime_rest_day)
        self.assertEqual(sum(a.retail_overtime_rest_day for a in days.values()), 1)

    def test_the_rest_day_is_found_however_late_in_the_week_it_was(self):
        # Rest on the Saturday, and the run that sees it is one over that day alone, made before
        # the week was over and again after: it is the week that decides, not the batch.
        employee, _dept = self._branch_employee()
        days = self._week(employee, rest=SATURDAY, worked=[SATURDAY])
        self.assertFalse(days[SATURDAY].retail_overtime_rest_day, "the week is not over")

        for day in WEEK[1:]:
            self._attendance(employee, day, 9.0, 17.0)
        days[SATURDAY]._retail_calculate_overtime()

        self.assertTrue(days[SATURDAY].retail_overtime_rest_day)

    def test_the_hourly_run_finds_it(self):
        employee, _dept = self._branch_employee()
        days = self._week(employee)
        days[TUESDAY].write({'retail_overtime_state': 'none',
                             'retail_overtime_rest_day': False})

        self.env['hr.attendance']._cron_calculate_overtime(
            employee_ids=employee.ids, date_from=SATURDAY - timedelta(days=1))

        self.assertTrue(days[TUESDAY].retail_overtime_rest_day)

    def test_a_decided_rest_day_is_not_recalculated(self):
        employee, _dept = self._branch_employee()
        days = self._week(employee)
        decider = self._user_in('ar_hr.group_ceo', 'rc_rest_ops')  # overtime is the GM's
        days[TUESDAY].with_user(decider).action_overtime_approve()

        self.env['hr.attendance']._cron_calculate_overtime(employee_ids=employee.ids)

        self.assertEqual(days[TUESDAY].retail_overtime_state, 'approved')

    # ------------------------------------------------------------------ by hand

    def test_hr_names_the_rest_day_when_a_scan_is_missing_elsewhere(self):
        employee, _dept = self._branch_employee()
        # Thursday's scans never arrived, so the run sees six.
        days = self._week(employee, worked=[day for day in WEEK if day != THURSDAY])
        self.assertFalse(days[TUESDAY].retail_overtime_rest_day)
        hr = self._user_in('hr.group_hr_user', 'rc_rest_hr')

        days[TUESDAY].with_user(hr)._retail_overtime_rest_day_request(
            "الجهاز كان واقف يوم الخميس")

        rest = days[TUESDAY]
        self.assertTrue(rest.retail_overtime_rest_day)
        self.assertEqual(rest.retail_overtime_hours, 8.0, "the scans' hours, not a typed one")
        self.assertEqual(rest.retail_overtime_state, 'proposed')
        self.assertEqual(rest.retail_overtime_proposed_by, hr)
        self.assertEqual(rest.retail_overtime_rest_day_reason, "الجهاز كان واقف يوم الخميس")

        self.env['hr.attendance']._cron_calculate_overtime(employee_ids=employee.ids)
        self.assertTrue(rest.retail_overtime_rest_day, "the next run keeps what HR raised")

    def test_a_request_needs_its_reason(self):
        employee, _dept = self._branch_employee()
        days = self._week(employee, worked=[TUESDAY])
        hr = self._user_in('hr.group_hr_user', 'rc_rest_hr_blank')

        with self.assertRaises(UserError):
            days[TUESDAY].with_user(hr)._retail_overtime_rest_day_request("   ")

    def test_another_branch_cannot_raise_it(self):
        employee, _dept = self._branch_employee()
        days = self._week(employee, worked=[TUESDAY])
        stranger = self._user_in('ar_hr.group_team_leader', 'rc_rest_other_branch')

        with self.assertRaises(UserError):
            days[TUESDAY].with_user(stranger)._retail_overtime_rest_day_request("مش فرعه")
        self.assertFalse(days[TUESDAY].retail_overtime_rest_day)

    def test_a_day_already_with_the_operations_manager_cannot_be_raised_again(self):
        employee, _dept = self._branch_employee()
        days = self._week(employee)
        hr = self._user_in('hr.group_hr_user', 'rc_rest_hr_twice')

        with self.assertRaises(UserError):
            days[TUESDAY].with_user(hr)._retail_overtime_rest_day_request("تاني")
