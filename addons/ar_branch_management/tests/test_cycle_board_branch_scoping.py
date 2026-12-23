"""A cycle board covering every branch must never hand a restricted viewer a record they cannot
read -- it must show them exactly what the plain list already would, silently narrowed, the same
as every other screen in this project.

Bug fixed retail.attendance.cycle.board populated its embedded lists with a
sudo search, so a viewer allowed only some branches was handed ids outside their own scope and
Odoo raised AccessError the moment the client tried to read them -- moving to the previous month
on a company-wide "Lateness and Deductions" board, in the report that reached this.
"""
from odoo.tests import TransactionCase, tagged


@tagged('post_install', '-at_install')
class TestCycleBoardBranchScoping(TransactionCase):

    def setUp(self):
        super().setUp()
        self.root = self.env.ref('ar_hr.branches_department')
        self.branch_a = self.env['hr.department'].create(
            {'name': "Scoping Branch A", 'parent_id': self.root.id})
        self.branch_b = self.env['hr.department'].create(
            {'name': "Scoping Branch B", 'parent_id': self.root.id})
        (self.branch_a | self.branch_b).action_create_branch_company()

        self.employee_a = self.env['hr.employee'].create({
            'name': "Scoping Employee A", 'department_id': self.branch_a.id,
            'company_id': self.branch_a.branch_company_id.id})
        self.employee_b = self.env['hr.employee'].create({
            'name': "Scoping Employee B", 'department_id': self.branch_b.id,
            'company_id': self.branch_b.branch_company_id.id})
        Day = self.env['retail.attendance.day']
        self.day_a = Day.create({
            'employee_id': self.employee_a.id, 'department_id': self.branch_a.id,
            'date': '2026-09-22', 'state': 'warning'})
        self.day_b = Day.create({
            'employee_id': self.employee_b.id, 'department_id': self.branch_b.id,
            'date': '2026-09-22', 'state': 'warning'})

        self.restricted = self.env['res.users'].create({
            'name': 'rc_scoping_restricted', 'login': 'rc_scoping_restricted',
            'group_ids': [(6, 0, [self.env.ref('base.group_user').id,
                                  self.env.ref('hr.group_hr_user').id])],
        })
        # Created with every branch, as every HR officer is; narrowed by hand afterwards.
        self.restricted.write({
            'company_ids': [(6, 0, self.branch_a.branch_company_id.ids)],
            'company_id': self.branch_a.branch_company_id.id,
        })

        self.board = self.env['retail.attendance.cycle.board'].create(
            {'date_from': '2026-09-21', 'date_to': '2026-10-20'})

    def test_a_restricted_viewer_reads_the_company_wide_board_without_an_access_error(self):
        board = self.board.with_user(self.restricted)
        # Reading it at all is the regression: the old sudo search handed back branch_b's day, and
        # the client's own read of that id under this user's session raised AccessError.
        self.assertEqual(board.exception_day_ids, self.day_a)

    def test_a_restricted_viewer_never_sees_a_branch_they_are_not_allowed(self):
        board = self.board.with_user(self.restricted)
        self.assertNotIn(self.day_b, board.exception_day_ids)

    def test_the_count_matches_what_the_viewer_can_actually_see(self):
        board = self.board.with_user(self.restricted)
        self.assertEqual(board.exception_count, 1)

    def test_a_fully_allowed_viewer_still_sees_both_branches(self):
        # assertIn rather than an exact set: on a database that already carries real attendance
        # days in this window (staging, production) a company-wide board legitimately holds far
        # more than this test's own two rows, and the point here is only that neither is missing.
        wide = self.env['res.users'].create({
            'name': 'rc_scoping_wide', 'login': 'rc_scoping_wide',
            'group_ids': [(6, 0, [self.env.ref('base.group_user').id,
                                  self.env.ref('hr.group_hr_manager').id])],
        })
        board = self.board.with_user(wide)
        self.assertIn(self.day_a, board.exception_day_ids)
        self.assertIn(self.day_b, board.exception_day_ids)
