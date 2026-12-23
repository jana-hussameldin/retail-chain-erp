"""The salary receipt sheet over several months, and its preview."""
from datetime import timedelta

from odoo.tests import new_test_user, tagged

from odoo.addons.ar_payroll.tests.test_payroll_end_to_end import MONTH_FROM, MONTH_TO, PayrollCase


@tagged('post_install', '-at_install')
class TestSalaryReceiptMonths(PayrollCase):

    def setUp(self):
        super().setUp()
        self.hr = new_test_user(self.env, login='rc_receipt_hr',
                                groups='base.group_user,hr.group_hr_user')
        self.section = self.env['hr.department'].create({
            'name': "Receipt Section", 'parent_id': self.branch.id})

    def _confirmed(self, wage, department):
        employee = self._employee(wage=wage)
        employee.department_id = department
        payslip = self._payslip(employee)
        payslip.action_payslip_done()
        return payslip

    def _receipt(self, **values):
        return self.env['retail.report.salary.receipt'].with_user(self.hr).create({
            'date_from': MONTH_FROM, 'date_to': MONTH_TO,
            'department_ids': [(6, 0, self.branch.ids)], **values})

    def test_two_months_in_one_receipt_sheet_name_the_month_of_each_row(self):
        first = self._confirmed(6000.0, self.section)
        one_month = self._receipt()._sheet_values()
        self.assertFalse(one_month['by_month'])
        self.assertNotIn('month', [column['key'] for column in one_month['columns']])

        later = (MONTH_TO + timedelta(days=1), MONTH_TO + timedelta(days=30))
        second = first.copy({'date_from': later[0], 'date_to': later[1]})
        second.compute_sheet()
        second.action_payslip_done()
        wizard = self._receipt(date_to=later[1], employee_ids=[(6, 0, first.employee_id.ids)])
        sheet = wizard._sheet_values()

        self.assertTrue(sheet['by_month'])
        self.assertIn('month', [column['key'] for column in sheet['columns']])
        months = [row['month'] for page in sheet['pages'] for row in page['rows']]
        self.assertEqual(len(set(months)), 2, "one person, a row for each month")
        self.assertEqual(sheet['month'], " - ".join(months))
        html = self.env['ir.actions.report'].with_user(self.hr)._render_qweb_html(
            'retail_reports.report_salary_receipt', wizard.ids)[0].decode()
        for month in months:
            self.assertIn(month, html)

    def test_the_receipt_preview_parts_the_sections_and_the_paper_breaks_them(self):
        self._confirmed(6000.0, self.section)
        self._confirmed(5000.0, self.branch)
        Report = self.env['ir.actions.report'].with_user(self.hr)
        name, ids = 'retail_reports.report_salary_receipt', self._receipt().ids
        screen = Report._render_qweb_html(name, ids)[0].decode()
        paper = Report._render_qweb_html(name, ids, data={'report_type': 'pdf'})[0].decode()
        self.assertIn('border-top: 3px dashed', screen)
        self.assertIn('page-break-before: always', paper)
        self.assertNotIn('border-top: 3px dashed', paper)
