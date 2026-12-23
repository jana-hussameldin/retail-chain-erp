"""HR's paper forms: the payslip «شريط القبض» (form 4, change 16) and the salary receipt sheet
«كشف استلام الراتب» (form 3, change 23). Both print the payslip's own lines, so they agree with the
payslips and the payroll sheet to the piastre; both are for pay readers only."""
from datetime import date

from odoo.exceptions import AccessError
from odoo.tests import new_test_user, tagged

from odoo.addons.ar_payroll.tests.test_payroll_end_to_end import MONTH_FROM, MONTH_TO, PayrollCase

PERIOD = {'date_from': MONTH_FROM, 'date_to': MONTH_TO}


@tagged('post_install', '-at_install')
class TestPayslipForms(PayrollCase):

    def setUp(self):
        super().setUp()
        self.hr = new_test_user(self.env, login='rc_forms_hr',
                                groups='base.group_user,hr.group_hr_user')
        self.administration = self.env['hr.department'].create({
            'name': "Forms Purchasing Administration", 'parent_id': self.branch.id})
        self.section = self.env['hr.department'].create({
            'name': "Forms Purchasing", 'parent_id': self.administration.id})

    def _adjust(self, payslip, amount, reason, kind='addition', **values):
        return self.env['retail.payslip.adjustment'].create(dict({
            'payslip_id': payslip.id, 'kind': kind, 'amount': amount, 'reason': reason},
            **values))

    def _confirmed(self, wage, department=None, **values):
        employee = self._employee(wage=wage, **values)
        if department:
            employee.department_id = department
        payslip = self._payslip(employee)
        payslip.compute_sheet()
        payslip.action_payslip_done()
        return payslip

    def _receipt(self, user=None, **values):
        return self.env['retail.report.salary.receipt'].with_user(user or self.hr).create(
            {**PERIOD, 'department_ids': [(6, 0, self.branch.ids)], **values})

    def _form(self, payslips):
        return self.env['report.retail_reports.report_payslip_form']._get_report_values(
            payslips.ids)['slips']

    @staticmethod
    def _rows(sheet):
        return [row for page in sheet['pages'] for row in page['rows']]

    # ------------------------------------------------------------------ form 4, golden

    def test_form_4_golden_figures(self):
        """The payslip on HR's form 4: monthly 11,625, variable 3,875, gross 15,500; 5,644.73
        deducted, 9,855.27 net. Readings of the form: time not worked is 73 minutes at the
        day's rate of a 9-hour day (11,625 / 30 / 9 / 60 x 73 = 52.38), the employee's insurance
        1,092.35, which leaves a short advance of exactly 4,500.00."""
        self.env['ir.config_parameter'].sudo().set_param('ar_payroll.advance_max_percent', '40')
        employee = self._employee(wage=11625.0, insured=True, insurance_wage=9930.45)
        employee.department_id = self.section
        employee.version_id.sudo().retail_payment_method = 'bank_transfer'
        self._day(employee, date(2026, 8, 26), 'ok', 0.0).motammem_minutes = 22
        self._day(employee, date(2026, 8, 27), 'ok', 0.0).motammem_minutes = 51
        advance = self.Charge.create({
            'employee_id': employee.id, 'charge_type': 'advance', 'reason_type': 'advance',
            'reason': "Short advance", 'amount': 4500.0, 'date': date(2026, 9, 1)})
        advance.state = 'approved'
        payslip = self._payslip(employee)
        self._adjust(payslip, 3875.0, "Monthly incentives", addition_type='incentive')
        payslip.compute_sheet()

        slip = self._form(payslip)[0]

        self.assertEqual((slip['monthly'], slip['variable'], slip['gross']),
                         (11625.0, 3875.0, 15500.0))
        self.assertEqual(len(slip['variable_lines']), 1)
        self.assertAlmostEqual(slip['variable_lines'][0][1], 3875.0)
        self.assertEqual([(code, amount) for code, _label, amount in slip['deductions']],
                         [('ADV', 4500.0), ('MOTAMMEM', 52.38), ('SIEE', 1092.35)])
        self.assertEqual([label for _code, label, _amount in slip['deductions']],
                         ["سلفة قصيرة", "وقت متمم", "التأمينات ح.الموظف"])
        self.assertEqual((slip['deductions_total'], slip['net']), (5644.73, 9855.27))
        self.assertEqual((slip['branch'], slip['administration'], slip['section']),
                         (self.branch.name, self.administration.name, self.section.name))
        self.assertEqual((slip['code'], slip['name']), (employee.employee_code or '',
                                                        employee.name))
        self.assertTrue(slip['payment'])
        self.assertTrue(slip['draft'])
        self.assertIn("2026", slip['month'])

        html, _kind = self.env['ir.actions.report']._render_qweb_html(
            'retail_reports.report_payslip_form', payslip.ids)
        html = html.decode()
        for text in ("شريط القبض", "المرتب الشهري", "مرتب متغير", "الصافي", "9,855.27",
                     "15,500.00", "وقت متمم"):
            self.assertIn(text, html)
        # Already inside the variable salary: said so, and never in the amounts column.
        self.assertIn("منها", html)
        self.assertEqual(html.count(">3,875.00</td>"), 1)

    def test_form_4_without_time_not_worked_prints_without_it(self):
        payslip = self._confirmed(6000.0)
        slip = self._form(payslip)[0]
        self.assertEqual(slip['deductions'], [])
        self.assertEqual((slip['monthly'], slip['variable'], slip['net']), (6000.0, 0.0, 6000.0))
        self.assertFalse(slip['draft'])

    # ------------------------------------------------------------------ form 3

    def test_the_receipt_sheet_equals_the_payslips_and_the_payroll_sheet(self):
        """To the piastre, with odd figures: insurance, lateness, a manual deduction on a day,
        incentives, a transport allowance and a penalty."""
        one = self._employee(wage=7777.77, insured=True, insurance_wage=5000.0)
        self._day(one, date(2026, 8, 26), 'deduction', 0.25)
        two = self._employee(wage=6000.0)
        decided = self._day(two, date(2026, 8, 27), 'deduction', 0.5)
        decided.write({'hr_decision': 'deduction', 'hr_decision_days': 0.5,
                       'hr_decision_reason': "Left early"})
        three = self._employee(wage=5432.10, transport=300.0)
        penalty = self.Charge.create({
            'employee_id': three.id, 'charge_type': 'deduction', 'reason_type': 'penalty',
            'reason': "Recorded", 'amount': 123.45, 'date': date(2026, 9, 1)})
        penalty.sudo().state = 'approved'
        payslips = self.env['hr.payslip']
        for employee in (one, two, three):
            payslip = self._payslip(employee)
            if employee == two:
                self._adjust(payslip, 333.33, "Target", addition_type='incentive')
            payslip.compute_sheet()
            payslip.action_payslip_done()
            payslips |= payslip

        sheet = self._receipt()._sheet_values()
        rows = self._rows(sheet)

        self.assertEqual(sorted(row['name'] for row in rows),
                         sorted(payslips.employee_id.mapped('name')))
        line = lambda code: round(sum(payslips.line_ids.filtered(
            lambda l: l.code == code).mapped('total')), 2)
        self.assertEqual(sheet['totals']['net'], line('NET'))
        self.assertEqual(sheet['totals']['earnings'], line('GROSS'))
        self.assertEqual(sheet['totals']['deductions'], round(line('GROSS') - line('NET'), 2))
        report = self.env['retail.salary.charge.report'].create({
            **PERIOD, 'scope_kind': 'department', 'department_ids': [(6, 0, self.branch.ids)]})
        sheet_rows = [row for rows in report._salary_sheet_rows().values() for row in rows]
        for key in ('earnings', 'deductions', 'net'):
            self.assertEqual(round(sum(row[key] for row in sheet_rows), 2), sheet['totals'][key],
                             key)
        by_name = {row['name']: row for row in rows}
        for row in sheet_rows:
            for key in ('earnings', 'deductions', 'net'):
                self.assertEqual(by_name[row['name']][key], row[key], (row['name'], key))

        html, _kind = self.env['ir.actions.report'].with_user(self.hr)._render_qweb_html(
            'retail_reports.report_salary_receipt', self._receipt().ids)
        html = html.decode()
        for text in ("كشف استلام الراتب", "التوقيع", "ملاحظات", "الاستقطاعات",
                     "{:,.2f}".format(line('NET'))):
            self.assertIn(text, html)

    def test_the_receipt_sheet_filters_by_run_and_department_and_pages_by_section(self):
        inside = self._confirmed(6000.0, self.section)
        outside = self._confirmed(5000.0)
        run = self.env['hr.payslip.run'].create({
            'name': "Forms run", 'date_start': MONTH_FROM, 'date_end': MONTH_TO})
        inside.payslip_run_id = run

        by_run = self._receipt(payslip_run_id=run.id)._sheet_values()
        self.assertEqual([row['name'] for row in self._rows(by_run)], [inside.employee_id.name])
        self.assertEqual((by_run['pages'][0]['administration'], by_run['pages'][0]['section']),
                         (self.administration.name, self.section.name))
        self.assertEqual(by_run['pages'][0]['branch'], self.branch.name)

        by_unit = self._receipt(unit_ids=[(6, 0, self.administration.ids)])._sheet_values()
        self.assertEqual([row['name'] for row in self._rows(by_unit)], [inside.employee_id.name])

        everyone = self._receipt()._sheet_values()
        self.assertEqual(len(everyone['pages']), 2, "a page per administration and section")
        self.assertIn(outside.employee_id.name, [row['name'] for row in self._rows(everyone)])

        html, _kind = self.env['ir.actions.report'].with_user(self.hr)._render_qweb_html(
            'retail_reports.report_salary_receipt', self._receipt().ids)
        html = html.decode()
        self.assertEqual(html.count('class="article"'), 1, "one document: its pages count 1 / 2, 2 / 2")
        self.assertEqual(html.count('class="rc-title"'), 2, "every section headed with its own name")

    # ------------------------------------------------------------------ who prints them

    def test_a_team_leader_prints_neither_form(self):
        """Pay is for pay readers (house rule 10): a branch manager given every report keeps to
        what his role reads, and the report url refuses the payslip form."""
        payslip = self._confirmed(6000.0)
        manager = new_test_user(
            self.env, login='rc_forms_manager',
            groups='base.group_user,ar_hr.group_team_leader,'
                   'retail_reports.group_report_all')
        with self.assertRaises(AccessError):
            self._receipt(manager)._sheet_values()
        with self.assertRaises(AccessError):
            self.env['report.retail_reports.report_payslip_form'].with_user(
                manager)._get_report_values(payslip.ids)
        officer = new_test_user(self.env, login='rc_forms_officer',
                                groups='base.group_user,ar_payroll.group_payroll_officer')
        slip = self.env['report.retail_reports.report_payslip_form'].with_user(
            officer)._get_report_values(payslip.ids)['slips'][0]
        self.assertEqual(slip['net'], 6000.0)

    def test_a_receipt_wizard_is_read_only_by_who_made_it(self):
        wizard = self._receipt()
        gm = new_test_user(self.env, login='rc_forms_gm', groups='base.group_user,ar_hr.group_ceo')
        with self.assertRaises(AccessError):
            wizard.with_user(gm).read(['date_from'])

    # ------------------------------------------------------------------ no query per employee

    def _queries(self, build):
        build()  # warms the caches that outlive a transaction's records
        self.env.flush_all()
        self.env.invalidate_all()
        before = self.env.cr.sql_log_count
        build()
        return self.env.cr.sql_log_count - before

    def test_both_forms_read_in_batches_whatever_the_headcount(self):
        payslips = self._confirmed(6000.0) | self._confirmed(6100.0)
        wizard = self._receipt()
        report = self.env['report.retail_reports.report_payslip_form']
        few_sheet = self._queries(wizard._sheet_values)
        few_form = self._queries(lambda: report._get_report_values(payslips.ids))
        for wage in (6200.0, 6300.0, 6400.0, 6500.0):
            payslips |= self._confirmed(wage)

        many_sheet = self._queries(wizard._sheet_values)
        many_form = self._queries(lambda: report._get_report_values(payslips.ids))

        self.assertEqual(len(self._rows(wizard._sheet_values())), 6)
        # Never more with six than with two: nothing is asked once per employee.
        self.assertLessEqual(many_sheet, few_sheet, "receipt sheet: 2 and 6 employees")
        self.assertLessEqual(many_form, few_form, "payslip form: 2 and 6 payslips")
