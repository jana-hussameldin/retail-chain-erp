"""Somebody who leaves inside a payroll cycle is paid through the End-of-Service Settlement, which
makes the final month's payslip itself: the run makes none for him and names
him, and the salary sheet does not list him. His attendance and his branch's close are untouched.

Daily wage 6,000 / 30 = 200; the cycle is 21 August to 20 September 2026."""
from datetime import date

from odoo.tests import tagged

from .test_payroll_end_to_end import MONTH_FROM, MONTH_TO, PayrollCase

LAST_DAY = date(2026, 9, 15)


@tagged('post_install', '-at_install')
class TestLeaversPaidBySettlement(PayrollCase):

    def setUp(self):
        super().setUp()
        self._close_attendance()
        self.stayer = self._employee(wage=6000.0)
        self.leaver = self._employee(wage=6000.0)
        self.leaver.sudo().departure_date = LAST_DAY
        self.later = self._employee(wage=6000.0)
        self.later.sudo().departure_date = date(2026, 9, 25)

    def _run(self):
        run = self.env['hr.payslip.run'].create({
            'date_start': MONTH_FROM, 'date_end': MONTH_TO,
            'retail_department_ids': [(6, 0, self.branch.ids)]})
        run.action_retail_generate()
        return run

    def test_the_run_leaves_a_leaver_inside_the_cycle_to_the_settlement(self):
        run = self._run()

        paid = run.slip_ids.employee_id
        self.assertIn(self.stayer, paid)
        self.assertNotIn(self.later, paid,
                         "a departure written down before the run, even after the cycle, goes to "
                         "the settlement (owner, 2026-11-29)")
        self.assertIn(self.later.name, run.retail_skipped_html)
        self.assertNotIn(self.leaver, paid)
        self.assertIn(self.leaver.name, run.retail_skipped_html)
        self.assertIn("paid in the end-of-service settlement", run.retail_skipped_html)
        self.assertIn(self.leaver, run._retail_employees(),
                      "still counted in the branch, whose close is untouched")

    def test_the_settlement_still_makes_and_confirms_his_final_payslip(self):
        self._run()
        settlement = self.env['retail.final.settlement'].create(
            {'employee_id': self.leaver.id, 'last_working_day': LAST_DAY})

        settlement.action_retail_attach_final_payslip()
        settlement.action_retail_settle()

        self.assertTrue(settlement.final_payslip_created_here)
        self.assertEqual(settlement.final_payslip_id.state, 'done')
        self.assertAlmostEqual(settlement.final_payslip_net, 5200.0)

    def test_the_salary_sheet_does_not_list_him(self):
        run = self._run()
        settlement = self.env['retail.final.settlement'].create(
            {'employee_id': self.leaver.id, 'last_working_day': LAST_DAY})
        settlement.action_retail_settle()
        report = self.env['retail.salary.charge.report'].create({
            'date_from': MONTH_FROM, 'date_to': MONTH_TO,
            'scope_kind': 'department', 'department_ids': [(6, 0, self.branch.ids)]})

        listed = report._salary_sheet_payslips().employee_id

        self.assertNotIn(self.leaver, listed)
        self.assertIn(self.stayer, listed)
        self.assertTrue(run.slip_ids)
