"""Whose order a roster records, and whose people the roster screens offer.

Whoever is signed in, and nobody is chosen. A write that does not come through a screen names nobody else's order either: never the
General Manager or the operations manager, who give their own, and never the owner or the CCO, who
only watch.
"""
from datetime import date, timedelta
from unittest.mock import patch

from odoo.exceptions import UserError
from odoo.tests import Form, tagged

from .common import RetailAttendanceCase


@tagged('post_install', '-at_install')
class TestRosterOrderer(RetailAttendanceCase):

    def setUp(self):
        super().setUp()
        root = self.env.ref('ar_hr.branches_department')
        self.branch = self._department("Orderer Branch", parent_id=root.id)
        self.section = self._department("Orderer Tills", parent_id=self.branch.id)
        self.other_branch = self._department("Orderer Other Branch", parent_id=root.id)

        self.manager = self._employee("Orderer Manager", department_id=self.branch.id)
        self.manager.user_id = self._user_in('ar_hr.group_team_leader', 'rc_ord_bm')
        self.branch.manager_id = self.manager
        self.section_head = self._employee("Orderer Section Head", department_id=self.section.id)
        self.section.manager_id = self.section_head
        self.other_manager = self._employee("Orderer Other Manager",
                                            department_id=self.other_branch.id)
        self.other_manager.user_id = self._user_in('ar_hr.group_team_leader',
                                                   'rc_ord_other_bm')
        self.other_branch.manager_id = self.other_manager

        self.hr_user = self._user_in('hr.group_hr_user', 'rc_ord_hr')
        self.hr_self = self._employee("Orderer HR Officer", user_id=self.hr_user.id)
        self.gm = self._employee("Orderer General Manager",
                                 user_id=self._user_in('ar_hr.group_ceo', 'rc_ord_gm').id)
        self.ops = self._employee(
            "Orderer Operations",
            user_id=self._user_in('ar_hr.group_operations_manager', 'rc_ord_ops').id)

        self.alice = self._employee("Orderer Alice", department_id=self.section.id)
        self.stranger = self._employee("Orderer Stranger", department_id=self.other_branch.id)
        self.early = self.env['retail.shift.type'].create({
            'name': 'Orderer 06-15', 'code': 'ORDERER_EARLY_%s' % self.alice.id,
            'shift_family': 'morning', 'hour_from': 6.0, 'hour_to': 15.0,
            'effective_date': '2024-01-01'})
        self.Roster = self.env['retail.shift.roster']
        # Far enough ahead that its deadline has not passed whatever day this runs on.
        self.open_week = date(2036, 8, 30)

    # ------------------------------------------------------------ helpers

    def _assign(self, user, department=None, **values):
        return self.env['retail.shift.assignment.wizard'].with_user(user).create({
            'department_id': (department or self.branch).id,
            'week_start': self.open_week,
            'line_ids': [(0, 0, {'shift_type_id': self.early.id, 'rest_day': 'fri',
                                 'employee_ids': [(6, 0, self.alice.ids)]})],
            **values,
        })

    def _week(self, user=None, employees=None, **values):
        Wizard = self.env['retail.roster.wizard'].with_user(user or self.hr_user)
        return Wizard.create({
            'department_id': self.branch.id,
            'week_start': self.open_week,
            'employee_ids': [(6, 0, (employees or self.alice).ids)],
            'sat_shift_id': self.early.id,
            **values,
        })

    def _rows(self, employee=None):
        return self.Roster.search([('employee_id', '=', (employee or self.alice).id)])

    def _watch_only(self):
        watch = self.env.ref('retail_dashboard.group_watch_only', raise_if_not_found=False)
        if not watch:
            self.skipTest("retail_dashboard is not installed")
        user = self._user_in('base.group_user', 'rc_ord_watch')
        user.group_ids |= watch | self.env.ref('hr.group_hr_user')
        return self._employee("Orderer Watcher", department_id=self.branch.id, user_id=user.id)

    # ------------------------------------------------------------ the account signed in

    def test_each_account_enters_in_its_own_name(self):
        for user, employee in ((self.hr_user, self.hr_self), (self.ops.user_id, self.ops)):
            wizard = self._assign(user)
            self.assertEqual(wizard.ordered_by_user_id, user)
            wizard.action_apply()
            self.assertEqual(self._rows().ordered_by_id, employee)

    def test_an_account_with_no_employee_leaves_no_other_name_behind(self):
        self._week().action_apply()
        self.assertEqual(self._rows().ordered_by_id, self.hr_self)

        self._week(user=self._user_in('hr.group_hr_user', 'rc_ord_unlinked')).action_apply()

        self.assertFalse(self._rows().ordered_by_id)

    def test_copying_last_week_is_in_the_name_of_whoever_copies(self):
        self._assign(self.hr_user, week_start=self.open_week - timedelta(days=7)).action_apply()
        self._assign(self.ops.user_id).action_copy_previous_week()
        self.assertEqual(
            self._rows().filtered(lambda r: r.date >= self.open_week).ordered_by_id, self.ops)

    def test_watch_only_is_never_offered_nor_recorded(self):
        watcher = self._watch_only()
        self.assertNotIn(watcher, self._assign(self.hr_user).branch_employee_ids)
        self.assertFalse(self.env['retail.roster.wizard'].with_user(
            watcher.user_id)._my_order())

    # ------------------------------------------------------------ the roster model itself

    def test_direct_roster_write_naming_the_gm_is_refused(self):
        Roster = self.Roster.with_user(self.hr_user)
        values = {'employee_id': self.alice.id, 'date': self.open_week,
                  'shift_type_id': self.early.id}
        with self.assertRaisesRegex(UserError, "by themselves"):
            Roster.create(dict(values, ordered_by_id=self.gm.id))

        row = Roster.create(dict(values, ordered_by_id=self.hr_self.id))
        with self.assertRaisesRegex(UserError, "by themselves"):
            row.write({'ordered_by_id': self.ops.id})
        self.assertEqual(row.ordered_by_id, self.hr_self)

    def test_gm_naming_himself_as_orderer_is_accepted(self):
        self.Roster.with_user(self.gm.user_id)._retail_check_orderer([self.gm.id])
        with self.assertRaises(UserError):
            self.Roster.with_user(self.hr_user)._retail_check_orderer([self.gm.id])

    def test_a_watcher_naming_himself_on_the_roster_is_refused(self):
        watcher = self._watch_only()
        with self.assertRaisesRegex(UserError, "by themselves"):
            self.Roster.with_user(watcher.user_id).create({
                'employee_id': self.alice.id, 'date': self.open_week,
                'shift_type_id': self.early.id, 'ordered_by_id': watcher.id})
        self.assertFalse(self._rows())

    def test_a_many_row_create_looks_up_the_protected_orderers_once(self):
        cls = type(self.Roster)
        with patch.object(cls, '_retail_protected_orderer_ids', autospec=True,
                          side_effect=cls._retail_protected_orderer_ids) as lookup:
            self.Roster.with_user(self.hr_user).create([
                {'employee_id': self.alice.id, 'date': self.open_week + timedelta(days=offset),
                 'shift_type_id': self.early.id, 'ordered_by_id': self.hr_self.id}
                for offset in range(7)])
        self.assertEqual(lookup.call_count, 1)

    def test_a_many_row_create_with_one_protected_orderer_is_refused(self):
        rows = [{'employee_id': self.alice.id, 'date': self.open_week + timedelta(days=offset),
                 'shift_type_id': self.early.id, 'ordered_by_id': self.manager.id}
                for offset in range(3)]
        rows[-1]['ordered_by_id'] = self.ops.id
        with self.assertRaisesRegex(UserError, "by themselves"):
            self.Roster.with_user(self.hr_user).create(rows)
        self.assertFalse(self._rows())

    # ------------------------------------------------------------ the week screen

    def test_week_screen_records_hr_as_orderer(self):
        wizard = self._week()
        self.assertEqual(wizard.ordered_by_user_id, self.hr_user)

        wizard.action_apply()

        self.assertEqual(self._rows().ordered_by_id, self.hr_self)

    def test_week_screen_refuses_an_employee_outside_the_branch(self):
        with self.assertRaisesRegex(UserError, "do not work in"):
            self._week(employees=self.alice + self.stranger).action_apply()
        self.assertFalse(self._rows())

    def test_week_screen_offers_only_the_branchs_people(self):
        wizard = self._week()

        self.assertIn(self.alice, wizard.branch_employee_ids)
        self.assertNotIn(self.stranger, wizard.branch_employee_ids)

    def test_same_shift_every_day_fills_working_days_and_keeps_friday_rest(self):
        form = Form(self.env['retail.roster.wizard'].with_user(self.hr_user))
        form.department_id = self.branch
        form.week_start = self.open_week
        form.all_days_shift_id = self.early

        for key in ('sat', 'sun', 'mon', 'tue', 'wed', 'thu'):
            self.assertEqual(form[f'{key}_shift_id'], self.early, key)
        self.assertTrue(form.fri_rest)
        self.assertFalse(form.fri_shift_id)
        self.assertIn(self.alice, form.employee_ids, "choosing the branch picks its people")
        form.save().action_apply()
        self.assertEqual(len(self._rows()), 7)

    def test_ticking_rest_clears_that_days_shift(self):
        form = Form(self.env['retail.roster.wizard'].with_user(self.hr_user))
        form.department_id = self.branch
        form.sat_shift_id = self.early
        form.sat_rest = True

        self.assertFalse(form.sat_shift_id)

    def test_lock_reason_is_only_asked_for_a_closed_week(self):
        self.assertTrue(self._week(week_start=date(2026, 1, 3)).week_locked)
        self.assertFalse(self._week().week_locked)

    def test_the_default_week_is_one_still_open(self):
        Wizard = self.env['retail.shift.assignment.wizard'].with_user(self.hr_user)
        week = Wizard._default_week_start()

        self.assertEqual(week.weekday(), 5, "a Saturday")
        self.assertFalse(self.Roster._retail_week_closed(week))
