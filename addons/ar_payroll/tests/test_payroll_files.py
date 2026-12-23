"""The insurance and tax files: confirmed payslips only, every figure the
payslip's own. No bank file."""
import base64
import io

from odoo.exceptions import UserError
from odoo.tests import tagged

from .test_payroll_end_to_end import MONTH_FROM, MONTH_TO, PayrollCase


@tagged('post_install', '-at_install')
class TestPayrollFiles(PayrollCase):

    def _report(self):
        return self.env['retail.salary.charge.report'].create({
            'date_from': MONTH_FROM, 'date_to': MONTH_TO,
            'scope_kind': 'department', 'department_ids': [(6, 0, self.branch.ids)]})

    def _paid(self, employee, **version):
        if version:
            employee.version_id.sudo().write(version)
        payslip = self._payslip(employee)
        payslip.action_payslip_done()
        return payslip

    def test_nothing_confirmed_is_no_file(self):
        self._payslip(self._employee(wage=6000.0))
        with self.assertRaises(UserError):
            self._report().action_tax_file_xlsx()

    def test_insurance_lists_the_insured_with_both_shares(self):
        insured = self._paid(self._employee(wage=8000.0, insured=True, insurance_wage=8000.0))
        self._paid(self._employee(wage=6000.0))
        rows = self._report()._insurance_file_rows()
        self.assertEqual(len(rows), 1)
        row = rows[0]
        self.assertEqual(row['national_id'], insured.employee_id.identification_id)
        self.assertAlmostEqual(row['employee'], insured.retail_insurance_employee)
        self.assertAlmostEqual(row['employer'], insured.retail_insurance_employer)
        self.assertGreater(row['employee'], 0)

    def test_tax_rows_are_the_payslips_figures_and_the_workbook_reads_back(self):
        payslip = self._paid(self._employee(wage=12000.0))
        rows = self._report()._tax_file_rows()
        self.assertEqual((rows[0]['taxable'], rows[0]['tax']),
                         (payslip.retail_taxable_amount, payslip.retail_income_tax))

        action = self._report().action_tax_file_xlsx()
        attachment = self.env['ir.attachment'].browse(
            int(action['url'].split('/')[3].split('?')[0]))
        try:
            import openpyxl
        except ImportError:
            self.skipTest("openpyxl is not installed to read the workbook back")
        sheet = openpyxl.load_workbook(io.BytesIO(base64.b64decode(attachment.datas))).active
        self.assertTrue(sheet.sheet_view.rightToLeft)
        self.assertEqual(sheet.cell(4, 4).value, payslip.employee_id.identification_id,
                         "the national ID is written as text, every digit kept")

    def test_a_team_leader_gets_no_file(self):
        self._paid(self._employee(wage=6000.0))
        manager = self.env['res.users'].create({
            'name': 'rc_files_bm', 'login': 'rc_files_bm',
            'group_ids': [(6, 0, [self.env.ref('base.group_user').id,
                                  self.env.ref('ar_hr.group_team_leader').id])]})
        with self.assertRaises(UserError):
            self._report().with_user(manager).action_insurance_file_xlsx()
