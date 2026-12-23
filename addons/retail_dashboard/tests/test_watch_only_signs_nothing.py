"""The owner holds the General Manager's group to read what he reads, not to sign as him
; and no context key a client sends passes a General Manager gate. Every gate
is pressed here as the watch-only owner and, where a context key used to open it, as HR with the
key -- and each one refuses or only queues the request. The General Manager himself still signs.

Here rather than in each module because the watch-only group is this module's."""
from datetime import date, datetime
from itertools import count

from odoo.exceptions import AccessError, UserError
from odoo.tests import TransactionCase, new_test_user, tagged

_SERIAL = count(1)
FORGED = {'retail_gm_approving': True}


@tagged('post_install', '-at_install')
class TestWatchOnlySignsNothing(TransactionCase):

    def setUp(self):
        super().setUp()
        self.env.company.root_id.sudo().write({
            'retail_tax_gross_up': False, 'retail_require_closed_month': False})
        self.branch = self.env['hr.department'].create({
            'name': "Watched Gates Branch",
            'parent_id': self.env.ref('ar_hr.branches_department').id})
        self.owner = new_test_user(self.env, login='rc_gates_owner', groups=(
            'base.group_user,ar_hr.group_ceo,retail_dashboard.group_watch_only'))
        self.gm = new_test_user(self.env, login='rc_gates_gm',
                                groups='base.group_user,ar_hr.group_ceo')
        self.hr = new_test_user(self.env, login='rc_gates_hr',
                                groups='base.group_user,hr.group_hr_user')
        self.calendar = self.env['resource.calendar'].create({
            'name': "Gates Week",
            'attendance_ids': [(5, 0, 0)] + [
                (0, 0, {'name': "Day %s" % dow, 'dayofweek': str(dow),
                        'hour_from': 9.0, 'hour_to': 18.0})
                for dow in (5, 6, 0, 1, 2, 3)],
        })

    def _employee(self, wage=5200.0):
        n = next(_SERIAL)
        employee = self.env['hr.employee'].create({
            'name': "Gate Person %s" % n, 'private_phone': '01012345678',
            'identification_id': '29701019%06d' % n, 'department_id': self.branch.id,
            'resource_calendar_id': self.calendar.id,
            'retail_insurance_status': 'uninsured', 'hire_date': date(2024, 1, 1)})
        employee.version_id.sudo().write({
            'wage': wage, 'contract_date_start': date(2024, 1, 1),
            'contract_type_id': self.env.ref('hr.contract_type_permanent').id,
            'resource_calendar_id': self.calendar.id})
        return employee

    def test_the_owner_is_not_the_general_manager(self):
        self.assertFalse(self.owner._retail_is_gm_approver())
        self.assertTrue(self.gm._retail_is_gm_approver())

    def test_the_owner_does_not_decide_hrs_work_either(self):
        """HR approves its own work; the owner, who holds groups to read, does
        not -- not even with HR's own group."""
        self.assertTrue(self.hr._retail_decides_hr_work())
        self.assertFalse(self.owner._retail_decides_hr_work())
        watcher = new_test_user(self.env, login='rc_gates_hr_watch', groups=(
            'base.group_user,hr.group_hr_user,retail_dashboard.group_watch_only'))
        self.assertFalse(watcher._retail_decides_hr_work())

    # ------------------------------------------------------------------ payslips

    def test_payslips_waiting_are_approved_by_hr_never_by_the_owner(self):
        """Somebody holding HR's group only to watch sends a payslip for approval rather than
        confirming it; a context key does not confirm it, and the owner decides nothing."""
        officer = new_test_user(self.env, login='rc_gates_payroll', groups=(
            'base.group_user,hr.group_hr_user,retail_dashboard.group_watch_only'))
        payslip = self.env['hr.payslip'].create({
            'employee_id': self._employee().id,
            'date_from': date(2026, 8, 21), 'date_to': date(2026, 9, 20)})

        payslip.with_user(officer).with_context(**FORGED).action_payslip_done()
        self.assertNotEqual(payslip.state, 'done', "a context key is not HR")
        self.assertEqual(payslip.retail_gm_state, 'pending')

        with self.assertRaises(UserError):
            payslip.with_user(self.owner).action_retail_gm_approve()
        with self.assertRaises(UserError):
            payslip.with_user(self.owner).action_retail_gm_refuse()
        with self.assertRaises(UserError):
            self.env['retail.gm.refuse.wizard'].with_user(self.owner)._open_for(payslip)
        # His Confirm is no approver's either: it is refused (he writes no payslip) or only sends.
        try:
            with self.env.cr.savepoint():
                payslip.with_user(self.owner).action_payslip_done()
        except (AccessError, UserError):
            pass
        self.assertNotEqual(payslip.state, 'done')

        payslip.with_user(self.hr).action_retail_gm_approve()
        self.assertEqual(payslip.state, 'done')

    # ------------------------------------------------------------------ the month close

    def test_the_month_is_closed_and_reopened_by_the_general_manager_alone(self):
        close = self.env['retail.attendance.month.close'].sudo().create({
            'date_from': date(2025, 1, 21), 'date_to': date(2025, 2, 20),
            'department_id': self.branch.id})

        with self.assertRaises(UserError):
            close.with_user(self.owner).action_close()
        close.with_user(self.hr).with_context(**FORGED).action_close()
        self.assertEqual(close.state, 'to_approve', "a context key does not close it")

        with self.assertRaises(UserError):
            close.with_user(self.owner).action_retail_gm_approve()
        with self.assertRaises(UserError):
            close.with_user(self.owner)._retail_gm_refuse("No.")
        self.assertEqual(close.state, 'to_approve')

        close.with_user(self.gm).action_retail_gm_approve()
        self.assertEqual(close.state, 'closed')
        with self.assertRaises(UserError):
            close.with_user(self.owner).action_reopen()
        self.assertEqual(close.state, 'closed')

    # ------------------------------------------------------------------ expenses

    def test_the_owner_gives_no_general_manager_signature_on_spending(self):
        self.assertTrue(self.owner.has_group('ar_expense_approval.group_expense_approver_gm'),
                        "the CEO group implies it: this is what made him sign")
        request = self.env['retail.expense.approval'].sudo()._retail_raise_request(
            expense_type='payroll', description="Gates payroll",
            period_from=date(2026, 8, 1), period_to=date(2026, 8, 31), total_amount=1000.0,
            source_model='retail.test.origin', source_id=1, requested_by=self.hr)

        with self.assertRaises(UserError):
            request.with_user(self.owner).action_approve()
        with self.assertRaises(UserError):
            request.with_user(self.owner).action_refuse()
        self.assertFalse(request.approved_gm_by)

        request.with_user(self.gm).action_approve()
        self.assertEqual(request.approved_gm_by, self.gm)

    # ------------------------------------------------------------------ salary charges

    def test_an_advance_above_the_cap_is_signed_by_the_general_manager_alone(self):
        employee = self._employee(wage=10000.0)
        employee.sudo().write({'struct_id': self.env.ref('ar_payroll.structure_retail').id})
        charge = self.env['retail.salary.charge'].create({
            'employee_id': employee.id, 'charge_type': 'advance', 'reason_type': 'advance',
            'reason': "Emergency.", 'amount': 5000.0, 'date': date(2026, 8, 10)})
        self.assertTrue(charge.above_cap)
        charge.with_user(self.hr).action_confirm()
        self.assertEqual(charge.state, 'to_approve')

        with self.assertRaises(UserError):
            charge.with_user(self.owner).action_approve_gm()
        charge.write({'refusal_reason': "No."})
        with self.assertRaises(UserError):
            charge.with_user(self.owner).action_refuse()
        self.assertEqual(charge.state, 'to_approve')

        charge.with_user(self.gm).action_approve_gm()
        self.assertEqual(charge.state, 'approved')

    # ------------------------------------------------------------------ what HR changed by hand

    def test_what_was_changed_by_hand_is_never_the_owners_to_confirm(self):
        employee = self._employee()
        request = self.env['retail.manual.attendance.request'].sudo().create({
            'employee_id': employee.id, 'shift_day': date(2026, 9, 1),
            'check_in': datetime(2026, 9, 1, 7, 0), 'check_out': datetime(2026, 9, 1, 15, 0),
            'note': "The terminal was down.", 'requested_by_id': self.hr.id})
        with self.assertRaises(UserError):
            request.with_user(self.owner).action_confirm()
        with self.assertRaises(UserError):
            request.with_user(self.owner).action_refuse()
        self.assertEqual(request.state, 'pending')

        day = self.env['retail.attendance.day'].create({
            'employee_id': employee.id, 'date': date(2026, 8, 25), 'state': 'deduction',
            'deduction_days': 0.5})
        waiver = self.env['retail.deduction.waiver'].with_user(self.hr).create(
            {'day_id': day.id, 'reason': "The terminal was down."})
        # The waiver applies from the moment HR makes it, so the refusal is the gate on it now --
        # and refusing is still his alone.
        self.assertEqual(waiver.state, 'confirmed')
        with self.assertRaises(UserError):
            waiver.with_user(self.owner).action_refuse()
        self.assertEqual(waiver.state, 'confirmed')

        action = waiver.with_user(self.gm).action_refuse()
        self.env['retail.gm.refuse.wizard'].with_user(self.gm).browse(
            action['res_id']).action_refuse()
        self.assertEqual(waiver.state, 'refused')

    # ------------------------------------------------------------------ the wage

    def test_a_wage_change_waits_however_it_is_written(self):
        """HR changes a wage at once; somebody holding HR's group only to watch
        still has his held, whatever context he sends, and the owner approves none of it."""
        version = self._employee(wage=5200.0).sudo().version_id
        Change = self.env['retail.wage.change'].sudo()
        watcher = new_test_user(self.env, login='rc_gates_wage_watch', groups=(
            'base.group_user,hr.group_hr_user,retail_dashboard.group_watch_only'))

        version.with_user(watcher).with_context(**FORGED).write({'wage': 6000.0})
        self.assertEqual(version.wage, 5200.0, "a context key is not HR's decision")
        self.assertEqual(Change.search_count([('version_id', '=', version.id),
                                              ('gm_state', '=', 'pending')]), 1)
        try:
            with self.env.cr.savepoint():
                version.with_user(self.owner).write({'wage': 7000.0})
        except (AccessError, UserError):
            pass
        self.assertEqual(version.wage, 5200.0, "the owner's write does not skip the approval")

        change = Change.search([('version_id', '=', version.id), ('new_wage', '=', 6000.0)])
        with self.assertRaises(UserError):
            change.with_user(self.owner).action_retail_gm_approve()
        change.with_user(self.hr).action_retail_gm_approve()
        self.assertEqual(version.wage, 6000.0)

    # ------------------------------------------------------------------ "is HR" by context

    def test_a_context_key_does_not_make_anybody_hr(self):
        for model in ('retail.violation', 'retail.staffing.request'):
            self.assertFalse(
                self.env[model].with_user(self.owner).with_context(**FORGED)._is_hr(), model)
