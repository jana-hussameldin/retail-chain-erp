"""The Reports app: one layout for every report, each report counting what it says, and every
role printing only its own branch and, for a branch, never money or a person's file."""
import base64
import io
import zipfile
from datetime import date, datetime, timedelta
from itertools import count

from odoo import fields
from odoo.exceptions import AccessError, ValidationError
from odoo.tests import HttpCase, TransactionCase, tagged

_SERIAL = count(1)
AUGUST = {'date_from': date(2026, 8, 1), 'date_to': date(2026, 8, 31)}
WIZARDS = ('retail.report.overtime', 'retail.report.leave',
           'retail.report.violation', 'retail.report.employee',
           'retail.report.departure', 'retail.report.travel',
           'retail.report.applicant', 'retail.report.charge',
           'retail.report.payslip', 'retail.report.permission',
           'retail.report.mission', 'retail.report.absence.streak',
           'retail.report.roster', 'retail.report.device',
           'retail.report.month.close', 'retail.report.transfer',
           'retail.report.resignation', 'retail.report.task',
           'retail.report.waiver', 'retail.report.wage.change',
           'retail.report.employee.salary',
           'retail.report.leave.balance', 'retail.report.sick.leave',
           'retail.report.holiday.cash', 'retail.report.payroll.correction',
           'retail.report.fingerprint', 'retail.report.salary.receipt')
# The reports the owner gives to an account himself: group, its menu, its wizard.
GIVEN = (
    ('retail_reports.group_report_absence_streak', 'menu_report_absence_streak',
     'retail.report.absence.streak'),
    ('retail_reports.group_report_holiday_cash', 'menu_report_holiday_cash',
     'retail.report.holiday.cash'),
    ('retail_reports.group_report_wage_change', 'menu_report_wage_change',
     'retail.report.wage.change'),
    ('retail_reports.group_report_month_close', 'menu_report_month_close',
     'retail.report.month.close'),
)


class ReportFixtures:
    """Two branches, a section inside the first, a person in each, and one user per role.

    Every sheet asserted here is limited to these branches: the database may hold real records
    for the same weeks."""

    def _department(self, name, parent=None):
        return self.env['hr.department'].create({
            'name': "%s %s" % (name, next(_SERIAL)),
            'parent_id': (parent or self.env.ref('ar_hr.branches_department')).id})

    def _employee(self, department, **values):
        n = next(_SERIAL)
        return self.env['hr.employee'].create({
            'name': "Reported Person %s" % n, 'department_id': department.id,
            'identification_id': '29801029%06d' % (800000 + n), **values})

    def _user_in(self, groups, login):
        return self.env['res.users'].create({
            'name': login, 'login': "%s.%s" % (login, next(_SERIAL)), 'password': 'reportpass1',
            'group_ids': [(6, 0, [self.env.ref('base.group_user').id]
                           + [self.env.ref(group).id for group in groups.split(',')])]})

    def _build(self):
        self.branch = self._department("Report Branch")
        self.section = self._department("Report Tills", self.branch)
        self.other = self._department("Report Other")
        self.alice = self._employee(self.section, hire_date=date(2024, 3, 1))
        self.bob = self._employee(self.branch, hire_date=date(2023, 5, 1))
        self.carol = self._employee(self.other, hire_date=date(2025, 1, 1))
        self.scope = [(6, 0, [self.branch.id, self.other.id])]
        # The team leader holds no report at all.
        self.leader = self._user_in('ar_hr.group_team_leader', 'report.leader')
        self.branch.manager_id = self._employee(self.branch, user_id=self.leader.id)
        self.hr = self._user_in('hr.group_hr_user', 'report.hr')
        self.gm = self._user_in('ar_hr.group_ceo', 'report.gm')
        self.viewer = self._user_in('ar_hr.group_executive_viewer', 'report.viewer')

    def _wizard(self, model, user=None, **values):
        Wizard = self.env[model].with_user(user) if user else self.env[model]
        return Wizard.create({**AUGUST, 'department_ids': self.scope, **values})

    def _names(self, sheet):
        return {row.get('name') for group in sheet['groups'] for row in group['rows']}

    def _by_branch(self, sheet):
        return [(group['name'], sorted(row['name'] for row in group['rows']))
                for group in sheet['groups']]

    def _move(self, employee, to, day):
        """`employee` transferred to `to` on `day`, as the transfer screen does."""
        # A stored branch computed on what was created before is written at the flush: without
        # it, records made earlier in the test would get the branch the move goes to.
        self.env.flush_all()
        self.env['retail.employee.transfer.wizard'].create({
            'employee_id': employee.id, 'kind': 'transfer', 'to_department_id': to.id,
            'date': day, 'reason': "Needed there"}).action_confirm()
        self.assertEqual(employee.department_id, to)

    def _html(self, wizard):
        report = self.env.ref(wizard._report_xmlid)
        html, _kind = self.env['ir.actions.report'].with_user(wizard.env.user)._render_qweb_html(
            report.report_name, wizard.ids)
        return html.decode()


@tagged('post_install', '-at_install')
class TestReports(ReportFixtures, TransactionCase):

    def setUp(self):
        super().setUp()
        self._build()

    # ------------------------------------------------------------------ the one layout

    def test_every_report_prints_on_the_shared_layout(self):
        """Each report renders the letterhead, its title, the filter line and the sign-off."""
        for model in WIZARDS:
            wizard = self._wizard(model, self.hr)
            html = self._html(wizard)
            self.assertIn('rc-titlebar', html, model)
            self.assertIn(self.env.company.name, html, model)
            self.assertIn('class="topage"', html, model)
            self.assertIn('Printed by', html, model)
            self.assertIn('rc-sign', html, model)

    def test_the_reports_that_existed_before_moved_onto_the_same_layout(self):
        """The attendance report and the monthly payroll report keep their figures and get the
        shared letterhead: both call it now, neither carries its own copy any more."""
        attendance = self.env['retail.attendance.report'].with_user(self.hr).create(
            {**AUGUST, 'department_ids': self.scope})
        payroll = self.env['retail.salary.charge.report'].with_user(self.hr).create(
            {**AUGUST, 'department_ids': [(6, 0, [self.branch.id])]})
        for wizard, name in ((attendance, 'ar_attendance.report_attendance_monthly'),
                             (payroll, 'ar_payroll.report_salary_charge_monthly')):
            html = self.env['ir.actions.report'].with_user(self.hr)._render_qweb_html(
                name, wizard.ids)[0].decode()
            self.assertIn('Printed by', html, name)
            self.assertIn('class="topage"', html, name)
            self.assertIn('.rc-table thead { display: table-header-group; }', html, name)

    def test_an_arabic_page_is_right_to_left(self):
        self.env['res.lang']._activate_lang('ar_001')
        self.hr.lang = 'ar_001'
        html = self._html(self._wizard('retail.report.violation', self.hr))
        self.assertIn('dir="rtl"', html)

    def test_the_restyled_reports_keep_their_arabic_letterhead(self):
        """The shared letterhead's words are this module's own view terms: without its own ar.po
        the Arabic payroll and attendance PDFs printed them in English."""
        self.env['res.lang']._activate_lang('ar_001')
        self.env['ir.module.module']._load_module_terms(['retail_reports'], ['ar_001'])
        attendance = self.env['retail.attendance.report'].with_user(self.hr).create(
            {**AUGUST, 'department_ids': self.scope})
        payroll = self.env['retail.salary.charge.report'].with_user(self.hr).create(
            {**AUGUST, 'department_ids': [(6, 0, [self.branch.id])]})
        for wizard, name in ((attendance, 'ar_attendance.report_attendance_monthly'),
                             (payroll, 'ar_payroll.report_salary_charge_monthly')):
            html = self.env['ir.actions.report'].with_user(self.hr).with_context(
                lang='ar_001')._render_qweb_html(name, wizard.ids)[0].decode()
            self.assertIn('طُبع بواسطة', html, name)
            self.assertIn('تاريخ الطباعة', html, name)
            self.assertNotIn('Printed by', html, name)
        self.assertIn('الموارد البشرية - الرواتب', html)
        self.assertIn('سري: بيانات رواتب', html)

    def test_the_owner_and_the_cco_never_get_a_signature_box(self):
        for model in WIZARDS:
            sheet = self._wizard(model, self.hr)._sheet_values()
            for label in sheet['signatures']:
                self.assertNotIn('Owner', label)
                self.assertNotIn('CCO', label)

    def test_print_and_preview_open_the_same_report(self):
        for model in WIZARDS:
            wizard = self._wizard(model, self.hr)
            printed, preview = wizard.action_print(), wizard.action_preview()
            self.assertEqual(printed['report_type'], 'qweb-pdf', model)
            self.assertEqual(preview['report_type'], 'qweb-html', model)
            self.assertEqual(printed['report_name'], preview['report_name'])

    def test_excel_is_never_previewed_as_a_pdf(self):
        # The owner chose Excel and the preview downloaded a PDF.
        for model in WIZARDS:
            action = self._wizard(model, self.hr, output_format='xlsx').action_preview()
            self.assertEqual(action['type'], 'ir.actions.act_url', model)
            self.assertIn('download=true', action['url'], model)

    def test_colour_is_printed_only_when_asked_for(self):
        for model in WIZARDS:
            plain = self._html(self._wizard(model, self.hr))
            colour = self._html(self._wizard(model, self.hr, ink='colour'))
            # The purple table head is the colour layer's: black and white has none.
            self.assertNotIn('background: #714b67', plain, model)
            self.assertIn('background: #714b67', colour, model)

    def test_an_empty_period_says_so(self):
        wizard = self._wizard('retail.report.violation', self.hr,
                              date_from=date(2001, 1, 1), date_to=date(2001, 1, 31))
        self.assertIn('No violations in this period.', self._html(wizard))

    def test_an_end_before_the_start_is_refused(self):
        with self.assertRaises(ValidationError):
            self._wizard('retail.report.overtime', date_from=date(2026, 8, 31),
                         date_to=date(2026, 8, 1))

    def test_the_month_buttons_set_the_financial_month(self):
        wizard = self._wizard('retail.report.travel', self.hr)
        wizard.action_previous_month()
        start, _end = self.env.company._retail_financial_month()
        self.assertEqual(wizard.date_to, start.replace(day=20))

    def test_the_month_buttons_keep_the_dialog_title_in_the_printers_language(self):
        # The title was the class's English constant: an Arabic dialog turned English on a click.
        self.env['res.lang']._activate_lang('ar_001')
        wizard = self._wizard('retail.report.payslip', self.hr).with_context(lang='ar_001')
        for button in (wizard.action_previous_month, wizard.action_current_month):
            self.assertEqual(button()['name'], "كشف القسائم")

    def test_a_number_cell_prints_every_digit_with_thousands(self):
        # '%g' kept six significant digits: 123456.25 printed "123456", 1,250,000 "1.25e+06".
        def cell(value):
            return str(self.env['ir.qweb']._render('retail_reports.report_cell', {
                'column': {'kind': 'number'}, 'value': value,
                'currency': self.env.company.currency_id}))
        self.assertIn('>123,456.25<', cell(123456.25))
        self.assertIn('>1,250,000<', cell(1250000))
        self.assertIn('>2.5<', cell(2.5))
        self.assertIn('>3<', cell(3.0))
        self.assertIn('>-<', cell(0))

    # ------------------------------------------------------------------ overtime

    def _overtime(self, employee, hours, amount, state='approved', day=10):
        record = self.env['hr.attendance'].create({
            'employee_id': employee.id,
            'check_in': datetime(2026, 8, day, 7, 0), 'check_out': datetime(2026, 8, day, 18, 0)})
        record.sudo().write({'retail_overtime_state': state,
                             'retail_overtime_hours': hours,
                             'retail_overtime_amount': amount,
                             'retail_shift_day': date(2026, 8, day)})
        return record

    def test_overtime_adds_up_per_person_and_per_branch(self):
        self._overtime(self.alice, 2.0, 100.0)
        self._overtime(self.alice, 1.0, 50.0, day=11)
        self._overtime(self.bob, 3.0, 150.0, state='proposed')
        self._overtime(self.carol, 4.0, 200.0)

        sheet = self._wizard('retail.report.overtime', self.hr)._sheet_values()

        alice = next(row for group in sheet['groups'] for row in group['rows']
                     if row['name'] == self.alice.name)
        self.assertEqual((alice['days'], alice['hours'], alice['amount']), (2, 3.0, 150.0))
        self.assertNotIn(self.bob.name, self._names(sheet), "unapproved overtime was counted")
        self.assertEqual(sheet['totals']['hours'], 7.0)
        branch_group = next(g for g in sheet['groups'] if g['name'] == self.branch.name)
        self.assertEqual(branch_group['subtotal']['hours'], 3.0, "a section is not a branch")

    def test_overtime_is_counted_as_the_payslip_counts_it(self):
        """Review, by the shift's own day and the branch it was worked at."""
        night = self._overtime(self.alice, 2.0, 100.0, day=31)
        # The night of the 31st, checked in after midnight: the payslip counts it in August.
        night.sudo().write({'check_in': datetime(2026, 9, 1, 0, 30),
                            'check_out': datetime(2026, 9, 1, 8, 30),
                            'retail_shift_day': date(2026, 8, 31)})
        self._overtime(self.carol, 4.0, 200.0)
        # Carol moves to the first branch after working her overtime in the other one.
        self.env['retail.employee.transfer.wizard'].create({
            'employee_id': self.carol.id, 'kind': 'transfer', 'to_department_id': self.branch.id,
            'date': date(2026, 9, 1), 'reason': "Needed at the first branch"}).action_confirm()
        self.assertEqual(self.carol.department_id, self.branch)

        sheet = self._wizard('retail.report.overtime', self.hr)._sheet_values()

        self.assertIn(self.alice.name, self._names(sheet), "the night of the 31st is August's")
        other = next(g for g in sheet['groups'] if g['name'] == self.other.name)
        self.assertIn(self.carol.name, {row['name'] for row in other['rows']},
                      "overtime stays with the branch it was worked at")

    def test_the_sheet_is_ready_to_be_signed_and_paid(self):
        self._overtime(self.alice, 2.0, 1250.0)
        wizard = self._wizard('retail.report.overtime', self.hr)
        sheet = wizard._sheet_values()

        self.assertEqual(sheet['signatures'], ["Prepared by", "Operations Manager",
                                               "General Manager", "Chief Executive Officer"])
        self.assertTrue(any("1,250.00" in note or "1250" in note for note in sheet['notes']),
                        "the total is written out for the payment")
        html = self._html(wizard)
        for role in sheet['signatures']:
            self.assertIn(role, html)

    # ------------------------------------------------------------------ leave

    def _leave(self, employee, day):
        leave = self.env['hr.leave'].with_context(leave_skip_state_check=True).create({
            'employee_id': employee.id,
            'holiday_status_id': self.env.ref('ar_leave.leave_type_annual').id,
            'request_date_from': day, 'request_date_to': day})
        leave.action_approve()
        if leave.state != 'validate':
            leave.action_validate()
        return leave

    def test_leave_counts_approved_days_by_type_and_the_balance_for_hr(self):
        self._leave(self.alice, date(2026, 8, 11))
        self._leave(self.carol, date(2026, 8, 12))

        sheet = self._wizard('retail.report.leave', self.hr)._sheet_values()

        self.assertEqual(self._names(sheet), {self.alice.name, self.carol.name})
        self.assertEqual(sheet['totals']['days'], 2.0)
        self.assertIn('balance', [column['key'] for column in sheet['columns']])

    def test_leave_stays_with_the_branch_it_was_taken_in(self):
        """Review, by today's branch a person moved since fell out of his old
        branch's sheet and onto the new one's."""
        self._leave(self.alice, date(2026, 8, 11))
        self._move(self.alice, self.other, date(2026, 9, 1))

        old = self._wizard('retail.report.leave', self.hr,
                           department_ids=[(6, 0, self.branch.ids)])._sheet_values()
        new = self._wizard('retail.report.leave', self.hr,
                           department_ids=[(6, 0, self.other.ids)])._sheet_values()

        self.assertEqual(self._by_branch(old), [(self.branch.name, [self.alice.name])])
        self.assertNotIn(self.alice.name, self._names(new))

    # ------------------------------------------------------------------ violations

    def _violation(self, employee, state='approved', day=date(2026, 8, 12)):
        return self.env['retail.violation'].create({
            'employee_id': employee.id, 'date': day, 'violation_type': next(iter(
                self.env['retail.violation']._fields['violation_type'].get_values(self.env))),
            'description': "Left the till open.", 'state': state})

    def test_violations_are_listed_in_the_period_and_scope(self):
        self._violation(self.alice)
        self._violation(self.carol)
        self._violation(self.bob, state='draft')
        self._violation(self.bob, day=date(2026, 9, 2))

        sheet = self._wizard('retail.report.violation', self.hr)._sheet_values()

        self.assertEqual(self._names(sheet), {self.alice.name, self.carol.name})
        self.assertNotIn('amount', [column['key'] for column in sheet['columns']])

    def test_a_branch_accountant_prints_violations_of_his_branch_only(self):
        accountant = self._user_in('ar_payroll.group_branch_accountant', 'report.accountant')
        self._employee(self.branch, user_id=accountant.id)
        self._violation(self.alice)
        self._violation(self.carol)

        sheet = self._wizard('retail.report.violation', accountant,
                             department_ids=False)._sheet_values()

        self.assertEqual(self._names(sheet), {self.alice.name})

    # ------------------------------------------------------------------ the employee register

    def test_hr_reads_the_code_and_the_hire_date(self):
        sheet = self._wizard('retail.report.employee', self.hr)._sheet_values()
        keys = [column['key'] for column in sheet['columns']]
        self.assertIn('code', keys)
        self.assertIn('hired', keys)
        self.assertTrue({self.alice.name, self.bob.name, self.carol.name} <= self._names(sheet))

    def test_senior_management_is_not_listed_as_an_employee(self):
        self.bob.sudo().retail_is_executive = True
        sheet = self._wizard('retail.report.employee', self.hr)._sheet_values()
        self.assertNotIn(self.bob.name, self._names(sheet))

    def test_the_owner_and_the_cco_are_never_listed_as_employees(self):
        """They only watch: out of the register and of the departures."""
        watch = self.env.ref('retail_dashboard.group_watch_only', raise_if_not_found=False)
        if not watch:
            self.skipTest("retail_dashboard is not installed: nobody is watch-only")
        watcher = self._user_in('retail_dashboard.group_watch_only', 'report.watch')
        self.bob.sudo().write({'user_id': watcher.id, 'departure_date': date(2026, 8, 20)})

        register = self._wizard('retail.report.employee', self.hr,
                                as_of=date(2026, 8, 10))._sheet_values()
        departures = self._wizard('retail.report.departure', self.hr)._sheet_values()

        self.assertIn(self.alice.name, self._names(register))
        self.assertNotIn(self.bob.name, self._names(register))
        self.assertNotIn(self.bob.name, self._names(departures))

    def test_hr_prints_the_register_as_of_an_earlier_day(self):
        """Somebody who left since is on the register of a day they still worked, and off today's;
        somebody not hired yet is on neither."""
        self.alice.sudo().departure_date = date(2026, 8, 15)
        self.carol.sudo().hire_date = date(2026, 8, 20)

        earlier = self._wizard('retail.report.employee', self.hr,
                               as_of=date(2026, 8, 10))._sheet_values()
        today = self._wizard('retail.report.employee', self.hr)._sheet_values()

        self.assertIn(self.alice.name, self._names(earlier))
        self.assertIn(self.bob.name, self._names(earlier))
        self.assertNotIn(self.carol.name, self._names(earlier))
        self.assertNotIn(self.alice.name, self._names(today))
        self.assertIn(self.carol.name, self._names(today))
        self.assertIn(('As of', '2026-08-10'), earlier['filters'])

    def test_the_register_of_an_earlier_day_puts_people_in_that_days_branch(self):
        """Review, the register as of a past day by the branch of that day."""
        self._move(self.carol, self.branch, date(2026, 9, 1))

        before = self._wizard('retail.report.employee', self.hr, as_of=date(2026, 8, 15),
                              department_ids=[(6, 0, self.other.ids)])._sheet_values()
        there = self._wizard('retail.report.employee', self.hr, as_of=date(2026, 8, 15),
                             department_ids=[(6, 0, self.branch.ids)])._sheet_values()
        today = self._wizard('retail.report.employee', self.hr,
                             department_ids=[(6, 0, self.branch.ids)])._sheet_values()

        self.assertEqual(self._by_branch(before), [(self.other.name, [self.carol.name])])
        self.assertEqual(before['groups'][0]['rows'][0]['department'], self.other.name)
        self.assertNotIn(self.carol.name, self._names(there))
        self.assertIn(self.carol.name, self._names(today))

    def test_todays_register_lists_everybody_on_the_books_and_names_the_file_to_correct(self):
        """-- all of them in the month's close. A contract that ended on paper or starts
        later left them off today's register; they are on it, the file to correct beside them."""
        today = fields.Date.context_today(self.env['retail.report.employee'])
        ended, starting = today - timedelta(days=40), today + timedelta(days=5)
        self.alice.version_id.sudo().write({'contract_date_start': date(2026, 1, 1),
                                            'contract_date_end': ended})
        self.bob.version_id.sudo().write({'contract_date_start': starting})

        sheet = self._wizard('retail.report.employee', self.hr)._sheet_values()
        rows = {row['name']: row for group in sheet['groups'] for row in group['rows']}
        self.assertIn("Contract ended on %s" % ended, rows[self.alice.name]['file'])
        self.assertIn("Contract starts on %s" % starting, rows[self.bob.name]['file'])
        self.assertEqual((rows[self.alice.name].get('_tone'), rows[self.carol.name].get('file')),
                         ('warn', ''))
        self.assertIn('file', [column['key'] for column in sheet['columns']])
        self.assertIn({'label': "Files to Correct", 'value': 2, 'tone': 'warn'}, sheet['cards'])

    def test_a_departure_recorded_still_takes_somebody_off_todays_register(self):
        today = fields.Date.context_today(self.env['retail.report.employee'])
        self.alice.sudo().departure_date = today - timedelta(days=1)
        self.bob.sudo().departure_date = today + timedelta(days=3)
        sheet = self._wizard('retail.report.employee', self.hr)._sheet_values()
        self.assertNotIn(self.alice.name, self._names(sheet))
        self.assertIn(self.bob.name, self._names(sheet))

    # ------------------------------------------------------------------ insured, cash or bank

    def _insured_and_paid(self):
        """Alice insured and paid in cash, Bob uninsured and paid by bank, Carol's file silent."""
        self.alice.sudo().retail_insurance_status = 'insured'
        self.bob.sudo().retail_insurance_status = 'uninsured'
        self.carol.sudo().retail_insurance_status = False
        self.alice.version_id.sudo().retail_payment_method = 'cash'
        self.bob.version_id.sudo().write({'retail_payment_method': 'bank_transfer',
                                          'retail_bank_account_number': "EG3800190005"})
        self.carol.version_id.sudo().retail_payment_method = False

    @staticmethod
    def _rows(sheet):
        return {row['name']: row for group in sheet['groups'] for row in group['rows']}

    def test_the_register_says_who_is_insured_and_how_they_are_paid(self):
        """A file that
        does not say is not insured, as payroll treats it; a payment not recorded is marked."""
        self._insured_and_paid()
        sheet = self._wizard('retail.report.employee', self.gm)._sheet_values()
        rows = self._rows(sheet)
        self.assertEqual([(rows[e.name]['insurance'], rows[e.name]['payment'])
                          for e in (self.alice, self.bob, self.carol)],
                         [("Insured", "Cash"), ("Not Insured", "Bank Transfer"),
                          ("Not Insured", "Not recorded")])
        self.assertEqual(rows[self.carol.name].get('_tone'), 'warn')
        self.assertNotIn('paid_by', rows[self.alice.name], "the sheet's own keys stay its own")
        keys = [column['key'] for column in sheet['columns']]
        self.assertIn('insurance', keys)
        self.assertIn('payment', keys)
        cards = {card['label']: card['value'] for card in sheet['cards']}
        everybody = sum(len(group['rows']) for group in sheet['groups'])
        self.assertEqual(cards["Insured"], 1)
        self.assertEqual(cards["Not Insured"], everybody - 1)
        self.assertEqual((cards["Paid in Cash"], cards["Paid by Bank"]), (1, 1))
        self.assertEqual(cards["Payment Not Recorded"], everybody - 2)

    def test_the_register_filters_on_insurance_and_on_payment(self):
        self._insured_and_paid()
        insured = self._wizard('retail.report.employee', self.gm,
                               insurance='insured')._sheet_values()
        uninsured = self._wizard('retail.report.employee', self.gm,
                                 insurance='uninsured')._sheet_values()
        bank = self._wizard('retail.report.employee', self.gm,
                            payment='bank_transfer')._sheet_values()
        self.assertEqual(self._names(insured), {self.alice.name})
        self.assertTrue({self.bob.name, self.carol.name} <= self._names(uninsured))
        self.assertNotIn(self.alice.name, self._names(uninsured))
        self.assertEqual(self._names(bank), {self.bob.name})
        self.assertIn(("Salary Payment", "Bank Transfer"), bank['filters'])
        self.assertIn(("Insurance Status", "Insured"), insured['filters'])

    def test_who_sees_insurance_and_who_sees_cash_or_bank(self):
        """Insurance for whoever reads a person's file; cash or bank for whoever reads the
        contract's pay -- every HR officer runs payroll, and finance reads it too. A filter the reader may not see filters nothing."""
        self._insured_and_paid()
        finance = self._user_in('ar_hr.group_finance_manager', 'report.finance')
        operations = self._user_in('ar_hr.group_operations_manager', 'report.ops')
        seen = {}
        for label, user in (('hr', self.hr), ('gm', self.gm), ('viewer', self.viewer),
                            ('finance', finance), ('operations', operations)):
            sheet = self._wizard('retail.report.employee', user)._sheet_values()
            keys = {column['key'] for column in sheet['columns']}
            labels = {card['label'] for card in sheet['cards']}
            seen[label] = ('insurance' in keys, 'payment' in keys, "Insured" in labels,
                           "Paid in Cash" in labels)
            row = next(iter(self._rows(sheet).values()), {})
            self.assertEqual('insurance' in row, 'insurance' in keys, label)
            self.assertEqual('payment' in row, 'payment' in keys, label)
        self.assertEqual(seen, {'hr': (True, True, True, True),
                                'gm': (True, True, True, True),
                                'viewer': (True, True, True, True),
                                'finance': (False, True, False, True),
                                'operations': (False, False, False, False)})
        finance_sheet = self._wizard('retail.report.employee', finance, insurance='uninsured',
                                     payment='cash')._sheet_values()
        self.assertEqual(self._names(finance_sheet), {self.alice.name},
                         "finance does not read insurance, so that filter is not applied")
        self.assertNotIn("Insurance Status", dict(finance_sheet['filters']))

    def test_an_earlier_days_register_pays_by_that_days_contract(self):
        """Alice moved from cash to bank: the register of a day before says cash."""
        self._insured_and_paid()
        self.alice.sudo().create_version({
            'date_version': date(2026, 9, 1), 'retail_payment_method': 'bank_transfer',
            'retail_bank_account_number': "EG3800190006"})
        earlier = self._wizard('retail.report.employee', self.gm,
                               as_of=date(2026, 8, 10))._sheet_values()
        today = self._wizard('retail.report.employee', self.gm)._sheet_values()
        self.assertEqual(self._rows(earlier)[self.alice.name]['payment'], "Cash")
        self.assertEqual(self._rows(today)[self.alice.name]['payment'], "Bank Transfer")
        self.assertIn("The salary payment is the contract's on 2026-08-10.", earlier['notes'])
        self.assertIn("Insurance is as it stands today: the file keeps no date for it.",
                      earlier['notes'])
        self.assertFalse(today['notes'])

    def test_the_register_prints_insurance_and_payment_in_excel(self):
        self._insured_and_paid()
        wizard = self._wizard('retail.report.employee', self.gm, output_format='xlsx')
        action = wizard.action_print()
        attachment = self.env['ir.attachment'].browse(
            int(action['url'].split('/')[3].split('?')[0]))
        strings = zipfile.ZipFile(io.BytesIO(base64.b64decode(attachment.datas))).read(
            'xl/sharedStrings.xml').decode()
        for text in ("Insurance Status", "Salary Payment", "Insured", "Bank Transfer", "Not recorded"):
            self.assertIn(text, strings)
        self.assertIn("Bank Transfer", self._html(
            self._wizard('retail.report.employee', self.gm)))

    # ------------------------------------------------------------------ departures

    def test_departures_list_who_left_in_the_period_with_the_reason(self):
        reason = self.env['hr.departure.reason'].create({'name': "Report reason"})
        self.alice.sudo().write({'departure_date': date(2026, 8, 15),
                                 'departure_reason_id': reason.id})
        self.bob.sudo().write({'departure_date': date(2026, 9, 15)})

        sheet = self._wizard('retail.report.departure', self.gm)._sheet_values()

        self.assertEqual(self._names(sheet), {self.alice.name})
        row = sheet['groups'][0]['rows'][0]
        self.assertEqual(row['reason'], "Report reason")

    def test_a_team_leader_cannot_open_departures(self):
        with self.assertRaises(AccessError):
            self._wizard('retail.report.departure', self.leader)

    # ------------------------------------------------------------------ travel

    def test_travel_counts_approved_journeys_with_their_amounts(self):
        Request = self.env['retail.travel.allowance.request']
        values = {'travel_type': 'branch', 'from_department_id': self.branch.id,
                  'to_department_id': self.other.id, 'date_from': date(2026, 8, 3),
                  'date_to': date(2026, 8, 3), 'purpose': "Cover",
                  'transfer_allowance': 100.0, 'branch_meal_allowance': 50.0}
        approved = Request.create({**values, 'employee_id': self.alice.id})
        approved.sudo().write({'state': 'approved'})
        Request.create({**values, 'employee_id': self.bob.id})

        sheet = self._wizard('retail.report.travel', self.gm)._sheet_values()

        self.assertEqual(self._names(sheet), {self.alice.name})
        self.assertEqual(sheet['totals']['amount'], approved.total_amount)

    def test_a_journey_stays_with_the_branch_it_was_made_from(self):
        """Review, grouped and filtered on the request's own branch, not today's."""
        request = self.env['retail.travel.allowance.request'].create({
            'employee_id': self.alice.id, 'travel_type': 'branch',
            'from_department_id': self.branch.id, 'to_department_id': self.other.id,
            'date_from': date(2026, 8, 3), 'date_to': date(2026, 8, 3), 'purpose': "Cover",
            'transfer_allowance': 100.0, 'branch_meal_allowance': 50.0})
        request.sudo().write({'state': 'approved'})
        self._move(self.alice, self.other, date(2026, 9, 1))

        old = self._wizard('retail.report.travel', self.gm,
                           department_ids=[(6, 0, self.branch.ids)])._sheet_values()
        new = self._wizard('retail.report.travel', self.gm,
                           department_ids=[(6, 0, self.other.ids)])._sheet_values()

        self.assertEqual(self._by_branch(old), [(self.branch.name, [self.alice.name])])
        self.assertNotIn(self.alice.name, self._names(new))

    def test_a_team_leader_cannot_open_the_travel_money(self):
        with self.assertRaises(AccessError):
            self._wizard('retail.report.travel', self.leader)

    # ------------------------------------------------------------------ applicants

    def test_applicants_received_in_the_period_are_listed(self):
        applicant = self.env['hr.applicant'].create({
            'partner_name': "Report Applicant %s" % next(_SERIAL),
            'department_id': self.branch.id})
        # create_date is the ORM's own: a write leaves it alone.
        self.env.flush_all()
        self.env.cr.execute("UPDATE hr_applicant SET create_date = %s WHERE id = %s",
                            (datetime(2026, 8, 5, 10, 0), applicant.id))
        applicant.invalidate_recordset(['create_date'])

        sheet = self._wizard('retail.report.applicant', self.hr)._sheet_values()

        self.assertIn(applicant.partner_name, self._names(sheet))
        # ar_recruitment lets them read every application; so does the report.
        for user in (self.gm, self.viewer):
            sheet = self._wizard('retail.report.applicant', user)._sheet_values()
            self.assertIn(applicant.partner_name, self._names(sheet), user.name)

    # ------------------------------------------------------------------ the settlement

    def test_the_settlement_prints_on_the_shared_layout_for_pay_readers_only(self):
        settlement = self.env['retail.final.settlement'].create({
            'employee_id': self.alice.id, 'last_working_day': date(2026, 8, 20),
            'gratuity_amount': 777.0})
        report = self.env.ref('retail_reports.action_report_final_settlement')

        html = self.env['ir.actions.report'].with_user(self.hr)._render_qweb_html(
            report.report_name, settlement.ids)[0].decode()

        self.assertIn('rc-titlebar', html)
        self.assertIn(self.alice.name, html)
        self.assertIn('777.00', html)
        bound = self.env['ir.actions.actions'].with_user(self.leader).get_bindings(
            'retail.final.settlement').get('report', [])
        self.assertNotIn(report.id, [action['id'] for action in bound])

    def test_the_rows_the_leaver_signs_add_up_to_the_total(self):
        """Review, a recorded deduction and a payroll correction were in the total
        and on no row."""
        charge = self.env['retail.salary.charge'].sudo().create({
            'employee_id': self.alice.id, 'charge_type': 'deduction',
            'reason_type': 'cashier_shortage', 'reason': "Till short", 'amount': 700.0,
            'date': date(2026, 8, 10)})
        charge.state = 'approved'
        settlement = self.env['retail.final.settlement'].create({
            'employee_id': self.alice.id, 'last_working_day': date(2026, 8, 20),
            'gratuity_amount': 5000.0, 'other_deductions': 100.0})

        sheet = self.env['report.retail_reports.report_final_settlement']._sheet(settlement)

        self.assertAlmostEqual(settlement.deductions_amount, 700.0)
        rows = sheet['groups'][0]['rows']
        taken = ('advance_residual', 'deductions_amount', 'other_deductions')
        self.assertAlmostEqual(
            sum(-row['amount'] if row['field'] in taken else row['amount'] for row in rows),
            settlement.total_amount)

    # ------------------------------------------------------------------ who opens what

    def test_each_role_sees_exactly_its_reports(self):
        expected = {
            self.hr: {'menu_report_attendance_monthly', 'menu_report_overtime',
                      'menu_report_leave', 'menu_report_salary_charge', 'menu_report_violation',
                      'menu_report_travel', 'menu_report_employee', 'menu_report_departure',
                      'menu_report_applicant', 'menu_report_charge', 'menu_report_payslip',
                      'menu_hr_letter_new', 'menu_hr_letter_register', 'menu_report_statement',
                      'menu_report_bank_letter'},
            self.gm: {'menu_report_attendance_monthly', 'menu_report_overtime',
                      'menu_report_leave', 'menu_report_salary_charge', 'menu_report_violation',
                      'menu_report_travel', 'menu_report_employee', 'menu_report_departure',
                      'menu_report_applicant', 'menu_report_charge', 'menu_report_payslip',
                      'menu_report_statement', 'menu_report_bank_letter'},
            self._user_in('ar_payroll.group_branch_accountant', 'report.acc'): {
                'menu_report_salary_charge', 'menu_report_violation', 'menu_report_charge'},
            # The Applicants report among them: the operations manager holds
            # hr_recruitment.group_hr_recruitment_user (owner's decision), which is what opens that
            # menu.
            self._user_in('ar_hr.group_operations_manager', 'report.ops'): {
                'menu_report_attendance_monthly', 'menu_report_overtime', 'menu_report_leave',
                'menu_report_violation', 'menu_report_travel', 'menu_report_employee',
                'menu_report_applicant', 'menu_report_charge'},
        }
        # The HR reports added.
        added = {
            self.hr: {'menu_report_permission', 'menu_report_mission', 'menu_report_absence_streak',
                      'menu_report_roster', 'menu_report_device', 'menu_report_month_close',
                      'menu_report_transfer', 'menu_report_resignation', 'menu_report_task',
                      'menu_report_waiver', 'menu_report_wage_change'},
            self.gm: {'menu_report_permission', 'menu_report_mission', 'menu_report_roster',
                      'menu_report_device', 'menu_report_month_close', 'menu_report_transfer',
                      'menu_report_resignation', 'menu_report_task', 'menu_report_waiver',
                      'menu_report_wage_change'},
        }
        for user, names in added.items():
            expected[user] |= names
        ops = next(user for user in expected if user.login.startswith('report.ops'))
        expected[ops] |= {'menu_report_permission', 'menu_report_mission', 'menu_report_roster',
                          'menu_report_device', 'menu_report_transfer', 'menu_report_task'}
        leave = {'menu_report_leave_balance', 'menu_report_sick_leave', 'menu_report_holiday_cash'}
        expected[self.hr] |= leave
        expected[self.gm] |= leave
        # Senior management holds no access to the cash-out requests themselves (ar_payroll).
        expected[self.viewer] = expected[self.gm] - {'menu_report_holiday_cash'}
        # Corrections are read by senior management like the payroll itself.
        expected[self.viewer] |= {'menu_report_payroll_correction', 'menu_report_salary_receipt'}
        # The employee fingerprint report (change 18).
        expected[self.viewer] |= {'menu_report_fingerprint', 'menu_report_employee_salary'}
        # Every report for HR, operations and the General Manager's role; the letters stay HR's.
        # Smart Sales is the administrator's and senior management's, as its pages are.
        every = self._every_hr_report()
        expected[self.hr] = every | {'menu_hr_letter_new', 'menu_hr_letter_register'}
        expected[self.gm] = every | {'menu_report_sales'}
        expected[self.viewer] |= {'menu_report_sales'}
        expected[ops] = every
        leaves = self.env['ir.ui.menu'].search(
            [('id', 'child_of', self.env.ref('retail_reports.menu_reports_root').id),
             ('id', '!=', self.env.ref('retail_reports.menu_reports_root').id),  # the list page
             ('action', '!=', False)])
        by_id = {menu.id: menu.get_external_id()[menu.id].split('.')[1] for menu in leaves}
        for user, names in expected.items():
            visible = self.env['ir.ui.menu'].with_user(user)._visible_menu_ids()
            self.assertEqual({by_id[i] for i in visible if i in by_id}, names, user.name)
            self.assertIn(self.env.ref('retail_reports.menu_reports_root').id, visible)
        for user in (self.leader, self._user_in('base.group_user', 'report.plain')):
            self.assertNotIn(self.env.ref('retail_reports.menu_reports_root').id,
                             self.env['ir.ui.menu'].with_user(user)._visible_menu_ids(), user.name)

    def _every_hr_report(self):
        menus = self.env['ir.ui.menu'].search(
            [('id', 'child_of', self.env.ref('retail_reports.menu_reports_root').id),
             ('id', '!=', self.env.ref('retail_reports.menu_reports_root').id),  # the list page
             ('action', '!=', False)])
        return {menu.get_external_id()[menu.id].split('.')[1] for menu in menus
                if menu.parent_id != self.env.ref('retail_reports.menu_reports_sales')
                and not menu.get_external_id()[menu.id].split('.')[1].startswith('menu_hr_letter')}

    def test_the_roles_the_owner_named_open_every_report(self):
        """HR, operations, the General Manager's role (the General Manager and the two owners)
        and the administrator: every report's menu, and every sheet prints."""
        roles = [self.hr, self.gm, self._user_in('ar_hr.group_operations_manager', 'report.every'),
                 self.env.ref('base.user_admin')]
        every = self._every_hr_report()
        for user in roles:
            self.assertTrue(user.has_group('retail_reports.group_report_all'), user.name)
            self.assertLessEqual(every, self._report_menus(user), user.name)
            for model in WIZARDS:
                if model == 'retail.report.sales':
                    continue
                self.assertTrue(self._wizard(model, user)._sheet_values()['title'],
                                (user.name, model))
        for user in (self.leader, self.viewer):
            self.assertFalse(user.has_group('retail_reports.group_report_all'), user.name)

    def test_every_menu_opens_for_every_role_it_shows_to(self):
        """A menu shown to a role whose wizard it cannot create, or whose sheet it cannot read,
        would open on an error."""
        roles = [self.hr, self.gm, self.viewer,
                 self._user_in('ar_hr.group_operations_manager', 'report.ops2'),
                 self._user_in('ar_hr.group_finance_manager', 'report.fin')]
        for user in roles:
            visible = self.env['ir.ui.menu'].with_user(user)._visible_menu_ids()
            for menu in self.env['ir.ui.menu'].browse(visible).filtered(
                    lambda m: m.action and m.action._name == 'ir.actions.act_window'
                    and m.action.res_model in WIZARDS):
                wizard = self._wizard(menu.action.res_model, user)
                self.assertTrue(wizard._sheet_values()['title'], (user.name, menu.name))

    def test_a_wizard_is_read_only_by_the_person_who_made_it(self):
        wizard = self._wizard('retail.report.overtime', self.hr)
        with self.assertRaises(AccessError):
            wizard.with_user(self.gm).read(['date_from'])

    def test_senior_management_prints_and_changes_nothing(self):
        self._overtime(self.alice, 2.0, 100.0)
        before = self.env['hr.attendance'].search_count([])
        wizard = self._wizard('retail.report.overtime', self.viewer)
        self.assertEqual(wizard.action_print()['report_type'], 'qweb-pdf')
        sheet = wizard._sheet_values()
        self.assertEqual(self._names(sheet), {self.alice.name})
        # ar_attendance keeps the overtime pay to its own readers; the report follows the field.
        self.assertNotIn('amount', [column['key'] for column in sheet['columns']])
        self.assertEqual(self.env['hr.attendance'].search_count([]), before)

    def test_the_administrator_opens_every_report(self):
        """admin is the one system administrator and keeps everything: no report may be shut to
        him because its ACL lists only the business roles."""
        admin = self.env.ref('base.user_admin')
        for model in WIZARDS:
            self.assertTrue(self._wizard(model, admin)._sheet_values()['title'], model)

    def test_the_general_manager_prints_every_branchs_overtime_and_its_cost(self):
        """He holds no rule on attendance beyond his own, and printed an empty sheet."""
        self._overtime(self.alice, 2.0, 100.0)
        self._overtime(self.carol, 4.0, 200.0)

        sheet = self._wizard('retail.report.overtime', self.gm)._sheet_values()

        self.assertEqual(self._names(sheet), {self.alice.name, self.carol.name})
        self.assertEqual(sheet['totals']['amount'], 300.0)

    # ------------------------------------------------------------------ reports the owner gives

    def _report_menus(self, user):
        leaves = self.env['ir.ui.menu'].search(
            [('id', 'child_of', self.env.ref('retail_reports.menu_reports_root').id),
             ('id', '!=', self.env.ref('retail_reports.menu_reports_root').id),  # the list page
             ('action', '!=', False)])
        by_id = {menu.id: menu.get_external_id()[menu.id].split('.')[1] for menu in leaves}
        visible = self.env['ir.ui.menu'].with_user(user)._visible_menu_ids()
        return {by_id[i] for i in visible if i in by_id}

    def test_nobody_is_put_in_a_given_report_by_the_code(self):
        """House rule 4: the owner ticks them on the accounts himself. What the code may not do is
        put an account it ships in them; the accounts he ticked on a copied database are his."""
        for group, _menu, _model in GIVEN:
            shipped = self.env.ref(group).user_ids.filtered(
                lambda user: user.get_external_id().get(user.id, '').split('.')[0] not in ('', '__export__'))
            self.assertFalse(shipped, group)

    def test_a_plain_user_gets_a_given_report_and_nothing_else(self):
        """The group opens its own menu and wizard only. With no role behind it, the sheet is
        refused: what it reads is the role's to decide, and no role reads nothing."""
        before = self._user_in('base.group_user', 'report.plain')
        self.assertFalse(self._report_menus(before))
        for group, menu, model in GIVEN:
            for other in WIZARDS:
                self.assertFalse(self.env[other].with_user(before).has_access('create'), other)
            given = self._user_in(group, 'report.given')
            self.assertEqual(self._report_menus(given), {menu}, group)
            for other in WIZARDS:
                self.assertEqual(self.env[other].with_user(given).has_access('create'),
                                 other == model, (group, other))
            wizard = self._wizard(model, given)
            with self.assertRaisesRegex(AccessError, "given to your account", msg=group):
                wizard._sheet_values()
            with self.assertRaisesRegex(AccessError, "given to your account", msg=group):
                wizard.action_print()

    def test_the_roles_the_owner_named_print_the_report_given_them(self):
        """The four open questions of, each answered by ticking the group."""
        self.env['retail.absence.streak'].create([
            {'employee_id': employee.id, 'date_from': date(2026, 8, 3),
             'date_to': date(2026, 8, 5), 'day_count': 3, 'state': 'open'}
            for employee in (self.alice, self.carol)])
        streak = 'retail.report.absence.streak'
        for role in ('ar_hr.group_ceo', 'ar_hr.group_executive_viewer'):
            user = self._user_in(role + ',retail_reports.group_report_absence_streak',
                                 'report.streak')
            sheet = self._wizard(streak, user)._sheet_values()
            self.assertEqual(self._names(sheet), {self.alice.name, self.carol.name}, role)

        cash = self._user_in('ar_hr.group_executive_viewer,'
                             'retail_reports.group_report_holiday_cash', 'report.cash')
        self.assertEqual(self._wizard('retail.report.holiday.cash', cash)
                         .action_print()['report_type'], 'qweb-pdf')

        change = self.env['retail.wage.change'].sudo().create({
            'version_id': self.alice.sudo().version_id.id, 'old_wage': 5000.0,
            'new_wage': 5500.0})
        change.write({'gm_state': 'approved', 'gm_approver': 'gm'})
        finance = self._user_in('ar_hr.group_finance_manager,'
                                'retail_reports.group_report_wage_change', 'report.fin')
        today = fields.Date.context_today(self.env['res.users'].with_user(finance))
        # A day either side: the user has no time zone, and the sheet reads the day in Cairo's.
        sheet = self._wizard('retail.report.wage.change', finance,
                             date_from=today - timedelta(days=1),
                             date_to=today + timedelta(days=1))._sheet_values()
        self.assertEqual(self._names(sheet), {self.alice.name})

        ops = self._user_in('ar_hr.group_operations_manager,'
                            'retail_reports.group_report_month_close', 'report.ops')
        wizard = self._wizard('retail.report.month.close', ops)
        self.assertEqual(wizard.action_print()['report_type'], 'qweb-pdf')
        self.assertTrue(wizard._sheet_values()['groups'])

    def test_a_team_leader_given_a_report_opens_none(self):
        """House rule 10 holds whatever the owner ticks: a report prints every branch."""
        for group, _menu, _model in GIVEN:
            self.leader.group_ids = [(4, self.env.ref(group).id)]
        for _group, _menu, model in GIVEN:
            wizard = self._wizard(model, self.leader)
            with self.assertRaises(AccessError, msg=model):
                wizard._sheet_values()
            with self.assertRaises(AccessError, msg=model):
                wizard.action_print()


@tagged('post_install', '-at_install')
class TestReportsOverHttp(ReportFixtures, HttpCase):

    def _open_as(self, user, wizard):
        self.authenticate(user.login, 'reportpass1')
        return self.url_open(
            '/report/html/retail_reports.report_employee/%s' % wizard.id, timeout=120)

    def test_the_person_who_made_the_wizard_gets_the_sheet(self):
        self._build()
        wizard = self.env['retail.report.employee'].with_user(self.hr).create(
            {**AUGUST, 'department_ids': self.scope})

        response = self._open_as(self.hr, wizard)

        self.assertEqual(response.status_code, 200, response.text[:300])
        self.assertIn(self.carol.name, response.text)

    def test_another_users_wizard_is_refused_at_the_report_url(self):
        """A team leader putting HR's wizard id into the URL reads nothing of it."""
        self._build()
        wizard = self.env['retail.report.employee'].with_user(self.hr).create(
            {**AUGUST, 'department_ids': self.scope})

        response = self._open_as(self.leader, wizard)

        self.assertNotEqual(response.status_code, 200)
        self.assertNotIn(self.carol.name, response.text)
