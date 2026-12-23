"""A branch manager saying who works which shift.

The sentence is "Ahmed, Mona and Sara work the early shift, the others the late one" -- two or three
groups at once, on his own branch, by his order. The screen has to take that sentence whole, write
it through the same rows as the weekly screen, refuse anything outside his branch in words, and
never invent a shift the branch has not been given.

is a Saturday, where the Retail Chain week starts.
"""
from datetime import date, datetime, time, timedelta

from odoo.exceptions import AccessError, UserError
from odoo.tests import Form, tagged

from .common import RetailAttendanceCase


@tagged('post_install', '-at_install')
class TestShiftAssignmentWizard(RetailAttendanceCase):

    def setUp(self):
        super().setUp()
        root = self.env.ref('ar_hr.branches_department')
        self.branch = self._department("Assign Branch", parent_id=root.id)
        self.section = self._department("Assign Tills", parent_id=self.branch.id)
        self.other_branch = self._department("Assign Other Branch", parent_id=root.id)

        self.manager = self._employee("Assign Manager", department_id=self.branch.id)
        self.manager.user_id = self._user_in('ar_hr.group_team_leader', 'rc_assign_bm')
        self.branch.manager_id = self.manager

        self.hr_user = self._user_in('hr.group_hr_user', 'rc_assign_hr')
        # «Ordered by» is HR's own people.
        self.hr_self = self._employee("Assign HR Officer", user_id=self.hr_user.id)

        self.alice = self._employee("Assign Alice", department_id=self.section.id)
        self.bob = self._employee("Assign Bob", department_id=self.branch.id)
        self.carol = self._employee("Assign Carol", department_id=self.section.id)
        self.stranger = self._employee("Assign Stranger", department_id=self.other_branch.id)

        Shift = self.env['retail.shift.type']
        self.early = Shift.create({
            'name': 'Assign 06-15', 'code': 'ASSIGN_EARLY_%s' % self.alice.id,
            'shift_family': 'morning', 'hour_from': 6.0, 'hour_to': 15.0,
            'effective_date': '2024-01-01'})
        self.late = Shift.create({
            'name': 'Assign 14-23', 'code': 'ASSIGN_LATE_%s' % self.alice.id,
            'shift_family': 'evening', 'hour_from': 14.0, 'hour_to': 23.0,
            'effective_date': '2024-01-01'})
        self.Roster = self.env['retail.shift.roster']

    # ------------------------------------------------------------ helpers

    def _group(self, shift, *employees, rest='fri'):
        return (0, 0, {
            'shift_type_id': shift.id if shift else False,
            'rest_day': rest,
            'employee_ids': [(6, 0, [e.id for e in employees])],
        })

    def _wizard(self, groups, user=None, department=None, **values):
        Wizard = self.env['retail.shift.assignment.wizard']
        if user:
            Wizard = Wizard.with_user(user)
        return Wizard.create({
            'department_id': (department or self.branch).id,
            'week_start': '2026-01-03',
            # This week is long since started relative to any date this suite actually runs on.
            # Only HR or operations can even reach past this, which is why the branch-manager
            # tests below override week_start to a week that has not started yet instead.
            'lock_override_reason': "Test fixture",
            'line_ids': groups,
            **values,
        })

    def _rows(self, employee):
        return self.Roster.search([('employee_id', '=', employee.id)], order='date')

    # ------------------------------------------------------------ two groups, one sentence

    def test_two_groups_get_their_own_shift_and_a_friday_off_by_default(self):
        self._wizard([self._group(self.early, self.alice, self.bob),
                      self._group(self.late, self.carol)]).action_apply()

        for person, shift in ((self.alice, self.early), (self.bob, self.early),
                              (self.carol, self.late)):
            rows = self._rows(person)
            self.assertEqual(len(rows), 7, person.name)
            working = rows.filtered(lambda r: not r.is_rest)
            self.assertEqual(working.mapped('shift_type_id'), shift, person.name)
            self.assertEqual(len(working), 6, person.name)
            self.assertEqual(rows.filtered('is_rest').mapped('date').pop().weekday(), 4,
                             "Friday is the default day off")

    def test_the_manager_can_pick_a_different_day_off(self):
        self._wizard([self._group(self.early, self.alice, rest='sun')]).action_apply()

        rest = self._rows(self.alice).filtered('is_rest')
        self.assertEqual([r.date.weekday() for r in rest], [6], "Sunday, not Friday")

    def test_each_employee_can_have_a_different_day_off_even_on_the_same_shift(self):
        self._wizard([self._group(self.early, self.alice, rest='sun'),
                      self._group(self.early, self.bob, rest='thu')]).action_apply()

        self.assertEqual([r.date.weekday() for r in self._rows(self.alice).filtered('is_rest')], [6])
        self.assertEqual([r.date.weekday() for r in self._rows(self.bob).filtered('is_rest')], [3])
        for person in (self.alice, self.bob):
            self.assertEqual(self._rows(person).filtered(lambda r: not r.is_rest)
                             .mapped('shift_type_id'), self.early)

    def test_a_group_with_no_day_off_works_all_seven_days(self):
        self._wizard([self._group(self.early, self.alice, rest=False)]).action_apply()

        rows = self._rows(self.alice)
        self.assertEqual(len(rows), 7)
        self.assertFalse(rows.filtered('is_rest'))

    def test_moving_the_day_off_rewrites_the_days_already_entered(self):
        future = '2036-08-30'
        self._wizard([self._group(self.early, self.alice, rest='fri')],
                     week_start=future).action_apply()
        self._wizard([self._group(self.early, self.alice, rest='sun')], user=self.hr_user,
                     week_start=future).action_apply()

        rows = self._rows(self.alice)
        self.assertEqual(len(rows), 7)
        self.assertEqual([r.date.weekday() for r in rows.filtered('is_rest')], [6])
        self.assertEqual(set(rows.mapped('ordered_by_id')), {self.hr_self})

    # ------------------------------------------------------------ whose order it is The shared
    # branch account's own reach through this screen is tested in ar_branch_management, not here:
    # creating one needs a branch company, which is that module's own concept and not something
    # ar_attendance's test suite can assume is installed.

    def test_hr_entering_it_defaults_to_their_own_order(self):
        wizard = self._wizard([self._group(self.early, self.alice)], user=self.hr_user)
        self.assertEqual(wizard.ordered_by_user_id, self.hr_user)

        wizard.action_apply()

        self.assertEqual(set(self._rows(self.alice).mapped('ordered_by_id')), {self.hr_self})

    # ------------------------------------------------------------ whose branch

    def test_a_branch_manager_cannot_open_the_screen(self):
        """HR and operations enter every roster: not even their own branch's."""
        with self.assertRaises(AccessError):
            self._wizard([], user=self.manager.user_id)

    def test_hr_still_lays_out_any_branch(self):
        wizard = self.env['retail.shift.assignment.wizard'].with_user(self.hr_user).new(
            {'department_id': self.other_branch.id, 'week_start': date(2026, 1, 3)})
        self.assertIn(self.stranger, wizard.branch_employee_ids._origin)
        self.assertEqual(wizard.ordered_by_user_id, self.hr_user)

    def test_somebody_from_another_branch_cannot_be_put_in_a_group(self):
        wizard = self._wizard([self._group(self.early, self.alice, self.stranger)])

        with self.assertRaisesRegex(UserError, "do not work in"):
            wizard.action_apply()
        self.assertFalse(self._rows(self.alice), "nothing is written when any of it is refused")

    def test_the_branch_picker_leaves_a_fixed_shift_department_out(self):
        """Administration works 9 to 5 with Friday off and is not a branch:
        it has no week to enter, so neither HR nor anybody else is offered it."""
        administration = self.env.ref('hr.dep_administration')
        values = {'shift_policy': 'fixed', 'rest_dayofweek': '4',
                  'fixed_shift_type_id': self.env.ref('ar_attendance.shift_admin_9_5').id}
        Policy = self.env['retail.branch.policy']
        policy = Policy.search([('department_id', '=', administration.id)])
        policy.write(values) if policy else Policy.create({**values, 'department_id': administration.id})
        Wizard = self.env['retail.shift.assignment.wizard'].with_user(self.hr_user)
        offered = self.env['hr.department'].search(Wizard._branch_domain())

        self.assertNotIn(administration, offered)
        self.assertIn(self.branch, offered)

    def test_the_branch_picker_never_offers_a_branchs_own_section(self):
        Wizard = self.env['retail.shift.assignment.wizard'].with_user(self.hr_user)
        offered = self.env['hr.department'].search(Wizard._branch_domain())

        self.assertNotIn(self.section, offered)

    # ------------------------------------------------------------ what it refuses

    def test_one_person_in_two_groups_is_refused(self):
        wizard = self._wizard([self._group(self.early, self.alice, self.bob),
                               self._group(self.late, self.alice)])

        with self.assertRaisesRegex(UserError, "more than one group"):
            wizard.action_apply()

    def test_a_group_with_a_shift_and_nobody_is_refused(self):
        with self.assertRaisesRegex(UserError, "nobody in it"):
            self._wizard([self._group(self.early)]).action_apply()

    def test_no_groups_is_refused(self):
        with self.assertRaisesRegex(UserError, "at least one group"):
            self._wizard([]).action_apply()

    # ------------------------------------------------------------ hours not yet given

    def test_a_group_without_a_shift_is_set_aside_and_named_and_left_unscheduled(self):
        result = self._wizard([self._group(self.early, self.alice),
                               self._group(None, self.bob)]).action_apply()

        self.assertTrue(self._rows(self.alice))
        self.assertFalse(self._rows(self.bob), "a person is not scheduled on a guess")
        self.assertEqual(result['params']['type'], 'warning')
        self.assertIn("Assign Bob", result['params']['message'])

    def test_when_no_group_has_a_shift_nothing_is_saved(self):
        with self.assertRaisesRegex(UserError, "No group has a shift"):
            self._wizard([self._group(None, self.alice)]).action_apply()

    def test_the_form_names_who_is_in_no_group(self):
        wizard = self._wizard([self._group(self.early, self.alice)])

        self.assertIn("Assign Bob", wizard.pending_note)
        self.assertIn("Assign Carol", wizard.pending_note)
        self.assertNotIn("Assign Alice", wizard.pending_note)
        self.assertNotIn("Assign Stranger", wizard.pending_note,
                         "another branch's people are not this branch's gap")

    # ------------------------------------------------------------ the period

    def test_a_span_repeats_the_week_and_is_trimmed_to_the_end_date(self):
        self._wizard([self._group(self.early, self.alice)],
                     repeat_until='2026-01-15').action_apply()

        dates = [str(r.date) for r in self._rows(self.alice)]
        self.assertEqual(dates[0], '2026-01-03')
        self.assertEqual(dates[-1], '2026-01-15')
        self.assertEqual(len(dates), 13)

    def test_an_existing_row_is_kept_when_replacing_is_switched_off(self):
        self._wizard([self._group(self.late, self.alice)]).action_apply()

        result = self._wizard([self._group(self.early, self.alice)], overwrite=False).action_apply()

        self.assertEqual(self._rows(self.alice).filtered(lambda r: not r.is_rest)
                         .mapped('shift_type_id'), self.late)
        self.assertIn("7 left untouched", result['params']['message'])

    def test_replacing_updates_the_shift_and_the_orderer(self):
        future = '2036-08-30'
        # The HR officer's own order first, another HR officer's second: each is recorded under its own account.
        other_hr = self._employee(
            "Assign HR Second", user_id=self._user_in('hr.group_hr_user', 'rc_assign_hr2').id)
        self._wizard([self._group(self.late, self.alice)], user=self.hr_user,
                     week_start=future).action_apply()

        self._wizard([self._group(self.early, self.alice)], user=other_hr.user_id,
                     week_start=future).action_apply()

        rows = self._rows(self.alice)
        self.assertEqual(rows.filtered(lambda r: not r.is_rest).mapped('shift_type_id'), self.early)
        self.assertEqual(set(rows.mapped('ordered_by_id')), {other_hr})

    # ------------------------------------------------------------ scans waiting on it

    def test_the_scans_that_were_waiting_for_the_shift_are_built_into_attendance(self):
        Policy = self.env['retail.branch.policy']
        Policy.search([('department_id', '=', self.branch.id)]).unlink()
        Policy.create({'department_id': self.branch.id, 'shift_policy': 'roster',
                       'rest_dayofweek': '4'})
        device = self._device(department=self.branch, serial_number='ASSIGN0001')
        self._enrol(device, 'A1', self.alice)
        self._punch(device, 'A1', when='2026-01-05 04:05:00')
        self._punch(device, 'A1', when='2026-01-05 13:00:00')
        # Parked the way pairing parked an unrostered day; such scans now pair on their own
        # (_pairs_on_scans_alone), but the ones parked before are still waiting.
        Punch = self.env['retail.attendance.punch']
        parked = Punch.search([('employee_id', '=', self.alice.id)])
        parked.sudo().write({'state': 'review', 'review_reason': 'no_shift'})

        # By HR, not the manager: the week the scans fell in has already started, and only HR or
        # operations can go back and fix a started week -- the branch manager cannot reach this
        # screen for it at all any more. Writing the roster still releases scans nobody has a
        # write on otherwise.
        self._wizard([self._group(self.early, self.alice)], user=self.hr_user).action_apply()

        self.assertTrue(all(parked.mapped('attendance_id')))

    # ------------------------------------------------------------ the screen itself

    def test_the_form_works_end_to_end(self):
        """Opened, filled row by row and saved the way the browser does it."""
        Wizard = self.env['retail.shift.assignment.wizard'].with_user(self.hr_user)
        with Form(Wizard) as form:
            form.department_id = self.branch
            self.assertEqual(form.ordered_by_user_id, self.hr_user)
            form.week_start = date(2036, 8, 30)
            while len(form.line_ids):
                form.line_ids.remove(0)
            with form.line_ids.new() as line:
                line.shift_type_id = self.early
                line.employee_ids.add(self.alice)
                line.employee_ids.add(self.bob)
            with form.line_ids.new() as line:
                line.shift_type_id = self.late
                line.employee_ids.add(self.carol)
        form.save().action_apply()

        self.assertEqual(self._rows(self.alice).filtered(lambda r: not r.is_rest)
                         .mapped('shift_type_id'), self.early)
        self.assertEqual(self._rows(self.carol).filtered(lambda r: not r.is_rest)
                         .mapped('shift_type_id'), self.late)

    # ------------------------------------------------------------ the branch, laid out

    def test_choosing_the_branch_lays_out_its_people_by_their_current_shift(self):
        """picking the branch shows its own people, already grouped, rather
        than an empty table and a list of names to hunt for. A week not entered yet starts from
        the week before; whoever has no shift is one highlighted row of their own."""
        self._wizard([self._group(self.early, self.alice, self.bob)]).action_apply()

        form = Form(self.env['retail.shift.assignment.wizard'].with_user(self.hr_user))
        form.week_start = date(2026, 1, 10)
        form.department_id = self.branch
        wizard = form.save()

        placed = wizard.line_ids.filtered('shift_type_id')
        self.assertEqual(len(placed), 1)
        self.assertEqual(placed.shift_type_id, self.early)
        self.assertEqual(placed.rest_day, 'fri')
        self.assertEqual(placed.employee_ids, self.alice | self.bob)

        unplaced = wizard.line_ids - placed
        self.assertEqual(unplaced.employee_ids, self.carol | self.manager,
                         "everybody of the branch, and nobody else, is on the screen")
        self.assertNotIn(self.stranger, wizard.line_ids.employee_ids)
        self.assertEqual(sum(wizard.line_ids.mapped('employee_count')), 4)

    def test_changing_the_week_keeps_groups_already_arranged(self):
        form = Form(self.env['retail.shift.assignment.wizard'].with_user(self.hr_user))
        form.week_start = date(2026, 1, 10)
        form.department_id = self.branch
        with form.line_ids.edit(0) as line:
            line.shift_type_id = self.late
        form.week_start = date(2026, 1, 17)
        wizard = form.save()
        self.assertEqual(wizard.line_ids[0].shift_type_id, self.late,
                         "picking the date after arranging the groups must not undo them")

    # ------------------------------------------------------------ never placed from scans

    def test_a_person_with_no_roster_is_left_for_the_manager_whatever_their_scans(self):
        """the screen does not choose a shift on its own. It used to lay
        people out from four weeks of scans, and picked the wrong shift for both real branch
        shifts."""
        device = self._device(department=self.branch)
        self._enrol(device, 'S%s' % self.carol.id, self.carol)
        for n in range(28):
            day = date(2025, 12, 13) + timedelta(days=n)
            for hour in (6, 15):
                self._punch(device, 'S%s' % self.carol.id,
                            when=datetime.combine(day, time(hour)) - timedelta(hours=2))
        form = Form(self.env['retail.shift.assignment.wizard'].with_user(self.hr_user))
        form.week_start = date(2026, 1, 10)
        form.department_id = self.branch
        wizard = form.save()

        row = wizard.line_ids.filtered(lambda line: self.carol in line.employee_ids)
        self.assertFalse(row.shift_type_id)

    # ------------------------------------------------------------ copy last week

    def test_copying_last_week_keeps_each_persons_own_days(self):
        """One press repeats the week before day by day, a mid-week swap included, on a
        week that has not started."""
        self._wizard([self._group(self.early, self.alice, self.bob)],
                     week_start='2036-08-23').action_apply()
        swap = self.Roster.search([('employee_id', '=', self.bob.id), ('date', '=', '2036-08-25')])
        swap.shift_type_id = self.late

        self._wizard([], user=self.hr_user, week_start='2036-08-30',
                     lock_override_reason=False).action_copy_previous_week()

        copied = self.Roster.search([('employee_id', '=', self.bob.id),
                                     ('date', '>=', '2036-08-30'), ('date', '<=', '2036-09-05')])
        self.assertEqual(len(copied), 7)
        self.assertEqual(copied.filtered(lambda r: str(r.date) == '2036-09-01').shift_type_id,
                         self.late, "the swapped day is copied as it was")
        self.assertEqual(len(self._rows(self.alice).filtered(
            lambda r: str(r.date) >= '2036-08-30')), 7)

    def test_nothing_to_copy_says_so(self):
        with self.assertRaises(UserError):
            self._wizard([], week_start='2036-08-30').action_copy_previous_week()
