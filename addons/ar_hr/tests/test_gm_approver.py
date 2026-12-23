"""Who signs where the General Manager signs.

The GM in the CEO group signs; the watch-only owner, who holds the same group to read, does not;
the administrator and the system itself always do. And a context key a client can set on any call
is never a way past the gate."""
from odoo.exceptions import AccessError, UserError
from odoo.tests import new_test_user, tagged

from odoo.addons.ar_hr.tests.common import RetailHrCase


@tagged('post_install', '-at_install')
class TestGmApprover(RetailHrCase):

    def setUp(self):
        super().setUp()
        self.gm = new_test_user(self.env, login='rc_approver_gm',
                                groups='base.group_user,ar_hr.group_ceo')
        self.hr = new_test_user(self.env, login='rc_approver_hr',
                                groups='base.group_user,hr.group_hr_user')
        self.branch = new_test_user(self.env, login='rc_approver_branch',
                                    groups='base.group_user,ar_hr.group_team_leader')
        self.watch = self.env.ref('retail_dashboard.group_watch_only',
                                  raise_if_not_found=False)
        self.owner = None
        if self.watch:
            self.owner = new_test_user(
                self.env, login='rc_approver_owner',
                groups='base.group_user,ar_hr.group_ceo,retail_dashboard.group_watch_only')

    def test_the_gm_signs(self):
        gm = self.gm.with_user(self.gm)
        self.assertTrue(gm._retail_is_gm_approver())
        self.assertFalse(gm._retail_is_watch_only())

    def test_the_administrator_signs_and_nobody_else_by_being_sudo(self):
        admin = self.env.ref('base.user_admin')
        self.assertTrue(admin.with_user(admin)._retail_is_gm_approver())
        # env.user is a sudo record: the helper must not take that for the system acting.
        self.assertFalse(self.hr.with_user(self.hr).env.user._retail_is_gm_approver())
        self.assertFalse(self.hr.sudo()._retail_is_gm_approver())

    def test_hr_and_the_branch_do_not_sign(self):
        self.assertFalse(self.hr.with_user(self.hr)._retail_is_gm_approver())
        self.assertFalse(self.branch.with_user(self.branch)._retail_is_gm_approver())

    def test_hr_and_the_gm_decide_hrs_own_work(self):
        """HR approves its own work, and the General Manager still may; HR
        does not become the General Manager for what stays his, and nobody else decides it."""
        self.assertTrue(self.hr.with_user(self.hr)._retail_decides_hr_work())
        self.assertTrue(self.gm.with_user(self.gm)._retail_decides_hr_work())
        self.assertFalse(self.branch.with_user(self.branch)._retail_decides_hr_work())
        self.assertFalse(self.hr.with_user(self.hr)._retail_is_gm_approver())
        if self.owner:
            self.assertFalse(self.owner.with_user(self.owner)._retail_decides_hr_work())

    def test_the_watch_only_owner_does_not_sign(self):
        if not self.owner:
            self.skipTest("retail_dashboard is not installed")
        owner = self.owner.with_user(self.owner)
        self.assertTrue(owner._retail_is_watch_only())
        self.assertFalse(owner._retail_is_gm_approver())
        self.assertNotIn(self.owner, self.env['res.users']._retail_general_managers())
        self.assertIn(self.gm, self.env['res.users']._retail_general_managers())

    # ------------------------------------------------------------------ the approval mixin

    def _waiting_change(self):
        """A wage change is the plainest act that waits for the GM: ar_payroll's."""
        if 'retail.wage.change' not in self.env:
            self.skipTest("ar_payroll is not installed")
        employee = self._create_employee(name="Approver Wage Employee")
        version = employee.version_id
        version.sudo().write({'wage': 5000.0})
        change = self.env['retail.wage.change'].sudo().create({
            'version_id': version.id, 'old_wage': 5000.0, 'new_wage': 9000.0})
        values = {'gm_state': 'pending', 'gm_approver': 'gm'}
        # The figure the GM was sent, as _retail_send records it: a change corrected after it was
        # sent is refused on approval.
        if 'gm_wage' in change._fields:
            values['gm_wage'] = 9000.0
        change.sudo().write(values)
        return change

    def test_the_context_key_is_not_approval(self):
        change = self._waiting_change()
        forged = change.with_user(self.branch).with_context(retail_gm_approving=True)
        self.assertFalse(forged._retail_gm_decides_now())
        # Odoo's assertRaises takes one class; either refusal will do here.
        for call in (forged._retail_gm_check_approver,
                     change.with_user(self.hr).with_context(
                         retail_gm_approving=True).action_retail_gm_approve):
            with self.assertRaises(Exception) as caught, self.env.cr.savepoint():
                call()
            self.assertIsInstance(caught.exception, (UserError, AccessError))
        self.assertEqual(change.gm_state, 'pending')
        self.assertEqual(change.version_id.wage, 5000.0)

    def test_the_watch_only_owner_cannot_approve(self):
        if not self.owner:
            self.skipTest("retail_dashboard is not installed")
        change = self._waiting_change()
        with self.assertRaises(UserError):
            change.with_user(self.owner).action_retail_gm_approve()
        self.assertEqual(change.gm_state, 'pending')

    def test_the_gm_approves_and_the_act_happens(self):
        change = self._waiting_change()
        change.with_user(self.gm).action_retail_gm_approve()
        self.assertEqual(change.gm_state, 'approved')
        self.assertEqual(change.version_id.wage, 9000.0)

    def test_at_hrs_level_hr_approves_and_nobody_else(self):
        change = self._waiting_change()
        change.sudo().write({'gm_approver': 'hr'})
        with self.assertRaises(UserError):
            change.with_user(self.branch).action_retail_gm_approve()
        change.with_user(self.hr).action_retail_gm_approve()
        self.assertEqual(change.gm_state, 'approved')
        self.assertEqual(change.version_id.wage, 9000.0)
