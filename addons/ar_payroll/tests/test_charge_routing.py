"""Who gives the second signature on a deduction or an advance.

From a penalty of more than a day's pay waited for the operations manager (branch
staff) or the General Manager (head office, a branch manager). Since HR approves its
own work:

  * a penalty of any size, on anybody: HR alone, the five-day cap and the written investigation
    still checked
  * an advance above the cap, and an HR officer's own advance: the General Manager as well, and
    never the officer himself
  * the operations manager signs nothing, and reads no entry

Daily wage 6,000 / 30 = 200, so 400 is two days and inside the five-day cap.
"""
import importlib.util
import os
from datetime import date

from odoo.exceptions import UserError
from odoo.tests import tagged

from .test_payroll_end_to_end import PayrollCase


@tagged('post_install', '-at_install')
class TestChargeRouting(PayrollCase):

    def setUp(self):
        super().setUp()
        self.hr = self._user('rc_route_hr', 'hr.group_hr_user')
        self.hr_second = self._user('rc_route_hr2', 'hr.group_hr_user')
        self.gm = self._user('rc_route_gm', 'ar_hr.group_ceo')
        self.ops = self._user('rc_route_ops', 'ar_hr.group_operations_manager')
        self.cashier = self._employee(wage=6000.0)
        self.manager = self._employee(wage=6000.0)
        self.branch.manager_id = self.manager
        self.head_office = self._employee(wage=6000.0)
        self.head_office.department_id = self.env['hr.department'].create(
            {'name': "Routing Head Office"})

    def _user(self, login, *groups):
        return self.env['res.users'].create({
            'name': login, 'login': login,
            'group_ids': [(6, 0, [self.env.ref('base.group_user').id]
                           + [self.env.ref(group).id for group in groups])]})

    def _penalty(self, employee, amount=400.0, user=None):
        user = user or self.hr
        charge = self.Charge.with_user(user).create({
            'employee_id': employee.id, 'charge_type': 'deduction', 'reason_type': 'penalty',
            'reason': "Left the till open.", 'amount': amount, 'date': date(2026, 9, 1),
            'investigation_note': "Investigated and found."})
        charge.with_user(user).action_confirm()
        return charge

    # ---------------------------------------------------------------- penalties over a day

    def test_a_penalty_over_a_day_is_hrs_alone_whoever_it_is_on(self):
        for employee in (self.cashier, self.head_office, self.manager):
            with self.subTest(employee=employee.name):
                charge = self._penalty(employee)
                self.assertFalse(charge.gm_required)
                self.assertFalse(charge.operations_required)
                self.assertEqual(charge.state, 'approved')
                self.assertEqual(charge.approved_hr_by, self.hr)
                self.assertFalse(charge.approved_gm_by or charge.approved_operations_by)

    def test_a_penalty_of_a_day_or_less_is_hrs_alone(self):
        for employee in (self.cashier, self.head_office, self.manager):
            charge = self._penalty(employee, amount=200.0)
            self.assertEqual(charge.state, 'approved')

    def test_a_penalty_submitted_for_hr_is_completed_by_one_hr_signature(self):
        """Recorded by one officer for himself to keep apart: another officer's signature alone
        approves it, with nobody after."""
        charge = self.Charge.create({
            'employee_id': self.cashier.id, 'charge_type': 'deduction', 'reason_type': 'penalty',
            'reason': "Left the till open.", 'amount': 400.0, 'date': date(2026, 9, 1),
            'investigation_note': "Investigated and found."})
        charge.sudo().write({'state': 'to_approve'})

        charge.with_user(self.hr).action_approve_hr()

        self.assertEqual(charge.state, 'approved')

    def test_the_operations_manager_signs_and_reads_no_entry(self):
        penalty = self._penalty(self.cashier)
        shortage = self.Charge.with_user(self.hr).create({
            'employee_id': self.cashier.id, 'charge_type': 'deduction',
            'reason_type': 'cashier_shortage', 'reason': "Till short.", 'amount': 50.0,
            'date': date(2026, 9, 1)})
        seen = self.Charge.with_user(self.ops).search([('id', 'in', (penalty | shortage).ids)])
        self.assertFalse(seen)
        with self.assertRaises(UserError):
            penalty.with_user(self.ops).action_approve_operations()

    # ---------------------------------------------------------------- an HR officer's own

    def test_an_hr_officers_own_advance_goes_to_the_general_manager(self):
        """Within the cap (20% of 6,000 is 1,200), and still not HR's alone."""
        officer = self._employee(wage=6000.0)
        officer.user_id = self.hr
        advance = self.Charge.with_user(self.hr).create({
            'employee_id': officer.id, 'charge_type': 'advance', 'reason_type': 'advance',
            'reason': "School fees.", 'amount': 500.0, 'date': date(2026, 9, 1)})
        advance.with_user(self.hr).action_confirm()
        self.assertEqual(advance.state, 'to_approve')
        self.assertFalse(advance.approved_hr_by, "nobody signs for his own advance")
        self.assertTrue(advance.gm_required)

        with self.assertRaises(UserError):
            advance.with_user(self.hr).action_approve_hr()
        tasks = self.env['retail.task.board'].with_user(self.hr)._retail_tasks()
        own = [t for t in tasks if t and t['key'] == 'charges_hr']
        self.assertFalse(own and own[0]['count'], "his own advance is not in his queue")

        advance.with_user(self.hr_second).action_approve_hr()
        self.assertEqual(advance.state, 'to_approve')
        advance.with_user(self.gm).action_approve_gm()
        self.assertEqual(advance.state, 'approved')

    def test_an_hr_officers_own_penalty_is_another_officers(self):
        officer = self._employee(wage=6000.0)
        officer.user_id = self.hr
        charge = self._penalty(officer)
        self.assertEqual(charge.state, 'to_approve', "nobody signs his own")
        with self.assertRaises(UserError):
            charge.with_user(self.hr).action_approve_hr()

        charge.with_user(self.hr_second).action_approve_hr()

        self.assertEqual(charge.state, 'approved')

    def test_the_general_managers_own_penalty_is_hrs(self):
        gm_employee = self._employee(wage=6000.0)
        gm_employee.department_id = self.head_office.department_id
        gm_employee.user_id = self.gm
        charge = self._penalty(gm_employee)
        self.assertFalse(charge.gm_required)
        self.assertEqual(charge.state, 'approved')

    # ---------------------------------------------------------------- the operations manager's reach

    def test_the_operations_manager_cannot_refuse_or_reopen_a_charge(self):
        charge = self._penalty(self.cashier)
        self.assertEqual(charge.state, 'approved')
        with self.assertRaises(UserError):
            charge.with_user(self.ops).action_refuse()
        with self.assertRaises(UserError):
            charge.with_user(self.ops).action_reset_to_draft()
        self.assertEqual(charge.state, 'approved')

    def test_the_upgrade_routes_open_charges_again(self):
        """What the 19.0.1.35.0 migration does, by the rules of the code it runs under: a heavy
        branch penalty stored as the General Manager's is routed again, now to nobody but HR."""
        charge = self.Charge.with_user(self.hr).create({
            'employee_id': self.cashier.id, 'charge_type': 'deduction', 'reason_type': 'penalty',
            'reason': "Left the till open.", 'amount': 400.0, 'date': date(2026, 9, 1),
            'investigation_note': "Investigated and found."})
        self.env.flush_all()
        self.env.cr.execute("UPDATE retail_salary_charge SET gm_required = TRUE WHERE id = %s",
                            (charge.id,))
        charge.invalidate_recordset(['gm_required'])
        self.assertTrue(charge.gm_required)
        path = os.path.join(os.path.dirname(__file__), os.pardir, 'migrations', '19.0.1.35.0',
                            'post-reroute_pending_charges.py')
        spec = importlib.util.spec_from_file_location('reroute_pending_charges', path)
        migration = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(migration)
        migration.migrate(self.env.cr, '19.0.1.34.0')
        charge.invalidate_recordset(['gm_required', 'operations_required'])
        self.assertFalse(charge.gm_required)
        self.assertFalse(charge.operations_required)
        charge.with_user(self.hr).action_confirm()
        self.assertEqual(charge.state, 'approved')
