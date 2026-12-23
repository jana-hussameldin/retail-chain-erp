"""What was changed by hand, shown again when the payroll is closed.

HR takes off a deduction for lateness, leaving early or a forgotten punch -- never an absence --
with the reason, and the payslip, the month's run and the salary sheet say who took it off, when
and why, beside every overtime day somebody lowered. Shown, never holding anything up.
"""
from datetime import date, datetime

from odoo.exceptions import UserError
from odoo.tests import tagged

from .test_payroll_end_to_end import MONTH_FROM, MONTH_TO, PayrollCase


@tagged('post_install', '-at_install')
class TestManualChanges(PayrollCase):

    def setUp(self):
        super().setUp()
        self.employee = self._employee(wage=6000.0)
        self.hr = self._hr('rc_manual_changes_hr', "Manual Changes HR")
        self.other_hr = self._hr('rc_manual_changes_hr2', "Second HR")
        self.Waiver = self.env['retail.deduction.waiver']

    def _hr(self, login, name):
        return self.env['res.users'].create({
            'name': name, 'login': login,
            'group_ids': [(6, 0, [self.env.ref('base.group_user').id,
                                  self.env.ref('hr.group_hr_user').id])]})

    def _waive(self, day, reason="The terminal was down that morning"):
        return self.Waiver.with_user(self.hr).create({'day_id': day.id, 'reason': reason})

    def _lowered_overtime(self, day=date(2026, 9, 2)):
        return self.env['hr.attendance'].sudo().create({
            'employee_id': self.employee.id, 'retail_shift_day': day,
            'check_in': datetime.combine(day, datetime.min.time()).replace(hour=6),
            'check_out': datetime.combine(day, datetime.min.time()).replace(hour=18),
        })

    def _overtime_edit(self):
        record = self._lowered_overtime()
        record.write({
            'retail_overtime_state': 'approved', 'retail_overtime_calculated_hours': 3.0,
            'retail_overtime_hours': 1.0, 'retail_overtime_rate': 50.0,
            'retail_overtime_amount': 50.0, 'retail_overtime_adjusted': True,
            'retail_overtime_adjusted_hours': 1.0, 'retail_overtime_adjusted_by': self.hr.id,
            'retail_overtime_adjusted_on': datetime(2026, 9, 25, 9, 0),
            'retail_overtime_adjustment_reason': "Only an hour was asked for"})
        return record

    # ------------------------------------------------------------------ what may be taken off

    def test_an_absence_is_not_waived(self):
        absent = self._day(self.employee, date(2026, 9, 1), 'absent', 1.5)
        self.assertFalse(absent.retail_waivable)
        with self.assertRaises(UserError):
            absent.with_user(self.hr).action_retail_waive()
        with self.assertRaises(UserError):
            self._waive(absent)

    def test_lateness_leaving_early_and_a_forgotten_punch_may_be_waived(self):
        late = self._day(self.employee, date(2026, 9, 1), 'deduction', 0.25)
        forgotten = self._day(self.employee, date(2026, 9, 2), 'deduction', 0.25,
                              missing_punch=True)
        self.assertEqual((late.retail_kind, forgotten.retail_kind),
                         ('lateness', 'missing_punch'))
        self.assertTrue(late.retail_waivable and forgotten.retail_waivable)
        self.assertEqual(late.with_user(self.hr).action_retail_waive()['res_model'],
                         'retail.deduction.waive.wizard')
        waiver = self._waive(forgotten)
        self.assertFalse(forgotten.retail_waivable)
        self.assertIn("Manual Changes HR", forgotten.retail_waiver_note)
        self.assertIn("The terminal was down that morning", forgotten.retail_waiver_note)
        self.assertEqual(waiver.department_id, self.branch)

    def test_a_waived_forgotten_punch_leaves_the_month_s_count(self):
        """a forgotten punch whose deduction HR took off is not counted on the
        month's ladder either; the next one is judged as if it had not happened."""
        self._day(self.employee, date(2026, 9, 2), 'warning', 0.0, missing_punch=True)
        second = self._day(self.employee, date(2026, 9, 3), 'deduction', 0.25,
                           missing_punch=True)
        Day = self.env['retail.attendance.day'].sudo()

        values = Day._apply_missing_punch(self.employee, False, date(2026, 9, 4), {})
        self.assertEqual((values['violation_sequence'], values['deduction_days']), (3, 0.5))

        self._waive(second)
        self.assertTrue(second.exists())
        values = Day._apply_missing_punch(self.employee, False, date(2026, 9, 4), {})
        self.assertEqual((values['violation_sequence'], values['deduction_days']), (2, 0.25))

    # ------------------------------------------------------------------ shown at the close

    def test_the_payslip_says_who_took_what_off_and_why(self):
        late = self._day(self.employee, date(2026, 9, 1), 'deduction', 0.25)
        self._waive(late)
        self._overtime_edit()
        payslip = self._payslip(self.employee)

        self.assertEqual((payslip.retail_manual_waiver_count,
                          payslip.retail_manual_overtime_count), (1, 1))
        html = str(payslip.retail_manual_changes_html)
        for text in ("Manual Changes HR", "The terminal was down that morning", "table-info",
                     "Only an hour was asked for", "table-warning", "3:00", "1:00"):
            self.assertIn(text, html)

    def test_a_deduction_put_back_reads_red(self):
        late = self._day(self.employee, date(2026, 9, 1), 'deduction', 0.25)
        waiver = self._waive(late)
        waiver.with_user(self.other_hr)._retail_gm_refuse("No paper for it")
        html = str(self._payslip(self.employee).retail_manual_changes_html)
        self.assertIn("Back on the payslip", html)
        self.assertIn("No paper for it", html)
        self.assertIn("Second HR", html)

    def test_the_run_names_the_changes_and_does_not_hold_the_payslips(self):
        late = self._day(self.employee, date(2026, 9, 1), 'deduction', 0.25)
        self._waive(late)
        self._overtime_edit()
        payslip = self._payslip(self.employee)
        run = self.env['hr.payslip.run'].create({
            'name': "Manual changes run", 'date_start': MONTH_FROM, 'date_end': MONTH_TO})
        payslip.payslip_run_id = run

        self.assertIn("1 deduction(s) taken off", run.retail_manual_summary)
        self.assertIn("1 overtime day(s) changed", run.retail_manual_summary)
        self.assertIn("The terminal was down that morning", str(run.retail_manual_changes_html))

    def test_the_salary_sheet_writes_them_out(self):
        late = self._day(self.employee, date(2026, 9, 1), 'deduction', 0.25)
        self._waive(late)
        self._overtime_edit()
        payslip = self._payslip(self.employee)
        report = self.env['retail.salary.charge.report'].create({
            'date_from': MONTH_FROM, 'date_to': MONTH_TO,
            'scope_kind': 'department', 'department_ids': [(6, 0, self.branch.ids)]})
        row = report._salary_sheet_row(payslip)
        self.assertIn("أزاله Manual Changes HR: The terminal was down that morning", row['waived'])
        self.assertIn("من 3:00 إلى 1:00", row['ot_changed'])
        self.assertIn("Only an hour was asked for", row['ot_changed'])

    def test_the_payslips_filter_by_the_branch_of_their_month(self):
        payslip = self._payslip(self.employee)
        self.assertEqual(payslip.retail_department_id, self.branch)
        self.assertEqual(self.env['hr.payslip'].search([
            ('retail_department_id', '=', self.branch.id),
            ('id', '=', payslip.id)]), payslip)
