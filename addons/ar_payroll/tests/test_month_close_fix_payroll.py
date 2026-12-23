"""Deductions, advances and violations on «حلّ مشاكل قفل الشهر».

Amber: the month closes over them, its payslips do not. The row signs the
step the person looking holds, through the entry's own button for it.
"""
from datetime import date
from itertools import count

from odoo.exceptions import UserError
from odoo.tests import TransactionCase, tagged

_SERIAL = count(1)


@tagged('post_install', '-at_install')
class TestMonthCloseFixPayroll(TransactionCase):

    def setUp(self):
        super().setUp()
        root = self.env.ref('ar_hr.branches_department')
        self.branch = self.env['hr.department'].create({'name': "Fix Pay Branch",
                                                        'parent_id': root.id})
        self.structure = self.env.ref('ar_payroll.structure_retail')
        self.employee = self._employee(wage=10000.0)
        accountant_employee = self._employee()
        self.accountant = self._user_in('ar_payroll.group_branch_accountant', 'fixpay.acc')
        accountant_employee.user_id = self.accountant
        self.hr = self._user_in('hr.group_hr_user', 'fixpay.hr')
        self.gm = self._user_in('ar_hr.group_ceo', 'fixpay.gm')
        self.Fix = self.env['retail.month.close.fix']
        self.close = self.env['retail.attendance.month.close'].sudo().create({
            'date_from': date(2026, 8, 21), 'date_to': date(2026, 9, 20),
            'department_id': self.branch.id})

    def _employee(self, wage=0.0):
        n = next(_SERIAL)
        employee = self.env['hr.employee'].create({
            'name': "Fix Payee %s" % n, 'department_id': self.branch.id,
            'retail_insurance_status': 'uninsured', 'private_phone': '01012345678',
            'identification_id': '29701039%06d' % n,
        })
        if wage:
            employee.sudo().write({'wage': wage, 'contract_date_start': date(2024, 1, 1),
                                   'struct_id': self.structure.id})
        return employee

    def _user_in(self, group, login):
        return self.env['res.users'].create({
            'name': login, 'login': "%s.%s" % (login, next(_SERIAL)),
            'group_ids': [(6, 0, [self.env.ref('base.group_user').id,
                                  self.env.ref(group).id])],
        })

    def _submitted_charge(self, day=date(2026, 9, 10)):
        charge = self.env['retail.salary.charge'].create({
            'employee_id': self.employee.id, 'charge_type': 'deduction',
            'reason_type': 'cashier_shortage', 'reason': "Till short at closing.",
            'amount': 250.0, 'date': day,
        })
        charge.with_user(self.accountant).action_confirm()
        self.assertEqual(charge.state, 'to_approve')
        return charge

    def _submitted_violation(self, kind='left_without_permission'):
        violation = self.env['retail.violation'].create({
            'employee_id': self.employee.id, 'violation_type': kind, 'date': date(2026, 9, 10),
            'description': "Seen by the shift supervisor."})
        violation.with_user(self.hr).action_submit()
        return violation

    def _screen(self, user):
        action = self.close.with_user(user).action_retail_fix()
        return self.Fix.with_user(user).browse(action['res_id'])

    # ------------------------------------------------------------------ amber, not red

    def test_they_hold_the_payslips_and_not_the_close(self):
        self._submitted_charge()
        self._submitted_violation()
        screen = self._screen(self.hr)
        self.assertEqual((screen.charge_count, screen.violation_count), (1, 1))
        self.assertEqual(screen.blocking_count, 0)

    def test_one_left_from_an_earlier_month_is_on_the_screen_too(self):
        """The payroll run holds the payslips for any entry up to the month's end still waiting."""
        charge = self._submitted_charge(date(2026, 7, 10))
        self.assertEqual(self._screen(self.hr).charge_line_ids.charge_id, charge)

    # ------------------------------------------------------------------ deductions and advances

    def test_hr_signs_what_the_branch_submitted(self):
        charge = self._submitted_charge()
        line = self._screen(self.hr).charge_line_ids
        self.assertEqual(line.decide, 'approve')
        self.assertIn("HR", line.holder)

        line.action_fix_line_approve()

        self.assertEqual(charge.state, 'approved')
        self.assertEqual(charge.approved_hr_by, self.hr)
        self.assertEqual(self._screen(self.hr).charge_count, 0)

    def test_nobody_signs_their_own_entry_from_the_screen(self):
        charge = self._submitted_charge()
        self.employee.sudo().user_id = self.hr
        line = self._screen(self.hr).charge_line_ids
        self.assertFalse(line.decide)
        self.assertFalse(line.may_refuse)
        with self.assertRaises(UserError):
            line.wizard_id._retail_fix_run(line, 'approve')
        self.assertEqual(charge.state, 'to_approve')

    def test_refusing_a_charge_needs_its_reason(self):
        charge = self._submitted_charge()
        screen = self._screen(self.hr)
        with self.assertRaises(UserError):
            screen.charge_line_ids.action_fix_line_refuse()

        screen.charge_reason = "Counted again: the till was right"
        screen.charge_line_ids.action_fix_line_refuse()

        self.assertEqual(charge.state, 'refused')
        self.assertEqual(charge.refusal_reason, "Counted again: the till was right")

    # ------------------------------------------------------------------ violations

    def test_hr_approves_a_violation(self):
        violation = self._submitted_violation()
        line = self._screen(self.hr).violation_line_ids
        self.assertEqual(line.decide, 'approve')

        line.action_fix_line_approve()

        self.assertEqual(violation.state, 'approved')

    def test_above_a_days_pay_it_is_hrs_alone(self):
        """It went on to the General Manager; HR's approval decides a violation of
        any size."""
        violation = self._submitted_violation('assault')
        self._screen(self.hr).violation_line_ids.action_fix_line_approve()

        self.assertFalse(violation.gm_state)
        self.assertEqual(violation.state, 'approved')
        self.assertEqual(self._screen(self.hr).violation_count, 0)

    def test_a_violation_still_held_is_hrs_to_decide_here(self):
        """Held for the General Manager before the upgrade, and moved to HR by it."""
        violation = self._submitted_violation('assault')
        violation.sudo().write({'gm_state': 'pending', 'gm_approver': 'hr',
                                'gm_requested_by_id': self.hr.id})

        line = self._screen(self.hr).violation_line_ids
        self.assertEqual(line.decide, 'approve')
        line.action_fix_line_approve()

        self.assertEqual(violation.state, 'approved')
        self.assertEqual(self._screen(self.hr).violation_count, 0)

    def test_refusing_a_violation_needs_its_reason(self):
        violation = self._submitted_violation()
        screen = self._screen(self.hr)
        with self.assertRaises(UserError):
            screen.violation_line_ids.action_fix_line_refuse()

        screen.violation_reason = "He had permission"
        screen.violation_line_ids.action_fix_line_refuse()

        self.assertEqual(violation.state, 'refused')
        self.assertEqual(violation.refusal_reason, "He had permission")
