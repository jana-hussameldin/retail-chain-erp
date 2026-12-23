"""The monthly report adds up to exactly the confirmed payslips of the period, and nothing else."""
from datetime import date
from unittest.mock import patch

from odoo.tests import new_test_user, tagged

from .test_payroll_end_to_end import MONTH_FROM, MONTH_TO, PayrollCase


@tagged('post_install', '-at_install')
class TestMonthlyPayrollReport(PayrollCase):

    def setUp(self):
        super().setUp()
        self.insured = self._employee(wage=7800.0, insured=True, insurance_wage=5000.0,
                                      transport=300.0)
        self.late = self._employee(wage=6000.0)
        self._day(self.late, date(2026, 8, 24), 'absent', 1.5)
        self._day(self.late, date(2026, 8, 25), 'deduction', 0.25)
        self.high = self._employee(wage=26000.0)
        self.confirmed = self.env['hr.payslip']
        for employee in (self.insured, self.late, self.high):
            payslip = self._payslip(employee)
            payslip.action_payslip_done()
            self.confirmed |= payslip
        # Computed but never confirmed: must not reach the report.
        self.waiting = self._payslip(self._employee(wage=9999.0))
        self.waiting.compute_sheet()

    def _report(self):
        return self.env['retail.salary.charge.report'].create({
            'date_from': MONTH_FROM, 'date_to': MONTH_TO,
            'department_ids': [(6, 0, self.branch.ids)],
        })._payroll_values()

    def _line_total(self, payslips, code):
        return sum(payslips.line_ids.filtered(lambda l: l.code == code).mapped('total'))

    def test_the_report_adds_up_to_the_confirmed_payslips(self):
        report = self._report()
        totals = report['totals']

        self.assertEqual(report['payslip_count'], 3)
        self.assertAlmostEqual(totals['gross'], self._line_total(self.confirmed, 'GROSS'))
        self.assertAlmostEqual(totals['net'], self._line_total(self.confirmed, 'NET'))
        self.assertAlmostEqual(totals['tax'], self._line_total(self.confirmed, 'TAX'))
        self.assertAlmostEqual(totals['insurance'], -self._line_total(self.confirmed, 'SIEE'))
        self.assertAlmostEqual(totals['absence'], -self._line_total(self.confirmed, 'ABS'))
        self.assertAlmostEqual(totals['lateness'], -self._line_total(self.confirmed, 'LATE'))
        self.assertAlmostEqual(totals['employer_insurance'],
                               self._line_total(self.confirmed, 'SIER'))
        self.assertAlmostEqual(totals['gross'] - totals['deductions'], totals['net'])
        # Cost is what leaves the company, so it is built on net, not gross: the penalties,
        # the attendance cuts and the advance instalments inside gross never go out.
        self.assertAlmostEqual(
            totals['cost'], totals['net'] + totals['employer_insurance'] + totals['tax'])

    def test_cost_leaves_out_the_deductions_the_company_keeps(self):
        """Worked by hand. Insured: gross 8,100, insurance 550, net 7,550, employer 937.50, tax
        on 7,550 = (90,600 - 20,000 - 40,000) bracketed = 3,870 / 12 = 322.50. Late: 1.5 days
        absent and a quarter day late at 6,000 / 30 = 200 = 350 off 6,000, net 5,650, tax on
        5,650 = (67,800 - 20,000 - 40,000) x 10% = 780 / 12 = 65. High: 26,000, tax 4,204.17.
        Net 39,200 + employer 937.50 + tax 4,591.67 = 44,729.17 -- not the 45,629.17 that building
        it on the 40,100 gross gave, which counted the 900 the company kept."""
        totals = self._report()['totals']

        self.assertAlmostEqual(totals['gross'], 40100.0)
        self.assertAlmostEqual(totals['deductions'], 900.0)
        self.assertAlmostEqual(totals['net'], 39200.0)
        self.assertAlmostEqual(totals['tax'], 4591.67)
        self.assertAlmostEqual(totals['cost'], 44729.17)

    def test_one_row_per_confirmed_employee_and_a_branch_total(self):
        report = self._report()
        branch = report['branches'][0]

        self.assertEqual(len(report['branches']), 1)
        self.assertEqual(branch['name'], self.branch.name)
        self.assertEqual({p['name'] for p in branch['people']},
                         {self.insured.name, self.late.name, self.high.name})
        self.assertAlmostEqual(branch['net'], sum(p['net'] for p in branch['people']))

    def test_an_unconfirmed_payslip_is_left_out(self):
        names = {p['name'] for b in self._report()['branches'] for p in b['people']}

        self.assertNotIn(self.waiting.employee_id.name, names)

    def test_the_finance_breakdown_counts_the_same_confirmed_payslips(self):
        close = self.env['retail.attendance.month.close'].create({
            'date_from': MONTH_FROM, 'date_to': MONTH_TO, 'department_id': self.branch.id})
        summary = self.env['retail.payroll.summary']._for_close(close)

        self.assertEqual(summary.payslip_ids, self.confirmed)
        self.assertAlmostEqual(summary.total_amount, self._line_total(self.confirmed, 'NET'))
        self.assertAlmostEqual(sum(summary.line_ids.mapped('total_amount')),
                               summary.total_amount)

    def test_a_deduction_nobody_had_prints_as_zero_not_minus_zero(self):
        row = self._report()['branches'][0]['people'][0]

        self.assertEqual('{:,.2f}'.format(row['advances']), '0.00')

    def test_a_manually_excluded_line_is_flagged_on_the_branch_detail(self):
        """Owner's rule: a tax or insurance exclusion shows up in the monthly report
        as a flag for the accountant, not silently inside a bigger net figure."""
        excluded_payslip = self._payslip(
            self._employee(wage=8000.0, insured=True, insurance_wage=8000.0))
        self.env['retail.payslip.line.exclusion'].create({
            'payslip_id': excluded_payslip.id, 'code': 'SIEE', 'reason': "Test"})
        excluded_payslip.action_payslip_done()
        close = self.env['retail.attendance.month.close'].create({
            'date_from': MONTH_FROM, 'date_to': MONTH_TO, 'department_id': self.branch.id})

        summary = self.env['retail.payroll.summary']._for_close(close)

        self.assertEqual(summary.line_ids.excluded_line_count, 1)

    def test_a_month_with_no_exclusions_reads_zero(self):
        close = self.env['retail.attendance.month.close'].create({
            'date_from': MONTH_FROM, 'date_to': MONTH_TO, 'department_id': self.branch.id})

        summary = self.env['retail.payroll.summary']._for_close(close)

        self.assertEqual(summary.line_ids.excluded_line_count, 0)

    # ------------------------------------------------------------------ the printed sheet

    def _html(self, layout):
        report = self.env['retail.salary.charge.report'].create({
            'date_from': MONTH_FROM, 'date_to': MONTH_TO, 'layout': layout,
            'department_ids': [(6, 0, self.branch.ids)]})
        action = self.env.ref('ar_payroll.action_report_salary_charge_monthly')
        return action._render_qweb_html(action.report_name, report.ids)[0].decode()

    def test_only_one_figure_is_called_the_cost(self):
        """HR staging tests, "Total cost to the company" (on net) and "What the
        month cost the company" (on gross) printed two costs side by side. The cost is the
        net one; the other is the spending, and says it is on gross."""
        html = self._html('summary')
        self.assertIn("Total cost to the company", html)
        self.assertIn("The month's spending, on gross salaries", html)
        self.assertIn("The total cost to the company above is on net pay.", html)
        self.assertNotIn("What the month cost the company", html)

    def test_the_sheet_is_portrait(self):
        self.assertEqual(
            self.env.ref('ar_payroll.paperformat_salary_charge_monthly').orientation, 'Portrait')

    def test_the_totals_page_then_a_page_for_each_employee(self):
        html = self._html('per_employee')
        self.assertIn("Summary by branch", html)
        for employee in (self.insured, self.late, self.high):
            self.assertIn(employee.name, html)
        self.assertEqual(html.count('class="rc-person"'), 3, "one page per confirmed employee")

    def test_the_summary_prints_one_line_per_employee(self):
        html = self._html('summary')
        self.assertIn("Summary by branch", html)
        self.assertNotIn('class="rc-person"', html)
        self.assertIn(self.high.name, html)

    def test_the_sign_off_is_printed_once_and_last(self):
        """Tester, the sign-off followed the totals page, so the employees, the
        deductions sheet and what awaits approval printed under the signatures."""
        html = self._html('summary')
        self.assertEqual(html.count('<td class="rc-role">Accounts Manager</td>'), 1)
        last_section = max(html.index("Summary by branch"), html.index("Deductions and advances"))
        self.assertGreater(html.index('<td class="rc-role">Accounts Manager</td>'), last_section)

    # ------------------------------------------------------------------ the salary statement

    def _statements(self, **values):
        report = self.env['retail.salary.charge.report'].create(dict({
            'date_from': MONTH_FROM, 'date_to': MONTH_TO, 'report_scope': 'statements',
            'department_ids': [(6, 0, self.branch.ids)]}, **values))
        return report, {s['name']: s for s in report._report_values()['statements']}

    def test_the_statement_shows_the_employees_own_pay_and_adds_up_to_the_net_line(self):
        """Insured on 5,000: BASIC 7,800 + TRANSPORT 300 = 8,100; SIEE 550; NET 7,550."""
        _report, statements = self._statements()
        insured = statements[self.insured.name]

        self.assertEqual([(i['code'], i['amount']) for i in insured['earnings']],
                         [('BASIC', 7800.0), ('TRANSPORT', 300.0)])
        self.assertEqual([(i['code'], i['amount']) for i in insured['deductions']],
                         [('SIEE', 550.0)])
        self.assertEqual((insured['gross'], insured['deductions_total'], insured['net']),
                         (8100.0, 550.0, 7550.0))
        for statement in statements.values():
            slip = self.confirmed.filtered(lambda p: p.employee_id.name == statement['name'])
            earned = sum(i['amount'] for i in statement['earnings'])
            self.assertAlmostEqual(earned - statement['deductions_total'],
                                   self._line_total(slip, 'NET'))
            self.assertAlmostEqual(statement['net'], self._line_total(slip, 'NET'))

    def test_the_statement_carries_nothing_of_the_companys_side(self):
        """26,000 uninsured pays 4,204.17 of income tax the company bears; the insured one carries
        937.50 of employer insurance. Neither belongs on the paper the employee signs."""
        report, statements = self._statements()
        for statement in statements.values():
            codes = {i['code'] for i in statement['earnings'] + statement['deductions']}
            self.assertFalse(codes & {'TAX', 'SIER'})
            self.assertFalse({'tax', 'cost', 'employer_insurance'} & set(statement))
        action = self.env.ref('ar_payroll.action_report_salary_charge_monthly')
        html = action._render_qweb_html(action.report_name, report.ids)[0].decode()
        self.assertIn(self.high.name, html)
        self.assertNotIn('4,204.17', html)
        self.assertNotIn('937.50', html)

    def test_the_statement_prints_right_to_left_once_arabic_is_installed(self):
        self.env['res.lang']._activate_lang('ar_001')
        report, _statements = self._statements()
        action = self.env.ref('ar_payroll.action_report_salary_charge_monthly')

        html = action.with_context(lang='en_US')._render_qweb_html(
            action.report_name, report.ids)[0].decode()

        self.assertIn('dir="rtl"', html)
        self.assertIn(self.insured.name, html)

    def test_the_statement_gives_the_days_and_dates_behind_each_deduction(self):
        """Absent 24 August (1.5 days, 300) and late 25 August (a quarter day, 50)."""
        _report, statements = self._statements()
        late = {i['code']: i for i in statements[self.late.name]['deductions']}

        self.assertEqual((late['ABS']['amount'], late['LATE']['amount']), (300.0, 50.0))
        self.assertIn('2026-08-24', late['ABS']['details'][0])
        self.assertTrue(all(i['law'] for i in late.values()), "every deduction names its law")

    # ------------------------------------------------------------------ the scope

    def _people(self, **values):
        report = self.env['retail.salary.charge.report'].create(dict({
            'date_from': MONTH_FROM, 'date_to': MONTH_TO}, **values))
        return {p['name'] for b in report._payroll_values()['branches'] for p in b['people']}

    def test_each_scope_reads_its_own_payslips(self):
        section = self.env['hr.department'].create({
            'name': "Report Tills", 'parent_id': self.branch.id})
        self.late.department_id = section
        other = self.env['hr.department'].create({
            'name': "Report Other Branch",
            'parent_id': self.env.ref('ar_hr.branches_department').id})
        elsewhere = self._employee(wage=5200.0)
        elsewhere.department_id = other
        self._payslip(elsewhere).action_payslip_done()
        ours = {self.insured.name, self.late.name, self.high.name}

        self.assertTrue(ours | {elsewhere.name} <= self._people(scope_kind='company'))
        self.assertEqual(self._people(department_ids=[(6, 0, self.branch.ids)]), ours)
        self.assertEqual(self._people(department_ids=[(6, 0, section.ids)]), {self.late.name})
        self.assertEqual(self._people(employee_ids=[(6, 0, self.high.ids)]), {self.high.name})

    def test_recalculate_and_check_names_what_holds_and_what_does_not(self):
        report = self.env['retail.salary.charge.report'].create({
            'date_from': MONTH_FROM, 'date_to': MONTH_TO,
            'department_ids': [(6, 0, self.branch.ids)]})
        report.action_recalculate_and_check()
        self.assertIn(self.late.name, report.check_html)
        checks = dict((label, ok) for label, ok, _detail
                      in self.confirmed[0]._retail_regulation_checks())
        self.assertTrue(checks, "the regulation checks run on a confirmed payslip")

    def test_only_payroll_recalculates_others_get_the_check(self):
        """Recalculating rebuilds days and payslips in sudo: a reader of pay checks, payroll changes."""
        viewer = new_test_user(self.env, login='payroll.report.viewer',
                               groups='base.group_user,ar_hr.group_executive_viewer')
        officer = new_test_user(self.env, login='payroll.report.officer',
                                groups='base.group_user,hr.group_hr_user')
        Payslip = type(self.env['hr.payslip'])
        for user, recomputes in ((viewer, False), (officer, True)):
            with self.subTest(user=user.login),                     patch.object(Payslip, 'compute_sheet', autospec=True) as compute:
                report = self.env['retail.salary.charge.report'].with_user(user).create({
                    'date_from': MONTH_FROM, 'date_to': MONTH_TO,
                    'department_ids': [(6, 0, self.branch.ids)]})
                report.action_recalculate_and_check()
                self.assertEqual(compute.called, recomputes)
                self.assertIn(self.late.name, report.check_html)

    def test_the_payroll_files_carry_the_national_id_only_for_its_readers(self):
        """The operations manager reads pay, not identity documents."""
        ops = new_test_user(self.env, login='payroll.files.ops',
                            groups='base.group_user,ar_hr.group_operations_manager')
        slip = self.confirmed[0].sudo()
        Report = self.env['retail.salary.charge.report']
        self.assertEqual(Report._payroll_file_person(1, slip)['national_id'],
                         slip.employee_id.identification_id)
        self.assertEqual(Report.with_user(ops)._payroll_file_person(1, slip)['national_id'], '')

    def test_the_operations_manager_reads_the_pay(self):
        """"""
        ops = new_test_user(self.env, login='payroll.report.ops',
                            groups='base.group_user,ar_hr.group_operations_manager')
        report = self.env['retail.salary.charge.report'].with_user(ops).create({
            'date_from': MONTH_FROM, 'date_to': MONTH_TO,
            'department_ids': [(6, 0, self.branch.ids)]})
        self.assertEqual(report._payroll_values()['payslip_count'], 3)
        report.report_scope = 'statements'
        statements = {s['name'] for s in report._report_values()['statements']}
        self.assertIn(self.insured.name, statements)
