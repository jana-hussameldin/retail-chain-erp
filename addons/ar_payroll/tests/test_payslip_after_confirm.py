"""A confirmed payslip cannot be edited into another month's pay, and the smaller things around it.

Daily wage 6,000 / 30 = 200 where a figure depends on it.
"""
from datetime import date

from odoo.exceptions import UserError
from odoo.tests import tagged

from .test_payroll_end_to_end import PayrollCase


@tagged('post_install', '-at_install')
class TestPayslipAfterConfirm(PayrollCase):

    def _confirmed(self, **employee):
        payslip = self._payslip(self._employee(wage=5200.0, **employee))
        payslip.action_payslip_done()
        return payslip

    # ---------------------------------------------------------------- 5a

    def test_what_a_confirmed_payslip_rests_on_cannot_be_written(self):
        """A comment claimed a guard that did not exist: the insurance, the employee, the dates
        and the lines of a done payslip took any write."""
        payslip = self._confirmed()
        for values in ({'retail_insured': True}, {'retail_insurance_wage': 9000.0},
                       {'employee_id': self._employee(wage=7800.0).id},
                       {'date_to': date(2026, 9, 10)}):
            with self.assertRaises(UserError):
                payslip.write(values)
        with self.assertRaises(UserError):
            payslip.compute_sheet()
        with self.assertRaises(UserError):
            payslip.line_ids[:1].write({'amount': 1.0})
        with self.assertRaises(UserError):
            payslip.line_ids[:1].unlink()
        self.assertEqual(self._lines(payslip)['NET'], 5200.0)
        payslip.action_retail_toggle_needs_review()
        self.assertTrue(payslip.retail_needs_review, "the review flag is not a figure")

    def test_a_cancelled_payslip_still_goes_away_with_its_lines(self):
        self.env['ir.config_parameter'].sudo().set_param('payroll.allow_cancel_payslips', 'True')
        payslip = self._confirmed()
        payslip.action_payslip_cancel()
        lines = payslip.line_ids

        payslip.unlink()

        self.assertFalse(lines.exists())

    # ---------------------------------------------------------------- 5b

    def test_insurance_wage_entered_only_on_the_payslip(self):
        """Insured, with no insurance wage on the file, and 4,000 typed on the payslip as its
        help says: confirm refused "no insurance wage on file". SIEE 4,000 x 11% = 440."""
        employee = self._employee(wage=5200.0, insured=True)
        payslip = self._payslip(employee)
        payslip.retail_insurance_wage = 4000.0

        payslip.action_payslip_done()

        self.assertEqual(payslip.state, 'done')
        self.assertEqual(self._lines(payslip)['SIEE'], -440.0)
        self.assertEqual(self._lines(payslip)['NET'], 4760.0)

    # ---------------------------------------------------------------- 5c

    def test_a_month_confirmed_over_an_open_attendance_month_can_be_listed(self):
        employee = self._employee(wage=5200.0)
        self._day(employee, date(2026, 8, 24), 'deduction', 0.5)
        stamped = self._payslip(employee)
        stamped.action_payslip_done()
        clean = self._confirmed()

        search = self.env['hr.payslip'].get_views([(False, 'search')])['views']['search']['arch']
        self.assertIn('name="confirmed_before_close"', search)
        found = self.env['hr.payslip'].search([
            ('retail_confirmed_before_close', '=', True), ('id', 'in', (stamped | clean).ids)])
        self.assertEqual(found, stamped)

    # ---------------------------------------------------------------- 5f

    def test_a_days_deduction_is_in_its_employees_currency(self):
        euros = self.env.ref('base.EUR')
        euros.sudo().active = True
        company = self.env['res.company'].create({'name': "Currency Branch Co",
                                                  'currency_id': euros.id})
        employee = self._employee(wage=5200.0)
        employee.sudo().company_id = company
        day = self._day(employee, date(2026, 8, 24), 'deduction', 0.5)

        self.assertNotEqual(euros, self.env.company.currency_id)
        self.assertEqual(day.retail_currency_id, euros)

    # ---------------------------------------------------------------- P-17

    def test_a_team_leader_reads_the_days_deducted_but_not_what_they_cost(self):
        """Days times the daily wage, read over RPC, was each employee's wage (house rule 10)."""
        employee = self._employee(wage=6000.0)
        day = self._day(employee, date(2026, 8, 24), 'deduction', 0.5)
        manager = self.env['res.users'].create({
            'name': "Deduction Amount BM", 'login': 'rc_ded_amount_bm',
            'group_ids': [(6, 0, [self.env.ref('base.group_user').id,
                                  self.env.ref('ar_hr.group_team_leader').id])]})
        Day = self.Day.with_user(manager)

        self.assertFalse(Day._has_field_access(Day._fields['retail_deduction_amount'], 'read'))
        self.assertTrue(Day._has_field_access(Day._fields['deduction_days'], 'read'))
        hr = self.env['res.users'].create({
            'name': "Deduction Amount HR", 'login': 'rc_ded_amount_hr',
            'group_ids': [(6, 0, [self.env.ref('base.group_user').id,
                                  self.env.ref('hr.group_hr_user').id])]})
        self.assertEqual(day.with_user(hr).retail_deduction_amount, 100.0)

    # ---------------------------------------------------------------- 5g

    def test_waived_days_are_searched_by_whether_they_are_waived(self):
        employee = self._employee(wage=5200.0)
        waived = self._day(employee, date(2026, 8, 24), 'deduction', 0.5)
        kept = self._day(employee, date(2026, 8, 25), 'deduction', 0.5)
        self.env['retail.deduction.waiver'].create({'day_id': waived.id, 'reason': "Down."})
        Day = self.Day.with_context(active_test=False)
        mine = [('employee_id', '=', employee.id)]

        self.assertEqual(Day.search(mine + [('retail_waived', '=', True)]), waived)
        self.assertEqual(Day.search(mine + [('retail_waived', '!=', True)]), kept)
        self.assertEqual(Day.search(mine + [('retail_waived', '=', False)]), kept)
        self.assertEqual(Day.search(mine + [('retail_waiver_id', '=', False)]), kept)
        self.assertEqual(Day.search(mine + [('retail_waiver_id', '!=', False)]), waived)
