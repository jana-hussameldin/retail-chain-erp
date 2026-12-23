"""A week of roster as a draft HR approves: last week copied day by day in one
press, what changed and what needs a look said beside it, every change to an entered day kept, and
each person's year of shifts.

and are Saturdays whose deadline is far off; started long ago.
"""
from datetime import date, datetime, time, timedelta
from zoneinfo import ZoneInfo

from odoo.exceptions import UserError
from odoo.tests import tagged

from .common import RetailAttendanceCase

LAST, THIS = date(2030, 1, 5), date(2030, 1, 12)


@tagged('post_install', '-at_install')
class TestShiftEntrySameWeek(RetailAttendanceCase):

    def setUp(self):
        super().setUp()
        root = self.env.ref('ar_hr.branches_department')
        self.branch = self._department("Same Branch", parent_id=root.id)
        self.other_branch = self._department("Same Other Branch", parent_id=root.id)
        self.leader_user = self._user_in('ar_hr.group_team_leader', 'rc_same_leader')
        self._employee("Same Leader", department_id=self.branch.id, user_id=self.leader_user.id)
        self.hr_user = self._user_in('hr.group_hr_user', 'rc_same_hr')
        # «Ordered by» on the entry screen is HR's own people only.
        self.hr_employee = self._employee("Same HR", user_id=self.hr_user.id)
        self.alice = self._employee("Same Alice", department_id=self.branch.id)
        self.bob = self._employee("Same Bob", department_id=self.branch.id)
        Shift = self.env['retail.shift.type']
        tag = self.alice.id
        self.early = Shift.create({
            'name': 'Same 08-16', 'code': 'SAME_EARLY_%s' % tag, 'shift_family': 'morning',
            'hour_from': 8.0, 'hour_to': 16.0, 'effective_date': '2024-01-01'})
        self.late = Shift.create({
            'name': 'Same 14-22', 'code': 'SAME_LATE_%s' % tag, 'shift_family': 'evening',
            'hour_from': 14.0, 'hour_to': 22.0, 'effective_date': '2024-01-01'})
        self.cross = Shift.create({
            'name': 'Same 17-02', 'code': 'SAME_CROSS_%s' % tag, 'shift_family': 'evening',
            'hour_from': 17.0, 'hour_to': 2.0, 'effective_date': '2024-01-01'})
        self.dawn = Shift.create({
            'name': 'Same 00-09', 'code': 'SAME_DAWN_%s' % tag, 'shift_family': 'night',
            'hour_from': 0.0, 'hour_to': 9.0, 'effective_date': '2024-01-01'})
        self.Entry = self.env['retail.shift.entry']
        self.Roster = self.env['retail.shift.roster']
        self.Week = self.env['retail.roster.week']

    # ------------------------------------------------------------------ helpers

    def _enter_last_week(self):
        """Alice mornings with Friday off, but Tuesday evening and supervising; Bob evenings with
        Tuesday off."""
        self._save(str(LAST), [
                {'employee_id': self.alice.id, 'shift_id': self.early.id, 'rest_day': 'fri'},
                {'employee_id': self.bob.id, 'shift_id': self.late.id, 'rest_day': 'tue'}])
        self.Roster._write_days(self.alice, [(date(2030, 1, 8), self.late, False)],
                                supervisors=self.alice)

    def _save(self, week, people):
        self.Entry.with_user(self.hr_user).retail_shift_entry_save(
            self.branch.id, week, people)

    def _week(self, employee, week):
        return self.Roster.search([('employee_id', '=', employee.id), ('date', '>=', week),
                                   ('date', '<', week + timedelta(days=7))], order='date')

    def _as_days(self, rows, week):
        return [((row.date - week).days, row.shift_type_id, row.is_rest, row.is_shift_supervisor)
                for row in rows]

    def _call(self, user, method, *args, week=THIS, **kwargs):
        return getattr(self.Entry.with_user(user), method)(self.branch.id, str(week), *args,
                                                           **kwargs)

    def _start(self, user=None, week=THIS):
        return self._call(user or self.hr_user, 'retail_shift_entry_start', week=week)

    def _plan(self, shift, rest):
        """Seven days of one shift with `rest` (0 for Saturday) off."""
        return [[False, True, False] if day == rest else [shift.id, False, False]
                for day in range(7)]

    def _person(self, screen, employee):
        return next(p for p in screen['people'] if p['id'] == employee.id)

    # ------------------------------------------------------------------ one press, one draft

    def test_an_empty_week_asks_and_one_press_makes_its_one_draft(self):
        self._enter_last_week()
        screen = self._call(self.hr_user, 'retail_shift_entry')
        self.assertTrue(screen['ask_same'])
        self.assertEqual(screen['same_count'], 2)
        screen = self._start()
        self.assertEqual(screen['state'], 'draft')
        self.assertFalse(screen['ask_same'], "the week has its draft")
        self.assertFalse(self._week(self.alice, THIS), "nothing is written before the approval")
        self._start()
        self.assertEqual(self.Week.search_count([('department_id', '=', self.branch.id),
                                                 ('week_start', '=', THIS)]), 1,
                         "asked again, the draft there is opened, not a second one")

    def test_the_draft_is_last_week_day_by_day(self):
        self._enter_last_week()
        screen = self._start()
        alice = self._person(screen, self.alice)
        self.assertEqual(alice['days'], alice['last_days'])
        self.assertEqual(alice['days'][3], [self.late.id, False, True, []],
                         "Tuesday's evening and its supervisor mark come along")
        self.assertEqual((alice['shift_id'], alice['rest_day']), (self.early.id, 'fri'))

    def test_approving_writes_the_draft_and_says_who(self):
        self._enter_last_week()
        self._start()
        self._call(self.hr_user, 'retail_shift_entry_approve')
        for employee in (self.alice, self.bob):
            self.assertEqual(self._as_days(self._week(employee, THIS), THIS),
                             self._as_days(self._week(employee, LAST), LAST))
            self.assertEqual(self._week(employee, THIS).ordered_by_id, self.hr_employee)
        week = self.Week.search([('department_id', '=', self.branch.id), ('week_start', '=', THIS)])
        self.assertEqual((week.state, week.approved_by_id, week.plan),
                         ('approved', self.hr_user, False))
        self.assertFalse(self.branch.retail_roster_repeats, "one week unless HR chose more")
        screen = self._call(self.hr_user, 'retail_shift_entry')
        self.assertEqual(screen['state'], 'approved')
        self.assertEqual(screen['stamp']['by'], self.hr_user.name)

    def test_the_draft_is_kept_as_it_changes(self):
        self._enter_last_week()
        self._start()
        self._call(self.hr_user, 'retail_shift_entry_draft',
                   {str(self.bob.id): self._plan(self.early, 4)})
        bob = self._person(self._call(self.hr_user, 'retail_shift_entry'), self.bob)
        self.assertEqual((bob['shift_id'], bob['rest_day']), (self.early.id, 'wed'))
        self.assertFalse(self._week(self.bob, THIS))

    def test_whoever_is_entered_or_gone_is_left_alone(self):
        self._enter_last_week()
        carol = self._employee("Same Carol", department_id=self.branch.id)
        self._save(str(THIS), [
            {'employee_id': self.bob.id, 'shift_id': self.early.id, 'rest_day': 'sat'}])
        self.alice.departure_date = date(2030, 1, 14)
        screen = self._start()
        kinds = {(e['kind'], tuple(e['employee_ids'])) for e in screen['review']['exceptions']}
        self.assertIn(('leaving', (self.alice.id,)), kinds)
        self.assertIn(('unassigned', (carol.id,)), kinds)
        self._call(self.hr_user, 'retail_shift_entry_approve')
        self.assertEqual(self._week(self.alice, THIS).mapped('date'),
                         [date(2030, 1, 12), date(2030, 1, 13), date(2030, 1, 14)],
                         "she leaves on the Monday")
        self.assertEqual(set(self._week(self.bob, THIS).shift_type_id.ids), {self.early.id},
                         "his entered week is not overwritten")

    def test_nothing_to_repeat_says_so(self):
        with self.assertRaises(UserError):
            self._start()

    def test_a_started_week_needs_hr_and_no_reason(self):
        old = date(2026, 1, 3)
        self.Entry.with_user(self.hr_user).retail_shift_entry_save(
            self.branch.id, str(old - timedelta(days=7)),
            [{'employee_id': self.alice.id, 'shift_id': self.early.id, 'rest_day': 'fri'}],
            reason="Back-filled")
        with self.assertRaises(UserError):
            self._start(user=self.leader_user, week=old)
        self._start(week=old)
        # No reason asked of HR.
        self._call(self.hr_user, 'retail_shift_entry_approve', week=old)
        self.assertEqual(len(self._week(self.alice, old)), 7)

    def test_a_team_leader_cannot(self):
        self._enter_last_week()
        with self.assertRaises(UserError):
            self._start(user=self.leader_user)

    # ------------------------------------------------------------------ what needs a look

    def _review(self, plan):
        return self._call(self.hr_user, 'retail_shift_entry_draft', plan)

    def _kinds(self, review, done=False):
        return sorted(e['kind'] for e in review['exceptions'] if e['done'] == done)

    def test_a_shift_with_fewer_people_than_last_week(self):
        self._enter_last_week()
        self._start()
        review = self._review({str(self.bob.id): self._plan(self.early, 3)})
        late = next(line for line in review['coverage'] if line['code'] == self.late.code)
        self.assertEqual([cell['state'] for cell in late['cells']],
                         ['down', 'down', 'down', 'same', 'down', 'down', 'down'],
                         "Bob's evenings are gone; on Tuesday Alice still works one")
        short = next(e for e in review['exceptions'] if e['kind'] == 'short')
        self.assertEqual(short['employee_ids'], [self.bob.id])
        self.assertEqual(review['counts']['short'], 1)
        self.assertEqual([m['name'] for m in review['diff']['moved']], [self.bob.name])

    def test_leave_errands_overlaps_and_unusual_changes(self):
        self._enter_last_week()
        # Bob on the evening with Tuesday off for four weeks running.
        for weeks_back in (1, 2, 3):
            start = LAST - timedelta(days=7 * weeks_back)
            self.Roster._write_days(self.bob, [
                (start + timedelta(days=d), self.late, d == 3) for d in range(7)])
        carol = self._employee("Same Carol", department_id=self.branch.id)
        self._start()
        self.env['retail.attendance.mission'].create({
            'employee_id': self.alice.id, 'date_from': '2030-01-13', 'date_to': '2030-01-13',
            'mission_type': 'full', 'destination': "Head office", 'reason': "Meeting"})
        bob = self._plan(self.late, 4)                   # Wednesday off now
        bob[1], bob[2] = [self.cross.id, False, False], [self.dawn.id, False, False]
        review = self._review({str(self.alice.id): self._person(
            self._call(self.hr_user, 'retail_shift_entry'), self.alice)['days'],
            str(self.bob.id): bob, str(carol.id): [[self.early.id, False, False]] * 7})
        exceptions = {(e['kind'], e['employee_ids'][0]) for e in review['exceptions']
                      if e['employee_ids']}
        self.assertIn(('away', self.alice.id), exceptions, "an errand on a day with a shift")
        self.assertIn(('overlap', self.bob.id), exceptions, "17:00 to 2:00, then midnight")
        self.assertIn(('unusual', self.bob.id), exceptions, "a new day off after four weeks")
        self.assertIn(('unusual', carol.id), exceptions, "seven days with no day off")
        sunday = next(line for line in review['coverage']
                      if line['code'] == self.early.code)['cells'][1]
        self.assertEqual((sunday['now'], sunday['away'], sunday['state']), (1, 1, 'same'),
                         "Alice is away on Sunday and Carol, new on it, makes up for her")

    def test_an_exception_looked_at_stays_done(self):
        self._enter_last_week()
        self._start()
        bob = self._plan(self.late, 3)
        bob[1], bob[2] = [self.cross.id, False, False], [self.dawn.id, False, False]
        review = self._review({str(self.bob.id): bob})
        overlap = next(e for e in review['exceptions'] if e['kind'] == 'overlap')
        short = next(e for e in review['exceptions'] if e['kind'] == 'short')
        review = self._call(self.hr_user, 'retail_shift_entry_acknowledge',
                            short['key'])
        self.assertIn('short', self._kinds(review, done=True))
        self.assertEqual(review['counts']['short'], 0)
        review = self._call(self.hr_user, 'retail_shift_entry_acknowledge',
                            overlap['key'])
        self.assertIn('overlap', self._kinds(review), "two shifts that overlap are never fine")

    def test_what_changed_and_only_that(self):
        self._enter_last_week()
        carol = self._employee("Same Carol", department_id=self.branch.id)
        self.env['retail.shift.type'].create({
            'name': 'Same 15-23', 'code': self.late.code, 'shift_family': 'evening',
            'hour_from': 15.0, 'hour_to': 23.0, 'effective_date': '2030-01-15'})
        self._start()
        review = self._review({
            str(self.alice.id): [list(d) for d in self._person(self._call(
                self.hr_user, 'retail_shift_entry'), self.alice)['last_days']],
            str(self.bob.id): self._plan(self.late, 5),
            str(carol.id): self._plan(self.early, 6)})
        diff = review['diff']
        self.assertEqual([a['name'] for a in diff['added']], [carol.name])
        self.assertEqual([r['name'] for r in diff['rest']], [self.bob.name])
        self.assertFalse(diff['moved'] or diff['removed'], "Alice is as she was")
        self.assertEqual(len(diff['times']), 1, "the evening starts at 3 from Tuesday")

    # ------------------------------------------------------------------ every week after

    def _cron(self, now):
        tz = ZoneInfo('Africa/Cairo')
        current = self.Roster._snap_to_saturday(now.date())
        following = current + timedelta(days=7)
        deadline = datetime.combine(following, time.min, tzinfo=tz) - timedelta(hours=24)
        self.branch._retail_check_own_roster_deadline(
            now, current, following, deadline, deadline - timedelta(hours=24))

    def test_a_repeating_branch_is_written_when_it_would_be_reminded(self):
        self._enter_last_week()
        self._start()
        self._call(self.hr_user, 'retail_shift_entry_approve', repeat=True)
        tz = ZoneInfo('Africa/Cairo')
        following = THIS + timedelta(days=7)
        self._cron(datetime(2030, 1, 16, 12, 0, tzinfo=tz))           # Wednesday: too early
        self.assertFalse(self._week(self.alice, following))
        self._cron(datetime(2030, 1, 17, 1, 0, tzinfo=tz))            # Thursday: the reminder
        self.assertEqual(self._as_days(self._week(self.alice, following), following),
                         self._as_days(self._week(self.alice, THIS), THIS))
        week = self.Week.search([('department_id', '=', self.branch.id),
                                 ('week_start', '=', following)])
        self.assertEqual((week.state, week.origin, week.approved_by_id.id),
                         ('approved', 'repeat', False))
        self._cron(datetime(2030, 1, 24, 1, 0, tzinfo=tz))            # and the week after
        self.assertEqual(len(self._week(self.bob, following + timedelta(days=7))), 7)

    def test_a_week_with_a_draft_is_left_to_hr(self):
        self._enter_last_week()
        self._start()
        self._call(self.hr_user, 'retail_shift_entry_approve', repeat=True)
        following = THIS + timedelta(days=7)
        self._start(week=following)
        self._cron(datetime(2030, 1, 17, 1, 0, tzinfo=ZoneInfo('Africa/Cairo')))
        self.assertFalse(self._week(self.alice, following))

    def test_a_partly_entered_week_keeps_what_was_entered(self):
        self._enter_last_week()
        self._start()
        self._call(self.hr_user, 'retail_shift_entry_approve', repeat=True)
        following = THIS + timedelta(days=7)
        self._save(str(following), [
            {'employee_id': self.bob.id, 'shift_id': self.early.id, 'rest_day': 'sat'}])
        self._cron(datetime(2030, 1, 17, 1, 0, tzinfo=ZoneInfo('Africa/Cairo')))
        self.assertEqual(set(self._week(self.bob, following).shift_type_id.ids), {self.early.id})
        self.assertEqual(len(self._week(self.alice, following)), 7)

    def test_a_branch_that_does_not_repeat_is_only_reminded(self):
        self._enter_last_week()
        self._start()
        self._call(self.hr_user, 'retail_shift_entry_approve')
        self._cron(datetime(2030, 1, 17, 1, 0, tzinfo=ZoneInfo('Africa/Cairo')))
        self.assertFalse(self._week(self.alice, THIS + timedelta(days=7)))
        self.assertEqual(self.branch.retail_roster_reminder_sent_for, THIS + timedelta(days=7))

    def test_the_repeat_is_switched_off_from_the_screen(self):
        self._enter_last_week()
        self._start()
        self._call(self.hr_user, 'retail_shift_entry_approve', repeat=True)
        self.Entry.with_user(self.hr_user).retail_shift_entry_repeat(
            self.branch.id, False)
        self.assertFalse(self.branch.retail_roster_repeats)
        with self.assertRaises(UserError):
            self.Entry.with_user(self.leader_user).retail_shift_entry_repeat(
                self.branch.id, False)

    def test_only_hr_make_the_roster_repeat_even_over_rpc(self):
        # «Permanent» is not on a team leader's screen; calling the server around it is refused
        # and leaves the week as it was.
        self._enter_last_week()
        self._start()
        with self.assertRaises(UserError):
            self._call(self.leader_user, 'retail_shift_entry_approve', repeat=True)
        with self.assertRaises(UserError):
            self.Entry.with_user(self.leader_user).retail_shift_entry_repeat(
                self.branch.id, True)
        self.assertFalse(self.branch.retail_roster_repeats)
        self.assertFalse(self._week(self.alice, THIS))
        week = self.Week.search([('department_id', '=', self.branch.id), ('week_start', '=', THIS)])
        self.assertNotEqual(week.state, 'approved')
        self.Entry.with_user(self.hr_user).retail_shift_entry_repeat(self.branch.id, True)
        self.assertTrue(self.branch.retail_roster_repeats)

    # ------------------------------------------------------------------ nothing is lost

    def test_every_change_to_an_entered_day_is_kept(self):
        self._enter_last_week()
        self._start()
        self._call(self.hr_user, 'retail_shift_entry_approve')
        Log = self.env['retail.shift.roster.log']
        self.assertFalse(Log.search([('employee_id', '=', self.alice.id),
                                     ('date', '>=', THIS)]), "entering is not changing")
        alice = self._person(self._call(self.hr_user, 'retail_shift_entry'), self.alice)
        days = [list(d) for d in alice['days']]
        days[3] = [self.early.id, False, False]
        self._call(self.hr_user, 'retail_shift_entry_approve', {str(self.alice.id): days})
        edit = Log.search([('employee_id', '=', self.alice.id), ('date', '=', '2030-01-15')])
        self.assertEqual((edit.old_shift_type_id, edit.new_shift_type_id, edit.user_id),
                         (self.late, self.early, self.hr_user))
        self.assertEqual(len(Log.search([('employee_id', '=', self.alice.id),
                                         ('date', '>=', THIS)])), 1, "only the day that changed")
        self._week(self.alice, THIS).filtered(lambda r: r.date == date(2030, 1, 16)).unlink()
        self.assertTrue(Log.search([('employee_id', '=', self.alice.id),
                                    ('date', '=', '2030-01-16'), ('removed', '=', True)]))
        history = self.Entry.with_user(self.hr_user).retail_shift_history(self.alice.id, 2030)
        self.assertTrue(history['days']['2030-01-15'][3], "the day shows it was changed")
        edits = [edit for edit in history['edits'] if edit['date'] >= '2030-01-12']
        self.assertEqual(len(edits), 2, "the change and the removal, newest first")
        self.assertEqual(edits[1]['by'], self.hr_user.name)

    # ------------------------------------------------------------------ one person's year

    def test_the_year_of_one_person(self):
        self._enter_last_week()
        self._start()
        self._call(self.hr_user, 'retail_shift_entry_approve')
        self._save('2030-01-19', [
            {'employee_id': self.alice.id, 'shift_id': self.late.id, 'rest_day': 'sun'}])
        self.env['retail.attendance.day'].sudo().create({
            'employee_id': self.alice.id, 'date': date(2030, 1, 6), 'state': 'absent'})
        history = self.Entry.with_user(self.hr_user).retail_shift_history(
            self.alice.id, 2030)
        self.assertEqual(history['days']['2030-01-05'][0], 'morning')
        self.assertEqual(history['days']['2030-01-08'][0], 'evening')
        self.assertEqual(history['days']['2030-01-11'][0], 'rest')
        self.assertEqual(history['days']['2030-01-06'][0], 'absent')
        totals = {total['key']: total['count'] for total in history['totals']}
        self.assertEqual(totals['rest'], 3)
        self.assertEqual(totals['absent'], 1)
        self.assertEqual(totals['morning'] + totals['evening'], 21 - 3 - 1)
        self.assertEqual(history['usual_rest'], 'Friday')
        whats = [change['what'] for change in history['changes']]
        self.assertEqual(whats, ['shift', 'rest'], "the third week changed both, newest first")
        self.assertEqual(history['changes'][0]['date'], '2030-01-19')

    def test_the_year_is_for_hr_and_operations_only(self):
        self.Entry.with_user(self.hr_user).retail_shift_history(self.alice.id)
        with self.assertRaises(UserError):
            self.Entry.with_user(self.leader_user).retail_shift_history(self.alice.id)

    def test_the_employee_file_opens_the_year(self):
        action = self.alice.action_retail_shift_history()
        self.assertEqual(action['tag'], 'retail_shift_history')
        self.assertEqual(action['params'], {'employee_id': self.alice.id})
