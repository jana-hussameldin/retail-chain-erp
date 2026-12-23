"""What is approved after its month's payslip was confirmed is carried by the next payslip, once.

A deduction, a journey or an hour of overtime approved the day after HR confirmed its month used
to fall between two payslips: the confirmed one is never recomputed, and the next one looked only
at its own dates. Picked up late rather than refused: refusing would leave the hours worked or the
journey made unpaid, with nowhere to put them but a manual adjustment.
"""
from datetime import date, datetime, timedelta

from odoo.tests import tagged

from .test_payroll_end_to_end import MONTH_FROM, PayrollCase

NEXT_FROM, NEXT_TO = date(2026, 9, 21), date(2026, 10, 20)


@tagged('post_install', '-at_install')
class TestLateApprovals(PayrollCase):

    def setUp(self):
        super().setUp()
        self.employee = self._employee(wage=5200.0)

    def _overtime(self, shift_day, hours=3.0, amount=90.0):
        start = datetime.combine(shift_day, datetime.min.time()) + timedelta(hours=6)
        record = self.env['hr.attendance'].sudo().create({
            'employee_id': self.employee.id,
            'check_in': start, 'check_out': start + timedelta(hours=12)})
        record.write({'retail_shift_day': shift_day, 'retail_overtime_state': 'approved',
                      'retail_overtime_hours': hours, 'retail_overtime_amount': amount})
        return record

    def _confirmed_month(self):
        payslip = self._payslip(self.employee)
        payslip.action_payslip_done()
        self.assertEqual(payslip.state, 'done')
        return payslip

    def test_overtime_approved_after_its_month_is_paid_by_the_next_payslip(self):
        first = self._confirmed_month()
        late = self._overtime(MONTH_FROM + timedelta(days=5))

        following = self._payslip(self.employee, NEXT_FROM, NEXT_TO)
        self.assertAlmostEqual(following.retail_overtime_amount, 90.0)
        following.action_payslip_done()
        self.assertEqual(late.retail_payslip_id, following)
        self.assertAlmostEqual(first.retail_overtime_amount, 0.0)

        third = self._payslip(self.employee, date(2026, 10, 21), date(2026, 11, 20))
        self.assertAlmostEqual(third.retail_overtime_amount, 0.0, msg="paid once")

    def test_overtime_paid_in_its_own_month_is_not_paid_again(self):
        paid = self._overtime(MONTH_FROM + timedelta(days=5))
        first = self._confirmed_month()
        self.assertEqual(paid.retail_payslip_id, first)
        following = self._payslip(self.employee, NEXT_FROM, NEXT_TO)
        self.assertAlmostEqual(following.retail_overtime_amount, 0.0)

    def test_cancelling_the_payslip_makes_its_overtime_owed_again(self):
        self.env['ir.config_parameter'].sudo().set_param('payroll.allow_cancel_payslips', 'True')
        paid = self._overtime(MONTH_FROM + timedelta(days=5))
        first = self._confirmed_month()
        first.action_payslip_cancel()
        self.assertFalse(paid.retail_payslip_id)
        again = self._payslip(self.employee)
        self.assertAlmostEqual(again.retail_overtime_amount, 90.0)

    def test_an_earlier_open_month_keeps_its_own_overtime(self):
        """Nobody settled the earlier month yet: its own payslip pays it, not this one."""
        self._overtime(MONTH_FROM + timedelta(days=5))
        following = self._payslip(self.employee, NEXT_FROM, NEXT_TO)
        self.assertAlmostEqual(following.retail_overtime_amount, 0.0)

    def test_a_deduction_approved_after_its_month_is_taken_by_the_next_payslip(self):
        self._confirmed_month()
        charge = self.Charge.create({
            'employee_id': self.employee.id, 'charge_type': 'deduction',
            'reason_type': 'cashier_shortage', 'reason': "Till short.", 'amount': 120.0,
            'date': MONTH_FROM + timedelta(days=5)})
        charge.write({'state': 'approved'})
        following = self._payslip(self.employee, NEXT_FROM, NEXT_TO)
        self.assertIn(charge, following.retail_charge_ids)
        following.action_payslip_done()
        self.assertEqual(charge.state, 'posted')
        self.assertEqual(charge.payslip_id, following)

    def test_a_journey_approved_after_its_month_is_paid_by_the_next_payslip(self):
        self._confirmed_month()
        other = self.env['hr.department'].create({
            'name': "Late Approval Other Branch",
            'parent_id': self.env.ref('ar_hr.branches_department').id})
        journey = self.env['retail.travel.allowance.request'].sudo().create({
            'employee_id': self.employee.id, 'travel_type': 'branch',
            'from_department_id': self.branch.id, 'to_department_id': other.id,
            'date_from': date(2026, 9, 1), 'date_to': date(2026, 9, 2),
            'purpose': "Cover the other branch",
            'transfer_allowance': 100.0, 'branch_meal_allowance': 100.0})
        journey.write({'state': 'approved'})
        following = self._payslip(self.employee, NEXT_FROM, NEXT_TO)
        self.assertIn(journey, following.retail_travel_ids)
        following.action_payslip_done()
        self.assertEqual(journey.state, 'paid')
        self.assertEqual(journey.payslip_id, following)
