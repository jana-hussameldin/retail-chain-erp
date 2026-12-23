"""Entering a branch's shifts by sweeping names: each person one shift and one
day off for the week, the screen opening on last week, and the same checks as the other entry
screens.

is a Saturday whose deadline is far off; started long ago.
"""
from datetime import date

from odoo.exceptions import UserError
from odoo.tests import tagged

from .common import RetailAttendanceCase


@tagged('post_install', '-at_install')
class TestShiftEntry(RetailAttendanceCase):

    def setUp(self):
        super().setUp()
        root = self.env.ref('ar_hr.branches_department')
        self.branch = self._department("Sweep Branch", parent_id=root.id)
        self.other_branch = self._department("Sweep Other Branch", parent_id=root.id)
        self.leader_user = self._user_in('ar_hr.group_team_leader', 'rc_sweep_leader')
        self._employee("Sweep Leader", department_id=self.branch.id, user_id=self.leader_user.id)
        self.hr_user = self._user_in('hr.group_hr_user', 'rc_sweep_hr')
        # «Ordered by» on the entry screen is HR's own people only.
        self.hr_employee = self._employee("Sweep HR", user_id=self.hr_user.id)
        self.alice = self._employee("Sweep Alice", department_id=self.branch.id)
        self.bob = self._employee("Sweep Bob", department_id=self.branch.id)
        self.stranger = self._employee("Sweep Stranger", department_id=self.other_branch.id)
        self.early = self.env['retail.shift.type'].create({
            'name': 'Sweep 08-16', 'code': 'SWEEP_EARLY_%s' % self.alice.id,
            'shift_family': 'morning', 'hour_from': 8.0, 'hour_to': 16.0,
            'effective_date': '2024-01-01'})
        self.late = self.env['retail.shift.type'].create({
            'name': 'Sweep 14-22', 'code': 'SWEEP_LATE_%s' % self.alice.id,
            'shift_family': 'evening', 'hour_from': 14.0, 'hour_to': 22.0,
            'effective_date': '2024-01-01'})
        self.Entry = self.env['retail.shift.entry']

    def _open(self, user, week='2030-01-05'):
        return self.Entry.with_user(user).retail_shift_entry(self.branch.id, week)

    def _save(self, user, people, week='2030-01-05', **kwargs):
        return self.Entry.with_user(user).retail_shift_entry_save(
            self.branch.id, week, people, **kwargs)

    def _days(self, employee, start, end):
        return self.env['retail.shift.roster'].search(
            [('employee_id', '=', employee.id), ('date', '>=', start), ('date', '<=', end)],
            order='date')

    def test_the_branch_is_entered_in_one_save(self):
        self._save(self.hr_user, [
            {'employee_id': self.alice.id, 'shift_id': self.early.id, 'rest_day': 'fri'},
            {'employee_id': self.bob.id, 'shift_id': self.late.id, 'rest_day': 'tue'}])
        alice = self._days(self.alice, '2030-01-05', '2030-01-11')
        self.assertEqual(len(alice), 7)
        self.assertEqual(alice.filtered('is_rest').date, date(2030, 1, 11), "Friday off")
        self.assertEqual(set((alice - alice.filtered('is_rest')).shift_type_id.ids), {self.early.id})
        bob = self._days(self.bob, '2030-01-05', '2030-01-11')
        self.assertEqual(bob.filtered('is_rest').date, date(2030, 1, 8), "Tuesday off")
        self.assertEqual(alice[0].ordered_by_id, self.hr_employee)

    def test_the_screen_opens_on_last_week(self):
        self._save(self.hr_user, [
            {'employee_id': self.alice.id, 'shift_id': self.late.id, 'rest_day': 'sun'}])
        self.assertTrue(self._open(self.hr_user, '2030-01-12')['ask_same'])
        # «Same as last week» opens the week as a draft of last week; nothing is written yet.
        screen = self.Entry.with_user(self.hr_user).retail_shift_entry_start(
            self.branch.id, '2030-01-12')
        alice = next(p for p in screen['people'] if p['id'] == self.alice.id)
        self.assertEqual((alice['shift_id'], alice['rest_day']), (self.late.id, 'sun'))
        self.assertTrue(alice['pending'], "next week is still to be written")
        self.assertEqual(screen['state'], 'draft')
        self.assertFalse(self._days(self.alice, '2030-01-12', '2030-01-18'))
        bob = next(p for p in screen['people'] if p['id'] == self.bob.id)
        self.assertFalse(bob['shift_id'])

    def test_several_weeks_at_once(self):
        self._save(self.hr_user, [
            {'employee_id': self.alice.id, 'shift_id': self.early.id, 'rest_day': 'fri'}],
            repeat_until='2030-01-25')
        self.assertEqual(len(self._days(self.alice, '2030-01-05', '2030-01-31')), 21)

    def test_a_started_week_is_hrs_with_no_reason(self):
        person = [{'employee_id': self.alice.id, 'shift_id': self.early.id, 'rest_day': 'fri'}]
        self.assertFalse(self._open(self.leader_user, '2026-01-03')['can_edit'])
        with self.assertRaises(UserError):
            self._save(self.leader_user, person, week='2026-01-03')
        self._save(self.hr_user, person, week='2026-01-03')
        self.assertEqual(len(self._days(self.alice, '2026-01-03', '2026-01-09')), 7)

    # ------------------------------------------------------------------ HR, straight on the roster

    def _write(self, user, plan, week='2026-01-03'):
        return self.Entry.with_user(user).retail_shift_entry_write(
            self.branch.id, week, plan)

    def test_hr_change_a_past_week_straight_on_the_roster(self):
        """a rest day moved mid-week goes on the roster at once, no draft and
        no approval."""
        screen = self._open(self.hr_user, '2026-01-03')
        self.assertTrue(screen['writes_directly'])
        week = [[self.early.id, False, False]] * 6 + [[False, True, False]]
        self._write(self.hr_user, {str(self.alice.id): week})
        days = self._days(self.alice, '2026-01-03', '2026-01-09')
        self.assertEqual(len(days), 7)
        self.assertFalse(days.filtered('is_temporary'))
        self.assertTrue(days[-1].is_rest)

        moved = [[self.early.id, False, False]] * 2 + [[False, True, False]] \
            + [[self.early.id, False, False]] * 4
        self._write(self.hr_user, {str(self.alice.id): moved})
        days = self._days(self.alice, '2026-01-03', '2026-01-09')
        self.assertEqual(days.filtered('is_rest').date, date(2026, 1, 5), "Monday off now")
        self.assertFalse(self._days(self.bob, '2026-01-03', '2026-01-09'), "nobody else touched")
        record = self.env['retail.roster.week']._retail_get(self.branch, date(2026, 1, 3))
        self.assertEqual(record.state, 'approved')
        self.assertFalse(record.plan, "nothing left waiting for an approval")

    def test_a_day_emptied_comes_off_the_roster(self):
        """Review, «Nothing» picked on a day that had a shift read as saved and
        stayed on the roster."""
        week = [[self.early.id, False, False]] * 7
        self._write(self.hr_user, {str(self.alice.id): week, str(self.bob.id): week})

        self._write(self.hr_user, {str(self.alice.id): [[False, False, False]] + week[1:]})
        self.assertEqual(self._days(self.alice, '2026-01-03', '2026-01-09').mapped('date'),
                         [date(2026, 1, day) for day in range(4, 10)])
        self._write(self.hr_user, {str(self.alice.id): [[False, False, False]] * 7})

        self.assertFalse(self._days(self.alice, '2026-01-03', '2026-01-09'))
        self.assertEqual(len(self._days(self.bob, '2026-01-03', '2026-01-09')), 7)

    def test_a_shift_taken_off_before_the_approval_never_reaches_the_roster(self):
        """a shift given by mistake is taken off before the week is approved,
        one day by its × or the whole week by «Cancel the shift». The screen sends the draft with
        those days empty; only what is left is written when the week is approved."""
        Entry = self.Entry.with_user(self.hr_user)
        week = [[self.early.id, False, False]] * 6 + [[False, True, False]]
        Entry.retail_shift_entry_draft(self.branch.id, '2030-01-05', {
            str(self.alice.id): week, str(self.bob.id): week})
        # Alice's Tuesday by its ×; Bob's whole week by «Cancel the shift».
        alice = list(week)
        alice[3] = [False, False, False]
        Entry.retail_shift_entry_draft(self.branch.id, '2030-01-05', {
            str(self.alice.id): alice, str(self.bob.id): [[False, False, False]] * 7})
        record = self.env['retail.roster.week']._retail_get(
            self.branch, date(2030, 1, 5))
        self.assertEqual(record.plan[str(self.alice.id)][3][:2], [False, False])
        self.assertFalse(self._days(self.alice, '2030-01-05', '2030-01-11'),
                         "nothing is on the roster before the approval")

        Entry.retail_shift_entry_approve(self.branch.id, '2030-01-05')

        days = self._days(self.alice, '2030-01-05', '2030-01-11')
        self.assertNotIn(date(2030, 1, 8), days.mapped('date'), "Tuesday stays empty")
        self.assertEqual(len(days), 6, "the other five days and the Friday off")
        self.assertEqual(days.filtered('is_rest').date, date(2030, 1, 11))
        self.assertFalse(self._days(self.bob, '2030-01-05', '2030-01-11'))

    def test_an_old_draft_takes_nothing_newer_off_the_roster(self):
        """A day entered after the draft was kept is nobody's to remove by approving it."""
        week = [[self.early.id, False, False]] * 6 + [[False, False, False]]
        Entry = self.Entry.with_user(self.hr_user)
        Entry.retail_shift_entry_draft(self.branch.id, '2030-01-05', {str(self.alice.id): week})
        record = self.env['retail.roster.week']._retail_get(
            self.branch, date(2030, 1, 5))
        record.sudo().drafted_on = '2020-01-01 00:00:00'
        self.env['retail.shift.roster'].sudo().create({
            'employee_id': self.alice.id, 'date': date(2030, 1, 11),
            'shift_type_id': self.late.id})

        Entry.retail_shift_entry_approve(self.branch.id, '2030-01-05')
        self.assertEqual(len(self._days(self.alice, '2030-01-05', '2030-01-11')), 7)

        record.sudo().drafted_on = '2099-01-01 00:00:00'
        Entry.retail_shift_entry_approve(self.branch.id, '2030-01-05',
                                             {str(self.alice.id): week})
        self.assertEqual(len(self._days(self.alice, '2030-01-05', '2030-01-11')), 6)

    def test_hr_see_the_roster_not_a_draft_left_from_before(self):
        """A draft the branch kept and never approved is not the roster: HR on a started week
        are shown what is written, and change that."""
        week = date(2026, 1, 3)
        self._write(self.hr_user, {str(self.alice.id): [[self.early.id, False, False]] * 7})
        record = self.env['retail.roster.week']._retail_get(self.branch, week)
        record.plan = {str(self.alice.id): [[self.late.id, False, False]] * 7}
        alice = next(p for p in self._open(self.hr_user, '2026-01-03')['people']
                     if p['id'] == self.alice.id)
        self.assertEqual({day[0] for day in alice['days']}, {self.early.id})

    def test_a_team_leader_cannot_write_a_past_week_straight(self):
        self.assertFalse(self._open(self.leader_user, '2026-01-03')['writes_directly'])
        with self.assertRaises(UserError):
            self._write(self.leader_user,
                        {str(self.alice.id): [[self.early.id, False, False]] * 7})

    def test_a_week_still_to_come_keeps_its_draft_and_approval(self):
        self.assertFalse(self._open(self.hr_user, '2030-01-05')['writes_directly'])
        with self.assertRaises(UserError):
            self._write(self.hr_user, {str(self.alice.id): [[self.early.id, False, False]] * 7},
                        week='2030-01-05')

    def test_a_team_leader_is_shown_no_branch_and_saves_nothing(self):
        screen = self._open(self.leader_user)
        self.assertEqual((screen['branches'], screen['people']), ([], []))
        with self.assertRaises(UserError):
            self._save(self.leader_user, [
                {'employee_id': self.alice.id, 'shift_id': self.early.id, 'rest_day': 'fri'}])

    def test_a_branch_shows_its_own_people_and_their_shifts_only(self):
        screen = self._open(self.hr_user)
        self.assertNotIn(self.stranger.id, [p['id'] for p in screen['people']])
        self.assertEqual(set(screen['people'][0]),
                         {'id', 'name', 'job', 'days', 'last_days', 'away', 'employed', 'shift_id',
                          'rest_day', 'last_shift_id', 'last_rest_day', 'pending', 'editable'},
                         "the name, the job and the shifts, nothing else about the person")
        with self.assertRaises(UserError):
            self._save(self.hr_user, [
                {'employee_id': self.stranger.id, 'shift_id': self.early.id, 'rest_day': 'fri'}])

    def test_nobody_with_a_shift_is_nothing_to_save(self):
        with self.assertRaises(UserError):
            self._save(self.hr_user, [{'employee_id': self.alice.id, 'shift_id': False,
                                       'rest_day': 'fri'}])

    def test_every_way_in_opens_this_screen(self):
        menu = self.env.ref('ar_attendance.menu_roster_group')
        self.assertFalse(menu.child_id, "one press opens the screen, not a choice of three")
        self.assertEqual(menu.action, self.env.ref('ar_attendance.action_shift_entry'))
        action = self.branch.action_retail_enter_roster()
        self.assertEqual(action['tag'], 'retail_shift_entry')
