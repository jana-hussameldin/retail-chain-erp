"""The payroll sheet in HR's template, and what feeds its new columns: a
bonus on its own line, a settlement that names its month, a held payment, and the General
Manager's approval with a note. Daily wage 6,000 / 30 = 200."""
import base64
import io
from datetime import date, timedelta

from odoo.exceptions import UserError
from odoo.tests import tagged

from .test_payroll_end_to_end import MONTH_FROM, MONTH_TO, PayrollCase


@tagged('post_install', '-at_install')
class TestSalarySheet(PayrollCase):

    def _user(self, group, login):
        return self.env['res.users'].create({
            'name': login, 'login': login,
            'group_ids': [(6, 0, [self.env.ref('base.group_user').id, self.env.ref(group).id])]})

    def _adjust(self, payslip, amount, reason, kind='addition', **values):
        return self.env['retail.payslip.adjustment'].create(dict({
            'payslip_id': payslip.id, 'kind': kind, 'amount': amount, 'reason': reason},
            **values))

    def _report(self):
        return self.env['retail.salary.charge.report'].create({
            'date_from': MONTH_FROM, 'date_to': MONTH_TO,
            'scope_kind': 'department', 'department_ids': [(6, 0, self.branch.ids)]})

    def _row(self, payslip):
        return self._report()._salary_sheet_row(payslip)

    # ---------------------------------------------------------------- the bonus and the settlement

    def test_a_draft_never_computed_says_so(self):
        """Tester, a draft not computed yet showed 0.00 earnings and net beside its
        contract's wage, and read as a sheet that does not add up."""
        payslip = self._payslip(self._employee(wage=6000.0))
        payslip.line_ids.unlink()
        row = self._row(payslip)
        self.assertEqual((row['earnings'], row['net']), (0.0, 0.0))
        self.assertEqual(row['status'], "مسودة — لم تُحسب بعد")
        payslip.compute_sheet()
        self.assertEqual(self._row(payslip)['status'], "مسودة")

    def test_a_bonus_has_its_own_line_and_a_settlement_says_its_month(self):
        payslip = self._payslip(self._employee(wage=6000.0))
        self._adjust(payslip, 500.0, "Best branch of the month", addition_type='bonus')
        self._adjust(payslip, 200.0, "August transport underpaid", addition_type='settlement',
                     for_month=date(2026, 8, 1))
        lines = self._lines(payslip)
        self.assertAlmostEqual(lines['BONUS'], 500.0)
        self.assertAlmostEqual(lines['ADJ_ADD'], 200.0)
        self.assertAlmostEqual(lines['NET'], 6700.0)
        with self.assertRaises(UserError):
            self._adjust(payslip, 50.0, "No month", addition_type='settlement')

    def test_the_approver_is_told_of_the_bonus(self):
        """HR, who approves a payslip sent for approval."""
        payslip = self._payslip(self._employee(wage=6000.0))
        self._adjust(payslip, 500.0, "Best branch", addition_type='bonus')
        told = []
        self.patch(type(self.env['retail.task.board']), '_retail_tell_hr',
                   lambda board, title, message, key, **kw: told.append(message))
        payslip.sudo().write({'retail_gm_state': 'pending'})

        self.env['hr.payslip']._retail_tell_gm_payslips(payslip)

        self.assertEqual(len(told), 1)
        self.assertIn("500.00", told[0])

    # ---------------------------------------------------------------- the held payment

    def test_a_held_payment_says_why_and_the_sheet_shows_it(self):
        employee = self._employee(wage=6000.0)
        payslip = self._payslip(employee)
        with self.assertRaises(UserError):
            payslip.write({'retail_payment_hold': True})
        payslip.write({'retail_payment_hold': True,
                       'retail_hold_reason': "Hiring papers not handed in",
                       'retail_sheet_note': "Called on 5 September"})
        row = self._row(payslip)
        self.assertIn("Hiring papers not handed in", row['payment'])
        self.assertEqual(row['notes'], "Called on 5 September")
        self.assertAlmostEqual(row['net'], 6000.0, msg="held, not unpaid: the figure is the same")

        payslip.write({'retail_payment_hold': False})
        self.assertNotIn("Hiring papers", self._row(payslip)['payment'])

    # ---------------------------------------------------------------- approved with a note

    def test_the_general_manager_approves_with_a_note(self):
        """Sent by somebody holding HR's group only to watch: HR's own Confirm no longer waits
. The note is the General Manager's still."""
        if not self.env.ref('retail_dashboard.group_watch_only', raise_if_not_found=False):
            self.skipTest("retail_dashboard is not installed, so nobody is watch-only")
        payslip = self._payslip(self._employee(wage=6000.0))
        sender = self._user('hr.group_hr_user', 'rc_sheet_note_watch')
        sender.group_ids = [(4, self.env.ref('retail_dashboard.group_watch_only').id)]
        gm = self._user('ar_hr.group_ceo', 'rc_sheet_note_gm')
        payslip.with_user(sender).action_payslip_done()
        self.assertEqual(payslip.retail_gm_state, 'pending')
        with self.assertRaises(UserError):
            payslip.with_user(sender).action_retail_gm_approve_with_note()

        action = payslip.with_user(gm).action_retail_gm_approve_with_note()
        wizard = self.env[action['res_model']].with_user(gm).browse(action['res_id'])
        wizard.note = "Check the overtime next month."
        wizard.action_approve()

        self.assertEqual((payslip.state, payslip.retail_gm_state), ('done', 'approved'))
        self.assertEqual(payslip.retail_gm_approval_note, "Check the overtime next month.")
        self.assertIn("Check the overtime next month.", self._row(payslip)['notes'])

    # ---------------------------------------------------------------- the sheet

    def test_every_column_adds_up_to_the_net(self):
        """Absent without permission once (1.5 days), absent with permission once (1 day), a
        quarter day late, a forgotten punch at a half, a 100 shortage, a 200 penalty, a 50 manual
        deduction and a 300 bonus. Insured on 5,000."""
        employee = self._employee(wage=6000.0, insured=True, insurance_wage=5000.0,
                                  transport=300.0)
        self._day(employee, date(2026, 8, 24), 'absent', 1.5)
        self._day(employee, date(2026, 8, 25), 'absent', 1.0).hr_decision = 'excused'
        self._day(employee, date(2026, 8, 26), 'deduction', 0.25)
        self._day(employee, date(2026, 8, 27), 'deduction', 0.5, missing_punch=True)
        for reason_type, amount in (('cashier_shortage', 100.0), ('penalty', 200.0)):
            charge = self.Charge.create({
                'employee_id': employee.id, 'charge_type': 'deduction',
                'reason_type': reason_type, 'reason': "Recorded.", 'amount': amount,
                'date': date(2026, 9, 1)})
            charge.state = 'approved'
        payslip = self._payslip(employee)
        self._adjust(payslip, 300.0, "Best cashier", addition_type='bonus')
        self._adjust(payslip, 50.0, "Uniform", kind='deduction')

        row = self._row(payslip)

        self.assertEqual((row['unexcused_days'], row['unexcused']), (1, 300.0))
        self.assertEqual((row['absence_days'], row['absence']), (1, 200.0))
        self.assertAlmostEqual(row['late'], 50.0)
        self.assertAlmostEqual(row['missing'], 100.0)
        self.assertAlmostEqual(row['penalty'], 200.0)
        self.assertAlmostEqual(row['penalty_days'], 1.0)
        self.assertAlmostEqual(row['charges'], 100.0)
        self.assertAlmostEqual(row['other_deductions'], 50.0)
        self.assertAlmostEqual(row['insurance'], 550.0)
        self.assertAlmostEqual(row['bonus'], 300.0)
        self.assertAlmostEqual(row['transport'], 300.0)
        self.assertEqual((row['wage'], row['total_wage'], row['days']), (6000.0, 6300.0, 30))
        self.assertFalse(row['mismatch'], row)
        self.assertAlmostEqual(row['earnings'] - row['deductions'], row['net'])
        self.assertEqual(row['status'], "مسودة")
        self.assertAlmostEqual(row['relief'], 0.0)

    def test_the_two_absences_stay_apart_by_hrs_decision(self):
        """Without permission costs a day and a half; the excused one and the one
        who stopped scanning the day alone. The column is HR's decision, not the price."""
        employee = self._employee(wage=6000.0)
        self._day(employee, date(2026, 11, 23), 'absent', 1.5)
        self._day(employee, date(2026, 11, 24), 'absent', 1.0).hr_decision = 'excused'
        self._day(employee, date(2026, 11, 25), 'absent', 1.0).stopped_scanning = True
        payslip = self._payslip(employee, date(2026, 11, 21), date(2026, 12, 20))

        row = self._row(payslip)

        self.assertEqual((row['unexcused_days'], row['unexcused']), (1, 300.0))
        # The one HR excused and the one who stopped scanning.
        self.assertEqual((row['absence_days'], row['absence']), (2, 400.0))
        self.assertAlmostEqual(payslip.retail_disciplinary_amount, 100.0, msg="the half day")
        self.assertFalse(row['mismatch'], row)
        checks = {label: ok for label, ok, _detail in payslip._retail_regulation_checks()}
        self.assertTrue(checks["Each absence is deducted at the rule's price for its day"])

    def test_a_deduction_hr_decided_on_a_day_has_its_own_column(self):
        """HR deducts two days on a day by hand: «خصم يدوي», neither a penalty nor lateness, and the net is the same."""
        employee = self._employee(wage=6000.0)
        self._day(employee, date(2026, 8, 26), 'deduction', 0.25)
        decided = self._day(employee, date(2026, 8, 27), 'deduction', 2.0)
        decided.write({'hr_decision': 'deduction', 'hr_decision_days': 2.0,
                       'hr_decision_reason': "Left the till open"})
        payslip = self._payslip(employee)

        row = self._row(payslip)

        self.assertAlmostEqual(row['manual_day'], 400.0)
        self.assertAlmostEqual(row['manual_day_days'], 2.0)
        self.assertAlmostEqual(row['penalty'], 0.0)
        self.assertAlmostEqual(row['penalty_days'], 0.0)
        self.assertAlmostEqual(row['late'], 50.0)
        self.assertAlmostEqual(row['late_days'], 0.25)
        self.assertFalse(row['mismatch'], row)
        self.assertAlmostEqual(row['earnings'] - row['deductions'], row['net'])

    def test_what_the_cap_gives_back_has_its_own_column(self):
        """Review (PAY-R3): relief taken off the penalty column alone drove it below
        zero when it came out of lateness. 26 absences at 1.5: 13 days of penalty, 8 over the
        five-day cap given back."""
        employee = self._employee(wage=3000.0)
        for offset in range(26):
            self._day(employee, MONTH_FROM + timedelta(days=offset), 'absent', 1.5)
        payslip = self._payslip(employee)

        row = self._row(payslip)

        self.assertGreater(row['relief'], 0.0)
        self.assertGreaterEqual(row['penalty'], 0.0)
        self.assertFalse(row['mismatch'], row)
        self.assertAlmostEqual(row['earnings'] - row['deductions'], row['net'])

    def test_a_loan_in_instalments_is_the_standing_advance_and_a_one_month_advance_is_not(self):
        """the standing advance is a loan taken back in instalments. One person
        pays 600 back at once; another 1,000 over two months, 500 of it this month. Each has one
        advance: a second waits until the first is repaid."""
        for amount, count, advance_col, standing_col in ((600.0, 1, 600.0, 0.0),
                                                         (1000.0, 2, 0.0, 500.0)):
            employee = self._employee(wage=10400.0)
            advance = self.Charge.create({
                'employee_id': employee.id, 'charge_type': 'advance', 'reason_type': 'advance',
                'reason': "Recorded.", 'amount': amount, 'date': date(2026, 9, 1),
                'installment_count': count})
            advance.state = 'approved'
            payslip = self._payslip(employee)
            for slip_state in ('open', 'done'):
                if slip_state == 'done':
                    payslip.action_payslip_done()
                row = self._row(payslip)
                label = "%s, %s" % (count, slip_state)
                self.assertAlmostEqual(row['advance'], advance_col, msg=label)
                self.assertAlmostEqual(row['standing_advance'], standing_col, msg=label)
                self.assertFalse(row['mismatch'], label)

    def test_the_sheet_downloads_as_a_right_to_left_workbook(self):
        payslip = self._payslip(self._employee(wage=6000.0))
        payslip.action_payslip_done()
        report = self._report()
        action = report.action_salary_sheet_xlsx()
        self.assertIn('/web/content/', action['url'])
        attachment = self.env['ir.attachment'].browse(int(action['url'].split('/')[3]
                                                          .split('?')[0]))
        try:
            import openpyxl
        except ImportError:
            self.skipTest("openpyxl is not installed to read the workbook back")
        book = openpyxl.load_workbook(io.BytesIO(base64.b64decode(attachment.datas)))
        # A tab per branch, opened on the totals tab first.
        self.assertEqual(book.sheetnames, ["الإجمالي", self.branch.name])
        self.assertEqual(book.active.title, "الإجمالي")
        sheet = book[self.branch.name]
        self.assertTrue(sheet.sheet_view.rightToLeft)
        headers = [sheet.cell(4, c).value for c in range(1, sheet.max_column + 1)]
        self.assertEqual(headers[2], "إسم الموظف\nEmployees Name")
        self.assertNotIn("صندوق المنح", headers, "the company has no grants fund (HR, 2026-10-11)")
        self.assertIn("نسيان البصمة", headers)
        self.assertEqual(sheet.cell(6, 3).value, payslip.employee_id.name)
        self.assertEqual(sheet.cell(7, 3).value, "إجمالي %s" % self.branch.name)
        net_col = headers.index("صافي الراتب") + 1
        self.assertEqual(sheet.cell(7, net_col).value, '=SUM(%s6:%s6)' % ((
            openpyxl.utils.get_column_letter(net_col),) * 2))

        totals = book["الإجمالي"]
        self.assertTrue(totals.sheet_view.rightToLeft)
        self.assertEqual(totals.cell(9, 1).value, self.branch.name)
        self.assertEqual(totals.cell(9, 1).hyperlink.location, "'%s'!A1" % self.branch.name)
        self.assertEqual(totals.cell(9, 2).value, 1)
        total_headers = [totals.cell(8, c).value for c in range(1, totals.max_column + 1)]
        self.assertEqual(totals.cell(10, 1).value, "الإجمالي العام")
        # The branch row reads the branch tab's own total row.
        self.assertEqual(totals.cell(9, total_headers.index("صافي الراتب") + 1).value,
                         "='%s'!%s7" % (self.branch.name,
                                        openpyxl.utils.get_column_letter(net_col)))
        # The figures on top carry the net itself, not a formula.
        self.assertAlmostEqual(totals.cell(5, 11).value,
                               payslip.line_ids.filtered(lambda l: l.code == 'NET').total)
        # Everything confirmed: no word of a draft anywhere.
        self.assertNotIn("مسودة", attachment.name)
        self.assertEqual(totals.cell(1, 1).value, "كشف الرواتب — الإجمالي العام")

    def test_a_sheet_of_unconfirmed_payslips_says_draft_on_every_tab_and_in_its_name(self):
        """a sheet of 157 unconfirmed payslips was taken for a closed month, the
        draft said only in small print. Now every title and the file's name say it."""
        self._payslip(self._employee(wage=6000.0))
        action = self._report().action_salary_sheet_xlsx()
        attachment = self.env['ir.attachment'].browse(int(action['url'].split('/')[3]
                                                          .split('?')[0]))
        self.assertTrue(attachment.name.startswith("كشف الرواتب (مسودة) "), attachment.name)
        try:
            import openpyxl
        except ImportError:
            self.skipTest("openpyxl is not installed to read the workbook back")
        book = openpyxl.load_workbook(io.BytesIO(base64.b64decode(attachment.datas)))
        for sheet in book.worksheets:
            self.assertTrue(sheet.cell(1, 1).value.startswith("مسودة — "), sheet.title)
            self.assertIn("1 من 1 قسيمة لم تُؤكَّد بعد", sheet.cell(2, 1).value)

    def test_the_sheet_asks_once_for_all_its_rows_not_once_a_row(self):
        """2,033 queries for 150 rows, the days, leave, advances, waivers and
        overtime each asked again for every row. Asked for the lot, two payslips and five cost
        the same number of queries."""
        for _ in range(5):
            self._payslip(self._employee(wage=6000.0))
        report = self._report()
        slips = report._salary_sheet_payslips()
        self.assertEqual(len(slips), 5)

        def queries(payslips):
            self.env.invalidate_all()
            before = self.env.cr.sql_log_count
            report._salary_sheet_batch(payslips)
            return self.env.cr.sql_log_count - before

        self.assertEqual(queries(slips[:2]), queries(slips))

    def test_a_branch_accountant_does_not_get_the_sheet(self):
        accountant = self._user('ar_payroll.group_branch_accountant', 'rc_sheet_accountant')
        report = self._report().with_user(accountant)
        with self.assertRaises(UserError):
            report._salary_sheet_rows()

    def test_a_transfer_inside_the_month_is_spelled_out_on_the_sheet(self):
        """Head office pays either way. Moved on 1 September, the whole month
        is the second branch's: the row is filed under it and the note says so,
        with no days left in the first."""
        employee = self._employee(wage=6000.0)
        second = self.env['hr.department'].create({
            'name': "Sheet Second Branch",
            'parent_id': self.env.ref('ar_hr.branches_department').id})
        self.env['retail.employee.transfer.wizard'].create({
            'employee_id': employee.id, 'to_department_id': second.id,
            'date': date(2026, 9, 1), 'reason': "Needed there"}).action_confirm()

        row = self._row(self._payslip(employee))

        self.assertEqual(row['branch'], second.name)
        self.assertIn("نُقل من %s إلى %s يوم 01/09/2026" % (self.branch.name, second.name),
                      row['notes'])
        self.assertIn("الشهر كله في %s" % second.name, row['notes'])

    def test_a_transfer_into_a_month_closed_on_one_side_counts_the_days(self):
        """A transfer filed from its own day (one recorded into a month already closed for one
        of the branches) still says how many days where: 21 to 31 August is 11 days in the first
        branch, 1 to 20 September 20 days in the second."""
        employee = self._employee(wage=6000.0)
        second = self.env['hr.department'].create({
            'name': "Sheet Split Branch",
            'parent_id': self.env.ref('ar_hr.branches_department').id})
        self.env['retail.employee.transfer'].sudo().create({
            'employee_id': employee.id, 'kind': 'transfer', 'date': date(2026, 9, 1),
            'filed_from': date(2026, 9, 1), 'applied': True,
            'from_department_id': self.branch.id, 'to_department_id': second.id,
            'reason': "Needed there"})
        employee.sudo().with_context(retail_transfer=True).department_id = second

        row = self._row(self._payslip(employee))

        self.assertIn("11 يوم في %s" % self.branch.name, row['notes'])
        self.assertIn("20 يوم في %s" % second.name, row['notes'])
