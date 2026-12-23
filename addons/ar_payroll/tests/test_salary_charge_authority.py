"""Deductions and advances: who may move them, what the signatures cover, and what a branch reads
.

Daily wage 6,000 / 30 = 200, so one day's pay is 200 and the five-day penalty cap is 1,000.
"""
from datetime import date

from odoo.exceptions import AccessError, UserError
from odoo.tests import tagged

from .test_payroll_end_to_end import PayrollCase

WAGE_FLAGS = ('above_cap', 'installment_above_legal_share', 'disciplinary_above_cap',
              'investigation_required', 'gm_required', 'operations_required')


@tagged('post_install', '-at_install')
class TestSalaryChargeAuthority(PayrollCase):

    def setUp(self):
        super().setUp()
        self.employee = self._employee(wage=6000.0)
        self.hr = self._user('hr.group_hr_user', 'rc_auth_hr')
        self.hr_second = self._user('hr.group_hr_user', 'rc_auth_hr2')
        self.gm = self._user('ar_hr.group_ceo', 'rc_auth_gm')
        self.ops = self._user('ar_hr.group_operations_manager', 'rc_auth_ops')
        self.accountant = self._user('ar_payroll.group_branch_accountant', 'rc_auth_acct')
        self._employee(wage=3000.0).user_id = self.accountant
        self.second_accountant = self._user('ar_payroll.group_branch_accountant', 'rc_auth_acct2')
        second_employee = self._employee(wage=3000.0)
        second_employee.user_id = self.second_accountant
        self.second_employee = second_employee

    def _user(self, xmlid, login, *more):
        groups = [self.env.ref('base.group_user').id, self.env.ref(xmlid).id]
        groups += [self.env.ref(x).id for x in more]
        return self.env['res.users'].create({
            'name': login, 'login': login, 'group_ids': [(6, 0, groups)]})

    def _record(self, user, **values):
        return self.Charge.with_user(user).create(dict({
            'employee_id': self.employee.id, 'charge_type': 'deduction',
            'reason_type': 'cashier_shortage', 'reason': "Till short.", 'amount': 100.0,
            'date': date(2026, 9, 1)}, **values))

    def _penalty(self, user, amount):
        return self._record(user, reason_type='penalty', amount=amount,
                            investigation_note="Investigated and found.")

    # ---------------------------------------------------------------- no context key opens it

    def test_the_old_transition_key_approves_nothing(self):
        """retail_charge_transition was the guard on state and signatures, and any client
        sets any context it likes."""
        key = {'retail_charge_transition': True}
        for user in (self.accountant, self.second_accountant, self.hr):
            charge = self._record(user)
            with self.assertRaises(UserError):
                charge.with_user(user).with_context(**key).write({
                    'state': 'approved', 'approved_hr_by': self.hr_second.id,
                    'approved_gm_by': self.gm.id})
            self.assertEqual(charge.state, 'draft')
            self.assertFalse(charge.approved_hr_by)

    def test_a_default_in_the_context_does_not_create_an_approved_entry(self):
        charge = self.Charge.with_user(self.accountant).with_context(
            default_state='approved', default_approved_hr_by=self.hr.id).create({
                'employee_id': self.employee.id, 'charge_type': 'deduction',
                'reason_type': 'cashier_shortage', 'reason': "Till short.",
                'amount': 100.0, 'date': date(2026, 9, 1)})
        self.assertEqual(charge.state, 'draft')
        self.assertFalse(charge.approved_hr_by)

    def test_the_buttons_still_move_it_and_name_who_pressed(self):
        charge = self._record(self.accountant)
        charge.with_user(self.accountant).action_confirm()
        self.assertEqual(charge.state, 'to_approve')
        charge.with_user(self.hr).action_approve_hr()
        self.assertEqual(charge.state, 'approved')
        self.assertEqual(charge.approved_hr_by, self.hr)

    # ---------------------------------------------------------------- the signatures cover the figure

    def test_an_approved_advance_cannot_be_raised_after_the_gm_signed(self):
        advance = self._record(self.accountant, charge_type='advance', reason_type='advance',
                               amount=3000.0, installment_count=10)
        advance.with_user(self.accountant).action_confirm()
        advance.with_user(self.hr).action_approve_hr()
        advance.with_user(self.gm).action_approve_gm()
        self.assertEqual(advance.state, 'approved')

        for user in (self.hr, self.gm):
            with self.assertRaises(UserError):
                advance.with_user(user).write({'amount': 15000.0})
            with self.assertRaises(UserError):
                advance.with_user(user).write({'employee_id': self.accountant.employee_id.id})
        self.assertEqual(advance.amount, 3000.0)

        advance.with_user(self.hr).action_reset_to_draft()
        advance.with_user(self.hr).write({'amount': 2500.0})
        self.assertFalse(advance.approved_gm_by, "a new figure is a new submission")

    def test_an_entry_with_hr_cannot_have_its_amount_changed_by_hr(self):
        charge = self._record(self.accountant)
        charge.with_user(self.accountant).action_confirm()
        with self.assertRaises(UserError):
            charge.with_user(self.hr).write({'amount': 900.0})
        charge.with_user(self.hr).write({'refusal_reason': "Not this branch's till."})
        charge.with_user(self.hr).action_refuse()
        self.assertEqual(charge.state, 'refused')

    # ---------------------------------------------------------------- a big penalty is HR's

    def test_a_penalty_over_a_day_entered_by_hr_is_hrs_alone(self):
        """Four days' pay waited for the operations manager on a branch employee;
        HR signs a penalty of any size alone."""
        charge = self._penalty(self.hr, 800.0)
        charge.with_user(self.hr).action_confirm()
        self.assertEqual(charge.state, 'approved')
        self.assertEqual(charge.approved_hr_by, self.hr)
        self.assertFalse(charge.operations_required)
        self.assertFalse(charge.gm_required)

        tasks = self.env['retail.task.board'].with_user(self.ops)._retail_tasks()
        ops_task = [t for t in tasks if t and t['key'] == 'charges_operations']
        self.assertFalse(ops_task and ops_task[0]['count'], "nothing waits for him")

    def test_a_penalty_from_the_branch_needs_one_hr_signature(self):
        charge = self._penalty(self.accountant, 800.0)
        charge.with_user(self.accountant).action_confirm()
        self.assertEqual(charge.state, 'to_approve')
        charge.with_user(self.hr).action_approve_hr()
        self.assertEqual(charge.state, 'approved')

    def test_a_penalty_of_a_day_or_less_stays_hrs(self):
        charge = self._penalty(self.hr, 200.0)
        charge.with_user(self.hr).action_confirm()
        self.assertEqual(charge.state, 'approved')
        self.assertFalse(charge.gm_required)

    def test_a_shortage_over_a_day_is_not_a_penalty_and_stays_hrs(self):
        charge = self._record(self.hr, amount=800.0)
        charge.with_user(self.hr).action_confirm()
        self.assertEqual(charge.state, 'approved')

    def test_the_watch_only_owner_does_not_sign_for_the_gm(self):
        watch = self.env.ref('retail_dashboard.group_watch_only', raise_if_not_found=False)
        if not watch:
            self.skipTest("retail_dashboard is not installed")
        owner = self._user('ar_hr.group_ceo', 'rc_auth_owner',
                           'retail_dashboard.group_watch_only')
        # An advance above the cap, which the General Manager still signs: 20% of the branch
        # manager's 3,000 is 600.
        charge = self._record(self.hr, charge_type='advance', reason_type='advance',
                              amount=900.0, employee_id=self.second_employee.id)
        charge.with_user(self.hr).action_confirm()
        self.assertTrue(charge.gm_required)
        with self.assertRaises(UserError):
            charge.with_user(owner).action_approve_gm()
        self.assertFalse(charge.approved_gm_by)
        charge.with_user(self.gm).action_approve_gm()
        self.assertEqual(charge.state, 'approved')

    # ---------------------------------------------------------------- no wage oracle for a branch

    def test_the_branch_reads_no_flag_derived_from_the_wage(self):
        """Each is a yes/no against a share of the wage; typing amounts on an own draft and
        reading one back bisects the wage."""
        advance = self._record(self.accountant, charge_type='advance', reason_type='advance',
                               amount=2000.0)
        for user in (self.accountant, self.second_accountant):
            described = self.Charge.with_user(user).fields_get()
            for name in WAGE_FLAGS:
                self.assertNotIn(name, described)
                with self.assertRaises(AccessError):
                    advance.with_user(user).read([name])
        for name in WAGE_FLAGS:
            self.assertIn(name, self.Charge.with_user(self.hr).fields_get())

    def test_the_branch_form_still_opens_and_confirms(self):
        advance = self._record(self.second_accountant, charge_type='advance', reason_type='advance',
                               amount=2000.0)
        arch = self.Charge.with_user(self.second_accountant).get_views(
            [(False, 'form'), (False, 'list'), (False, 'search')])['views']
        for view in arch.values():
            for name in WAGE_FLAGS:
                self.assertNotIn('name="%s"' % name, view['arch'])
        advance.with_user(self.second_accountant).action_confirm()
        self.assertEqual(advance.state, 'to_approve')

    def _what_the_branch_sees(self, charge, user):
        """Everything the branch reads back after confirming its own draft: the outcome, the
        last chatter line, the signature slots on the printed sheet and the blocked notice."""
        charge.with_user(user).action_confirm()
        charge.invalidate_recordset()
        mine = charge.with_user(user)
        last = mine.message_ids.filtered(lambda m: m.body)[:1]
        report = self.env['retail.salary.charge.report'].with_user(user).new({})
        slots = [label for label, _on in report._pending_line(mine)['signatures']]
        return (mine.state, str(last.body), slots, mine.approval_blocked,
                mine.approval_blocked_reason)

    def test_a_branch_confirm_says_the_same_below_and_above_a_days_pay(self):
        """A refusal, a chatter line or a signature slot that came with an amount over a day's
        pay (200) let the branch bisect the daily rate by confirm, read, reset, retype. Without
        the written investigation, so that its absence is no signal either."""
        for user in (self.accountant, self.second_accountant):
            below = self._record(user, reason_type='penalty', amount=199.0)
            above = self._record(user, reason_type='penalty', amount=201.0)
            self.assertEqual(self._what_the_branch_sees(below, user),
                             self._what_the_branch_sees(above, user))

        # HR, who reads the wage, still meets the rules at its approval.
        with self.assertRaises(UserError) as caught:
            above.with_user(self.hr).action_approve_hr()
        self.assertIn("written investigation", str(caught.exception))
        below.with_user(self.hr).action_approve_hr()
        self.assertEqual(below.state, 'approved')

    def test_a_branch_confirm_says_the_same_below_and_above_the_advance_cap(self):
        """20% of 6,000 is 1,200."""
        below = self._record(self.accountant, charge_type='advance', reason_type='advance',
                             amount=1199.0, installment_count=10)
        seen_below = self._what_the_branch_sees(below, self.accountant)
        below.with_user(self.hr).write({'refusal_reason': "One at a time."})
        below.with_user(self.hr).action_refuse()
        above = self._record(self.accountant, charge_type='advance', reason_type='advance',
                             amount=1201.0, installment_count=10)
        self.assertEqual(seen_below, self._what_the_branch_sees(above, self.accountant))

        above.with_user(self.hr).action_approve_hr()
        self.assertEqual(above.state, 'to_approve', "the General Manager still signs above the cap")
        self.assertIn("General Manager", str(above.message_ids[:1].body))
        hr_slots = self.env['retail.salary.charge.report'].with_user(self.hr).new(
            {})._pending_line(above.with_user(self.hr))['signatures']
        self.assertEqual(len(hr_slots), 2, "HR's sheet still shows the General Manager's slot")

    def test_a_branch_confirm_over_the_five_day_room_is_not_refused_at_the_branch(self):
        spent = self._penalty(self.hr, 800.0)
        spent.with_user(self.hr).action_confirm()
        self.assertEqual(spent.state, 'approved', "HR's signature alone, since 2026-11-18")
        late = self._penalty(self.accountant, 400.0)
        late.with_user(self.accountant).action_confirm()
        self.assertEqual(late.state, 'to_approve')
        with self.assertRaises(UserError):
            late.with_user(self.hr).action_approve_hr()

    # ---------------------------------------------------------------- instalments by branch

    def test_the_accountant_reads_only_their_branchs_instalments(self):
        other_branch = self.env['hr.department'].create({
            'name': "Other Payroll Branch",
            'parent_id': self.env.ref('ar_hr.branches_department').id})
        stranger = self._employee(wage=6000.0)
        stranger.department_id = other_branch
        Repayment = self.env['retail.advance.repayment'].sudo()
        repayments = Repayment
        for employee in (self.employee, stranger):
            advance = self.Charge.sudo().create({
                'employee_id': employee.id, 'charge_type': 'advance', 'reason_type': 'advance',
                'reason': "Advance.", 'amount': 500.0, 'date': date(2026, 9, 1),
                'installment_count': 5, 'state': 'approved'})
            repayments |= Repayment.create({'advance_id': advance.id, 'date': date(2026, 9, 20),
                                            'amount': 100.0})
        own, other = repayments

        seen = self.env['retail.advance.repayment'].with_user(self.accountant).search([])
        self.assertIn(own, seen)
        self.assertNotIn(other, seen)
        seen = self.env['retail.advance.repayment'].with_user(self.hr).search([])
        self.assertIn(other, seen)
