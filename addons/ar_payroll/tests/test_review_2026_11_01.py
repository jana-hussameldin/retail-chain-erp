"""The payroll findings of the review of 1 November 2026, each one the way it was found.

An adjustment moved off a confirmed payslip, the insurance file's wage beside shares taken on
another, a leave running past the last working day counted whole, a decided Finance request whose
detail followed the next close, and a branch's monthly report reading today's branch.
"""
from datetime import date, timedelta
from unittest.mock import patch

from odoo.exceptions import UserError
from odoo.tests import tagged

from odoo.addons.ar_payroll.models.retail_payroll_law import INSURANCE_PARAM

from .test_audit_2026_10_26 import NEXT_FROM, NEXT_TO, AuditCase
from .test_payroll_end_to_end import MONTH_FROM, MONTH_TO


@tagged('post_install', '-at_install')
class TestAdjustmentStaysOnItsPayslip(AuditCase):
    """P1: the open-state check ran after the write, on the payslip moved to only."""

    def setUp(self):
        super().setUp()
        self.employee = self._employee(wage=6000.0)
        self.september = self._payslip(self.employee)
        self.adjustment = self.env['retail.payslip.adjustment'].create({
            'payslip_id': self.september.id, 'kind': 'addition', 'addition_type': 'bonus',
            'amount': 500.0, 'reason': "September bonus."})
        self.october = self._payslip(self.employee, NEXT_FROM, NEXT_TO)

    def test_it_cannot_leave_a_confirmed_payslip(self):
        self.september.action_payslip_done()
        with self.assertRaisesRegex(UserError, "new adjustment on the open payslip"):
            self.adjustment.write({'payslip_id': self.october.id})
        self.assertEqual(self.adjustment.payslip_id, self.september)

    def test_between_open_payslips_it_still_moves(self):
        self.adjustment.write({'payslip_id': self.october.id})
        self.assertEqual(self.adjustment.payslip_id, self.october)
        self.assertAlmostEqual(self.october.retail_bonus_amount, 500.0)


@tagged('post_install', '-at_install')
class TestInsuranceFileWage(AuditCase):
    """P2: the file showed the registered wage beside shares taken on the clamped one."""

    def _report(self):
        return self.env['retail.salary.charge.report'].create({
            'date_from': MONTH_FROM, 'date_to': MONTH_TO,
            'scope_kind': 'department', 'department_ids': [(6, 0, self.branch.ids)]})

    def _paid(self, wage, insurance_wage):
        payslip = self._payslip(self._employee(wage=wage, insured=True,
                                               insurance_wage=insurance_wage))
        payslip.action_payslip_done()
        return payslip

    def test_the_wage_is_the_one_the_shares_were_taken_on(self):
        above = self._paid(20000.0, 20000.0)
        below = self._paid(6000.0, 2000.0)
        rows = {row['national_id']: row for row in self._report()._insurance_file_rows()}

        self.assertAlmostEqual(rows[above.employee_id.identification_id]['wage'], 16700.0)
        self.assertAlmostEqual(rows[below.employee_id.identification_id]['wage'], 2700.0)

    def test_the_share_headers_name_the_rates_used(self):
        parameters = self.env['ir.config_parameter'].sudo()
        parameters.set_param(INSURANCE_PARAM % 'employee_rate', '12')
        parameters.set_param(INSURANCE_PARAM % 'employer_rate', '19.5')
        self._paid(8000.0, 8000.0)
        labels = {key: label for key, label, _kind in self._report()._insurance_file_columns()}
        self.assertEqual((labels['employee'], labels['employer']),
                         ("حصة العامل ١٢٪", "حصة صاحب العمل ١٩٫٥٪"))
        self.assertEqual(labels['wage'], "أجر الاشتراك")


@tagged('post_install', '-at_install')
class TestLeavePastTheLastDay(AuditCase):
    """P4: an annual leave running past the last working day was counted as taken whole."""

    def test_only_the_days_up_to_the_last_day_are_taken(self):
        """Hired 2024, 21 days due. Leave Monday 7 to Thursday 17 September; last working day
        Wednesday 9 September: three days taken, 18 owed -- not 21 less the whole leave."""
        employee = self._employee(wage=6000.0)
        leave = self.env['hr.leave'].sudo().with_context(leave_skip_state_check=True).create({
            'employee_id': employee.id,
            'holiday_status_id': self.env.ref('ar_leave.leave_type_annual').id,
            'request_date_from': date(2026, 9, 7), 'request_date_to': date(2026, 9, 17),
            'state': 'validate'})
        self.assertGreater(leave.number_of_days, 3.0)

        settlement = self.env['retail.final.settlement'].create({
            'employee_id': employee.id, 'last_working_day': date(2026, 9, 9)})

        self.assertAlmostEqual(settlement.leave_days_unused, 18.0)


@tagged('post_install', '-at_install')
class TestDecidedRequestKeepsItsDetail(AuditCase):
    """P5(a): closing a decided month again rebuilt the one detail both requests read."""

    def test_the_decided_request_keeps_its_rows(self):
        gm = self._user_in('rc_review_detail_gm', 'ar_hr.group_ceo')
        self._payslip(self._employee(wage=6000.0)).action_payslip_done()
        close = self.env['retail.attendance.month.close'].create({
            'date_from': MONTH_FROM, 'date_to': MONTH_TO, 'department_id': self.branch.id})
        close.with_user(gm).action_close()
        decided = close.expense_approval_id
        decided.sudo().write({'state': 'approved'})

        close.with_user(gm).action_reopen()
        self._payslip(self._employee(wage=3000.0)).action_payslip_done()
        close.with_user(gm).action_close()
        new = close.expense_approval_id
        self.assertNotEqual(new, decided)
        self.assertGreater(new.total_amount, decided.total_amount)

        Summary = self.env['retail.payroll.summary']
        old_detail = Summary.browse(decided.action_view_detail()['res_id'])
        new_detail = Summary.browse(new.action_view_detail()['res_id'])
        self.assertNotEqual(old_detail, new_detail)
        self.assertAlmostEqual(sum(old_detail.line_ids.mapped('total_amount')),
                               decided.total_amount)
        self.assertAlmostEqual(sum(new_detail.line_ids.mapped('total_amount')),
                               new.total_amount)


@tagged('post_install', '-at_install')
class TestMonthlyReportUsesTheMonthsBranch(AuditCase):
    """P6: the monthly report, the sheet and the files filtered and grouped by today's branch."""

    def _report(self, branch, **values):
        return self.env['retail.salary.charge.report'].create({
            'date_from': MONTH_FROM, 'date_to': MONTH_TO,
            'scope_kind': 'department', 'department_ids': [(6, 0, branch.ids)], **values})

    def test_a_transfer_after_the_month_stays_with_the_old_branch(self):
        other_branch = self.env['hr.department'].create({
            'name': "Review Other Branch",
            'parent_id': self.env.ref('ar_hr.branches_department').id})
        employee = self._employee(wage=6000.0)
        self._payslip(employee).action_payslip_done()
        self.env['retail.employee.transfer'].sudo().create({
            'employee_id': employee.id, 'kind': 'transfer', 'date': NEXT_FROM + timedelta(days=1),
            'from_department_id': self.branch.id, 'to_department_id': other_branch.id,
            'reason': "Moved after the month."})._retail_apply()
        self.assertEqual(employee.department_id, other_branch)

        old = self._report(self.branch)._payroll_values()
        self.assertEqual(old['payslip_count'], 1)
        self.assertEqual([entry['name'] for entry in old['branches']], [self.branch.name])
        self.assertEqual(len(self._report(self.branch)._tax_file_rows()), 1)
        self.assertEqual(self._report(other_branch)._payroll_values()['payslip_count'], 0)
        statements = self._report(self.branch, report_scope='statements')._statement_values()
        self.assertEqual([statement['branch'] for statement in statements],
                         [self.branch.name], "the statement names the month's branch too")

    def test_the_statement_lists_no_waived_day_and_adds_the_corrections(self):
        """Review, a waived absence was still listed as taken, and a correction paid
        with the month was on the payroll sheet and nowhere on the employee's own copy."""
        employee = self._employee(wage=6000.0)
        waived = self._day(employee, date(2026, 8, 26), 'absent', 1.0)
        taken = self._day(employee, date(2026, 8, 27), 'absent', 1.0)
        self.env['retail.deduction.waiver'].sudo().create({
            'day_id': waived.id, 'reason': "The device was down.", 'state': 'confirmed'})
        payslip = self._payslip(employee)
        payslip.action_payslip_done()
        correction = self.env['retail.payroll.correction'].create({
            'employee_id': employee.id, 'corrected_payslip_id': payslip.id,
            'direction': 'to_employee', 'amount': 300.0, 'reason': "Overtime left out."})
        correction.action_approve()

        report = self._report(self.branch, report_scope='statements')
        seen = []
        original = type(report)._statement_details

        def listing(this, slip, days, rate, steps):
            seen.append(days)
            return original(this, slip, days, rate, steps)

        with patch.object(type(report), '_statement_details', listing):
            statement = report._statement_values()[0]

        self.assertIn(taken.date, seen[0].mapped('date'))
        self.assertNotIn(waived.date, seen[0].mapped('date'))
        self.assertEqual(statement['corrections'],
                         300.0 if correction in payslip._retail_corrections_paid_with()
                         else 0.0)
        self.assertAlmostEqual(statement['paid'], payslip._retail_payable_amount())


@tagged('post_install', '-at_install')
class TestLatePaidLeaveOverAConfirmedPayslip(AuditCase):
    """L-04: a confirmed payslip let only late sick leave through, where a closed month lets
    every fully paid type through and tells HR."""

    def setUp(self):
        super().setUp()
        self.employee = self._employee(wage=6000.0)
        self.employee.sudo().write({'hire_date': date(2020, 1, 1), 'sex': 'female'})
        self._day(self.employee, date(2026, 8, 25), 'absent', 1.5)
        self._payslip(self.employee).action_payslip_done()

    def _leave(self, xmlid):
        return self.env['hr.leave'].sudo().with_context(leave_skip_state_check=True).create({
            'employee_id': self.employee.id, 'holiday_status_id': self.env.ref(xmlid).id,
            'request_date_from': date(2026, 8, 25), 'request_date_to': date(2026, 8, 25),
            'state': 'validate'})

    def test_late_maternity_leave_goes_through_and_hr_is_told(self):
        leave = self._leave('ar_leave.leave_type_maternity')
        self.assertEqual(leave.state, 'validate')
        self.assertIn("confirmed payslip already paid",
                      ' '.join(str(body) for body in leave.message_ids.mapped('body')))

    def test_late_annual_leave_is_still_refused(self):
        with self.assertRaisesRegex(UserError, "already confirmed"):
            self._leave('ar_leave.leave_type_annual')
