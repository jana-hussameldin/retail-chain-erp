"""The fixed transport allowance is paid for the days of the month the person was employed
, over the same 30-day month as the wage:
allowance / 30 x the calendar days employed, 30 for a whole month, and the payslip says so.

The month is 21 August to 20 September 2026: 31 calendar days, counted as 30.
"""
from datetime import date

from odoo.tests import tagged

from .test_payroll_end_to_end import PayrollCase


@tagged('post_install', '-at_install')
class TestTransportProration(PayrollCase):

    def test_a_full_month_pays_the_whole_allowance(self):
        payslip = self._payslip(self._employee(wage=5200.0, transport=600.0))
        self.assertAlmostEqual(self._lines(payslip)['TRANSPORT'], 600.0)
        self.assertEqual(payslip.retail_transport_days, 30)
        self.assertEqual(payslip.retail_transport_period_days, 30)
        self.assertIn("whole month", payslip.retail_transport_detail)

    def test_a_joiner_is_paid_for_the_days_from_joining(self):
        """Joined 6 September: 6 to 20 September is 15 days. 600 / 30 x 15 = 300."""
        employee = self._employee(wage=5200.0, transport=600.0, start=date(2026, 9, 6))
        payslip = self._payslip(employee)
        self.assertAlmostEqual(payslip.retail_transport_allowance_amount, 300.0)
        self.assertAlmostEqual(self._lines(payslip)['TRANSPORT'], 300.0)
        self.assertEqual(payslip.retail_transport_days, 15)
        self.assertEqual(payslip.retail_transport_detail, "600.00 ÷ 30 × 15 days = 300.00")

    def test_a_leaver_is_paid_up_to_the_last_day(self):
        """Left on 4 September, with no contract end on file: 21 August to 4 September is 15
        days, so 300 again."""
        employee = self._employee(wage=5200.0, transport=600.0)
        employee.sudo().departure_date = date(2026, 9, 4)
        payslip = self._payslip(employee)
        self.assertAlmostEqual(payslip.retail_transport_allowance_amount, 300.0)
        self.assertEqual(payslip.retail_transport_days, 15)

    def test_no_allowance_on_the_file_pays_none_but_still_pays_the_journeys(self):
        employee = self._employee(wage=5200.0, start=date(2026, 9, 6))
        other = self.env['hr.department'].create({
            'name': "Transport Other Branch",
            'parent_id': self.env.ref('ar_hr.branches_department').id})
        journey = self.env['retail.travel.allowance.request'].sudo().create({
            'employee_id': employee.id, 'travel_type': 'branch',
            'from_department_id': self.branch.id, 'to_department_id': other.id,
            'date_from': date(2026, 9, 8), 'date_to': date(2026, 9, 9),
            'purpose': "Cover the other branch",
            'transfer_allowance': 100.0, 'branch_meal_allowance': 100.0})
        journey.write({'state': 'approved'})
        payslip = self._payslip(employee)
        self.assertEqual(payslip.retail_transport_allowance_amount, 0.0)
        self.assertFalse(payslip.retail_transport_detail)
        self.assertAlmostEqual(self._lines(payslip)['TRANSPORT'], 200.0,
                               msg="a journey is an expense paid in full, not prorated")

    def test_a_confirmed_payslip_keeps_its_figure_and_its_explanation(self):
        employee = self._employee(wage=5200.0, transport=600.0, start=date(2026, 9, 6))
        payslip = self._payslip(employee)
        payslip.action_payslip_done()
        employee.version_id.sudo().retail_transport_allowance = 930.0
        self.env.invalidate_all()
        self.assertAlmostEqual(payslip.retail_transport_allowance_amount, 300.0)
        self.assertEqual(payslip.retail_transport_detail, "600.00 ÷ 30 × 15 days = 300.00")

    def test_the_transport_line_explains_itself(self):
        employee = self._employee(wage=5200.0, transport=600.0, start=date(2026, 9, 6))
        payslip = self._payslip(employee)
        line = payslip.line_ids.filtered(lambda l: l.code == 'TRANSPORT')
        action = line.action_retail_details()
        self.assertIn("600.00 ÷ 30 × 15 days = 300.00", action['params']['message'])
        details = self.env['retail.salary.charge.report']._statement_details(
            payslip, self.Day.browse(), 0.0, {})
        self.assertIn("600.00 ÷ 30 × 15 days = 300.00", details['TRANSPORT'])

    def test_a_thirty_day_month_counts_the_same(self):
        """21 September to 20 October, joined 6 October: 15 days before it, 15 paid."""
        employee = self._employee(wage=5200.0, transport=600.0, start=date(2026, 10, 6))
        payslip = self._payslip(employee, date(2026, 9, 21), date(2026, 10, 20))
        self.assertEqual(payslip.retail_transport_period_days, 30)
        self.assertEqual(payslip.retail_transport_detail, "600.00 ÷ 30 × 15 days = 300.00")

    def test_a_short_month_is_still_thirty_days(self):
        """21 February to 20 March 2027 is 28 days: a whole month there is still 30, and a
        joiner on 6 March is paid the 15 days employed -- 600 / 30 x 15 = 300."""
        employee = self._employee(wage=5200.0, transport=600.0, start=date(2027, 3, 6))
        payslip = self._payslip(employee, date(2027, 2, 21), date(2027, 3, 20))
        self.assertEqual(payslip.retail_transport_detail, "600.00 ÷ 30 × 15 days = 300.00")
        self.assertEqual(payslip.retail_paid_working_days, 15)
