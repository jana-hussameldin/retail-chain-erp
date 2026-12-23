"""A penalty recorded in days: the General Manager decides some penalties as a number of days, HR records them, and the
amount is those days at the daily wage -- so the five-day cap and the written investigation above a
day read it as they read any other penalty.

Daily wage 9,000 / 30 = 300, so the five-day cap is 1,500 a month.
"""
from datetime import date

from unittest.mock import patch

from lxml import etree

from odoo.exceptions import AccessError, UserError, ValidationError
from odoo.models import BaseModel
from odoo.tests import tagged

from .test_payroll_end_to_end import PayrollCase

DAY = date(2026, 9, 10)


@tagged('post_install', '-at_install')
class TestPenaltyDays(PayrollCase):

    def setUp(self):
        super().setUp()
        self.employee = self._employee(wage=9000.0)
        self.hr = self._user('hr.group_hr_user', 'rc_days_hr')
        self.ops = self._user('ar_hr.group_operations_manager', 'rc_days_ops')
        self.accountant = self._user('ar_payroll.group_branch_accountant', 'rc_days_acct')
        self._employee(wage=3000.0).user_id = self.accountant

    def _user(self, xmlid, login):
        return self.env['res.users'].create({
            'name': login, 'login': login,
            'group_ids': [(6, 0, [self.env.ref('base.group_user').id, self.env.ref(xmlid).id])]})

    def _penalty(self, days, employee=None, **values):
        """Recorded by HR in days, with nothing typed in the amount."""
        return self.Charge.with_user(self.hr).create(dict({
            'employee_id': (employee or self.employee).id, 'charge_type': 'deduction',
            'reason_type': 'penalty', 'reason': "Decided by the General Manager.",
            'penalty_days': days, 'date': DAY}, **values))

    def _approve(self, charge):
        """Confirmed by HR, whose signature alone a penalty of any size needs since HR approves
        its own work: nobody after it, whoever the penalty is on."""
        charge.with_user(self.hr).action_confirm()
        self.assertFalse(charge.sudo().gm_required, "the General Manager keeps advances only")
        self.assertFalse(charge.sudo().operations_required)
        return charge

    # ---------------------------------------------------------------- days into money

    def test_the_days_are_priced_at_the_daily_wage(self):
        charge = self._penalty(2.0)
        self.assertEqual(charge.amount, 600.0)
        self.assertEqual(charge.penalty_days_summary, "2 day(s) × 300.00 = 600.00")
        self.assertTrue(charge.amount_from_days)

    def test_halves_and_quarters_of_a_day(self):
        for days, amount in ((0.5, 150.0), (0.25, 75.0), (1.75, 525.0)):
            with self.subTest(days=days):
                self.assertEqual(self._penalty(days).amount, amount)

    def test_a_daily_wage_that_does_not_divide_evenly(self):
        """7,000 / 30 is 233.3333: rounded once, on the amount, as a violation's is -- and the
        rate is shown as it is, or 3 x 233.33 would not make the 700.00 beside it."""
        employee = self._employee(wage=7000.0)
        self.assertEqual(self._penalty(0.25, employee).amount, 58.33)
        charge = self._penalty(3.0, employee)
        self.assertEqual(charge.amount, 700.0)
        self.assertEqual(charge.penalty_days_summary, "3 day(s) × 233.3333 = 700.00")

    def test_without_days_the_amount_is_typed_as_before(self):
        charge = self._penalty(0.0, amount=450.0)
        self.assertEqual(charge.amount, 450.0)
        self.assertFalse(charge.wage_derived)
        self.assertFalse(charge.penalty_days_summary)

    def test_days_are_counted_in_quarters_and_never_below_zero(self):
        for days in (1.3, 0.1, -1.0):
            with self.subTest(days=days), self.assertRaises(ValidationError):
                self._penalty(days)
        self.assertEqual(self._penalty(5.0).amount, 1500.0)

    def test_an_employee_with_no_wage_is_refused_with_the_reason(self):
        nobody = self._employee(wage=0.0)
        with self.assertRaisesRegex(ValidationError, "no basic wage"):
            self._penalty(2.0, nobody)

    def test_only_a_penalty_is_recorded_in_days(self):
        with self.assertRaises(ValidationError):
            self._penalty(1.0, reason_type='cashier_shortage', amount=300.0)
        charge = self._penalty(2.0)
        # Its amount is the daily wage twice over, and it goes with the days: the change of
        # reason comes with the new entry's own amount.
        with self.assertRaises(UserError) as caught:
            charge.with_user(self.hr).write({'reason_type': 'damaged_goods'})
        self.assertIn("type its amount", str(caught.exception))
        self.assertEqual((charge.penalty_days, charge.amount), (2.0, 600.0))
        charge.with_user(self.hr).write({'reason_type': 'damaged_goods', 'amount': 250.0})
        self.assertFalse(charge.penalty_days, "no longer a penalty, so no longer in days")
        self.assertEqual(charge.amount, 250.0)
        self.assertFalse(charge.wage_derived)

    def test_the_form_clears_the_amount_with_the_days(self):
        """Changed off a penalty on the form, the amount priced from the days goes too, and HR
        types the new one: left at 600, it would be saved as a figure the branch reads."""
        charge = self._penalty(2.0)
        spec = {'amount': {}, 'penalty_days': {}, 'amount_from_days': {}}
        changed = charge.with_user(self.hr).onchange(
            {'reason_type': 'damaged_goods'}, ['reason_type'], spec)['value']
        self.assertEqual(changed['penalty_days'], 0.0)
        self.assertEqual(changed['amount'], 0.0)
        self.assertFalse(changed['amount_from_days'])
        # Changing anything else leaves the price alone.
        same = charge.with_user(self.hr).onchange(
            {'reason': "Decided again."}, ['reason'], spec)['value']
        self.assertNotIn('amount', same)

    def test_a_duplicate_keeps_its_days_and_stays_out_of_the_branchs_sight(self):
        charge = self._penalty(2.0)
        copy = charge.with_user(self.hr).copy()
        self.assertEqual((copy.penalty_days, copy.amount), (2.0, 600.0))
        self.assertTrue(copy.wage_derived)
        self.assertFalse(self.Charge.with_user(self.accountant).search([('id', '=', copy.id)]))

    # ---------------------------------------------------------------- the law reads it as before

    def test_a_penalty_in_days_is_hrs_alone_with_the_cap_and_the_investigation_still_read(self):
        """The two pull requests together: the days price the amount, HR signs it alone, and the
        five-day cap and the written investigation read the priced amount at that signature."""
        manager = self._employee(wage=9000.0)
        self.branch.manager_id = manager
        for employee in (self.employee, manager):
            with self.subTest(employee=employee.name):
                charge = self._approve(self._penalty(
                    4.0, employee, investigation_note="Heard the employee."))
                self.assertEqual((charge.state, charge.amount), ('approved', 1200.0))
                self.assertEqual(charge.approved_hr_by, self.hr)
                over = self._penalty(1.25, employee, investigation_note="Heard again.")
                self.assertTrue(over.disciplinary_above_cap)
                with self.assertRaises(UserError):
                    over.with_user(self.hr).action_confirm()
        unheard = self._penalty(2.0, self._employee(wage=9000.0))
        with self.assertRaises(UserError):
            unheard.with_user(self.hr).action_confirm()
        self.assertEqual(unheard.state, 'draft')

    def test_a_three_day_penalty_with_its_investigation_is_approved(self):
        charge = self._penalty(3.0, investigation_note="Heard the employee on 2026-09-09.")
        self.assertTrue(charge.investigation_required)
        self._approve(charge)
        self.assertEqual(charge.state, 'approved')
        self.assertEqual(charge.amount, 900.0)

    def test_a_six_day_penalty_is_refused(self):
        with self.assertRaisesRegex(ValidationError, "five days"):
            self._penalty(6.0, investigation_note="Heard the employee.")

    def test_over_a_day_still_needs_the_written_investigation(self):
        charge = self._penalty(1.5)
        self.assertTrue(charge.investigation_required)
        with self.assertRaises(UserError):
            charge.with_user(self.hr).action_confirm()
        self.assertEqual(charge.state, 'draft')

        one_day = self._penalty(1.0)
        self.assertFalse(one_day.investigation_required)
        one_day.with_user(self.hr).action_confirm()
        self.assertEqual(one_day.state, 'approved', "a day or less is HR's alone")

    def test_the_monthly_cap_counts_penalties_in_days(self):
        self._approve(self._penalty(3.0, investigation_note="Heard the employee."))
        second = self._penalty(3.0, investigation_note="Heard the employee again.")
        self.assertTrue(second.disciplinary_above_cap)
        with self.assertRaises(UserError):
            second.with_user(self.hr).action_confirm()
        self.assertEqual(second.state, 'draft')

        last = self._approve(self._penalty(2.0, investigation_note="Heard the employee once more."))
        self.assertEqual(last.state, 'approved', "two more days make five, and five fit")

    # ---------------------------------------------------------------- what the amount follows

    def test_a_draft_is_priced_at_the_wage_it_is_confirmed_at(self):
        charge = self._penalty(2.0, investigation_note="Heard the employee.")
        self.employee.version_id.sudo().wage = 12000.0
        self._approve(charge)
        self.assertEqual(charge.state, 'approved')
        self.assertEqual(charge.amount, 800.0)

    def test_a_submitted_penalty_keeps_the_amount_it_was_signed_for(self):
        charge = self._penalty(2.0, investigation_note="Heard the employee.")
        charge.with_user(self.hr).action_confirm()
        self.assertNotEqual(charge.state, 'draft')

        self.employee.version_id.sudo().wage = 12000.0
        # What every later signature runs first: the caps read again at today's wage.
        charge._retail_refresh_caps()
        self.assertEqual(charge.amount, 600.0)
        self.assertEqual(charge.penalty_days_summary, "2 day(s) × 300.00 = 600.00")
        with self.assertRaises(UserError):
            charge.with_user(self.hr).write({'penalty_days': 1.0})

    # ---------------------------------------------------------------- the branch never reads it

    def test_the_branch_reads_neither_the_days_nor_the_entry(self):
        """The amount over the days is the daily wage, as on a violation's deduction."""
        charge = self._penalty(2.0)
        self.assertTrue(charge.wage_derived)
        self.assertNotIn('600.00', charge.name, "the name carries no amount")
        self.assertFalse(self.Charge.with_user(self.accountant).search([('id', '=', charge.id)]))

        arch = self.Charge.with_user(self.accountant).get_views(
            [(False, 'form')])['views']['form']['arch']
        names = {node.get('name') for node in etree.fromstring(arch).iter('field')}
        self.assertIn('amount', names)
        self.assertNotIn('penalty_days', names)
        self.assertNotIn('penalty_days_summary', names)
        with self.assertRaises(AccessError):
            self.Charge.with_user(self.accountant).create({
                'employee_id': self.employee.id, 'charge_type': 'deduction',
                'reason_type': 'penalty', 'reason': "Late.", 'penalty_days': 1.0,
                'date': DAY})

    def test_the_branch_cannot_price_days_through_the_form(self):
        """The form asks the server for the amount whenever the employee or the date changes, as
        the branch too: days slipped into its own draft and the amount read back would be the
        daily wage."""
        values = {'employee_id': self.employee.id, 'charge_type': 'deduction',
                  'reason_type': 'penalty', 'date': str(DAY), 'state': 'draft',
                  'amount': 0.0, 'penalty_days': 1.0}
        spec = {'amount': {}, 'amount_from_days': {}}
        Branch = self.Charge.with_user(self.accountant)

        with self.assertRaises(AccessError):
            Branch.onchange(dict(values), ['penalty_days'], spec)
        branch = Branch.onchange(dict(values), ['date'], spec)
        self.assertNotIn('amount', branch['value'])

        hr = self.Charge.with_user(self.hr).onchange(dict(values), ['date'], spec)
        self.assertEqual(hr['value']['amount'], 300.0)

    def test_the_branch_still_duplicates_its_own_entries(self):
        own = self.Charge.with_user(self.accountant).create({
            'employee_id': self.employee.id, 'charge_type': 'deduction',
            'reason_type': 'penalty', 'reason': "Late.", 'amount': 120.0, 'date': DAY})
        copy = own.copy()
        self.assertEqual(copy.amount, 120.0)
        self.assertFalse(copy.wage_derived)

    # ---------------------------------------------------------------- the build production runs

    @staticmethod
    def _production_precompute(self, vals_list):
        """BaseModel._add_precomputed_values as the Odoo build production runs it: every precomputed field read as the user creating the record, whatever its
        compute_sudo. Later builds read it as superuser when compute_sudo is set."""
        precomputable = {fname: field for fname, field in self._fields.items()
                         if field.precompute}
        if not precomputable:
            return
        todo = [vals for vals in vals_list
                if any(fname not in vals for fname in precomputable)]
        if not todo:
            return
        records = self.browse().concat(*(self.new(vals) for vals in todo))
        for record, vals in zip(records, todo):
            vals['__precomputed__'] = precomputed = set()
            for fname, field in precomputable.items():
                if fname not in vals:
                    vals[fname] = field.convert_to_write(record[fname], self)
                    precomputed.add(field)

    def test_the_branch_records_a_deduction_on_the_build_production_runs(self):
        """Staging, every deduction or advance a branch accountant created was
        refused, the days it may not read being precomputed as the accountant."""
        with patch.object(BaseModel, '_add_precomputed_values', self._production_precompute):
            for kind, reason in (('deduction', 'cashier_shortage'), ('advance', 'advance')):
                with self.subTest(kind=kind):
                    charge = self.Charge.with_user(self.accountant).create({
                        'employee_id': self.employee.id, 'charge_type': kind,
                        'reason_type': reason, 'reason': "Recorded by the branch.",
                        'amount': 120.0, 'date': DAY})
                    self.assertEqual(charge.amount, 120.0)
                    self.assertFalse(charge.sudo().penalty_days)
            priced = self._penalty(2.0)
            self.assertEqual(priced.amount, 600.0, "HR's days still price the amount")
