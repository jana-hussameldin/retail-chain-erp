"""Deductions and advances: who can open them, how they move, and caps read as they stand.

Every case here passed a green suite before it was found by pressing buttons as each role, or by
calling the model over RPC the way any logged-in user can. Daily wage 6,000 / 30 = 200, so the
five-day penalty cap is 1,000 a month.
"""
from datetime import date

from lxml import etree

from odoo.exceptions import UserError
from odoo.tests import tagged
from odoo.tools import convert_file

from .test_payroll_end_to_end import PayrollCase


@tagged('post_install', '-at_install')
class TestSalaryChargeGuards(PayrollCase):

    def setUp(self):
        super().setUp()
        self.employee = self._employee(wage=6000.0)
        self.hr = self._user('hr.group_hr_user', 'rc_guard_hr')
        self.hr_second = self._user('hr.group_hr_user', 'rc_guard_hr2')
        self.gm = self._user('ar_hr.group_ceo', 'rc_guard_gm')
        self.finance = self._user('ar_hr.group_finance_manager', 'rc_guard_finance')
        self.accountant = self._user('ar_payroll.group_branch_accountant', 'rc_guard_acct')
        self._employee(wage=3000.0).user_id = self.accountant
        self.second_accountant = self._user('ar_payroll.group_branch_accountant', 'rc_guard_acct2')
        second_employee = self._employee(wage=3000.0)
        second_employee.user_id = self.second_accountant

    def _user(self, xmlid, login):
        return self.env['res.users'].create({
            'name': login, 'login': login,
            'group_ids': [(6, 0, [self.env.ref('base.group_user').id, self.env.ref(xmlid).id])]})

    def _record(self, user, **values):
        return self.Charge.with_user(user).create(dict({
            'employee_id': self.employee.id, 'charge_type': 'deduction',
            'reason_type': 'cashier_shortage', 'reason': "Till short.", 'amount': 100.0,
            'date': date(2026, 9, 1)}, **values))

    # ---------------------------------------------------------------- the form opens (4a)

    def _form_spec(self, node, model):
        spec = {}
        for child in node:
            name = child.get('name')
            if child.tag == 'field' and name in self.env[model]._fields:
                field = self.env[model]._fields[name]
                if field.type in ('one2many', 'many2many'):
                    sub = {}
                    for view in child:
                        if view.tag in ('list', 'form'):
                            sub.update(self._form_spec(view, field.comodel_name))
                    spec[name] = {'fields': sub or {'display_name': {}}}
                elif field.type == 'many2one':
                    spec[name] = {'fields': {'display_name': {}}}
                else:
                    spec[name] = {}
            else:
                spec.update(self._form_spec(child, model))
        return spec

    def _open_form(self, user, record):
        """What the browser does to open the form: the view as the user, then web_read with
        every field the view names."""
        Charge = self.Charge.with_user(user)
        arch = Charge.get_views([(False, 'form')])['views']['form']['arch']
        spec = self._form_spec(etree.fromstring(arch), Charge._name)
        return arch, Charge.browse(record.id).web_read(spec)[0]

    def test_the_accountant_and_the_general_manager_open_an_advance(self):
        """No read access on the repayments, which the form lists, so neither could open ANY
        charge form -- and the General Manager could not sign an advance above the cap."""
        advance = self._record(self.second_accountant, charge_type='advance', reason_type='advance',
                               amount=2000.0)
        advance.with_user(self.second_accountant).action_confirm()

        arch, values = self._open_form(self.second_accountant, advance)
        self.assertNotIn('repayment_ids', values, "a share of the wage, on a branch screen")
        self.assertNotIn('cap_amount', values)

        _arch, values = self._open_form(self.gm, advance)
        self.assertIn('repayment_ids', values)
        advance.with_user(self.hr).action_approve_hr()
        advance.with_user(self.gm).action_approve_gm()
        self.assertEqual(advance.state, 'approved')

    # ---------------------------------------------------------------- the buttons, not RPC (4b)

    def test_a_charge_cannot_be_created_already_approved(self):
        for user in (self.accountant, self.second_accountant):
            with self.assertRaises(UserError):
                self._record(user, state='approved')
            with self.assertRaises(UserError):
                self._record(user, approved_hr_by=self.hr.id)

    def test_an_own_draft_cannot_be_written_straight_to_posted(self):
        charge = self._record(self.accountant)
        with self.assertRaises(UserError):
            charge.with_user(self.accountant).write({'state': 'posted'})
        self.assertEqual(charge.state, 'draft')

    def test_an_approved_entry_cannot_be_written_back_to_draft_by_the_branch(self):
        """...and then raised and re-confirmed on HR's old signature."""
        charge = self._record(self.accountant)
        charge.with_user(self.accountant).action_confirm()
        charge.with_user(self.hr).action_approve_hr()

        with self.assertRaises(UserError):
            charge.with_user(self.accountant).write({'state': 'draft'})
        self.assertEqual(charge.state, 'approved')

    def test_back_to_draft_spends_every_signature(self):
        charge = self._record(self.accountant)
        charge.with_user(self.accountant).action_confirm()
        charge.with_user(self.hr).action_approve_hr()

        charge.with_user(self.gm).action_reset_to_draft()

        self.assertEqual(charge.state, 'draft')
        self.assertFalse(charge.approved_hr_by)
        self.assertFalse(charge.approved_hr_on)

    # ---------------------------------------------------------------- caps read now (4c)

    def test_an_advance_that_went_over_the_cap_after_a_wage_cut_needs_the_gm(self):
        """1,500 on 7,800 is under the 1,560 cap. The wage is cut to 5,000 (cap 1,000) before HR
        approves: HR alone approved it, on the flag stored at submission."""
        self.employee.version_id.sudo().wage = 7800.0
        advance = self._record(self.accountant, charge_type='advance', reason_type='advance',
                               amount=1500.0, installment_count=10)
        advance.with_user(self.accountant).action_confirm()
        self.assertFalse(advance.sudo().above_cap)

        self.employee.version_id.sudo().wage = 5000.0
        advance.with_user(self.hr).action_approve_hr()

        self.assertEqual(advance.state, 'to_approve', "the General Manager's signature is due")
        advance.with_user(self.gm).action_approve_gm()
        self.assertEqual(advance.state, 'approved')

    def _penalty(self, amount):
        return self._record(self.accountant, reason_type='penalty', amount=amount,
                            investigation_note="Investigated with the employee.")

    def test_two_penalties_drafted_together_cannot_both_fit_one_cap(self):
        """Two 800 penalties against a 1,000 cap: each fitted when it was drafted."""
        first, second = self._penalty(800.0), self._penalty(800.0)
        first.with_user(self.accountant).action_confirm()
        second.with_user(self.accountant).action_confirm()
        # Four days' pay each: HR's signature alone approves it.
        first.with_user(self.hr).action_approve_hr()
        self.assertEqual(first.state, 'approved')

        with self.assertRaises(UserError):
            second.with_user(self.hr).action_approve_hr()
        self.assertEqual(second.state, 'to_approve')

    def test_a_branch_role_is_not_told_the_room_and_hr_refuses_over_the_cap(self):
        """The room left is a share of the wage: printed, it gave the wage away in one try, and
        a bare yes/no at the branch's own confirm gave it away in twenty."""
        spent = self._penalty(800.0)
        spent.with_user(self.hr).action_confirm()
        self.assertEqual(spent.state, 'approved', "HR's signature alone, since 2026-11-18")
        late = self._penalty(400.0)

        late.with_user(self.accountant).action_confirm()
        self.assertEqual(late.state, 'to_approve')

        with self.assertRaises(UserError) as caught:
            late.with_user(self.hr).action_approve_hr()
        self.assertIn("five days' wage", str(caught.exception))
        self.assertFalse(late.approved_hr_by)

    # ---------------------------------------------------------------- the last instalment (4d)

    def test_an_advance_that_does_not_divide_ends_on_its_last_instalment(self):
        """HR scenario S20: 1,000 in three from the 21 September cycle -- 333.33, 333.33,
        333.34, and nothing in a fourth month."""
        advance = self.Charge.sudo().create({
            'employee_id': self.employee.id, 'charge_type': 'advance', 'reason_type': 'advance',
            'reason': "Advance.", 'amount': 1000.0, 'date': date(2026, 8, 25),
            'installment_count': 3, 'first_deduction_date': date(2026, 9, 25)})
        advance.state = 'approved'
        taken = []
        for start, end in ((date(2026, 9, 21), date(2026, 10, 20)),
                           (date(2026, 10, 21), date(2026, 11, 20)),
                           (date(2026, 11, 21), date(2026, 12, 20)),
                           (date(2026, 12, 21), date(2027, 1, 20))):
            payslip = self._payslip(self.employee, start, end)
            taken.append(-self._lines(payslip).get('ADV', 0.0))
            payslip.action_payslip_done()

        self.assertEqual(taken, [333.33, 333.33, 333.34, 0.0])
        self.assertTrue(advance.is_settled)

    # ---------------------------------------------------------------- the wage stays hidden (4e)

    def test_no_branch_role_reads_a_figure_derived_from_the_wage(self):
        for user in (self.accountant, self.second_accountant):
            Charge = self.Charge.with_user(user)
            for name in ('cap_amount', 'disciplinary_room_left'):
                self.assertFalse(Charge._has_field_access(Charge._fields[name], 'read'),
                                 "%s reads %s" % (user.login, name))

    def test_the_operations_manager_reads_no_figure_derived_from_the_wage(self):
        """he sees every page but the pay. The room left is five days' wage
        less what was taken, and the cap a fifth of it: either gives the wage back."""
        Charge = self.Charge.with_user(self._user('ar_hr.group_operations_manager', 'rc_ops_wage'))
        for name in ('cap_amount', 'disciplinary_room_left'):
            self.assertFalse(Charge._has_field_access(Charge._fields[name], 'read'),
                             "the operations manager reads %s" % name)

    # ---------------------------------------------------------------- buttons that only refuse (4f)

    def _header_buttons(self, model, user):
        arch = self.env[model].with_user(user).get_views([(False, 'form')])['views']['form']['arch']
        return {button.get('name') for button in etree.fromstring(arch).find('.//header')
                if button.tag == 'button'}

    def test_finance_is_not_offered_buttons_that_refuse_it(self):
        charge_buttons = self._header_buttons('retail.salary.charge', self.finance)
        self.assertFalse({'action_confirm', 'action_reset_to_draft'} & charge_buttons)
        payslip_buttons = self._header_buttons('hr.payslip', self.finance)
        self.assertFalse({'action_payslip_done', 'action_payslip_cancel',
                          'action_retail_compute', 'action_retail_previous_cycle'}
                         & payslip_buttons)
        self.assertIn('action_payslip_done', self._header_buttons('hr.payslip', self.hr))

    def test_the_general_manager_may_reopen_what_the_message_says_they_may(self):
        charge = self._record(self.accountant)
        charge.with_user(self.accountant).action_confirm()
        charge.with_user(self.hr_second).action_approve_hr()

        charge.with_user(self.gm).action_reset_to_draft()

        self.assertEqual(charge.state, 'draft')

    # ---------------------------------------------------------------- the tuned cap survives (4g)

    def test_an_upgrade_leaves_a_tuned_advance_cap_alone(self):
        parameters = self.env['ir.config_parameter'].sudo()
        parameters.set_param('ar_payroll.advance_max_percent', '25')

        convert_file(self.env, 'ar_payroll', 'data/retail_salary_structure.xml', {},
                     mode='update')

        self.assertEqual(parameters.get_param('ar_payroll.advance_max_percent'), '25')
