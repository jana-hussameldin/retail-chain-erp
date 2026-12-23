"""HR or the operations manager enters and changes the roster, on every branch."""
from datetime import date, timedelta

from odoo.exceptions import UserError
from odoo.tests import tagged

from .common import RetailAttendanceCase


@tagged('post_install', '-at_install')
class TestRosterOperations(RetailAttendanceCase):

    def setUp(self):
        super().setUp()
        root = self.env.ref('ar_hr.branches_department')
        self.branch = self._department("Ops Roster Branch", parent_id=root.id)
        self.other_branch = self._department("Ops Roster Other Branch", parent_id=root.id)

        self.ops_user = self._user_in('ar_hr.group_operations_manager', 'rc_opsroster_ops')

        self.employee = self._employee("Ops Roster Subject", department_id=self.branch.id)
        self.stranger = self._employee("Ops Roster Stranger", department_id=self.other_branch.id)
        Shift = self.env['retail.shift.type']
        self.early = Shift.create({
            'name': 'Ops Roster 06-15', 'code': 'OPSROSTER_EARLY_%s' % self.employee.id,
            'shift_family': 'morning', 'hour_from': 6.0, 'hour_to': 15.0,
            'effective_date': '2024-01-01'})
        self.late = Shift.create({
            'name': 'Ops Roster 14-23', 'code': 'OPSROSTER_LATE_%s' % self.employee.id,
            'shift_family': 'evening', 'hour_from': 14.0, 'hour_to': 23.0,
            'effective_date': '2024-01-01'})

        self.Roster = self.env['retail.shift.roster']
        # The week after next: its deadline is days away whatever day this runs on.
        self.open_week = self.Roster._snap_to_saturday(date.today()) + timedelta(days=14)
        # Long since started and past its deadline relative to any date this suite runs on.
        self.closed_week = date(2026, 1, 3)

    def test_the_list_names_the_branch_not_the_section(self):
        """"""
        tills = self._department("Ops Roster Tills", parent_id=self.branch.id)
        cashier = self._employee("Ops Roster Cashier", department_id=tills.id)
        row = self.Roster.create({'employee_id': cashier.id, 'date': self.open_week,
                                  'shift_type_id': self.early.id})
        self.assertEqual(row.department_id, tills)
        self.assertEqual(row.retail_branch_id, self.branch)
        office = self._department("Ops Roster Office")
        clerk = self._employee("Ops Roster Clerk", department_id=office.id)
        row = self.Roster.create({'employee_id': clerk.id, 'date': self.open_week,
                                  'shift_type_id': self.early.id})
        self.assertEqual(row.retail_branch_id, office)

    def test_the_branch_follows_a_section_moved_two_levels_up(self):
        """Review the tills sit under operations, under the branch; operations moved to
        another branch takes the tills' rows with it."""
        operations = self._department("Ops Roster Operations", parent_id=self.branch.id)
        tills = self._department("Ops Roster Deep Tills", parent_id=operations.id)
        cashier = self._employee("Ops Roster Deep Cashier", department_id=tills.id)
        row = self.Roster.create({'employee_id': cashier.id, 'date': self.open_week,
                                  'shift_type_id': self.early.id})
        self.assertEqual(row.retail_branch_id, self.branch)
        giza = self._department("Ops Roster Other Branch", parent_id=self.env.ref('ar_hr.branches_department').id)
        operations.parent_id = giza
        self.assertEqual(row.retail_branch_id, giza)

    # ------------------------------------------------------------ helpers

    def _wizard(self, user, week_start, employee, shift, department=None, **values):
        return self.env['retail.shift.assignment.wizard'].with_user(user).create({
            'department_id': (department or self.branch).id,
            'week_start': week_start,
            'line_ids': [(0, 0, {'shift_type_id': shift.id, 'rest_day': 'fri',
                                 'employee_ids': [(6, 0, employee.ids)]})],
            **values,
        })

    def _row(self, employee, day):
        return self.Roster.search([('employee_id', '=', employee.id), ('date', '=', day)])

    # ------------------------------------------------------------ the assignment screen

    def test_operations_changes_an_entered_day_through_the_assignment_screen(self):
        self.Roster.create({'employee_id': self.employee.id, 'date': self.open_week,
                            'shift_type_id': self.early.id})

        self._wizard(self.ops_user, self.open_week, self.employee, self.late).action_apply()

        self.assertEqual(self._row(self.employee, self.open_week).shift_type_id, self.late)

    def test_operations_enters_a_closed_week_with_a_reason_like_hr(self):
        with self.assertRaises(UserError):
            self._wizard(self.ops_user, self.closed_week, self.employee,
                         self.early).action_apply()
        self.assertFalse(self._row(self.employee, self.closed_week))

        self._wizard(self.ops_user, self.closed_week, self.employee, self.early,
                     lock_override_reason="Entered late").action_apply()

        row = self._row(self.employee, self.closed_week)
        self.assertEqual(row.shift_type_id, self.early)
        self.assertEqual(row.retail_lock_override_reason, "Entered late")

    def test_operations_assigns_any_branch(self):
        """An all-branches role: refused none of them."""
        wizard = self._wizard(self.ops_user, self.open_week, self.stranger, self.early,
                              department=self.other_branch)
        wizard.action_apply()
        self.assertEqual(self._row(self.stranger, self.open_week).shift_type_id, self.early)

    # ------------------------------------------------------------ reaching it

    def test_operations_reaches_the_roster_screens(self):
        visible = self.env['ir.ui.menu'].with_user(self.ops_user)._visible_menu_ids()
        self.assertIn(self.env.ref('ar_attendance.menu_roster_group').id, visible)
        plain = self.env['ir.ui.menu'].with_user(
            self._user_in('base.group_user', 'rc_roster_plain'))._visible_menu_ids()
        self.assertNotIn(self.env.ref('ar_attendance.menu_roster_group').id, plain)
