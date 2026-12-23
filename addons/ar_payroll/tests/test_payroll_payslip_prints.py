"""What the payslip prints say."""
from datetime import date

from psycopg2.extras import Json

from odoo.tests import tagged

from .test_payroll_end_to_end import MONTH_FROM, MONTH_TO, PayrollCase


@tagged('post_install', '-at_install')
class TestPayslipPrints(PayrollCase):

    def _deductions(self, employee):
        report = self.env['retail.salary.charge.report'].create({
            'date_from': MONTH_FROM, 'date_to': MONTH_TO, 'report_scope': 'statements',
            'employee_ids': [(6, 0, employee.ids)], 'scope_kind': 'employee'})
        [statement] = report._statement_values()
        return statement, {item['code']: item for item in statement['deductions']}

    def test_the_statement_keeps_the_reasons_the_payslip_was_confirmed_on(self):
        """A quarter day for lateness, 50 of 6,000 / 30. The day judged again afterwards as
        covered by the balance does not change the reason printed beside the 50."""
        employee = self._employee(wage=6000.0)
        day = self._day(employee, date(2026, 8, 25), 'deduction', 0.25)
        day.write({'late_minutes': 20, 'deduction_step': 'quarter'})
        self._payslip(employee).action_payslip_done()
        before = self._deductions(employee)
        day.write({'state': 'permission', 'deduction_days': 0.0, 'deduction_step': False,
                   'permission_used': True, 'permission_minutes_charged': 20})
        self.env.invalidate_all()

        statement, deductions = self._deductions(employee)

        self.assertEqual((statement, deductions), before)
        self.assertEqual(deductions['LATE']['amount'], 50.0)
        self.assertIn('= 50.00', deductions['LATE']['details'][0])
        self.assertEqual(statement['permission_used'], 0)

    def test_the_statement_prints_the_two_balances_from_the_month_they_began(self):
        employee = self._employee(wage=6000.0)
        day = self._day(employee, date(2026, 8, 25), 'permission', 0.0)
        day.write({'late_minutes': 150, 'permission_used': True, 'permission_requested': True,
                   'permission_minutes_charged': 150})
        self._payslip(employee).action_payslip_done()

        statement, _deductions = self._deductions(employee)

        self.assertFalse(statement['split_balance'], "a month before 21 December 2026")
        self.assertEqual((statement['permission_used'], statement['permission_balance']),
                         (150, 240))
        self.assertEqual((statement['late_used'], statement['requested_used']), (30, 120))

    def test_a_day_the_balance_covered_in_part_prints_what_was_deducted_too(self):
        employee = self._employee(wage=6000.0)
        self._day(employee, date(2026, 8, 25), 'deduction', 0.25).write({
            'late_minutes': 27, 'deduction_step': 'quarter', 'permission_used': True,
            'permission_minutes_charged': 10})
        self._payslip(employee).action_payslip_done()

        _statement, deductions = self._deductions(employee)

        [line] = deductions['LATE']['details']
        self.assertIn('(10 min)', line)
        self.assertIn('= 50.00', line)

    def test_leaving_early_is_named_beside_its_deduction(self):
        employee = self._employee(wage=6000.0)
        self._day(employee, date(2026, 8, 25), 'deduction', 0.25).write({
            'early_leave_minutes': 40, 'deduction_step': 'quarter'})
        self._payslip(employee).action_payslip_done()

        _statement, deductions = self._deductions(employee)

        self.assertIn('left 40 min early', deductions['LATE']['details'][0])

    def _detail(self, payslip, code):
        action = payslip.line_ids.filtered(
            lambda line: line.code == code).action_retail_details()
        return self.env[action['res_model']].browse(action['res_id'])

    def test_the_line_opens_on_the_days_the_payslip_was_confirmed_on(self):
        """The screen behind the line says what the statement prints, not today's verdict."""
        employee = self._employee(wage=6000.0)
        self.env['retail.branch.policy'].create({'department_id': self.branch.id})
        day = self._day(employee, date(2026, 8, 25), 'deduction', 0.25)
        day.write({'late_minutes': 20, 'deduction_step': 'quarter'})
        punch = self._day(employee, date(2026, 8, 26), 'deduction', 0.5, missing_punch=True)
        payslip = self._payslip(employee)
        payslip.action_payslip_done()
        self.assertEqual(self._detail(payslip, 'LATE').day_ids, day, "nothing moved: the days")
        day.write({'state': 'permission', 'deduction_days': 0.0, 'deduction_step': False,
                   'permission_used': True, 'permission_minutes_charged': 20})
        self.env.invalidate_all()

        detail = self._detail(payslip, 'LATE')

        self.assertEqual(detail.total, -50.0)
        self.assertEqual(detail.confirmed_details,
                         "\n".join(self._deductions(employee)[1]['LATE']['details']))
        self.assertIn('= 50.00', detail.confirmed_details)
        self.assertFalse(detail.day_ids | detail.permission_day_ids)
        self.assertEqual((detail.permission_used_minutes, detail.permission_left_minutes),
                         (0, 240))
        self.assertEqual(self._detail(payslip, 'MISSP').day_ids, punch,
                         "a line whose own days did not move keeps its table")

    def test_days_kept_before_the_balance_was_split_are_not_a_change(self):
        employee = self._employee(wage=6000.0)
        self.env['retail.branch.policy'].create({'department_id': self.branch.id})
        day = self._day(employee, date(2026, 8, 25), 'deduction', 0.25)
        day.write({'late_minutes': 20, 'deduction_step': 'quarter', 'permission_requested': True})
        payslip = self._payslip(employee)
        payslip.action_payslip_done()
        figures = dict(payslip.retail_confirmed_figures)
        figures['statement_days'] = [
            {name: value for name, value in kept.items() if name != 'permission_requested'}
            for kept in figures['statement_days']]
        # In SQL: what a confirmed payslip paid is not written over any other way.
        self.env.cr.execute("UPDATE hr_payslip SET retail_confirmed_figures = %s WHERE id = %s",
                            [Json(figures), payslip.id])
        self.env.invalidate_all()

        self.assertEqual(self._detail(payslip, 'LATE').day_ids, day)

    def test_a_day_removed_after_confirmation_still_explains_its_line(self):
        employee = self._employee(wage=6000.0)
        day = self._day(employee, date(2026, 8, 24), 'absent', 1.0)
        payslip = self._payslip(employee)
        payslip.action_payslip_done()
        day.sudo().write({'state': 'ok', 'deduction_days': 0.0})
        self.env.invalidate_all()

        self.assertIn('2026-08-24', self._detail(payslip, 'ABS').confirmed_details)

    def _html(self, report, payslip):
        return self.env['ir.actions.report']._render_qweb_html(report, payslip.ids)[0].decode()

    def test_the_address_is_the_employees_own_or_a_dash(self):
        employee = self._employee(wage=6000.0)
        payslip = self._payslip(employee)
        payslip.compute_sheet()
        for report in ('payroll.report_payslip', 'payroll.report_payslipdetails'):
            self.assertIn('<span class="rc-address">-</span>', self._html(report, payslip))
        employee.write({'private_street': "7 Faisal St", 'private_city': "Giza"})
        for report in ('payroll.report_payslip', 'payroll.report_payslipdetails'):
            self.assertIn('<span class="rc-address">7 Faisal St, Giza</span>',
                          self._html(report, payslip))

    def test_the_details_print_each_amount_once(self):
        employee = self._employee(wage=6000.0)
        self._day(employee, date(2026, 8, 24), 'absent', 1.0)
        self._day(employee, date(2026, 8, 25), 'deduction', 0.25)
        payslip = self._payslip(employee)
        payslip.compute_sheet()
        lines = payslip.line_ids.filtered('appears_on_payslip')

        rows = self.env['report.payroll.report_payslipdetails'].get_details_by_rule_category(
            lines)[payslip.id]

        codes = [row['code'] for row in rows]
        for code in ('BASIC', 'GROSS', 'NET'):
            self.assertEqual(codes.count(code), 1, code)
        # Two or more deductions keep their category above them, as the subtotal.
        deductions = lines.filtered(lambda line: line.category_id.code == 'DED')
        [subtotal] = [row for row in rows if row['code'] == 'DED']
        self.assertAlmostEqual(subtotal['total'], sum(deductions.mapped('total')))
        self.assertTrue(set(lines.mapped('code')) <= set(codes), "no line was lost")

    def _confirmed_before_days_were_kept(self, employee):
        """A payslip as the code of early December left it: one lateness line holding what HR
        deducted by hand too, and no days kept with it."""
        payslip = self._payslip(employee)
        payslip.action_payslip_done()
        kept = {name: value for name, value in payslip.retail_confirmed_figures.items()
                if name != 'statement_days' and not name.startswith('retail_manual_day')}
        # By SQL: a confirmed payslip refuses the write, as it should. Flushed first, or the
        # confirmation's own write lands after this one.
        self.env.flush_all()
        self.env.cr.execute("UPDATE hr_payslip SET retail_confirmed_figures = %s WHERE id = %s",
                            [Json(kept), payslip.id])
        self.env.cr.execute("UPDATE hr_payslip_line SET code = 'LATE' WHERE code = 'MANUAL' "
                            "AND slip_id = %s", [payslip.id])
        self.env.invalidate_all()
        return payslip

    def test_an_older_payslip_gives_hrs_reason_and_not_the_lateness(self):
        """Payslip 1187: half a day HR deducted by hand printed as 250 of lateness, beside a
        lateness the balance had covered."""
        employee = self._employee(wage=6000.0)
        self._day(employee, date(2026, 8, 23), 'permission', 0.0).write({
            'late_minutes': 20, 'permission_used': True, 'permission_minutes_charged': 20})
        self._day(employee, date(2026, 8, 25), 'deduction', 0.5).write({
            'hr_decision': 'deduction', 'hr_decision_days': 0.5,
            'hr_decision_reason': "Half a day"})
        self._confirmed_before_days_were_kept(employee)

        statement, deductions = self._deductions(employee)

        self.assertEqual(deductions['LATE']['amount'], 100.0, "the amount is the payslip's own")
        by_hand, covered = deductions['LATE']['details']
        self.assertIn("Half a day", by_hand)
        self.assertIn("HR's decision, not lateness", by_hand)
        self.assertIn("nothing deducted", covered)
        self.assertEqual((statement['permission_used'], statement['permission_left']), (20, 220))

    def test_an_older_payslip_says_when_its_day_changed_afterwards(self):
        employee = self._employee(wage=6000.0)
        day = self._day(employee, date(2026, 8, 25), 'deduction', 0.25, missing_punch=True)
        self._confirmed_before_days_were_kept(employee)
        _statement, unchanged = self._deductions(employee)
        self.assertFalse([line for line in unchanged['MISSP']['details'] if "changed" in line])
        day.write({'state': 'review', 'deduction_days': 0.0, 'missing_punch': False})

        _statement, deductions = self._deductions(employee)

        self.assertEqual(deductions['MISSP']['amount'], 50.0)
        [line] = deductions['MISSP']['details']
        self.assertIn("changed after the payslip was confirmed", line)
