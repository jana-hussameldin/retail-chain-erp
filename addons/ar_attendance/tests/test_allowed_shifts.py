"""Change 2: more than one shift for an employee.

. HR sets the shifts a
person may work once; each check-in is matched to the nearest of the planned and the allowed
shifts, so working another allowed shift is never late. The planned shift stays the default. A
second shift the same day is overtime and goes to the branch manager, then the General Manager. A
scan no shift reaches is not accepted on its own: it goes to review for HR.

August 2026 in Cairo is UTC+3: a scan stored at 14:05 UTC is 17:05 on the wall.
"""
from datetime import date, datetime, timedelta
from zoneinfo import ZoneInfo

from odoo.tests import tagged

from odoo.addons.ar_attendance.tests.common import RetailAttendanceCase
from odoo.addons.ar_attendance.tests.test_absence import AbsenceSetup


def _shift(env, name, code, hour_from, hour_to):
    return env['retail.shift.type'].create({
        'name': name, 'code': code, 'shift_family': 'fixed',
        'hour_from': hour_from, 'hour_to': hour_to, 'effective_date': '2024-01-01'})


@tagged('post_install', '-at_install')
class TestAllowedShiftsDay(RetailAttendanceCase):
    """From the scans to the judged day, through pairing, as the engine runs it."""

    def setUp(self):
        super().setUp()
        self.branch = self._department(name="Allowed Shifts Branch")
        self.device = self._device(department=self.branch, serial_number='ALLOWED001')
        self.employee = self._employee(name="Allowed Shifts Subject", badge=False)
        self.employee.department_id = self.branch
        self._enrol(self.device, 'A1', self.employee)

        self.morning = _shift(self.env, 'Allowed 08-17', 'ALLOW_AM', 8.0, 17.0)
        self.evening = _shift(self.env, 'Allowed 17-02', 'ALLOW_PM', 17.0, 2.0)
        self.env['retail.branch.policy'].search(
            [('department_id', '=', self.branch.id)]).unlink()
        # Narrow margins, so a scan far from both shifts is far from both shifts.
        self.policy = self.env['retail.branch.policy'].create({
            'department_id': self.branch.id, 'shift_policy': 'fixed',
            'fixed_shift_type_id': self.morning.id, 'rest_dayofweek': '4',
            'early_arrival_margin_hours': 1, 'late_leave_margin_hours': 1,
            'allowed_shift_type_ids': [(6, 0, self.evening.ids)],
        })
        self.Punch = self.env['retail.attendance.punch']
        self.Day = self.env['retail.attendance.day']

    def _scan(self, when_utc):
        return self._punch(self.device, 'A1', when=when_utc)

    def _build(self):
        self.Punch._cron_build_attendances(employee_ids=self.employee.ids)
        self.Day._cron_build_days(employee_ids=self.employee.ids)

    def _day(self, day):
        return self.Day.search([('employee_id', '=', self.employee.id), ('date', '=', day)])

    def test_the_planned_shift_is_still_the_default(self):
        self._scan('2026-08-03 05:10:00')   # 08:10
        self._scan('2026-08-03 14:00:00')   # 17:00
        self._build()
        day = self._day('2026-08-03')
        self.assertEqual(day.shift_type_id, self.morning)
        self.assertEqual(day.shift_source, 'fixed')
        self.assertEqual(day.late_minutes, 10)

    def test_another_allowed_shift_is_matched_and_not_late(self):
        """17:05 to 02:00: the evening shift, five minutes late, not nine hours."""
        self._scan('2026-08-03 14:05:00')   # 17:05
        self._scan('2026-08-03 23:00:00')   # 02:00 on the 4th
        self._build()
        day = self._day('2026-08-03')
        self.assertEqual(day.shift_type_id, self.evening)
        self.assertEqual(day.shift_source, 'matched')
        self.assertEqual(day.late_minutes, 5)
        self.assertEqual(day.early_leave_minutes, 0)

    def test_a_check_out_after_midnight_belongs_to_the_shift_of_the_day_before(self):
        self._scan('2026-08-03 14:00:00')   # 17:00
        self._scan('2026-08-03 22:40:00')   # 01:40 on the 4th
        self._build()
        attendance = self.env['hr.attendance'].search([('employee_id', '=', self.employee.id)])
        self.assertEqual(len(attendance), 1)
        self.assertEqual(attendance.retail_shift_day, date(2026, 8, 3))
        self.assertEqual(self._day('2026-08-03').shift_type_id, self.evening)
        self.assertFalse(self._day('2026-08-04').attendance_ids)

        tz = self.employee._retail_shift_timezone()
        local = datetime(2026, 8, 4, 1, 40, tzinfo=tz)
        day, shift, reason = self.employee._retail_shift_day_for(local)
        self.assertEqual((day, shift, reason), (date(2026, 8, 3), self.evening, 'matched'))

    def test_a_morning_arrival_is_not_last_nights_overrun(self):
        """07:30 is inside the evening shift's late margin of the night before only on paper."""
        tz = self.employee._retail_shift_timezone()
        self.policy.late_leave_margin_hours = 6
        day, shift, _reason = self.employee._retail_shift_day_for(
            datetime(2026, 8, 4, 7, 30, tzinfo=tz))
        self.assertEqual((day, shift), (date(2026, 8, 4), self.morning))

    def test_a_scan_no_allowed_shift_reaches_goes_to_review(self):
        """05:00 is an hour before the morning shift's earliest arrival and three after the
        evening shift's latest leave: nothing is invented, HR decides."""
        first = self._scan('2026-08-03 02:00:00')   # 05:00
        self._scan('2026-08-03 05:30:00')           # 08:30
        self.Punch._cron_build_attendances(employee_ids=self.employee.ids)
        self.assertEqual(first.state, 'review')
        self.assertEqual(first.review_reason, 'before_shift')

    def test_without_allowed_shifts_nothing_changes(self):
        self.policy.allowed_shift_type_ids = [(5, 0, 0)]
        tz = self.employee._retail_shift_timezone()
        shift, reason = self.employee._retail_match_shift(
            date(2026, 8, 3), datetime(2026, 8, 3, 17, 5, tzinfo=tz), self.policy,
            self.morning, 'fixed')
        self.assertEqual((shift, reason), (self.morning, 'fixed'))

    def test_the_employees_own_list_replaces_the_branchs(self):
        afternoon = _shift(self.env, 'Allowed 13-22', 'ALLOW_MID', 13.0, 22.0)
        self.employee.retail_allowed_shift_type_ids = [(6, 0, afternoon.ids)]
        tz = self.employee._retail_shift_timezone()
        shift, reason = self.employee._retail_match_shift(
            date(2026, 8, 3), datetime(2026, 8, 3, 13, 5, tzinfo=tz), self.policy,
            self.morning, 'fixed')
        self.assertEqual((shift, reason), (afternoon, 'matched'))


@tagged('post_install', '-at_install')
class TestAllowedShiftsOvertime(RetailAttendanceCase):
    """The overtime reads the shift matched; a second shift is overtime and waits for approval."""

    def setUp(self):
        super().setUp()
        self.morning = self.env.ref('ar_attendance.shift_morning_9_6')    # 09:00-18:00
        self.evening = self.env.ref('ar_attendance.shift_evening_5_2')    # 17:00-02:00
        self.branch = self._department(
            "Allowed OT Branch", parent_id=self.env.ref('ar_hr.branches_department').id)
        self.env['retail.branch.policy'].create({
            'department_id': self.branch.id, 'shift_policy': 'roster',
            'allowed_shift_type_ids': [(6, 0, self.evening.ids)]})
        self.employee = self._employee("Allowed OT Worker", department_id=self.branch.id)
        self.employee.sudo().write({'wage': 9000.0})
        manager = self._employee("Allowed OT Manager", department_id=self.branch.id)
        self.branch.manager_id = manager
        self.manager = self._user_in('ar_hr.group_team_leader', 'allowed.ot.bm')
        manager.user_id = self.manager
        self.gm = self._user_in('ar_hr.group_ceo', 'allowed.ot.gm')

    def _attendance(self, day, in_hour, out_hour):
        """Local Cairo hours; an hour past 24 is the next morning."""
        tz = self.employee._punch_activity_timezone()

        def utc(hour):
            local = datetime.combine(day, datetime.min.time()).replace(tzinfo=tz) \
                + timedelta(hours=hour)
            return local.astimezone(ZoneInfo('UTC')).replace(tzinfo=None)

        return self.env['hr.attendance'].create({
            'employee_id': self.employee.id, 'check_in': utc(in_hour),
            'check_out': utc(out_hour), 'retail_shift_day': day})

    def _roster_morning(self, day):
        self.env['retail.shift.roster'].create({
            'employee_id': self.employee.id, 'date': day, 'shift_type_id': self.morning.id})

    def test_an_allowed_evening_is_not_overtime_over_the_planned_morning(self):
        day = date(2026, 3, 14)
        self._roster_morning(day)
        record = self._attendance(day, 17.0, 26.0)     # 17:00 to 02:00
        record._retail_calculate_overtime()
        self.assertEqual(record.retail_overtime_hours, 0.0)

    def test_a_second_shift_the_same_day_is_overtime_for_the_gm(self):
        day = date(2026, 3, 15)
        self._roster_morning(day)
        first = self._attendance(day, 9.0, 18.0)
        second = self._attendance(day, 18.5, 26.0)     # 18:30 to 02:00
        (first | second)._retail_calculate_overtime()

        self.assertEqual(second.retail_overtime_hours, 8.0)
        self.assertEqual(second.retail_overtime_state, 'draft')

        second.with_user(self.gm).action_overtime_approve()
        self.assertEqual(second.retail_overtime_state, 'approved')


@tagged('post_install', '-at_install')
class TestThreeShiftsRoundTheClock(RetailAttendanceCase):
    """Three shifts covering the day, rotated freely: 08-16, 16-24,
    00-08, with no daily roster. The scan says which one was worked; a late arrival is late for
    that shift; an arrival more than the early margin before a shift is not that shift's.

    December 2026 in Cairo is UTC+2: a scan stored at 21:50 UTC is 23:50 on the wall.
    """

    def setUp(self):
        super().setUp()
        self.branch = self._department(name="Round The Clock Branch")
        self.device = self._device(department=self.branch, serial_number='ROUND00001')
        self.employee = self._employee(name="Round The Clock Worker", badge=False)
        self.employee.department_id = self.branch
        self._enrol(self.device, 'R1', self.employee)
        self.morning = _shift(self.env, 'Round 08-16', 'ROUND_AM', 8.0, 16.0)
        self.evening = _shift(self.env, 'Round 16-24', 'ROUND_PM', 16.0, 0.0)
        self.night = _shift(self.env, 'Round 00-08', 'ROUND_NT', 0.0, 8.0)
        self.env['retail.branch.policy'].search(
            [('department_id', '=', self.branch.id)]).unlink()
        self.policy = self.env['retail.branch.policy'].create({
            'department_id': self.branch.id, 'shift_policy': 'fixed',
            'fixed_shift_type_id': self.morning.id, 'rest_dayofweek': '4',
            'early_arrival_margin_hours': 1, 'late_leave_margin_hours': 1,
            'allowed_shift_type_ids': [(6, 0, (self.evening | self.night).ids)],
        })
        self.Punch = self.env['retail.attendance.punch']
        self.Day = self.env['retail.attendance.day']
        self.tz = self.employee._retail_shift_timezone()

    def _resolve(self, *wall):
        return self.employee._retail_shift_day_for(datetime(*wall, tzinfo=self.tz))[:2]

    def _worked(self, in_utc, out_utc):
        self._punch(self.device, 'R1', when=in_utc)
        self._punch(self.device, 'R1', when=out_utc)
        self.Punch._cron_build_attendances(employee_ids=self.employee.ids)
        self.Day._cron_build_days(employee_ids=self.employee.ids)

    def _day(self, day):
        return self.Day.search([('employee_id', '=', self.employee.id), ('date', '=', day)])

    def test_each_scan_picks_its_shift(self):
        self.assertEqual(self._resolve(2026, 12, 1, 8, 5), (date(2026, 12, 1), self.morning))
        self.assertEqual(self._resolve(2026, 12, 1, 16, 5), (date(2026, 12, 1), self.evening))
        self.assertEqual(self._resolve(2026, 12, 2, 0, 5), (date(2026, 12, 2), self.night))

    def test_an_early_arrival_for_the_night_shift_is_that_nights(self):
        """23:50 is ten minutes early for 00:00, not eight hours late for 16:00."""
        self.assertEqual(self._resolve(2026, 12, 1, 23, 50), (date(2026, 12, 2), self.night))

    def test_hours_late_for_the_morning_are_late_not_early_for_the_evening(self):
        """13:00 is three hours before the evening shift, past the one-hour early margin."""
        self.assertEqual(self._resolve(2026, 12, 1, 13, 0), (date(2026, 12, 1), self.morning))
        self.assertEqual(self._resolve(2026, 12, 1, 15, 30), (date(2026, 12, 1), self.evening))

    def test_the_evening_shift_late_and_judged_on_its_own_start(self):
        self._worked('2026-12-01 14:20:00', '2026-12-01 22:00:00')   # 16:20 to 00:00
        day = self._day('2026-12-01')
        self.assertEqual(day.shift_type_id, self.evening)
        self.assertEqual(day.late_minutes, 20)

    def test_the_night_shift_from_an_early_arrival_the_evening_before(self):
        self._worked('2026-12-01 21:50:00', '2026-12-02 06:00:00')   # 23:50 to 08:00
        attendance = self.env['hr.attendance'].search([('employee_id', '=', self.employee.id)])
        self.assertEqual(attendance.retail_shift_day, date(2026, 12, 2))
        day = self._day('2026-12-02')
        self.assertEqual(day.shift_type_id, self.night)
        self.assertEqual(day.late_minutes, 0)

    def test_five_hours_late_for_the_morning_is_five_hours_late(self):
        self._worked('2026-12-01 11:00:00', '2026-12-01 14:00:00')   # 13:00 to 16:00
        day = self._day('2026-12-01')
        self.assertEqual(day.shift_type_id, self.morning)
        self.assertEqual(day.late_minutes, 300)


@tagged('post_install', '-at_install')
class TestNoAllowedShiftsAsBefore(AbsenceSetup, RetailAttendanceCase):
    """Nobody given allowed shifts: every scan lands on the day it always did. Default margins,
    a roster of 15:00-23:00 on the 5th and 00:00-08:00 on the 6th."""

    def setUp(self):
        super().setUp()
        self.late = _shift(self.env, 'Before 15-23', 'BEFORE_PM', 15.0, 23.0)
        self.night = _shift(self.env, 'Before 00-08', 'BEFORE_NT', 0.0, 8.0)
        self._roster(shift_type_id=self.late.id)
        self._roster(date='2026-08-06', shift_type_id=self.night.id)
        self.tz = self.employee._retail_shift_timezone()

    def _day_on(self, day):
        return self.Day.search([('employee_id', '=', self.employee.id), ('date', '=', day)])

    def test_a_check_out_at_23_10_stays_on_its_own_day(self):
        """The one scan of the day, 23:10, is the forgotten check-out of the 5th's 15:00-23:00,
        not an early arrival for the 6th's 00:00."""
        self._punch(self.device, 'D1', when='2026-08-05 20:10:00')   # 23:10
        self.Punch._cron_build_attendances(employee_ids=self.employee.ids)
        self._evaluate()
        self.assertTrue(self._day_on(date(2026, 8, 5)).missing_punch)
        self.assertFalse(self._day_on(date(2026, 8, 6)).missing_punch)
        day, shift, reason = self.employee._retail_shift_day_for(
            datetime(2026, 8, 5, 23, 10, tzinfo=self.tz))
        self.assertEqual((day, shift, reason), (date(2026, 8, 5), self.late, 'roster'))

    def test_with_allowed_shifts_a_check_out_is_still_not_the_next_days_arrival(self):
        """The same 23:10 after a 15:00 check-in, with an allowed night list: the day is still
        open, so 23:10 is its end."""
        self.policy.allowed_shift_type_ids = [(6, 0, self.night.ids)]
        self._punch(self.device, 'D1', when='2026-08-05 12:00:00')   # 15:00
        self._punch(self.device, 'D1', when='2026-08-05 20:10:00')   # 23:10
        self.Punch._cron_build_attendances(employee_ids=self.employee.ids)
        self._evaluate()
        day, shift, _reason = self.employee._retail_shift_day_for(
            datetime(2026, 8, 5, 23, 10, tzinfo=self.tz))
        self.assertEqual((day, shift), (date(2026, 8, 5), self.late))
        self.assertEqual(self._day_on(date(2026, 8, 5)).state, 'ok')


@tagged('post_install', '-at_install')
class TestAllowedShiftsKeepTheSafeguards(AbsenceSetup, RetailAttendanceCase):
    """A day matched to an allowed shift keeps what its plan said: a copied roster deducts
    nothing, and a fixed shift gives way to a public holiday."""

    def setUp(self):
        super().setUp()
        self.evening = _shift(self.env, 'Guard 17-02', 'GUARD_PM', 17.0, 2.0)
        self.policy.allowed_shift_type_ids = [(6, 0, self.evening.ids)]

    def _evening_worked(self):
        self._punch(self.device, 'D1', when='2026-08-05 14:40:00')   # 17:40, 40 minutes late
        self._punch(self.device, 'D1', when='2026-08-05 22:55:00')   # 01:55 on the 6th
        self.Punch._cron_build_attendances(employee_ids=self.employee.ids)
        self._evaluate()
        return self._day()

    def test_an_allowed_shift_on_a_copied_roster_goes_to_hr_with_nothing_deducted(self):
        self.Roster.with_context(retail_system_write=True).create({
            'employee_id': self.employee.id, 'date': self.day,
            'shift_type_id': self.shift.id, 'is_temporary': True})
        record = self._evening_worked()
        self.assertEqual(record.state, 'review')
        self.assertTrue(record.roster_unapproved)
        self.assertEqual(record.deduction_days, 0.0)
        self.assertFalse(record.late_arrival)

    def test_a_fixed_shift_on_a_public_holiday_is_rest_whatever_shift_was_worked(self):
        self.policy.write({'shift_policy': 'fixed', 'fixed_shift_type_id': self.shift.id})
        self.env['resource.calendar.leaves'].create({
            'name': "Holiday", 'date_from': datetime(2026, 8, 4, 21, 0),
            'date_to': datetime(2026, 8, 5, 20, 59)})
        record = self._evening_worked()
        self.assertEqual(record.state, 'rest')
        self.assertEqual(record.late_minutes, 0)
        self.assertEqual(record.deduction_days, 0.0)


@tagged('post_install', '-at_install')
class TestAllowedNightShiftOnlyClosesItsOwnNight(AbsenceSetup, RetailAttendanceCase):
    """Last night's allowed shift takes a scan only as its check-out. Default margins."""

    def setUp(self):
        super().setUp()
        self.tz = self.employee._retail_shift_timezone()

    def _fixed(self, morning, night):
        self.policy.write({'shift_policy': 'fixed', 'fixed_shift_type_id': morning.id,
                           'allowed_shift_type_ids': [(6, 0, night.ids)]})

    def _build(self):
        self.Punch._cron_build_attendances(employee_ids=self.employee.ids)
        self._evaluate()

    def test_an_early_arrival_is_this_mornings_not_last_nights(self):
        """Morning 08:00-16:00, allowed night 22:00-06:00: 06:50 with nothing open from the night
        is seventy minutes early for the morning, not fifty past the night's end."""
        morning = _shift(self.env, 'Morning 08-16', 'CLOSE_AM', 8.0, 16.0)
        self._fixed(morning, _shift(self.env, 'Night 22-06', 'CLOSE_NT', 22.0, 6.0))
        self._punch(self.device, 'D1', when='2026-08-05 03:50:00')   # 06:50
        self._punch(self.device, 'D1', when='2026-08-05 13:00:00')   # 16:00
        self._build()
        attendance = self.env['hr.attendance'].search([('employee_id', '=', self.employee.id)])
        self.assertEqual(attendance.retail_shift_day, date(2026, 8, 5))
        record = self._day()
        self.assertEqual(record.shift_type_id, morning)
        self.assertEqual(record.late_minutes, 0)

    def test_a_check_out_as_near_the_nights_end_as_the_mornings_start_is_the_nights(self):
        """Morning 07:00-15:00, allowed night 23:00-07:00, in at 23:00: 07:05 is five minutes
        past the night's end and five past the morning's start, and the night is still open."""
        night = _shift(self.env, 'Night 23-07', 'CLOSE_NT2', 23.0, 7.0)
        self._fixed(_shift(self.env, 'Morning 07-15', 'CLOSE_AM2', 7.0, 15.0), night)
        self._punch(self.device, 'D1', when='2026-08-04 20:00:00')   # 23:00 on the 4th
        self._punch(self.device, 'D1', when='2026-08-05 04:05:00')   # 07:05 on the 5th
        self._build()
        attendance = self.env['hr.attendance'].search([('employee_id', '=', self.employee.id)])
        self.assertEqual(attendance.retail_shift_day, date(2026, 8, 4))
        day, shift, reason = self.employee._retail_shift_day_for(
            datetime(2026, 8, 5, 7, 5, tzinfo=self.tz))
        self.assertEqual((day, shift, reason), (date(2026, 8, 4), night, 'matched'))
        self.assertFalse(self._day().attendance_ids)


@tagged('post_install', '-at_install')
class TestAllowedShiftsNearestStartWithDefaultMargins(AbsenceSetup, RetailAttendanceCase):
    """HR sets each person's shifts and the arrival picks the one that starts
    nearest, so coming at 13:00 means the shift that starts nearest 13:00, not five hours late for
    the morning. Checked with the default margins (3 hours early, 5 late)."""

    def test_a_13_00_arrival_takes_the_nearest_allowed_shift_not_late_for_the_morning(self):
        morning = _shift(self.env, 'Open 08-16', 'OPEN_AM', 8.0, 16.0)
        evening = _shift(self.env, 'Open 16-24', 'OPEN_PM', 16.0, 0.0)
        self.policy.write({'shift_policy': 'fixed', 'fixed_shift_type_id': morning.id,
                           'allowed_shift_type_ids': [(6, 0, evening.ids)]})
        tz = self.employee._retail_shift_timezone()
        day, shift, reason = self.employee._retail_shift_day_for(
            datetime(2026, 8, 5, 13, 0, tzinfo=tz))
        self.assertEqual((day, shift, reason), (date(2026, 8, 5), evening, 'matched'))
