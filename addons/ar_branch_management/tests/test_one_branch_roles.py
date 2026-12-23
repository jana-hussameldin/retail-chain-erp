"""House rule 10: a team leader sees nothing of another branch -- and the
rows that belong to no branch at all are not lost to everybody on the way.
"""
from odoo.tests import TransactionCase, new_test_user, tagged


@tagged('post_install', '-at_install')
class TestOneBranchRoles(TransactionCase):

    def setUp(self):
        super().setUp()
        root = self.env.ref('ar_hr.branches_department')
        Department = self.env['hr.department']
        self.branch_a = Department.create({'name': "One Branch A", 'parent_id': root.id})
        self.branch_b = Department.create({'name': "One Branch B", 'parent_id': root.id})
        (self.branch_a | self.branch_b).action_create_branch_company()
        self.company_a = self.branch_a.branch_company_id
        self.company_b = self.branch_b.branch_company_id
        # Hired from head office, the way most staff are: the session stands in the group company.
        group = self.env.ref('base.main_company')
        Employee = self.env['hr.employee'].with_company(group)
        self.manager_employee = Employee.create(
            {'name': "One Manager A", 'department_id': self.branch_a.id})
        self.branch_a.manager_id = self.manager_employee
        self.colleague_a = Employee.create({
            'name': "One Colleague A", 'department_id': self.branch_a.id,
            'work_email': 'a@retail.test', 'work_phone': '0221000001'})
        self.colleague_b = Employee.create({
            'name': "One Colleague B", 'department_id': self.branch_b.id,
            'work_email': 'b@retail.test', 'work_phone': '0221000002'})
        self.manager = new_test_user(
            self.env, login='rc_one_branch_manager',
            groups='base.group_user,ar_hr.group_team_leader')
        self.manager_employee.user_id = self.manager

    # ------------------------------------------------------------------ work contacts

    def test_a_work_contact_lives_in_its_employees_branch(self):
        self.assertEqual(self.colleague_a.work_contact_id.company_id, self.company_a)
        self.assertEqual(self.colleague_b.work_contact_id.company_id, self.company_b)

    def test_a_team_leader_cannot_read_another_branchs_contacts(self):
        """They sat in the group company, the parent of every branch, so any branch read every
        other branch's staff names, work emails and work phones."""
        Partner = self.env['res.partner'].with_user(self.manager).with_context(
            allowed_company_ids=self.manager.company_ids.ids)
        visible = Partner.search([('id', 'in', (self.colleague_a | self.colleague_b)
                                   .work_contact_id.ids)])
        self.assertNotIn(self.colleague_b.work_contact_id, visible)

    def test_the_alignment_moves_a_contact_left_in_the_group_company(self):
        contact = self.colleague_b.work_contact_id
        contact.company_id = self.env.ref('base.main_company')

        self.env['retail.branch.alignment']._align_work_contacts()

        self.assertEqual(contact.company_id, self.company_b)

    def test_a_login_contact_is_left_where_it_is(self):
        contact = self.manager.partner_id
        before = contact.company_id
        self.manager_employee.work_contact_id = contact
        self.manager_employee._retail_place_work_contact_in_company()
        self.assertEqual(contact.company_id, before)

    # ------------------------------------------------------------------ allowed branches

    def test_the_cutover_widening_runs_once(self):
        """It used to run on every upgrade and gave every login every branch each time."""
        Alignment = self.env['retail.branch.alignment']
        Alignment._widen_existing_users()
        self.manager.write({'company_ids': [(6, 0, self.company_a.ids)],
                            'company_id': self.company_a.id})

        Alignment._widen_existing_users()

        self.assertEqual(self.manager.company_ids, self.company_a)

    def test_a_team_leader_holding_every_branch_is_narrowed_to_their_own(self):
        group = self.env.ref('base.main_company')
        self.manager.write({'company_ids': [(6, 0, (self.company_a | self.company_b | group).ids)],
                            'company_id': self.company_b.id})

        self.env['retail.branch.alignment']._narrow_one_branch_roles()

        self.assertIn(self.company_a, self.manager.company_ids)
        self.assertNotIn(self.company_b, self.manager.company_ids)
        self.assertIn(group, self.manager.company_ids, "a company that is not a branch is kept")
        self.assertEqual(self.manager.company_id, self.company_a)

    def test_somebody_whose_work_spans_the_branches_is_not_narrowed(self):
        self.manager.write({'group_ids': [(4, self.env.ref('ar_hr.group_operations_manager').id)]})
        self.assertIn(self.company_b, self.manager.company_ids)

        self.env['retail.branch.alignment']._narrow_one_branch_roles()

        self.assertIn(self.company_b, self.manager.company_ids)

    def test_a_branch_role_with_no_branch_on_file_is_left_alone(self):
        stray = new_test_user(self.env, login='rc_one_branch_stray',
                              groups='base.group_user,ar_hr.group_team_leader')
        stray.write({'company_ids': [(4, self.company_a.id), (4, self.company_b.id)]})
        before = stray.company_ids

        self.env['retail.branch.alignment']._narrow_one_branch_roles()

        self.assertEqual(stray.company_ids, before)

    # ------------------------------------------------------------------ transfers

    def test_a_team_leader_moved_to_another_branch_leaves_the_old_one(self):
        """He kept branch A's company and its manager seat, opened on A, and went on seeing its
        staff and punches after the move to B. The narrowing above ran once and never again."""
        self.assertEqual(self.manager.company_id, self.company_a)
        group = self.env.ref('base.main_company')
        self.manager.write({'company_ids': [(4, group.id)]})

        self.manager_employee.department_id = self.branch_b

        self.assertFalse(self.branch_a.manager_id)
        self.assertNotIn(self.company_a, self.manager.company_ids)
        self.assertIn(self.company_b, self.manager.company_ids)
        self.assertIn(group, self.manager.company_ids, "a company that is not a branch is kept")
        self.assertEqual(self.manager.company_id, self.company_b)
        Employee = self.env['hr.employee'].with_user(self.manager).with_context(
            allowed_company_ids=self.manager.company_ids.ids)
        self.assertFalse(Employee.search([('id', '=', self.colleague_a.id)]))

    def test_somebody_whose_work_spans_the_branches_keeps_them_on_a_move(self):
        self.manager.write({'group_ids': [(4, self.env.ref('ar_hr.group_operations_manager').id)]})

        self.manager_employee.department_id = self.branch_b

        self.assertIn(self.company_a, self.manager.company_ids)
        self.assertIn(self.company_b, self.manager.company_ids)

    # ------------------------------------------------------------------ rows with no department

    def _hr_officer(self):
        return new_test_user(self.env, login='rc_one_branch_hr',
                             groups='base.group_user,hr.group_hr_user')

    def test_the_company_wide_month_close_is_visible(self):
        """It has no department by design, and a path through department_id matched no row whose
        department is empty, so nobody could open it -- the administrator included."""
        close = self.env['retail.attendance.month.close'].create(
            {'date_from': '2031-01-21', 'date_to': '2031-02-20'})
        self.assertFalse(close.department_id)
        officer = self._hr_officer()

        found = self.env['retail.attendance.month.close'].with_user(officer).with_context(
            allowed_company_ids=officer.company_ids.ids).search([('id', '=', close.id)])

        self.assertEqual(found, close)

    def test_the_day_of_an_employee_without_a_department_is_visible(self):
        employee = self.env['hr.employee'].create({'name': "One Nowhere"})
        day = self.env['retail.attendance.day'].create(
            {'employee_id': employee.id, 'date': '2031-01-25', 'state': 'warning'})
        self.assertFalse(day.department_id)
        officer = self._hr_officer()

        found = self.env['retail.attendance.day'].with_user(officer).with_context(
            allowed_company_ids=officer.company_ids.ids).search([('id', '=', day.id)])

        self.assertEqual(found, day)

    def test_another_branchs_day_is_still_hidden(self):
        day = self.env['retail.attendance.day'].create({
            'employee_id': self.colleague_b.id, 'department_id': self.branch_b.id,
            'date': '2031-01-25', 'state': 'warning'})
        self.manager.write({'company_ids': [(6, 0, self.company_a.ids)],
                            'company_id': self.company_a.id})

        found = self.env['retail.attendance.day'].with_user(self.manager).with_context(
            allowed_company_ids=self.company_a.ids).search([('id', '=', day.id)])

        self.assertFalse(found)
