"""Change 3: the month's payroll run is closed after its corrections and final
settlements, and shows what the month cost.

Closing is refused while a correction recorded up to the month's end is a draft, or while somebody
who left inside the month has no settled final settlement. The cycle is 21 August to 20 September
2026."""
from datetime import date

from odoo.exceptions import UserError
from odoo.tests import tagged

from .test_payroll_corrections import LAST_DAY, CorrectionCase
from .test_payroll_end_to_end import MONTH_FROM, MONTH_TO

IN_THE_MONTH = date(2026, 9, 10)
NEXT_MONTH = date(2026, 9, 25)


@tagged('post_install', '-at_install')
class TestMonthCostClose(CorrectionCase):

    def setUp(self):
        super().setUp()
        self.run = self.env['hr.payslip.run'].create({
            'date_start': MONTH_FROM, 'date_end': MONTH_TO,
            'retail_department_ids': [(6, 0, self.branch.ids)]})
        self.employee = self._employee(wage=6000.0)
        self.paid = self._payslip(self.employee)
        self.paid.payslip_run_id = self.run
        self.paid.action_payslip_done()
        self.paid._retail_stamp_paid(MONTH_TO, 'cash')

    def _draft_correction(self, day):
        correction = self._correction(self.employee, self.paid, approve=False)
        correction.date = day
        return correction

    def _leaver(self, department=None):
        leaver = self._employee(wage=6000.0)
        if department:
            leaver.department_id = department
        leaver.version_id.sudo().write({'retail_payment_method': 'cash'})
        return leaver

    def _settled(self, leaver):
        settlement = self.Settlement.create({
            'employee_id': leaver.id, 'last_working_day': LAST_DAY})
        settlement.action_retail_settle()
        self.assertEqual(settlement.state, 'done')
        return settlement

    def _refused(self, *names):
        with self.assertRaises(UserError) as caught:
            self.run.close_payslip_run()
        for name in names:
            self.assertIn(name, str(caught.exception))
        self.assertEqual(self.run.state, 'draft')

    # ------------------------------------------------------------------ corrections

    def test_a_draft_correction_of_the_month_holds_the_close(self):
        correction = self._draft_correction(IN_THE_MONTH)
        self.assertIn(self.employee.name, self.run.retail_close_blockers)
        self._refused("correction", self.employee.name)

        correction.action_approve()
        self.run.close_payslip_run()
        self.assertEqual(self.run.state, 'close')

    def test_a_cancelled_correction_does_not_hold_it(self):
        self._draft_correction(IN_THE_MONTH).state = 'cancel'
        self.run.close_payslip_run()
        self.assertEqual(self.run.state, 'close')

    def test_a_correction_recorded_after_the_month_is_the_next_months(self):
        self._draft_correction(NEXT_MONTH)
        self.assertFalse(self.run.retail_close_blockers)
        self.run.close_payslip_run()
        self.assertEqual(self.run.state, 'close')

    # ------------------------------------------------------------------ final settlements

    def test_a_leaver_without_a_settled_settlement_holds_the_close(self):
        leaver = self._leaver()
        leaver.sudo().departure_date = LAST_DAY
        self._refused("final settlement", leaver.name)

        self._settled(leaver)
        self.run.close_payslip_run()
        self.assertEqual(self.run.state, 'close')

    def test_a_draft_settlement_of_the_month_holds_the_close(self):
        leaver = self._leaver()
        self.Settlement.create({'employee_id': leaver.id, 'last_working_day': LAST_DAY})
        self._refused("final settlement", leaver.name)

    def test_somebody_who_left_in_another_month_does_not_hold_it(self):
        leaver = self._leaver()
        leaver.sudo().departure_date = NEXT_MONTH
        self.run.close_payslip_run()
        self.assertEqual(self.run.state, 'close')

    def test_a_leaver_of_a_branch_outside_the_run_does_not_hold_it(self):
        other = self.env['hr.department'].create({
            'name': "Month Cost Other Branch",
            'parent_id': self.env.ref('ar_hr.branches_department').id})
        leaver = self._leaver(department=other)
        leaver.sudo().departure_date = LAST_DAY
        self.run.close_payslip_run()
        self.assertEqual(self.run.state, 'close')

    # ------------------------------------------------------------------ what the month cost

    def test_the_month_cost_is_the_payroll_and_the_final_settlements(self):
        leaver = self._leaver()
        settlement = self._settled(leaver)
        self.run.invalidate_recordset()

        payroll = self.run.retail_net_total
        self.assertTrue(payroll)
        self.assertAlmostEqual(self.run.retail_cost_payroll, payroll)
        self.assertAlmostEqual(self.run.retail_cost_settlements, settlement.total_amount)
        self.assertAlmostEqual(self.run.retail_cost_total,
                               payroll + settlement.total_amount)

    def test_corrections_carried_this_month_are_shown(self):
        following_run = self.env['hr.payslip.run'].create({
            'date_start': date(2026, 9, 21), 'date_end': date(2026, 10, 20),
            'retail_department_ids': [(6, 0, self.branch.ids)]})
        following = self._payslip(self.employee, date(2026, 9, 21), date(2026, 10, 20))
        following.payslip_run_id = following_run
        self._correction(self.employee, self.paid, 300.0)
        self._correction(self.employee, self.paid, 100.0, 'from_employee')
        following.action_payslip_done()
        following_run.invalidate_recordset()

        self.assertAlmostEqual(following_run.retail_cost_corrections, 200.0)

    # ------------------------------------------------------------------ review,

    def test_no_path_round_the_button_closes_the_month(self):
        self._draft_correction(IN_THE_MONTH)
        with self.assertRaises(UserError):
            self.run.write({'state': 'close'})
        self.assertEqual(self.run.state, 'draft')

    def test_a_draft_forgotten_in_an_earlier_month_holds_only_that_month(self):
        self._draft_correction(date(2026, 8, 1))
        self.assertFalse(self.run.retail_close_blockers)
        self.run.close_payslip_run()
        self.assertEqual(self.run.state, 'close')

    def test_a_settlement_cancelled_for_somebody_owed_nothing_lets_it_close(self):
        leaver = self._leaver()
        leaver.sudo().departure_date = LAST_DAY
        self.Settlement.create({'employee_id': leaver.id, 'last_working_day': LAST_DAY}
                               ).action_retail_cancel()
        self.run.close_payslip_run()
        self.assertEqual(self.run.state, 'close')

    def test_corrections_paid_with_their_payslip_are_in_the_month_cost(self):
        unpaid = self._payslip(self._employee(wage=5000.0))
        unpaid.payslip_run_id = self.run
        unpaid.action_payslip_done()
        self._correction(unpaid.employee_id, unpaid, 300.0)
        self.run.invalidate_recordset()

        self.assertAlmostEqual(self.run.retail_cost_payroll,
                               self.run.retail_net_total + 300.0)
        self.assertAlmostEqual(self.run.retail_cost_corrections, 300.0)
