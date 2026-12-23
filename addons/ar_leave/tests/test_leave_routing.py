"""hr.employee.leave_manager_id, routed the way an attendance permission already is.

hr_holidays' own compute only ever looks at parent_id, which is a shift supervisor for branch
staff. This overrides it with _retail_request_decider (ar_hr): nobody for branch staff, whose
leave is HR's, the direct manager for head office, and never somebody deciding their own.
"""
from odoo.tests import new_test_user, tagged

from .common import RetailLeaveCase



@tagged('post_install', '-at_install')
class TestLeaveRouting(RetailLeaveCase):

    def setUp(self):
        super().setUp()
        root = self.env.ref('ar_hr.branches_department')
        self.branch = self._department("Leave Branch", parent_id=root.id)
        self.section = self._department("Leave Tills", parent_id=self.branch.id)
        self.head_office = self._department("Leave Head Office")

        self.manager = self._employee("Leave Manager", department_id=self.branch.id)
        self.branch.manager_id = self.manager
        self.manager_user = new_test_user(self.env, login='rc_leave_bm',
                                          groups='base.group_user')
        self.manager.user_id = self.manager_user.id

    def test_branch_staffs_leave_is_hrs(self):
        """hr_holidays reads an empty leave_manager_id as 'an Administrator or Approver decides'."""
        cashier = self._employee("Leave Cashier", department_id=self.section.id,
                                 parent_id=self.manager.id)

        self.assertFalse(cashier.leave_manager_id)
        self.assertTrue(cashier._retail_leave_goes_to_hr())

    def test_head_office_keeps_the_direct_manager(self):
        boss = self._employee("Leave Boss", department_id=self.head_office.id)
        boss_user = new_test_user(self.env, login='rc_leave_boss', groups='base.group_user')
        boss.user_id = boss_user.id
        person = self._employee("Leave Office Person", department_id=self.head_office.id,
                                parent_id=boss.id)

        self.assertEqual(person.leave_manager_id, boss_user)

    def test_a_branch_managers_own_leave_goes_to_their_manager_not_themselves(self):
        above = self._employee("Leave Above", department_id=self.branch.id)
        above_user = new_test_user(self.env, login='rc_leave_above', groups='base.group_user')
        above.user_id = above_user.id
        self.manager.parent_id = above

        # The General Manager's when there is one, else whoever is above.
        gm = self.env['res.users']._retail_general_managers().sorted('id')[:1]
        self.assertEqual(self.manager.leave_manager_id,
                         gm._retail_own_employee().user_id if gm else above_user)
        self.assertNotEqual(self.manager.leave_manager_id, self.manager.user_id)

    def test_naming_a_branch_manager_moves_both_peoples_approver(self):
        """department.write on manager_id has to touch the manager named and the one before:
        leave_manager_id is stored and nothing else would move it."""
        gm = self.env['res.users']._retail_general_managers().sorted('id')[:1] \
            or new_test_user(self.env, login='rc_leave_gm', groups='ar_hr.group_ceo')
        approver = gm._retail_own_employee().user_id or gm
        successor = self._employee("Leave Successor", department_id=self.branch.id)
        self.assertFalse(successor.leave_manager_id)
        self.assertEqual(self.manager.leave_manager_id, approver)

        self.branch.manager_id = successor

        (successor | self.manager).invalidate_recordset()
        self.assertEqual(successor.leave_manager_id, approver)
        self.assertFalse(self.manager.leave_manager_id)
