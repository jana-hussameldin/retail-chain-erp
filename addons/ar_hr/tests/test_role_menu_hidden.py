"""The "Roles and Who Holds Them" screen, hidden at the owner's request.

Nothing else references retail.role.assign.wizard, so the model stays and only the menu and
its action are switched off -- reversible in one write, and appointing a role from Settings > Users
directly still works exactly as it always did.
"""
from odoo.tests import new_test_user, tagged

from odoo.addons.ar_hr.tests.common import RetailHrCase


@tagged('post_install', '-at_install')
class TestRoleMenuHidden(RetailHrCase):

    def test_the_menu_is_inactive(self):
        """ir.actions.act_window has no active field of its own to switch off; with no menu
        pointing at it, the action is unreachable regardless."""
        menu = self.env.ref('ar_hr.menu_retail_roles')

        self.assertFalse(menu.active)

    def test_the_wizard_still_works_for_whoever_reaches_it_directly(self):
        """Hidden from the menu, not disabled: an administrator who still knows the model can use
        it, and nothing else in the codebase depends on the menu being there."""
        target = new_test_user(self.env, login='rc_role_wizard_target', groups='base.group_user')
        wizard = self.env['retail.role.assign.wizard'].with_user(
            self.env.ref('base.user_admin')).create({
                'role': 'hr.group_hr_user', 'action': 'add', 'user_id': target.id})
        self.assertTrue(wizard.overview)

        wizard.action_apply()

        self.assertIn(target, self.env.ref('hr.group_hr_user').sudo().user_ids)

    def test_the_payroll_officer_offered_is_ours_not_ocas(self):
        """OCA's payroll.group_payroll_user implies HR Manager: appointing it from this screen
        handed out the right to delete employees. The module that owns the real role lists it."""
        if not self.env.ref('ar_payroll.group_payroll_officer', raise_if_not_found=False):
            self.skipTest("ar_payroll is not installed")
        Wizard = self.env['retail.role.assign.wizard']
        roles = dict(Wizard._role_selection())

        self.assertIn('ar_payroll.group_payroll_officer', roles)
        self.assertNotIn('payroll.group_payroll_user', roles)
        self.assertIn('ar_payroll.group_branch_accountant', roles)
        descriptions = {xmlid: text for xmlid, _name, text in Wizard._retail_roles()}
        self.assertNotIn("No salaries", descriptions['hr.group_hr_user'])
