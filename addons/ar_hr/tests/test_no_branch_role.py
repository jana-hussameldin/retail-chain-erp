"""A branch has no account and decides nothing."""
from odoo.tests import new_test_user, tagged

from odoo.addons.ar_hr.tests.common import RetailHrCase


@tagged('post_install', '-at_install')
class TestNoBranchRole(RetailHrCase):

    def setUp(self):
        super().setUp()
        self.branch = self.env['hr.department'].create({
            'name': "No Role Branch", 'parent_id': self.env.ref('ar_hr.branches_department').id})
        self.manager = self._create_employee(name="No Role Manager", department_id=self.branch.id)
        self.branch.manager_id = self.manager
        self.staff = self._create_employee(name="No Role Staff", department_id=self.branch.id)

    def _login(self, login, groups):
        self.manager.user_id = new_test_user(self.env, login=login, groups=groups)
        return self.manager.user_id

    def test_the_role_and_the_shared_account_are_gone(self):
        self.assertFalse(self.env.ref('ar_hr.group_department_manager', raise_if_not_found=False))
        self.assertNotIn('branch_account_id', self.env['hr.department']._fields)

    def test_no_rule_of_ours_was_left_open_to_everybody(self):
        """A rule that loses its only group applies to every login, so the upgrade deletes the
        role's rules rather than the role alone."""
        ours = self.env['ir.model.data'].search([
            ('model', '=', 'ir.rule'), ('name', 'like', '%department_manager%'),
            ('module', 'like', 'ar_%')])
        self.assertFalse(ours.mapped('name'))

    def test_running_a_branch_opens_nobodys_file(self):
        user = self._login('rc_no_role_plain', 'base.group_user')
        self.assertFalse(self.env['hr.employee'].with_user(user).has_access('read'))
        self.assertFalse(self.env['hr.version'].with_user(user).has_access('read'))

    def test_a_team_leader_who_runs_a_branch_still_reads_direct_reports_only(self):
        user = self._login('rc_no_role_leader', 'base.group_user,ar_hr.group_team_leader')
        report = self._create_employee(name="No Role Report", parent_id=self.manager.id)
        found = self.env['hr.employee'].with_user(user).search([])
        self.assertIn(report, found)
        self.assertNotIn(self.staff, found)
        versions = self.env['hr.version'].with_user(user).search([], order='id')
        self.assertIn(report.version_id, versions)
        self.assertNotIn(self.staff.version_id, versions)
