"""everything payroll has its own print, on the shared layout, as PDF or Excel,
with each branch's people under it -- and the figures are the payslip's own."""
import base64
import io
import zipfile
from datetime import date

from lxml import etree

from odoo.exceptions import AccessError, UserError
from odoo.tests import new_test_user, tagged

from odoo.addons.ar_payroll.tests.test_payroll_end_to_end import MONTH_FROM, MONTH_TO, PayrollCase
from odoo.addons.retail_reports.wizards.retail_report_bank_letter import (
    RetailReportBankLetter)

PERIOD = {'date_from': MONTH_FROM, 'date_to': MONTH_TO}


@tagged('post_install', '-at_install')
class TestPayrollReports(PayrollCase):

    def setUp(self):
        super().setUp()
        self.other = self.env['hr.department'].create({
            'name': "Payroll Report Other Branch",
            'parent_id': self.env.ref('ar_hr.branches_department').id})
        self.scope = [(6, 0, [self.branch.id, self.other.id])]
        self.hr = new_test_user(self.env, login='rc_payroll_report_hr',
                                groups='base.group_user,hr.group_hr_user')

    def _charge(self, employee, charge_type, amount, reason_type='cashier_shortage'):
        charge = self.Charge.sudo().create({
            'employee_id': employee.id, 'charge_type': charge_type, 'reason_type': reason_type,
            'reason': "Recorded.", 'amount': amount, 'date': date(2026, 9, 1)})
        charge.state = 'approved'
        return charge

    def _wizard(self, model, **values):
        return self.env[model].with_user(self.hr).create(
            {**PERIOD, 'department_ids': self.scope, **values})

    @staticmethod
    def _xlsx_text(action, env):
        attachment = env['ir.attachment'].browse(int(action['url'].split('/')[3].split('?')[0]))
        book = zipfile.ZipFile(io.BytesIO(base64.b64decode(attachment.datas)))
        return book.read('xl/sharedStrings.xml').decode()

    def test_deductions_and_advances_are_listed_per_branch_with_what_is_owed(self):
        here = self._employee(wage=6000.0)
        there = self._employee(wage=6000.0)
        there.department_id = self.other
        self._charge(here, 'deduction', 150.0)
        self._charge(there, 'advance', 900.0, reason_type='advance')

        sheet = self._wizard('retail.report.charge')._sheet_values()

        by_branch = {group['name']: group for group in sheet['groups']}
        self.assertEqual(set(by_branch), {self.branch.name, self.other.name})
        self.assertEqual([row['name'] for row in by_branch[self.branch.name]['rows']],
                         [here.name])
        self.assertAlmostEqual(sheet['totals']['amount'], 1050.0)
        self.assertAlmostEqual(sheet['totals']['residual'], 900.0, msg="the advance's, not the "
                               "deduction's: a payslip takes a deduction whole")
        self.assertIsNone(by_branch[self.branch.name]['rows'][0]['residual'])

        advances = self._wizard('retail.report.charge', charge_type='advance')._sheet_values()
        self.assertEqual({row['name'] for g in advances['groups'] for row in g['rows']},
                         {there.name})

    def test_the_payslips_report_gives_the_payslips_own_net(self):
        employee = self._employee(wage=6000.0)
        payslip = self._payslip(employee)
        payslip.compute_sheet()

        draft = self._wizard('retail.report.payslip')._sheet_values()
        self.assertFalse([row for g in draft['groups'] for row in g['rows']],
                         "confirmed payslips only, unless asked")

        sheet = self._wizard('retail.report.payslip', status='open')._sheet_values()
        row = next(row for g in sheet['groups'] for row in g['rows'] if row['name'] == employee.name)
        figures = payslip._retail_report_figures()
        self.assertAlmostEqual(row['net'], figures['net'])
        self.assertAlmostEqual(row['gross'], figures['gross'])
        self.assertAlmostEqual(row['net'], payslip.retail_net_amount)

    def test_a_deduction_recorded_as_other_is_not_an_attendance_deduction(self):
        """HR staging tests, a 300 «other» read under "Attendance Deductions"."""
        employee = self._employee(wage=6000.0)
        self._charge(employee, 'deduction', 300.0, reason_type='other')
        self._charge(employee, 'deduction', 100.0, reason_type='penalty')
        self._payslip(employee).action_payslip_done()
        sheet = self._wizard('retail.report.payslip')._sheet_values()
        row = next(row for g in sheet['groups'] for row in g['rows'] if row['name'] == employee.name)
        self.assertAlmostEqual(row['attendance'], 100.0, msg="the penalty alone")
        self.assertAlmostEqual(row['other'], 300.0)

    def test_a_team_leader_opens_neither(self):
        """Money from the first column to the last (house rule 10)."""
        manager = new_test_user(self.env, login='rc_payroll_report_manager',
                                groups='base.group_user,ar_hr.group_team_leader')
        for model in ('retail.report.charge', 'retail.report.payslip'):
            self.assertFalse(self.env[model].with_user(manager).has_access('create'), model)

    def test_excel_has_a_branch_column_with_each_branchs_people_under_it(self):
        here = self._employee(wage=6000.0)
        there = self._employee(wage=6000.0)
        there.department_id = self.other
        self._charge(here, 'deduction', 150.0)
        self._charge(there, 'deduction', 70.0)

        action = self._wizard('retail.report.charge', output_format='xlsx').action_print()

        self.assertEqual(action['type'], 'ir.actions.act_url')
        self.assertIn('download=true', action['url'])
        text = self._xlsx_text(action, self.env)
        for expected in (here.name, there.name, self.branch.name, self.other.name, "Branch"):
            self.assertIn(expected, text)

    def test_the_print_buttons_are_on_the_payroll_screens(self):
        for view, action in (('ar_payroll.view_salary_charge_list', 'action_charge_report'),
                             ('payroll.hr_payslip_view_tree', 'action_payslip_report'),
                             ('payroll.hr_payslip_run_view_tree', 'action_payslip_report'),
                             ('ar_payroll.view_violation_list', 'action_violation_report'),
                             ('ar_attendance.view_attendance_overtime_list',
                              'action_overtime_report'),
                             ('hr_holidays.hr_leave_view_tree', 'action_leave_report'),
                             ('hr.view_employee_tree', 'action_employee_report'),
                             ('ar_travel.view_travel_request_list', 'action_travel_report')):
            arch = etree.tostring(self.env.ref(view)._get_combined_arch(), encoding='unicode')
            action_id = self.env.ref('retail_reports.%s' % action).id
            self.assertIn('name="%s"' % action_id, arch, view)

    def test_the_payroll_sheet_prints_from_the_payslips_not_the_payroll_bar(self):
        """"""
        sheet = self.env.ref('ar_payroll.action_salary_sheet')
        arch = etree.tostring(self.env.ref('payroll.hr_payslip_view_tree')._get_combined_arch(),
                              encoding='unicode')
        self.assertIn('name="%s"' % sheet.id, arch)
        self.assertFalse(self.env['ir.ui.menu'].sudo().with_context(active_test=False).search(
            [('action', '=', 'ir.actions.act_window,%s' % sheet.id)]))
        form = self.env.ref('ar_payroll.view_salary_sheet_form').arch
        self.assertIn('name="action_print"', form, "it prints the monthly report first")

    def test_the_statement_prints_from_a_confirmed_payslip_only(self):
        """Every deduction with where it came from and the article behind it, from the payslip."""
        payslip = self._payslip(self._employee(wage=6000.0))
        payslip.compute_sheet()
        with self.assertRaises(UserError):
            payslip.action_retail_print_statement()
        payslip.action_payslip_done()

        action = payslip.action_retail_print_statement()

        self.assertEqual(action['report_name'], 'ar_payroll.report_salary_charge_monthly')
        statements = self.env['retail.salary.charge.report'].search(
            [], order='id desc', limit=1)._statement_values()
        self.assertEqual([s['name'] for s in statements], [payslip.employee_id.name])
        basic = next(item for item in statements[0]['earnings'] if item['code'] == 'BASIC')
        self.assertIn("14/2025", basic['law'], "each line says the law behind it")

    def _confirmed(self, wage, department=None):
        employee = self._employee(wage=wage)
        if department:
            employee.department_id = department
        payslip = self._payslip(employee)
        payslip.compute_sheet()
        payslip.action_payslip_done()
        return payslip

    def test_the_totals_sheet_is_one_line_per_branch(self):
        """the totals page."""
        here = self._confirmed(6000.0)
        there = self._confirmed(5000.0, self.other)

        sheet = self._wizard('retail.report.payslip', detail='totals')._sheet_values()

        rows = sheet['groups'][0]['rows']
        self.assertEqual({row['name'] for row in rows}, {self.branch.name, self.other.name})
        self.assertEqual(sheet['totals']['count'], 2)
        self.assertAlmostEqual(sheet['totals']['net'],
                               here.retail_net_amount + there.retail_net_amount)

    def _paid(self, payslip, way):
        values = {'retail_payment_method': way}
        if way == 'bank_transfer':
            values['retail_bank_account_number'] = "EG38001900%02d" % payslip.id
        RetailReportBankLetter._version(payslip).sudo().write(values)
        return payslip

    def test_the_payslips_report_says_cash_or_bank_with_what_each_pays(self):
        """what finance draws in cash and what goes to the bank that month."""
        cash = self._paid(self._confirmed(6000.0), 'cash')
        bank = self._paid(self._confirmed(5000.0, self.other), 'bank_transfer')
        silent = self._paid(self._confirmed(4000.0), False)

        sheet = self._wizard('retail.report.payslip')._sheet_values()

        rows = {row['name']: row for g in sheet['groups'] for row in g['rows']}
        self.assertEqual([rows[p.employee_id.name]['payment'] for p in (cash, bank, silent)],
                         ["Cash", "Bank Transfer", "Not recorded"])
        self.assertEqual(rows[silent.employee_id.name].get('_tone'), 'warn')
        self.assertIn('payment', [column['key'] for column in sheet['columns']])
        cards = {card['label']: card['value'] for card in sheet['cards']}
        self.assertAlmostEqual(cards["Net in Cash"], cash.retail_net_amount)
        self.assertAlmostEqual(cards["Net by Bank"], bank.retail_net_amount)
        self.assertEqual(cards["Payment Not Recorded"], 1)

        by_bank = self._wizard('retail.report.payslip', payment='bank_transfer')
        sheet = by_bank._sheet_values()
        self.assertEqual({row['name'] for g in sheet['groups'] for row in g['rows']},
                         {bank.employee_id.name})
        self.assertAlmostEqual(sheet['totals']['net'], bank.retail_net_amount)
        self.assertIn(("Salary Payment", "Bank Transfer"), sheet['filters'])
        self.assertNotIn("Payment Not Recorded", {card['label'] for card in sheet['cards']})

    def test_the_payslips_totals_page_has_no_payment_column_but_keeps_the_sums(self):
        self._paid(self._confirmed(6000.0), 'cash')
        sheet = self._wizard('retail.report.payslip', detail='totals')._sheet_values()
        self.assertNotIn('payment', [column['key'] for column in sheet['columns']])
        self.assertIn("Net in Cash", {card['label'] for card in sheet['cards']})

    def test_the_payslips_report_prints_the_payment_in_pdf_and_excel(self):
        self._paid(self._confirmed(5000.0), 'bank_transfer')
        wizard = self._wizard('retail.report.payslip')
        html = self.env['ir.actions.report'].with_user(self.hr)._render_qweb_html(
            'retail_reports.report_payslip', wizard.ids)[0].decode()
        self.assertIn("Bank Transfer", html)
        self.assertIn("Net by Bank", html)
        excel = self._wizard('retail.report.payslip', output_format='xlsx').action_print()
        self.assertIn("Bank Transfer", self._xlsx_text(excel, self.env))

    def _moved_after_the_month(self, payslip, to):
        """`payslip`'s employee transferred to `to` after its month, as the transfer screen does."""
        employee = payslip.employee_id
        self.env['retail.employee.transfer'].sudo().create({
            'employee_id': employee.id, 'from_department_id': employee.department_id.id,
            'to_department_id': to.id, 'date': date(2026, 10, 5), 'reason': "Needed there",
            'recorded_by_id': self.hr.id, 'applied': True})
        employee.sudo().with_context(retail_transfer=True).write({'department_id': to.id})

    def test_a_branch_prints_the_payslips_of_who_was_in_it_that_month(self):
        """Filtered on today's branch and grouped on the month's, a person moved since fell out of
        his old branch's sheet and into the new one's under the old heading."""
        moved = self._confirmed(6000.0)
        self._moved_after_the_month(moved, self.other)
        name = moved.employee_id.name

        old = self._wizard('retail.report.payslip',
                           department_ids=[(6, 0, self.branch.ids)])._sheet_values()
        self.assertEqual([(g['name'], [r['name'] for r in g['rows']]) for g in old['groups']],
                         [(self.branch.name, [name])])
        self.assertAlmostEqual(old['totals']['net'], moved.retail_net_amount)
        new = self._wizard('retail.report.payslip',
                           department_ids=[(6, 0, self.other.ids)])._sheet_values()
        self.assertFalse([r for g in new['groups'] for r in g['rows']])

        moved.employee_id.version_id.sudo().retail_payment_method = 'bank_transfer'
        letter = self._wizard('retail.report.bank.letter', bank_name="Test Bank",
                              department_ids=[(6, 0, self.branch.ids)])._letter()
        self.assertEqual([(p['name'], p['branch']) for p in letter['people']],
                         [(name, self.branch.name)])
        self.assertAlmostEqual(letter['total'], moved.retail_net_amount)
        with self.assertRaises(UserError):
            self._wizard('retail.report.bank.letter', bank_name="Test Bank",
                         department_ids=[(6, 0, self.other.ids)])._letter()

    def _sick_to_recover(self, sheet):
        return next((card['value'] for card in sheet['cards']
                     if card['label'] == "Sick pay to recover from insurance"), None)

    def test_sick_pay_to_recover_stays_with_the_branch_of_the_payslip(self):
        """Review, the refund of a person moved since counted on his new branch's
        sick leave sheet and fell off his old one's."""
        moved = self._confirmed(6000.0)
        self.env['retail.sick.refund'].sudo().create({
            'employee_id': moved.employee_id.id, 'payslip_id': moved.id, 'amount': 321.0})
        self._moved_after_the_month(moved, self.other)

        old = self._wizard('retail.report.sick.leave',
                           department_ids=[(6, 0, self.branch.ids)])._sheet_values()
        new = self._wizard('retail.report.sick.leave',
                           department_ids=[(6, 0, self.other.ids)])._sheet_values()

        self.assertEqual(self._sick_to_recover(old), 321.0)
        self.assertIsNone(self._sick_to_recover(new))

    def test_the_bank_letter_covers_what_hr_chose(self):
        """net salaries, and as HR decides, tax and insurance on top."""
        payslip = self._confirmed(6000.0)
        payslip.employee_id.version_id.sudo().write({
            'retail_payment_method': 'bank_transfer',
            'retail_bank_account_number': "EG3800190005"})
        cash = self._confirmed(5000.0)
        letter = self._wizard('retail.report.bank.letter', bank_name="بنك مصر",
                              company_account="1234567890", add_tax=True)

        values = letter._letter()

        labels = [label for label, _amount in values['lines']]
        self.assertEqual(len(labels), 2, "net and income tax, nothing else")
        self.assertAlmostEqual(values['total'], payslip.retail_net_amount
                               + (payslip.retail_income_tax or 0.0))
        self.assertIn("1234567890", values['body'], "the placeholders are filled in")
        self.assertNotIn("{", values['body'])
        self.assertEqual([p['name'] for p in values['people']], [payslip.employee_id.name],
                         "the one paid in cash stays out")
        self.assertEqual(values['people'][0]['account'], "EG3800190005")
        self.assertNotEqual(cash.employee_id.name, values['people'][0]['name'])
        html = self.env['ir.actions.report'].with_user(self.hr)._render_qweb_html(
            'retail_reports.report_bank_letter', letter.ids)[0].decode()
        self.assertIn("بنك مصر", html)

        letter.action_print()
        again = self.env['retail.report.bank.letter'].with_user(self.hr).create(PERIOD)
        self.assertEqual(again.bank_name, "بنك مصر", "the bank is remembered for next month")

    def test_the_bank_letter_pays_a_correction_with_its_payslip(self):
        """a correction of a payslip not paid yet goes to the bank with it."""
        payslip = self._confirmed(6000.0)
        payslip.employee_id.version_id.sudo().write({
            'retail_payment_method': 'bank_transfer',
            'retail_bank_account_number': "EG3800190005"})
        self._corrected(payslip, 300.0, 'to_employee')
        letter = self._wizard('retail.report.bank.letter', bank_name="Test Bank",
                              company_account="1234567890")

        values = letter._letter()

        self.assertAlmostEqual(values['total'], payslip.retail_net_amount + 300.0)
        self.assertAlmostEqual(values['people'][0]['net'], payslip.retail_net_amount + 300.0)

    def test_the_bank_is_not_asked_for_a_held_salary_nor_a_leavers_last_month(self):
        """Review, the letter listed 7 leavers whose last month their End-of-Service
        Settlement pays. Their tax and insurance stay owed."""
        paid, held, left = (self._confirmed(6000.0) for _each in range(3))
        held.write({'retail_payment_hold': True, 'retail_hold_reason': "Papers missing"})
        left.employee_id.sudo().write({'departure_date': date(2026, 9, 10), 'active': False})

        values = self._wizard('retail.report.bank.letter', bank_name="Test Bank",
                              only_transfer=False, add_tax=True)._letter()

        self.assertEqual([p['name'] for p in values['people']], [paid.employee_id.name])
        net, tax = (amount for _label, amount in values['lines'])
        self.assertAlmostEqual(net, paid.retail_net_amount)
        self.assertAlmostEqual(
            tax, sum((paid | held | left).mapped('retail_income_tax')), places=2)

    def test_the_statement_of_somebody_archived_is_theirs_alone(self):
        """Review, an archived person was dropped from the report's list, and the
        button printed the salary statement of everybody in the company."""
        self._confirmed(5000.0)
        left = self._confirmed(6000.0)
        left.employee_id.sudo().active = False

        left.action_retail_print_statement()

        self.env.flush_all()
        self.env.invalidate_all()
        report = self.env['retail.salary.charge.report'].search([], order='id desc', limit=1)
        self.assertEqual(report.scope_kind, 'employee')
        self.assertEqual([s['name'] for s in report._statement_values()],
                         [left.employee_id.name])
        wizard = self._wizard('retail.report.payslip',
                              employee_ids=[(6, 0, left.employee_id.ids)])
        self.env.flush_all()
        self.env.invalidate_all()
        self.assertEqual({row['name'] for g in wizard._sheet_values()['groups']
                          for row in g['rows']}, {left.employee_id.name})

    def test_no_bank_letter_without_a_confirmed_payslip(self):
        letter = self._wizard('retail.report.bank.letter', bank_name="Test Bank")
        with self.assertRaises(UserError):
            letter._letter()

    def test_the_bank_letter_body_is_html_with_the_figures_escaped(self):
        self._confirmed(6000.0)
        letter = self._wizard('retail.report.bank.letter', bank_name="Test Bank",
                              company_account="<b>12</b>")
        body = letter._letter()['body']
        self.assertIn("<p>", body, "the letter's own paragraphs stay HTML")
        self.assertIn("&lt;b&gt;12&lt;/b&gt;", body, "the account is text, not markup")
        html = self.env['ir.actions.report'].with_user(self.hr)._render_qweb_html(
            'retail_reports.report_bank_letter', letter.ids)[0].decode()
        self.assertNotIn("&lt;p&gt;", html)

    def test_only_hr_and_finance_keep_the_bank_for_the_next_letter(self):
        self._confirmed(6000.0)
        params = self.env['ir.config_parameter'].sudo()
        params.set_param('retail_reports.bank_letter.company_account', "1111")
        viewer = new_test_user(self.env, login='rc_bank_letter_viewer',
                               groups='base.group_user,ar_hr.group_executive_viewer')
        letter = self.env['retail.report.bank.letter'].with_user(viewer).create(
            {**PERIOD, 'bank_name': "Other Bank", 'company_account': "2222"})
        letter.action_print()
        self.assertEqual(params.get_param('retail_reports.bank_letter.company_account'),
                         "1111", "a viewer prints without changing the next letter")
        self._wizard('retail.report.bank.letter', bank_name="Test Bank",
                     company_account="3333").action_print()
        self.assertEqual(params.get_param('retail_reports.bank_letter.company_account'),
                         "3333")

    def test_the_pay_reports_render_only_for_their_printers(self):
        branch = new_test_user(self.env, login='rc_payroll_report_branch',
                               groups='base.group_user,ar_hr.group_team_leader')
        for name in ('payslip', 'bank_letter', 'employee_salary', 'wage_change', 'holiday_cash', 'sick_leave',
                     'payroll_correction'):
            parser = self.env['report.retail_reports.report_%s' % name]
            with self.assertRaises(AccessError, msg=name):
                parser.with_user(branch)._check_report_groups()
            parser.with_user(self.hr)._check_report_groups()

    def test_the_bank_list_shows_ids_and_accounts_only_to_who_may_read_them(self):
        """Operations reads pay, not identity documents or bank details."""
        payslip = self._confirmed(6000.0)
        payslip.employee_id.sudo().identification_id = "29001011234567"
        payslip.employee_id.version_id.sudo().write({
            'retail_payment_method': 'bank_transfer',
            'retail_bank_account_number': "EG3800190005"})
        operations = new_test_user(self.env, login='rc_bank_letter_ops',
                                   groups='base.group_user,ar_hr.group_operations_manager')
        values = {**PERIOD, 'department_ids': self.scope, 'bank_name': "Test Bank"}
        hidden = self.env['retail.report.bank.letter'].with_user(operations).create(
            values)._letter()
        self.assertEqual([(p['national_id'], p['account']) for p in hidden['people']],
                         [('', '')])
        self.assertEqual(hidden['missing_accounts'], 0)
        shown = self.env['retail.report.bank.letter'].with_user(self.hr).create(
            values)._letter()
        self.assertEqual([(p['national_id'], p['account']) for p in shown['people']],
                         [("29001011234567", "EG3800190005")])

    # ------------------------------------------------------------------ corrections

    def _corrected(self, payslip, amount, direction, day=date(2026, 9, 10), approve=True):
        correction = self.env['retail.payroll.correction'].create({
            'employee_id': payslip.employee_id.id, 'corrected_payslip_id': payslip.id,
            'direction': direction, 'amount': amount, 'date': day,
            'reason': "Overtime left out."})
        if approve:
            correction.action_approve()
        return correction

    def test_every_correction_of_the_month_with_which_way_and_where_it_is(self):
        """."""
        here, there = self._confirmed(6000.0), self._confirmed(6000.0, self.other)
        owed = self._corrected(here, 300.0, 'to_employee')
        self._corrected(there, 120.0, 'from_employee')
        self._corrected(here, 50.0, 'to_employee', approve=False)
        self._corrected(here, 70.0, 'to_employee', day=date(2026, 9, 25))

        sheet = self._wizard('retail.report.payroll.correction')._sheet_values()

        rows = [row for group in sheet['groups'] for row in group['rows']]
        self.assertEqual(len(rows), 2, "approved and in the period only")
        self.assertEqual({group['name'] for group in sheet['groups']},
                         {self.branch.name, self.other.name})
        mine = next(row for row in rows if row['ref'] == owed.name)
        self.assertEqual((mine['to_employee'], mine['from_employee']), (300.0, 0.0))
        self.assertEqual(mine['stage'], "Paid With the Payslip It Corrects",
                         "its payslip is confirmed and not paid yet")
        self.assertAlmostEqual(sheet['totals']['to_employee'], 300.0)
        self.assertAlmostEqual(sheet['totals']['from_employee'], 120.0)
        self.assertEqual([card['value'] for card in sheet['cards']], [2, 300.0, 120.0, 180.0])

        listed = self._wizard('retail.report.payroll.correction', status='all')._sheet_values()
        self.assertEqual(len([row for group in listed['groups'] for row in group['rows']]), 3)
        self.assertAlmostEqual(listed['totals']['to_employee'], 300.0,
                               "a draft is listed, not added to the totals")
        self.assertEqual(listed['cards'][0]['value'], 2)

    def test_the_corrections_report_prints_to_excel_for_their_readers_only(self):
        correction = self._corrected(self._confirmed(6000.0), 300.0, 'to_employee')
        wizard = self._wizard('retail.report.payroll.correction', output_format='xlsx')
        action = wizard.action_print()
        self.assertIn(correction.name, self._xlsx_text(action, self.env))
        from openpyxl import load_workbook
        attachment = self.env['ir.attachment'].browse(
            int(action['url'].split('/')[3].split('?')[0]))
        cells = {cell.value: cell.column for row in load_workbook(io.BytesIO(
            base64.b64decode(attachment.datas))).active.iter_rows() for cell in row}
        self.assertNotEqual(cells["Owed to employees"], 2,
                            "a card under the narrow # column prints as ###")

        branch = new_test_user(self.env, login='rc_correction_report_branch',
                               groups='base.group_user,ar_hr.group_team_leader')
        with self.assertRaises(AccessError):
            self.env['retail.report.payroll.correction'].with_user(branch).create(PERIOD)
        finance = new_test_user(self.env, login='rc_correction_report_finance',
                                groups='base.group_user,ar_hr.group_finance_manager')
        sheet = self.env['retail.report.payroll.correction'].with_user(finance).create(
            {**PERIOD, 'department_ids': self.scope})._sheet_values()
        self.assertTrue(sheet['groups'])
