"""What everybody is paid as their file stands today: a pay report (house rule 10)."""
from datetime import date

from odoo.exceptions import AccessError
from odoo.tests import TransactionCase, tagged

from .test_reports import ReportFixtures


@tagged('post_install', '-at_install')
class TestEmployeeSalaryReport(ReportFixtures, TransactionCase):

    def setUp(self):
        super().setUp()
        self._build()

    def test_employee_salaries_list_what_the_file_says_today(self):
        """the name, the hire date, the branch, the wage and the transport
        allowance; somebody who left is off it, and a branch account never prints it."""
        job = self.env['hr.job'].create({'name': "Salary report cashier"})
        self.alice.sudo().write({'wage': 5200.0, 'retail_transport_allowance': 300.0,
                                 'job_id': job.id})
        self.bob.sudo().wage = 4000.0
        self.carol.sudo().active = False

        sheet = self._wizard('retail.report.employee.salary', self.hr)._sheet_values()

        self.assertEqual([group['name'] for group in sheet['groups']], [self.branch.name])
        row = {row['name']: row for row in sheet['groups'][0]['rows']}[self.alice.name]
        self.assertEqual((row['job'], row['hired'], row['wage'], row['transport']),
                         (job.name, date(2024, 3, 1), 5200.0, 300.0))
        self.assertNotIn(self.carol.name, [row['name'] for row in sheet['groups'][0]['rows']])
        self.assertEqual((sheet['totals']['wage'], sheet['totals']['transport']),
                         (9200.0, 300.0))
        with self.assertRaises(AccessError):
            self._wizard('retail.report.employee.salary',
                         self._user_in('ar_payroll.group_branch_accountant', 'salary.acc'))
