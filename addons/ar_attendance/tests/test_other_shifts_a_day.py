"""Other shifts a day on the roster, as many as HR gives, the scans picking, and
«Ordered by» on the entry screen kept to HR's own people.

A roster row may carry other shifts besides its first: the person works one of them, and the day
is judged on whichever the first arrival is nearest. The first stays the plan and wins a tie.
August 2026 in Cairo is UTC+3: a scan stored at 10:05 UTC is 13:05 on the wall.
"""
from datetime import date, datetime, timedelta
from zoneinfo import ZoneInfo

from odoo import Command
from odoo.exceptions import UserError, ValidationError
from odoo.tests import tagged

from odoo.addons.ar_attendance.tests.common import RetailAttendanceCase


def _shift(env, name, code, hour_from, hour_to, family='morning'):
    return env['retail.shift.type'].create({
        'name': name, 'code': code, 'shift_family': family,
        'hour_from': hour_from, 'hour_to': hour_to, 'effective_date': '2024-01-01'})


@tagged('post_install', '-at_install')
class TestOtherShiftsADay(RetailAttendanceCase):
    """From the roster row to the judged day, through pairing, as the engine runs it."""

    def setUp(self):
        super().setUp()
        self.branch = self._department(name="Other Shifts Branch")
        self.device = self._device(department=self.branch, serial_number='OTHERSH01')
        self.employee = self._employee(name="Other Shifts Subject", badge=False)
        self.employee.department_id = self.branch
        self._enrol(self.device, 'T1', self.employee)
        self.morning = _shift(self.env, 'Other 08-17', 'OTHER_AM', 8.0, 17.0)
        self.split = _shift(self.env, 'Other 13-22', 'OTHER_MID', 13.0, 22.0, 'split')
        self.evening = _shift(self.env, 'Other 17-02', 'OTHER_PM', 17.0, 2.0, 'evening')
        self.env['retail.branch.policy'].search(
            [('department_id', '=', self.branch.id)]).unlink()
        self.policy = self.env['retail.branch.policy'].create({
            'department_id': self.branch.id, 'shift_policy': 'roster',
            'early_arrival_margin_hours': 1, 'late_leave_margin_hours': 1,
        })
        self.Roster = self.env['retail.shift.roster']
        self.Punch = self.env['retail.attendance.punch']
        self.Day = self.env['retail.attendance.day']

    def _row(self, day, others=()):
        return self.Roster.create({
            'employee_id': self.employee.id, 'date': day, 'shift_type_id': self.morning.id,
            'other_shift_type_ids': [Command.set([shift.id for shift in others])]})

    def _scan(self, when_utc):
        return self._punch(self.device, 'T1', when=when_utc)

    def _build(self):
        self.Punch._cron_build_attendances(employee_ids=self.employee.ids)
        self.Day._cron_build_days(employee_ids=self.employee.ids)

    def _day(self, day):
        return self.Day.search([('employee_id', '=', self.employee.id), ('date', '=', day)])

    def test_another_shift_is_matched_and_not_late(self):
        """13:05 to 22:00 on a day of 08-17 or 13-22: the other shift, five minutes late."""
        self._row('2026-08-03', [self.split])
        self._scan('2026-08-03 10:05:00')   # 13:05
        self._scan('2026-08-03 19:00:00')   # 22:00
        self._build()
        day = self._day('2026-08-03')
        self.assertEqual(day.shift_type_id, self.split)
        self.assertEqual(day.late_minutes, 5)
        self.assertEqual(day.early_leave_minutes, 0)

    def test_as_many_shifts_as_hr_gives(self):
        """Three shifts on one day: 17:05 to 02:00 is the evening one, not the morning or split."""
        self._row('2026-08-03', [self.split, self.evening])
        self._scan('2026-08-03 14:05:00')   # 17:05
        self._scan('2026-08-03 23:00:00')   # 02:00 on the 4th
        self._build()
        day = self._day('2026-08-03')
        self.assertEqual(day.shift_type_id, self.evening)
        self.assertEqual(day.late_minutes, 5)
        tz = self.employee._retail_shift_timezone()
        _day, shift, _reason = self.employee._retail_shift_day_for(
            datetime(2026, 8, 3, 13, 10, tzinfo=tz))
        self.assertEqual(shift, self.split, "13:10 is nearest the split shift's start")

    def test_the_first_shift_is_still_the_default(self):
        self._row('2026-08-03', [self.split, self.evening])
        self._scan('2026-08-03 05:10:00')   # 08:10
        self._scan('2026-08-03 14:00:00')   # 17:00
        self._build()
        day = self._day('2026-08-03')
        self.assertEqual(day.shift_type_id, self.morning)
        self.assertEqual(day.shift_source, 'roster')
        self.assertEqual(day.late_minutes, 10)

    def test_without_other_shifts_nothing_changes(self):
        row = self._row('2026-08-03')
        tz = self.employee._retail_shift_timezone()
        shift, reason = self.employee._retail_match_shift(
            date(2026, 8, 3), datetime(2026, 8, 3, 13, 5, tzinfo=tz), self.policy,
            self.morning, 'roster', roster=row)
        self.assertEqual((shift, reason), (self.morning, 'roster'))

    def test_last_nights_other_shift_does_not_take_a_morning_arrival(self):
        """Yesterday morning or night (22:00-07:00), today morning: 07:30 with nothing open from
        the night is this morning's, early; with a check-in at 22:00 it closes the night."""
        night = _shift(self.env, 'Other 22-07', 'OTHER_NT', 22.0, 7.0, 'night')
        self._row('2026-08-03', [night])
        self._row('2026-08-04')
        tz = self.employee._retail_shift_timezone()
        morning_scan = datetime(2026, 8, 4, 7, 30, tzinfo=tz)
        self.assertEqual(self.employee._retail_shift_day_for(morning_scan)[:2],
                         (date(2026, 8, 4), self.morning))
        self._scan('2026-08-03 19:00:00')   # 22:00 on the 3rd
        self.Punch._cron_build_attendances(employee_ids=self.employee.ids)
        self.assertEqual(self.employee._retail_shift_day_for(morning_scan)[:2],
                         (date(2026, 8, 3), night))

    def test_other_shifts_on_an_unapproved_week_go_to_review_with_nothing_deducted(self):
        self.Roster.with_context(retail_system_write=True).create({
            'employee_id': self.employee.id, 'date': '2026-08-03',
            'shift_type_id': self.morning.id, 'is_temporary': True,
            'other_shift_type_ids': [Command.set(self.split.ids)]})
        self._scan('2026-08-03 10:30:00')   # 13:30, late for either
        self._scan('2026-08-03 19:00:00')   # 22:00
        self._build()
        day = self._day('2026-08-03')
        self.assertEqual(day.state, 'review')
        self.assertTrue(day.roster_unapproved)
        self.assertEqual(day.deduction_days, 0.0)

    def test_other_shifts_on_a_public_holiday_are_judged_as_rostered(self):
        """A branch that rosters somebody onto a holiday means it: the other shift worked is
        judged, not turned into a day off."""
        self.env['resource.calendar.leaves'].create({
            'name': "Other Shifts Holiday", 'date_from': datetime(2026, 8, 2, 21, 0),
            'date_to': datetime(2026, 8, 3, 20, 59)})
        self._row('2026-08-03', [self.split])
        self._scan('2026-08-03 10:05:00')   # 13:05
        self._scan('2026-08-03 19:00:00')   # 22:00
        self._build()
        day = self._day('2026-08-03')
        self.assertNotEqual(day.state, 'rest')
        self.assertEqual(day.shift_type_id, self.split)
        self.assertEqual(day.late_minutes, 5)

    def test_a_rest_day_has_no_other_shifts_and_the_first_is_not_among_them(self):
        with self.assertRaises(ValidationError):
            self.Roster.create({'employee_id': self.employee.id, 'date': '2026-08-04',
                                'is_rest': True,
                                'other_shift_type_ids': [Command.set(self.split.ids)]})
        with self.assertRaises(ValidationError):
            self._row('2026-08-05', [self.morning])


@tagged('post_install', '-at_install')
class TestOtherShiftsOnTheEntryScreen(RetailAttendanceCase):
    """The entry screen keeps the other shifts in the draft and writes them on approval;
    «Ordered by» is HR's own people."""

    def setUp(self):
        super().setUp()
        root = self.env.ref('ar_hr.branches_department')
        self.branch = self._department("Other Entry Branch", parent_id=root.id)
        self.manager = self._employee("Other Entry Manager", department_id=self.branch.id)
        self.branch.manager_id = self.manager
        self.hr_user = self._user_in('hr.group_hr_user', 'rc_other_hr')
        self.hr_employee = self._employee("Other Entry HR", user_id=self.hr_user.id)
        self.alice = self._employee("Other Entry Alice", department_id=self.branch.id)
        tag = self.alice.id
        self.early = _shift(self.env, 'Other Entry 08-16', 'OE_AM_%s' % tag, 8.0, 16.0)
        self.mid = _shift(self.env, 'Other Entry 11-19', 'OE_MID_%s' % tag, 11.0, 19.0, 'split')
        self.late = _shift(self.env, 'Other Entry 14-22', 'OE_PM_%s' % tag, 14.0, 22.0, 'evening')
        self.Entry = self.env['retail.shift.entry']
        self.week = '2030-01-05'

    def _plan(self):
        days = [[self.early.id, False, False, [self.mid.id, self.late.id]]] * 6 \
            + [[False, True, False, []]]
        return {str(self.alice.id): days}

    def _rows(self):
        return self.env['retail.shift.roster'].search(
            [('employee_id', '=', self.alice.id), ('date', '>=', self.week)])

    def test_the_other_shifts_are_kept_and_written(self):
        Entry = self.Entry.with_user(self.hr_user)
        Entry.retail_shift_entry_draft(self.branch.id, self.week, self._plan())
        screen = Entry.retail_shift_entry(self.branch.id, self.week)
        alice = next(p for p in screen['people'] if p['id'] == self.alice.id)
        self.assertEqual(alice['days'][0],
                         [self.early.id, False, False, [self.mid.id, self.late.id]])
        self.assertTrue({self.mid.id, self.late.id} <= set(screen['shift_info']))
        Entry.retail_shift_entry_approve(self.branch.id, self.week, self._plan())
        rows = self._rows()
        working = rows.filtered(lambda row: not row.is_rest)
        self.assertEqual(len(working), 6)
        for row in working:
            self.assertEqual(row.other_shift_type_ids, self.mid | self.late)
        self.assertFalse(rows.filtered('is_rest').other_shift_type_ids)

    def test_taking_one_off_the_list_is_written(self):
        Entry = self.Entry.with_user(self.hr_user)
        Entry.retail_shift_entry_approve(self.branch.id, self.week, self._plan())
        plan = {str(self.alice.id): [[self.early.id, False, False, [self.late.id]]] * 6
                + [[False, True, False, []]]}
        self.Entry.with_user(self.hr_user).retail_shift_entry_approve(
            self.branch.id, self.week, plan)
        working = self._rows().filtered(lambda row: not row.is_rest)
        self.assertEqual(working.other_shift_type_ids, self.late)

    def test_a_draft_kept_with_one_other_shift_still_opens(self):
        """A day sent as one id, as the screen sent it before the list."""
        plan = {str(self.alice.id): [[self.early.id, False, False, self.late.id]] * 6
                + [[False, True, False, False]]}
        self.Entry.with_user(self.hr_user).retail_shift_entry_approve(
            self.branch.id, self.week, plan)
        working = self._rows().filtered(lambda row: not row.is_rest)
        self.assertEqual(working.other_shift_type_ids, self.late)

    def test_a_week_repeated_keeps_the_other_shifts(self):
        Entry = self.Entry.with_user(self.hr_user)
        Entry.retail_shift_entry_approve(self.branch.id, self.week, self._plan())
        self.env['retail.shift.roster']._retail_repeat_week(
            self.branch, date(2030, 1, 5), date(2030, 1, 12))
        row = self.env['retail.shift.roster'].search(
            [('employee_id', '=', self.alice.id), ('date', '=', '2030-01-12')])
        self.assertEqual((row.shift_type_id, row.other_shift_type_ids),
                         (self.early, self.mid | self.late))

    def test_ordered_by_is_the_account_signed_in(self):
        """Two HR accounts on one screen, one of them with no employee of its own: each sees its
        own name, and the rows never carry the other's."""
        unlinked = self._user_in('hr.group_hr_user', 'rc_order_unlinked')
        row = self.env['retail.shift.roster']
        for user, employee in ((self.hr_user, self.hr_employee), (unlinked, row.ordered_by_id)):
            Entry = self.Entry.with_user(user)
            self.assertEqual(
                Entry.retail_shift_entry(self.branch.id, self.week)['ordered_by'], user.name)
            plan = self._plan()
            if user == unlinked:
                plan[str(self.alice.id)][0] = [self.late.id, False, None, []]
            Entry.retail_shift_entry_approve(self.branch.id, self.week, plan)
            row = self.env['retail.shift.roster'].search(
                [('employee_id', '=', self.alice.id), ('date', '=', self.week)])
            self.assertEqual(row.ordered_by_id, employee)


@tagged('post_install', '-at_install')
class TestOtherShiftsOvertime(RetailAttendanceCase):
    """Overtime is measured from the end of the other shift the day was worked on."""

    def setUp(self):
        super().setUp()
        self.morning = self.env.ref('ar_attendance.shift_morning_9_6')    # 09:00-18:00
        self.evening = self.env.ref('ar_attendance.shift_evening_5_2')    # 17:00-02:00
        self.branch = self._department(
            "Other OT Branch", parent_id=self.env.ref('ar_hr.branches_department').id)
        self.env['retail.branch.policy'].create({
            'department_id': self.branch.id, 'shift_policy': 'roster'})
        self.employee = self._employee("Other OT Worker", department_id=self.branch.id)
        self.employee.sudo().write({'wage': 9000.0})

    def _worked(self, day, others):
        self.env['retail.shift.roster'].create({
            'employee_id': self.employee.id, 'date': day, 'shift_type_id': self.morning.id,
            'other_shift_type_ids': [Command.set(others.ids)]})
        tz = self.employee._punch_activity_timezone()

        def utc(hour):
            local = datetime.combine(day, datetime.min.time()).replace(tzinfo=tz) \
                + timedelta(hours=hour)
            return local.astimezone(ZoneInfo('UTC')).replace(tzinfo=None)

        record = self.env['hr.attendance'].create({
            'employee_id': self.employee.id, 'check_in': utc(17.0), 'check_out': utc(27.0),
            'retail_shift_day': day})
        record._retail_calculate_overtime()
        return record

    def test_overtime_starts_at_the_end_of_the_other_shift(self):
        """17:00 to 03:00 on a day of morning or evening: an hour past the evening's 02:00, not
        nine past the morning's 18:00."""
        evening = self._worked(date(2026, 3, 14), self.evening)
        self.assertEqual(evening.retail_overtime_hours, 1.0)
        self.assertNotIn("made up the lateness", evening.retail_overtime_explanation or '')
        # Without the other shift it is measured from the morning: eight hours late, made up by
        # the full day (change 7), so the same hour counts, for that reason.
        morning = self._worked(date(2026, 3, 15), self.env['retail.shift.type'])
        self.assertEqual(morning.retail_overtime_hours, 1.0)
        self.assertIn("made up the lateness", morning.retail_overtime_explanation,
                      "measured from the morning without the other shift")
