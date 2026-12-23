"""Change 20, incentives on a line of their own beside the bonus, and change 17, a
deduction HR decided by hand on an attendance day that is no penalty: its own line and
column, outside the penalties and outside the five-day cap. Daily wage
6,000 / 30 = 200."""
from datetime import date

from odoo.exceptions import UserError
from odoo.tests import tagged

from odoo.addons.ar_attendance.tests.common import RetailAttendanceCase
from odoo.addons.ar_attendance.tests.test_motammem import MotammemSetup

from .test_payroll_end_to_end import MONTH_FROM, MONTH_TO, PayrollCase


@tagged('post_install', '-at_install')
class TestIncentivesAndManualDay(PayrollCase):

    def _adjust(self, payslip, amount, reason, **values):
        return self.env['retail.payslip.adjustment'].create(dict({
            'payslip_id': payslip.id, 'kind': 'addition', 'amount': amount, 'reason': reason},
            **values))

    def _report(self):
        return self.env['retail.salary.charge.report'].create({
            'date_from': MONTH_FROM, 'date_to': MONTH_TO,
            'scope_kind': 'department', 'department_ids': [(6, 0, self.branch.ids)]})

    def _decided(self, employee, day, days, reason="Left the till open"):
        record = self._day(employee, day, 'deduction', days)
        record.write({'hr_decision': 'deduction', 'hr_decision_days': days,
                      'hr_decision_reason': reason})
        return record

    def test_incentives_have_their_own_line_beside_the_bonus(self):
        payslip = self._payslip(self._employee(wage=6000.0))
        self._adjust(payslip, 500.0, "Best branch", addition_type='bonus')
        self._adjust(payslip, 750.0, "Sales target met", addition_type='incentive')
        self._adjust(payslip, 100.0, "Other", addition_type='other')

        lines = self._lines(payslip)

        self.assertAlmostEqual(lines['INCENTIVE'], 750.0)
        self.assertAlmostEqual(lines['BONUS'], 500.0)
        self.assertAlmostEqual(lines['ADJ_ADD'], 100.0, "incentives are not other additions")
        self.assertAlmostEqual(lines['GROSS'], 7350.0)
        self.assertAlmostEqual(lines['NET'], 7350.0)
        self.assertAlmostEqual(payslip.retail_incentive_amount, 750.0)
        row = self._report()._salary_sheet_row(payslip)
        self.assertAlmostEqual(row['incentive'], 750.0)
        self.assertAlmostEqual(row['bonus'], 500.0)
        self.assertAlmostEqual(row['other_earnings'], 100.0)
        self.assertFalse(row['mismatch'], row)
        self.assertAlmostEqual(payslip._retail_report_figures()['allowances'], 1350.0)

    def test_the_approver_is_told_of_the_incentives(self):
        payslip = self._payslip(self._employee(wage=6000.0))
        self._adjust(payslip, 750.0, "Sales target met", addition_type='incentive')
        told = []
        self.patch(type(self.env['retail.task.board']), '_retail_tell_hr',
                   lambda board, title, message, key, **kw: told.append(message))
        payslip.sudo().write({'retail_gm_state': 'pending'})

        self.env['hr.payslip']._retail_tell_gm_payslips(payslip)

        self.assertEqual(len(told), 1)
        self.assertIn("incentives of 750.00", told[0])

    def test_a_manual_deduction_on_a_day_is_no_penalty_and_stays_out_of_the_cap(self):
        """A penalty of 900 and a quarter day late (50) stay under the five-day cap (1,000); two
        days HR deducted by hand (400) used to push it over and 350 came back as relief. Now they
        are taken in full on their own line and nothing is given back."""
        employee = self._employee(wage=6000.0)
        self._day(employee, date(2026, 8, 26), 'deduction', 0.25)
        self._decided(employee, date(2026, 8, 27), 2.0)
        penalty = self.Charge.create({
            'employee_id': employee.id, 'charge_type': 'deduction', 'reason_type': 'penalty',
            'reason': "Investigation", 'amount': 900.0, 'date': date(2026, 9, 1)})
        penalty.sudo().state = 'approved'
        payslip = self._payslip(employee)

        lines = self._lines(payslip)

        self.assertAlmostEqual(lines['MANUAL'], -400.0)
        self.assertAlmostEqual(lines['LATE'], -50.0, msg="the quarter day alone")
        self.assertAlmostEqual(lines['PEN'], -900.0)
        self.assertAlmostEqual(lines.get('CAP', 0.0), 0.0, msg="950 of penalty, under 5 days")
        self.assertAlmostEqual(payslip.retail_disciplinary_amount, 950.0)
        self.assertAlmostEqual(lines['NET'], 6000.0 - 400.0 - 50.0 - 900.0)
        self.assertAlmostEqual(payslip.retail_manual_day_days, 2.0)

        row = self._report()._salary_sheet_row(payslip)
        self.assertEqual((row['manual_day_days'], row['manual_day']), (2.0, 400.0))
        self.assertAlmostEqual(row['penalty'], 900.0)
        self.assertAlmostEqual(row['late'], 50.0)
        self.assertFalse(row['mismatch'], row)
        figures = payslip._retail_report_figures()
        self.assertAlmostEqual(figures['manual_day'], 400.0)
        self.assertAlmostEqual(figures['penalties'], 900.0)
        self.assertAlmostEqual(figures['deductions'], 1350.0)

        checks = {label: ok for label, ok, _detail in payslip._retail_regulation_checks()}
        self.assertTrue(checks["Deductions match the judged attendance days"])
        self.assertTrue(checks["Income tax is not taken from the employee"])

    def test_a_manual_deduction_the_month_cannot_cover_goes_to_next_month(self):
        """3,000 a month (100 a day), 2,800 deducted by hand on the payslip and three days HR
        deducted by hand (300): 100 short. Like an advance, the manual deduction gives way and
        what is left of it is carried, never forgiven and never a negative net."""
        employee = self._employee(wage=3000.0)
        self._decided(employee, date(2026, 8, 27), 1.5)
        self._decided(employee, date(2026, 8, 28), 1.5)
        payslip = self._payslip(employee)
        self._adjust(payslip, 2800.0, "Till shortage agreed", kind='deduction')

        lines = self._lines(payslip)

        self.assertAlmostEqual(lines['NET'], 0.0)
        self.assertAlmostEqual(lines['MANUAL'], -200.0)
        self.assertAlmostEqual(payslip.retail_manual_day_carried, 100.0)
        row = self._report()._salary_sheet_row(payslip)
        self.assertIn("خصم يدوي مُرحّل للشهر التالي 100.00", row['notes'])
        self.assertFalse(row['mismatch'], row)
        checks = {label: ok for label, ok, _detail in payslip._retail_regulation_checks()}
        self.assertTrue(checks["Deductions match the judged attendance days"])
        payslip.action_payslip_done()
        self.assertEqual(payslip.state, 'done')

        following = self._payslip(employee, date(2026, 9, 21), date(2026, 10, 20))
        following_lines = self._lines(following)

        self.assertAlmostEqual(following.retail_manual_day_brought, 100.0)
        self.assertAlmostEqual(following_lines['MANUAL'], -100.0)
        self.assertAlmostEqual(following_lines['NET'], 2900.0)
        self.assertFalse(following.retail_manual_day_carried)
        self.assertIn("خصم يدوي مُرحّل من الشهر الماضي 100.00",
                      self._report()._salary_sheet_row(following)['notes'])

    def test_the_statement_says_which_day_hr_deducted_and_why(self):
        employee = self._employee(wage=6000.0)
        self._decided(employee, date(2026, 8, 27), 1.0, reason="Broke the scale")
        payslip = self._payslip(employee)
        payslip.action_payslip_done()

        report = self.env['retail.salary.charge.report'].create({
            'date_from': MONTH_FROM, 'date_to': MONTH_TO, 'report_scope': 'statements',
            'employee_ids': [(6, 0, employee.ids)]})
        statement = report._statement_values()[0]

        manual = next(item for item in statement['deductions'] if item['code'] == 'MANUAL')
        self.assertAlmostEqual(manual['amount'], 200.0)
        self.assertIn("Broke the scale", manual['details'][0])
        self.assertIn("cap", manual['law'])
        self.assertFalse([item for item in statement['deductions'] if item['code'] == 'LATE'])

    def _short_month(self, typed):
        """3,000 a month (100 a day): an advance of 200, a full day of time not worked (100),
        three days HR deducted by hand (300), a penalty of 150 and `typed` on the payslip."""
        employee = self._employee(wage=3000.0)
        self._day(employee, date(2026, 8, 26), 'ok', 0.0).motammem_minutes = 540
        self._decided(employee, date(2026, 8, 27), 3.0)
        for kind, reason_type, amount in (('advance', 'advance', 200.0),
                                          ('deduction', 'penalty', 150.0)):
            charge = self.Charge.create({
                'employee_id': employee.id, 'charge_type': kind, 'reason_type': reason_type,
                'reason': "Short month", 'amount': amount, 'date': date(2026, 9, 1)})
            charge.sudo().state = 'approved'
        payslip = self._payslip(employee)
        self._adjust(payslip, typed, "Till shortage agreed", kind='deduction')
        return payslip

    def test_the_net_floor_takes_the_time_not_worked_in_full(self):
        """The advance gives way, then the manual deduction is carried, then the penalty is
        forgiven: 600 short, 500 of it found there and 100 off the penalty. The time not worked is
        wage never earned, like an absence: neither carried nor forgiven."""
        payslip = self._short_month(2850.0)

        lines = self._lines(payslip)

        self.assertAlmostEqual(lines['NET'], 0.0)
        self.assertAlmostEqual(lines['MOTAMMEM'], -100.0)
        self.assertFalse(lines.get('ADV'))
        self.assertFalse(lines.get('MANUAL'))
        self.assertAlmostEqual(payslip.retail_manual_day_carried, 300.0)
        self.assertAlmostEqual(lines['PEN'], -150.0)
        self.assertAlmostEqual(lines['CAP'], 100.0)
        row = self._report()._salary_sheet_row(payslip)
        self.assertAlmostEqual(row['motammem'], 100.0)
        self.assertFalse(row['mismatch'], row)
        checks = {label: (ok, detail)
                  for label, ok, detail in payslip._retail_regulation_checks()}
        for label in ("Deductions match the judged attendance days",
                      "Income tax is not taken from the employee"):
            self.assertTrue(checks[label][0], checks[label])

    def test_a_month_that_cannot_cover_the_time_not_worked_is_refused(self):
        """Everything that gives way gave way and the net is still below zero: the payslip is
        refused, not paid with the time not worked forgiven."""
        payslip = self._short_month(2950.0)

        self.assertAlmostEqual(self._lines(payslip)['MOTAMMEM'], -100.0)
        self.assertAlmostEqual(payslip.retail_net_amount, -50.0)
        with self.assertRaisesRegex(UserError, "more than this month pays"):
            payslip.action_payslip_done()


@tagged('post_install', '-at_install')
class TestManualDayIsChargedOnce(MotammemSetup, RetailAttendanceCase):

    def test_a_day_deducted_by_hand_charges_nothing_else(self):
        """An hour and a half late and an hour early, then HR deducts half a day by hand: that half day
        and no lateness, penalty or time not worked beside it. Taken back, the day's own
        deductions return."""
        self.employee.sudo().write({
            'wage': 6000.0, 'contract_date_start': date(2024, 1, 1),
            'struct_id': self.env.ref('ar_payroll.structure_retail').id})
        self.policy.permission_balance_minutes = 0
        self.Roster.create({'employee_id': self.employee.id, 'date': '2026-10-10',
                            'shift_type_id': self.shift.id})
        for clock in ('10:30', '16:00'):
            self._punch(self.device, 'D1', when=self._utc('2026-10-10', clock))
        self.Punch._cron_build_attendances(employee_ids=self.employee.ids)
        self.Day._cron_build_days(employee_ids=self.employee.ids)
        day = self._on('2026-10-10')
        self.assertTrue(day.late_arrival)
        self.assertEqual(day.motammem_minutes, 60)
        hr = self._user_in('hr.group_hr_user', 'rc_manual_once_hr')

        day.with_user(hr)._retail_set_hr_decision('deduction', "Left the till open", 0.5)
        payslip = self.env['hr.payslip'].create({
            'employee_id': self.employee.id, 'date_from': date(2026, 9, 21),
            'date_to': date(2026, 10, 20)})
        payslip.compute_sheet()

        self.assertEqual(day.motammem_minutes, 0)
        deducted = {line.code: line.total for line in payslip.line_ids
                    if line.category_id.code == 'DED' and line.total}
        self.assertEqual(deducted, {'MANUAL': -100.0})

        day.with_user(hr).action_hr_decision_revert()

        self.assertEqual(day.motammem_minutes, 60)
        payslip.compute_sheet()
        codes = set(payslip.line_ids.filtered('total').mapped('code'))
        self.assertIn('MOTAMMEM', codes)
        self.assertNotIn('MANUAL', codes)
