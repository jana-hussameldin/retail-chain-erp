"""The Administrator sees every screen, always.

Odoo's admin (base.user_admin) holds Settings and ERP Manager on install but NOT any of the
business roles the dashboard cards check against with has_access. Without an explicit grant,
the cards silently disappear for the very user meant to see everything.
"""
from odoo.tests import TransactionCase, tagged


@tagged('post_install', '-at_install')
class TestAdminFullAccess(TransactionCase):

    def _admin(self):
        return self.env.ref('base.user_admin')

    def test_admin_holds_every_umbrella_role(self):
        admin = self._admin()

        for xmlid in ('hr.group_hr_manager',
                      'ar_hr.group_ceo',
                      'ar_hr.group_finance_manager',
                      'ar_hr.group_operations_manager',
                      # Discuss and Tasks.
                      'ar_hr.group_chat',
                      # "Every permission in the whole system".
                      'ar_attendance.group_device_administrator',
                      'ar_payroll.group_payroll_officer',
                      'ar_expense_approval.group_expense_approver',
                      'ar_expense_approval.group_expense_approver_gm',
                      'hr_holidays.group_hr_holidays_manager',
                      'hr_attendance.group_hr_attendance_manager'):
            if not self.env.ref(xmlid, raise_if_not_found=False):
                continue
            with self.subTest(group=xmlid):
                self.assertTrue(admin.has_group(xmlid),
                                "admin should hold %s" % xmlid)

    def test_admin_reads_every_hr_model_the_dashboard_asks_about(self):
        admin = self._admin()

        for model in ('hr.employee', 'hr.department', 'hr.leave', 'hr.attendance'):
            with self.subTest(model=model):
                self.assertTrue(
                    self.env[model].with_user(admin).has_access('read'),
                    "admin should read %s" % model)

    def test_the_grant_is_not_scoped_to_a_branch(self):
        """The branch-scoped roles narrow reads to one branch: the grant never adds admin to one.

        Asked of the grant, not of the live account: the owner may give his own admin account
        any role by hand, and a
        copy of production carries whatever he chose."""
        admin = self._admin()
        scoped = ('ar_payroll.group_branch_accountant',
                  'ar_hr.group_team_leader',
                  # Watch-only refuses every approval: granting it would take rights away.
                  'retail_dashboard.group_watch_only')
        groups = self.env['res.groups'].browse(
            [group.id for group in (self.env.ref(x, raise_if_not_found=False) for x in scoped)
             if group])
        admin.sudo().write({'group_ids': [(3, group.id) for group in groups]})

        self.env['res.users']._retail_grant_admin_full_access()

        for group in groups:
            with self.subTest(group=group.name):
                self.assertNotIn(group, admin.sudo().group_ids,
                                 "%s narrows reads by branch and the grant must not give it to "
                                 "admin" % group.name)
