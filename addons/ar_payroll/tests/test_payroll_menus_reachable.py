"""The people whose job it is can run payroll, and that is all the role gives them.

Every payroll screen in this module extends an OCA model, and OCA keys their access on
payroll.group_payroll_user and payroll.group_payroll_manager. Nothing linked our roles to those
groups, so the payslip and batch menus opened for the Administrator and nobody else.

The first fix granted the manager group to hr.group_hr_manager. That reached nobody: there is no
HR Manager on this system, the group holds only `admin`. The owner's answer to "who actually
runs payroll" was every HR officer, so there is now a Payroll Officer role implied into
hr.group_hr_user.

It is deliberately NOT payroll.group_payroll_user, and the tests below are mostly about what that
avoids: that group implies hr.group_hr_manager, so taking the short way would have handed every
officer the right to unlink employees and edit grades as a side effect of reaching a menu.
"""
from datetime import date

from freezegun import freeze_time

from odoo.tests import tagged

from .test_payroll_end_to_end import PayrollCase


@tagged('post_install', '-at_install')
class TestPayrollReachableByTheRightPeople(PayrollCase):

    def _user(self, xmlid, login):
        return self.env['res.users'].create({
            'name': login, 'login': login,
            'group_ids': [(6, 0, [self.env.ref(xmlid).id,
                                  self.env.ref('base.group_user').id])]})

    # ---------------------------------------------------------------- it opens for HR

    def test_an_hr_officer_can_run_the_monthly_batch(self):
        """The owner's decision, every HR officer runs payroll."""
        user = self._user('hr.group_hr_user', 'rc_payroll_officer')

        Run = self.env['hr.payslip.run'].with_user(user)
        self.assertTrue(Run.has_access('create'))
        self.assertTrue(self.env['hr.payslip'].with_user(user).has_access('create'))
        self.assertTrue(self.env['hr.payslip'].with_user(user).has_access('write'))

    def test_an_hr_officer_sees_every_payslip_not_just_their_own_subordinates(self):
        """OCA's officer rule narrows payslips to the user's own and their subordinates'.
        Somebody processing 136 people needs all of them, so the role carries its own rule."""
        employee = self._employee(wage=5200.0)
        payslip = self._payslip(employee)
        user = self._user('hr.group_hr_user', 'rc_payroll_sees_all')

        found = self.env['hr.payslip'].with_user(user).search([('id', '=', payslip.id)])

        self.assertEqual(found, payslip)

    def test_an_hr_officer_can_read_a_wage_because_payroll_needs_it(self):
        """Recorded because it is a real widening of who sees pay, taken as a decision rather
        than inherited by accident: the figure a payroll officer works with IS the wage."""
        employee = self._employee(wage=5200.0)
        user = self._user('hr.group_hr_user', 'rc_payroll_wage')

        version = employee.version_id.with_user(user)

        self.assertEqual(version.read(['wage'])[0]['wage'], 5200.0)

    def test_an_hr_officer_can_generate_and_confirm_a_real_month(self):
        """The end-to-end check: the role is only worth anything if a month actually runs."""
        self._employee(wage=5200.0)
        self._close_attendance()
        user = self._user('hr.group_hr_user', 'rc_payroll_endtoend')
        # The month the run opens on is today's, so the day is fixed: 10 September 2026 opens
        # 21 August - 20 September, where 5,200 pays 5,200.
        with freeze_time('2026-09-10'):
            run = self.env['hr.payslip.run'].with_user(user).create({
                'retail_department_ids': [(6, 0, self.branch.ids)]})
            run.action_retail_generate()
            # HR confirms the month itself; nobody after it.
            run.action_retail_confirm_all()
            self.assertEqual(run.retail_gm_pending_count, 0)

        self.assertEqual((run.date_start, run.date_end), (date(2026, 8, 21), date(2026, 9, 20)))
        self.assertEqual(run.retail_confirmed_count, 1)
        self.assertAlmostEqual(run.retail_net_total, 5200.0)

    # ---------------------------------------------------------------- and that is all it gives

    def test_the_short_way_would_have_made_every_officer_an_hr_manager(self):
        """The fact that decided the design, pinned so nobody takes the short way later.

        OCA's payroll.group_payroll_user implies hr.group_hr_manager. Granting it to reach a
        menu would have carried unlinking employees and editing grades with it.
        """
        payroll_user = self.env.ref('payroll.group_payroll_user')

        self.assertIn(self.env.ref('hr.group_hr_manager'), payroll_user.implied_ids)

    def test_an_hr_officer_did_not_become_an_hr_manager(self):
        user = self._user('hr.group_hr_user', 'rc_payroll_notmanager')

        self.assertFalse(user.has_group('hr.group_hr_manager'))
        self.assertFalse(user.has_group('payroll.group_payroll_user'))
        self.assertFalse(user.has_group('payroll.group_payroll_manager'))

    def test_an_hr_officer_cannot_delete_a_payslip_or_rewrite_the_salary_rules(self):
        """Cancelling is how a payslip is undone. Deleting one, and editing the rules every
        payslip runs, are not an officer's to do."""
        user = self._user('hr.group_hr_user', 'rc_payroll_limits')

        self.assertFalse(self.env['hr.payslip'].with_user(user).has_access('unlink'))
        self.assertFalse(self.env['hr.salary.rule'].with_user(user).has_access('write'))
        self.assertFalse(self.env['hr.payroll.structure'].with_user(user).has_access('write'))

    def test_the_general_manager_is_still_in_neither_hr_group(self):
        """A boundary this repo already tested for, and which an earlier attempt here broke.
        Asked of a real user and every implication, not of the direct list: the loop that made
        a payroll officer a manager was two hops long."""
        ceo = self.env.ref('ar_hr.group_ceo')
        user = self._user('ar_hr.group_ceo', 'rc_payroll_ceo')

        for xmlid in ('payroll.group_payroll_manager', 'payroll.group_payroll_user',
                      'hr.group_hr_manager', 'hr.group_hr_user'):
            self.assertNotIn(self.env.ref(xmlid), ceo.all_implied_ids, xmlid)
            self.assertFalse(user.has_group(xmlid), xmlid)

    def test_payroll_officer_level_does_not_grant_manager(self):
        """hr.group_hr_manager implied payroll_manager, and OCA's payroll_user implies
        hr.group_hr_manager: a user given only OCA's "Payroll: Officer" became payroll manager
        and could rewrite the salary rules."""
        user = self._user('payroll.group_payroll_user', 'rc_payroll_oca_officer')

        self.assertFalse(user.has_group('payroll.group_payroll_manager'))
        self.assertNotIn(self.env.ref('payroll.group_payroll_manager'),
                         self.env.ref('hr.group_hr_manager').all_implied_ids)
        self.assertFalse(self.env['hr.salary.rule'].with_user(user).has_access('write'))

    def test_a_payroll_officer_alone_reaches_the_payslips_and_what_is_behind_a_line(self):
        """Our officer is deliberately not OCA's payroll_user, whose group alone opened the
        payslip menu; and the line details, exclusions and waivers had no access row for it."""
        user = self._user('ar_payroll.group_payroll_officer', 'rc_payroll_officer_alone')
        menus = self.env['ir.ui.menu'].with_user(user)._visible_menu_ids()
        self.assertIn(self.env.ref('payroll.hr_payslip_menu').id, menus)
        # The batches are where HR runs the month; giving the CEO the menu once took it from HR.
        self.assertIn(self.env.ref('payroll.hr_payslip_run_menu').id, menus)

        employee = self._employee(wage=5200.0)
        self._day(employee, date(2026, 8, 25), 'deduction', 0.5)
        payslip = self._payslip(employee)
        line = payslip.line_ids.filtered(lambda l: l.code == 'LATE').with_user(user)
        action = line.action_retail_details()
        detail = self.env[action['res_model']].with_user(user).browse(action['res_id'])
        self.assertEqual(detail.day_ids.mapped('deduction_days'), [0.5])
        self.assertFalse(detail.exclusion_id)
        self.assertTrue(self.env['retail.deduction.waiver'].with_user(user).has_access('read'))

    def test_a_branch_accountant_still_cannot_touch_a_payslip(self):
        """Payroll is not branch work, and the new role must not have leaked sideways."""
        user = self._user('ar_payroll.group_branch_accountant', 'rc_payroll_acct')

        self.assertFalse(self.env['hr.payslip.run'].with_user(user).has_access('create'))
        self.assertFalse(user.has_group('ar_payroll.group_payroll_officer'))

    def test_the_role_has_its_own_privilege_so_it_cannot_displace_another(self):
        """A privilege renders as a single select, so two groups sharing one where neither
        implies the other means assigning either silently drops the other. That is the incident
        this repo already paid for with the branch accountant and the team leader; the first
        version of this role repeated it by borrowing the branch-accounting privilege, and
        test_role_privileges caught it.
        """
        officer = self.env.ref('ar_payroll.group_payroll_officer')
        accountant = self.env.ref('ar_payroll.group_branch_accountant')

        self.assertTrue(officer.privilege_id)
        self.assertNotEqual(officer.privilege_id, accountant.privilege_id)
