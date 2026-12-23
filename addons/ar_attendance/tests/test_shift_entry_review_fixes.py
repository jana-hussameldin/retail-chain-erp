"""Change 6 under review: a «Permanent» week is HR's explicit choice and is judged as usual, a day
moved onto one of its other shifts is written by every writer, a scan reads the roster once, and
«Ordered by» is HR's own people on every way into the roster.

August 2026 in Cairo is UTC+3: a scan stored at 06:00 UTC is 09:00 on the wall. and
are Saturdays; is a Saturday whose deadline is far off.
"""
from datetime import date, datetime, time, timedelta
from unittest.mock import patch
from zoneinfo import ZoneInfo

from odoo import Command
from odoo.exceptions import UserError
from odoo.tests import tagged

from odoo.addons.ar_attendance.tests.common import RetailAttendanceCase

SOURCE, TARGET = date(2026, 8, 1), date(2026, 8, 8)
MONDAY, TUESDAY = date(2026, 8, 10), date(2026, 8, 11)


def _shift(env, name, code, hour_from, hour_to, family='morning'):
    return env['retail.shift.type'].create({
        'name': name, 'code': code, 'shift_family': family,
        'hour_from': hour_from, 'hour_to': hour_to, 'effective_date': '2024-01-01'})


class ReviewFixesSetup:

    def setUp(self):
        super().setUp()
        root = self.env.ref('ar_hr.branches_department')
        self.branch = self._department("Review Fix Branch", parent_id=root.id)
        self.env['retail.branch.policy'].search(
            [('department_id', '=', self.branch.id)]).unlink()
        self.env['retail.branch.policy'].create({
            'department_id': self.branch.id, 'shift_policy': 'roster'})
        self.device = self._device(department=self.branch, serial_number='REVIEWFIX1')
        self.manager = self._employee("Review Fix Manager", department_id=self.branch.id)
        self.manager.user_id = self._user_in('ar_hr.group_team_leader', 'rc_rf_bm')
        self.branch.manager_id = self.manager
        self.hr_user = self._user_in('hr.group_hr_user', 'rc_rf_hr')
        self.hr_employee = self._employee("Review Fix HR", user_id=self.hr_user.id)
        self.alice = self._employee("Review Fix Alice", department_id=self.branch.id, badge=False)
        self._enrol(self.device, 'RF1', self.alice)
        tag = self.alice.id
        self.morning = _shift(self.env, 'Review 09-17', 'RF_AM_%s' % tag, 9.0, 17.0)
        self.evening = _shift(self.env, 'Review 17-02', 'RF_PM_%s' % tag, 17.0, 2.0, 'evening')
        self.Roster = self.env['retail.shift.roster']
        self.Entry = self.env['retail.shift.entry']
        self.Day = self.env['retail.attendance.day']


@tagged('post_install', '-at_install')
class TestPermanentWeekIsJudged(ReviewFixesSetup, RetailAttendanceCase):
    """shifts are normally fixed, so a week HR chose to repeat («Permanent»,
    confirmed on the screen) is an approved week and its days are judged as usual. One week, the
    screen's default, repeats nothing."""

    def _approve(self, repeat):
        plan = {str(self.alice.id): [[self.morning.id, False, False, []]] * 6
                + [[False, True, False, []]]}
        self.Entry.with_user(self.hr_user).retail_shift_entry_approve(
            self.branch.id, str(SOURCE), plan, repeat=repeat)

    def _cron(self):
        """Thursday of the source week, past the reminder: when the repeat writes the next."""
        tz = ZoneInfo('Africa/Cairo')
        now = datetime(2026, 8, 6, 1, 0, tzinfo=tz)
        deadline = datetime.combine(TARGET, time.min, tzinfo=tz) - timedelta(hours=24)
        self.branch._retail_check_own_roster_deadline(
            now, SOURCE, TARGET, deadline, deadline - timedelta(hours=24))

    def _next_week(self):
        return self.Roster.search([('employee_id', '=', self.alice.id), ('date', '>=', TARGET)])

    def _day(self, day):
        return self.Day.search([('employee_id', '=', self.alice.id), ('date', '=', day)])

    def test_a_permanent_week_repeats_approved_and_is_judged(self):
        self._approve(repeat=True)
        self._cron()
        rows = self._next_week()
        self.assertEqual(len(rows), 7)
        self.assertFalse(any(rows.mapped('is_temporary')), "HR chose to repeat it")
        week = self.env['retail.roster.week'].search(
            [('department_id', '=', self.branch.id), ('week_start', '=', TARGET)])
        self.assertEqual((week.state, week.origin), ('approved', 'repeat'))

        self._punch(self.device, 'RF1', when='2026-08-11 06:40:00')     # Tuesday 09:40
        self._punch(self.device, 'RF1', when='2026-08-11 14:00:00')     # Tuesday 17:00
        self.env['retail.attendance.punch']._cron_build_attendances(
            employee_ids=self.alice.ids)
        self.Day._cron_build_days(employee_ids=self.alice.ids, date_from=TARGET,
                                  date_to=TARGET + timedelta(days=6))
        monday = self._day(MONDAY)
        self.assertEqual((monday.state, monday.deduction_days), ('absent', 1.5))
        self.assertFalse(monday.roster_unapproved)
        tuesday = self._day(TUESDAY)
        self.assertEqual(tuesday.late_minutes, 40)
        self.assertNotEqual(tuesday.state, 'review')
        self.assertFalse(tuesday.roster_unapproved)

    def test_one_week_the_default_repeats_nothing(self):
        self._approve(repeat=False)
        self._cron()
        self.assertFalse(self.branch.retail_roster_repeats)
        self.assertFalse(self._next_week())


@tagged('post_install', '-at_install')
class TestMovedOntoAnOtherShift(ReviewFixesSetup, RetailAttendanceCase):
    """Monday's morning with evening as its other shift, moved to evening: evening is the first
    now, and no longer an other one."""

    MONDAY = date(2030, 1, 7)

    def setUp(self):
        super().setUp()
        self.row = self.Roster.create({
            'employee_id': self.alice.id, 'date': self.MONDAY, 'shift_type_id': self.morning.id,
            'other_shift_type_ids': [Command.set(self.evening.ids)]})

    def test_the_week_writer(self):
        self.Roster._write_days(self.alice, [(self.MONDAY, self.evening, False)])
        self.assertEqual(self.row.shift_type_id, self.evening)
        self.assertNotIn(self.evening, self.row.other_shift_type_ids)


@tagged('post_install', '-at_install')
class TestOneRosterReadAScan(ReviewFixesSetup, RetailAttendanceCase):
    """Placing a scan reads the roster of the three days it may belong to once, whoever scans:
    it used to search again for the shift and again for its other shifts, day by day."""

    def _roster_queries(self, call):
        cr = self.env.cr
        execute = cr.execute
        seen = []

        def counting(query, *args, **kwargs):
            if 'retail_shift_roster' in str(getattr(query, 'code', query)):
                seen.append(query)
            return execute(query, *args, **kwargs)

        with patch.object(cr, 'execute', counting):
            call()
        return len(seen)

    def test_each_scan_reads_the_roster_once(self):
        people = self.env['hr.employee']
        for index in range(5):
            person = self._employee("Review Fix Scan %s" % index, department_id=self.branch.id,
                                    badge=False)
            self.Roster.create([{
                'employee_id': person.id, 'date': date(2026, 8, day),
                'shift_type_id': self.morning.id,
                'other_shift_type_ids': [Command.set(self.evening.ids)]} for day in (9, 10, 11)])
            people |= person
        tz = self.alice._retail_shift_timezone()
        scan = datetime(2026, 8, 10, 9, 5, tzinfo=tz)
        for person in people:
            self.env.invalidate_all()
            count = self._roster_queries(lambda p=person: p._retail_shift_day_for(scan))
            # One search and the one read of the rows it found.
            self.assertLessEqual(count, 2, "the roster is read %s times for one scan" % count)
        self.assertEqual(people[0]._retail_shift_day_for(scan)[:2],
                         (date(2026, 8, 10), self.morning))


@tagged('post_install', '-at_install')
class TestOrderedByIsHrOnEveryPath(ReviewFixesSetup, RetailAttendanceCase):
    """HR names somebody from HR under «Ordered by» on the screen, both wizards and a direct
    write, and nobody else."""

    WEEK = date(2030, 1, 5)

    def setUp(self):
        super().setUp()
        self.ops = self._employee(
            "Review Fix Operations",
            user_id=self._user_in('ar_hr.group_operations_manager', 'rc_rf_ops').id)

    def _rows(self):
        return self.Roster.search([('employee_id', '=', self.alice.id)])

    def test_the_week_wizard(self):
        Wizard = self.env['retail.roster.wizard'].with_user(self.hr_user)
        values = {'department_id': self.branch.id, 'week_start': self.WEEK,
                  'employee_ids': [Command.set(self.alice.ids)],
                  'sat_shift_id': self.morning.id}
        Wizard.create(values).action_apply()
        self.assertEqual(self._rows().ordered_by_id, self.hr_employee)

    def test_the_assignment_wizard(self):
        Wizard = self.env['retail.shift.assignment.wizard'].with_user(self.hr_user)
        values = {'department_id': self.branch.id, 'week_start': self.WEEK,
                  'line_ids': [Command.create({'shift_type_id': self.morning.id,
                                               'rest_day': 'fri',
                                               'employee_ids': [Command.set(self.alice.ids)]})]}
        wizard = Wizard.create(values)
        self.assertEqual(wizard.ordered_by_user_id, self.hr_user)
        wizard.action_apply()
        self.assertEqual(self._rows().ordered_by_id, self.hr_employee)

    def test_a_direct_write(self):
        Roster = self.Roster.with_user(self.hr_user)
        values = {'employee_id': self.alice.id, 'date': self.WEEK,
                  'shift_type_id': self.morning.id}
        with self.assertRaisesRegex(UserError, "somebody from HR"):
            Roster.create(dict(values, ordered_by_id=self.manager.id))
        row = Roster.create(dict(values, ordered_by_id=self.hr_employee.id))
        with self.assertRaisesRegex(UserError, "somebody from HR"):
            row.write({'ordered_by_id': self.manager.id})
        self.assertEqual(row.ordered_by_id, self.hr_employee)

    def test_operations_name_themselves(self):
        row = self.Roster.with_user(self.ops.user_id).create({
            'employee_id': self.alice.id, 'date': self.WEEK,
            'shift_type_id': self.morning.id, 'ordered_by_id': self.ops.id})
        self.assertEqual(row.ordered_by_id, self.ops)
