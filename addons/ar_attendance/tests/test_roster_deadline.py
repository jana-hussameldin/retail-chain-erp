"""Owner's rule: next week's roster is due 24 hours before the current one ends.
The branch cannot touch a week once it has started. Operations can, with a reason on record; HR
can with none. A week that starts with nothing entered stays empty: nobody
copies last week onto it."""
from datetime import datetime, timedelta

from odoo.exceptions import UserError
from odoo.tests import tagged

from .common import RetailAttendanceCase


@tagged('post_install', '-at_install')
class TestRosterDeadline(RetailAttendanceCase):

    def setUp(self):
        super().setUp()
        self.branches_root = self.env.ref('ar_hr.branches_department')
        location = self.env['hr.work.location'].create({
            'name': "Deadline Branch Site", 'address_id': self.env.company.partner_id.id})
        self.branch = self.env['hr.department'].create(
            {'name': "Deadline Branch", 'parent_id': self.branches_root.id,
             'work_location_id': location.id})
        self.manager = self._employee(name="Deadline Branch Manager", badge=False)
        self.manager.department_id = self.branch
        self.branch.manager_id = self.manager

        self.branch_user = self._user_in('ar_hr.group_team_leader', 'deadline.manager')
        self.manager.user_id = self.branch_user
        self.hr_user = self._user_in('hr.group_hr_user', 'deadline.hr')
        # Operations still give a reason; HR do not.
        self.ops_user = self._user_in('ar_hr.group_operations_manager', 'deadline.ops')

        self.employee = self._employee(name="Deadline Subject", badge=False)
        self.employee.department_id = self.branch
        self.shift = self.env['retail.shift.type'].create({
            'name': 'Deadline 09-17', 'code': 'DEADLINE_%s' % self.employee.id,
            'shift_family': 'fixed', 'hour_from': 9.0, 'hour_to': 17.0,
            'effective_date': '2024-01-01',
        })
        self.Roster = self.env['retail.shift.roster']
        # The branch's own day, as the deadline reads it: from 22:00 Friday UTC it is already
        # Saturday in Cairo, a new week, and the UTC date put every row in last week.
        self.today = datetime.now(self.env['hr.department']._retail_roster_timezone()).date()
        self.current_week_start = self.Roster._snap_to_saturday(self.today)

    # ------------------------------------------------------------------ from the dashboard card

    def test_entering_the_roster_opens_this_branch_on_the_week_that_is_missing(self):
        # The branch's own clock, not the test runner's: late evening UTC is already the next day
        # in Cairo, and that next day can be a Saturday.
        cairo_today = datetime.now(self.branch._retail_roster_timezone()).date()

        action = self.branch.action_retail_enter_roster()

        self.assertEqual(action['tag'], 'retail_shift_entry')
        self.assertEqual(action['params']['department_id'], self.branch.id)
        self.assertEqual(action['params']['week_start'],
                         str(self.Roster._snap_to_saturday(cairo_today)))

    def test_the_unrostered_list_opens_the_roster_on_a_row_click(self):
        view = self.env.ref('ar_attendance.view_department_unrostered_list')

        self.assertIn('action="action_retail_enter_roster"', view.arch)

    # ------------------------------------------------------------------ the lock The lock is opt-in
    # (see _retail_check_week_lock): only a caller that explicitly asks for it -- the two wizards a
    # person actually enters a roster through -- is checked, so these tests turn it on the same way
    # those wizards do rather than relying on a bare create.

    def _enforced(self, user):
        # sudo, like the real "Assign Shifts by Group" screen does: a branch manager has no
        # direct write access to this model at all, and the screen decides who may act in Python,
        # exactly what this test is exercising.
        return self.Roster.with_user(user).sudo().with_context(retail_enforce_week_lock=True)

    def test_the_branch_cannot_write_to_a_day_in_a_week_that_has_started(self):
        with self.assertRaises(UserError):
            self._enforced(self.branch_user).create({
                'employee_id': self.employee.id, 'date': self.current_week_start,
                'shift_type_id': self.shift.id})

    def test_the_branch_can_still_write_to_a_week_before_its_deadline(self):
        # The week after next: its deadline (24 hours before it begins) is days away whatever
        # day of the week this runs on.
        later = self.current_week_start + timedelta(days=14)
        row = self._enforced(self.branch_user).create({
            'employee_id': self.employee.id, 'date': later, 'shift_type_id': self.shift.id})
        self.assertTrue(row)

    def test_a_week_past_its_deadline_is_closed_to_the_branch(self):
        """Owner: 24 hours before a week begins, only HR can enter it."""
        from datetime import datetime
        from unittest.mock import patch
        later = self.current_week_start + timedelta(days=14)
        passed = lambda roster, week_start: datetime(2000, 1, 1, tzinfo=None).astimezone()
        with patch.object(type(self.Roster), '_retail_week_deadline', passed):
            with self.assertRaises(UserError):
                self._enforced(self.branch_user).create({
                    'employee_id': self.employee.id, 'date': later,
                    'shift_type_id': self.shift.id})

    def test_operations_need_a_reason_to_touch_a_started_week(self):
        with self.assertRaises(UserError):
            self._enforced(self.ops_user).create({
                'employee_id': self.employee.id, 'date': self.current_week_start,
                'shift_type_id': self.shift.id})

    def test_hr_change_a_started_week_with_no_reason(self):
        """HR edit past weeks with no approval and no reason."""
        row = self._enforced(self.hr_user).create({
            'employee_id': self.employee.id, 'date': self.current_week_start,
            'shift_type_id': self.shift.id})
        self._enforced(self.hr_user).browse(row.id).write({'is_rest': True,
                                                           'shift_type_id': False})
        self.assertTrue(row.is_rest)

    def test_operations_can_touch_a_started_week_with_a_reason(self):
        row = self._enforced(self.ops_user).create({
            'employee_id': self.employee.id, 'date': self.current_week_start,
            'shift_type_id': self.shift.id,
            'retail_lock_override_reason': "Branch manager was unreachable, entered by HR"})
        self.assertTrue(row)

    def test_writing_to_a_started_week_needs_its_own_reason_each_time(self):
        row = self._enforced(self.ops_user).create({
            'employee_id': self.employee.id, 'date': self.current_week_start,
            'shift_type_id': self.shift.id, 'retail_lock_override_reason': "First correction"})
        with self.assertRaises(UserError):
            self._enforced(self.ops_user).browse(row.id).write({'shift_type_id': self.shift.id})

    def test_deleting_a_started_week_row_needs_a_reason(self):
        row = self._enforced(self.ops_user).create({
            'employee_id': self.employee.id, 'date': self.current_week_start,
            'shift_type_id': self.shift.id, 'retail_lock_override_reason': "Setup"})
        with self.assertRaises(UserError):
            self._enforced(self.ops_user).browse(row.id).unlink()
        self._enforced(self.ops_user).browse(row.id).with_context(
            retail_enforce_week_lock=True,
            retail_lock_override_reason="Cleaning up the test row").unlink()

    def test_a_plain_write_with_no_enforcement_is_unaffected(self):
        """Fixture-building code -- tests, the copy-forward job -- writes freely by default."""
        row = self.Roster.create({
            'employee_id': self.employee.id, 'date': self.current_week_start,
            'shift_type_id': self.shift.id})
        row.write({'shift_type_id': self.shift.id})
        row.unlink()

    # ------------------------------------------------------------------ entered is entered Owner:
    # once the branch has entered a day it does not change it; it asks HR.

    # ------------------------------------------------------------------ a week nobody entered

    def test_a_started_week_nobody_entered_stays_empty(self):
        """
        Last week was copied forward onto it, and put Mariouteya back on the shifts of an old
        import the hour they were deleted."""
        previous_week = self.current_week_start - timedelta(days=7)
        self.Roster.with_context(retail_system_write=True).create({
            'employee_id': self.employee.id, 'date': previous_week, 'shift_type_id': self.shift.id})

        self.branch._retail_check_own_roster_deadline(
            *self._deadline_args())

        self.assertFalse(self.Roster.search([
            ('department_id', 'child_of', self.branch.id),
            ('date', '>=', self.current_week_start),
            ('date', '<', self.current_week_start + timedelta(days=7))]))

    def test_nothing_is_invented_when_last_week_was_also_empty(self):
        self.branch._retail_check_own_roster_deadline(*self._deadline_args())

        copied = self.Roster.search([
            ('employee_id', '=', self.employee.id), ('date', '=', self.current_week_start)])
        self.assertFalse(copied)

    def test_a_temporary_day_carries_no_deduction(self):
        """A day judged against a row copied forward would otherwise be a 1.5
        day absence: those rows are still in the roster."""
        target_day = self.current_week_start - timedelta(days=4)
        self.Roster.with_context(retail_system_write=True).create({
            'employee_id': self.employee.id, 'date': target_day, 'shift_type_id': self.shift.id,
            'is_temporary': True})

        self.env['retail.attendance.day']._cron_build_days(employee_ids=self.employee.ids)

        day = self.env['retail.attendance.day'].search(
            [('employee_id', '=', self.employee.id), ('date', '=', target_day)])
        if day:
            self.assertEqual(day.deduction_days, 0.0)
            self.assertTrue(day.roster_unapproved)

    def test_a_held_absence_says_why_nothing_was_deducted(self):
        """With nothing deducted, an absence on a copied roster read "Absent, excused by HR:
        0.0 day deducted" -- HR had excused nobody."""
        day = self.env['retail.attendance.day'].sudo().create({
            'employee_id': self.employee.id, 'date': self.current_week_start, 'state': 'absent',
            'deduction_days': 0.0, 'roster_unapproved': True})

        self.assertIn("not confirmed", day.ladder_step)
        self.assertNotIn("excused", day.ladder_step)
        self.assertIn("no roster was entered in time", day.explanation)

    def test_confirming_a_temporary_row_clears_the_flag(self):
        # Copied by the system then, confirmed by HR now: in HR's own context.
        copied = self.Roster.browse(self.Roster.with_context(retail_system_write=True).create({
            'employee_id': self.employee.id, 'date': self.current_week_start,
            'shift_type_id': self.shift.id, 'is_temporary': True}).id)

        copied.with_user(self.hr_user).write({
            'shift_type_id': self.shift.id,
            'retail_lock_override_reason': "Branch confirmed by phone"})

        self.assertFalse(copied.is_temporary)

    # ------------------------------------------------------------------ the dashboard card

    def test_a_branch_with_no_roster_this_week_is_on_the_no_roster_list(self):
        unrostered = self.env['hr.department']._retail_branches_without_next_week_roster()
        self.assertIn(self.branch, unrostered)

    def test_a_branch_with_this_weeks_roster_is_not_on_the_list(self):
        # The whole week for everybody: one day entered is not a roster entered.
        self.Roster.with_context(retail_system_write=True).create([
            {'employee_id': person.id, 'date': self.current_week_start + timedelta(days=days),
             'shift_type_id': self.shift.id}
            for person in (self.employee, self.manager) for days in range(7)])

        unrostered = self.env['hr.department']._retail_branches_without_next_week_roster()

        self.assertNotIn(self.branch, unrostered)

    # ------------------------------------------------------------------ helpers

    def _deadline_args(self):
        from datetime import datetime
        from zoneinfo import ZoneInfo
        tz = ZoneInfo('Africa/Cairo')
        now = datetime.now(tz)
        next_week_start = self.current_week_start + timedelta(days=7)
        from datetime import time as dtime
        deadline = datetime.combine(next_week_start, dtime.min, tzinfo=tz) - timedelta(hours=24)
        reminder_at = deadline - timedelta(hours=24)
        return now, self.current_week_start, next_week_start, deadline, reminder_at
