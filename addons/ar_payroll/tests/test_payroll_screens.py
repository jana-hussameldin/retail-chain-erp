"""The payroll screens show each button only to whoever it works for, and the menus the owner
folded together stay folded."""
from lxml import etree

from odoo.exceptions import UserError
from odoo.tests import tagged

from .test_payroll_end_to_end import PayrollCase


@tagged('post_install', '-at_install')
class TestPayrollScreens(PayrollCase):

    def setUp(self):
        super().setUp()
        self.hr = self._user('rc_screen_hr', 'hr.group_hr_user')
        self.gm = self._user('rc_screen_gm', 'ar_hr.group_ceo')
        self.viewer = self._user('rc_screen_viewer', 'ar_hr.group_executive_viewer')
        self.accountant = self._user('rc_screen_acct', 'ar_payroll.group_branch_accountant')

    def _user(self, login, *groups):
        return self.env['res.users'].create({
            'name': login, 'login': login,
            'group_ids': [(6, 0, [self.env.ref('base.group_user').id]
                           + [self.env.ref(group).id for group in groups])]})

    def _arch(self, model, user, view_type='form'):
        views = self.env[model].with_user(user).get_views([(False, view_type)])['views']
        return etree.fromstring(views[view_type]['arch'])

    def _buttons(self, model, user, view_type='form'):
        return {button.get('name') for button in self._arch(model, user, view_type).iter('button')}

    # ---------------------------------------------------------------- buttons by who acts

    def test_only_payroll_runs_the_month(self):
        for user in (self.gm, self.viewer):
            buttons = self._buttons('hr.payslip.run', user)
            self.assertNotIn('action_retail_generate', buttons)
            self.assertNotIn('action_retail_confirm_all', buttons)
        buttons = self._buttons('hr.payslip.run', self.hr)
        self.assertIn('action_retail_generate', buttons)
        self.assertIn('action_retail_confirm_all', buttons)

    def test_only_hr_marks_sick_pay_received(self):
        self.assertNotIn('action_received', self._buttons('retail.sick.refund', self.gm, 'list'))
        self.assertIn('action_received', self._buttons('retail.sick.refund', self.hr, 'list'))

    def test_senior_management_reads_the_payroll_detail_without_recalculating_it(self):
        for user in (self.gm, self.viewer):
            self.assertNotIn('action_refresh', self._buttons('retail.payroll.summary', user))
        self.assertIn('action_refresh', self._buttons('retail.payroll.summary', self.hr))

    def test_violation_buttons_are_for_those_who_record_and_decide(self):
        buttons = self._buttons('retail.violation', self.viewer)
        for name in ('action_submit', 'action_approve', 'action_refuse', 'action_reset_to_draft'):
            self.assertNotIn(name, buttons)
        self.assertIn('action_submit', self._buttons('retail.violation', self.accountant))

    def test_a_directive_is_marked_done_by_hr_or_the_management(self):
        self.assertNotIn('action_done', self._buttons('retail.directive', self.viewer))
        self.assertIn('action_done', self._buttons('retail.directive', self.hr))

    # ---------------------------------------------------------------- menus folded together

    def test_violation_on_the_shift_supervisor_is_a_button_on_the_violations_list(self):
        self.assertFalse(self.env.ref('ar_payroll.menu_shift_violation').active)
        action = self.env.ref('ar_payroll.action_shift_violation_wizard')
        self.assertIn(str(action.id), self._buttons('retail.violation', self.hr, 'list'))
        self.assertNotIn(str(action.id),
                         self._buttons('retail.violation', self.accountant, 'list'))

    def test_the_watch_only_owner_books_no_violation_on_a_supervisor(self):
        watch = self.env.ref('retail_dashboard.group_watch_only', raise_if_not_found=False)
        if not watch:
            self.skipTest("retail_dashboard is not installed")
        owner = self._user('rc_screen_owner', 'ar_hr.group_ceo',
                           'retail_dashboard.group_watch_only')
        wizard = self.env['retail.shift.violation.wizard'].with_user(owner).new(
            {'branch_id': self.branch.id})
        with self.assertRaises(UserError):
            wizard.action_record()

    def test_deductions_awaiting_approval_is_a_filter_not_a_menu(self):
        self.assertFalse(self.env.ref('ar_payroll.menu_salary_charge_to_approve').active)
        menu = self.env.ref('ar_payroll.menu_salary_charge')
        for xmlid in ('ar_hr.group_finance_manager', 'ar_hr.group_operations_manager',
                      'hr.group_hr_user', 'ar_hr.group_ceo'):
            self.assertIn(self.env.ref(xmlid), menu.group_ids)
        action = self.env.ref('ar_payroll.action_salary_charge')
        self.assertIn('to_approve', action.context)
        arch = self._arch('retail.salary.charge', self.hr, 'list')
        self.assertEqual(arch.get('js_class'), 'retail_quick_list')

    def test_the_charge_form_names_the_employee_field(self):
        arch = self._arch('retail.salary.charge', self.accountant)
        labels = [label for label in arch.iter('label') if label.get('for') == 'employee_id']
        self.assertTrue(labels)
        self.assertEqual(labels[0].get('string'), "Employee Name")
