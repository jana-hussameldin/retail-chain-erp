"""A confirmed payslip says what it paid, on every screen and for as long as anybody looks.

Confirming moves the very records the live figures are read from: the approved deductions become
posted, the last instalment of an advance leaves nothing owed, the journeys become paid. A figure
recomputed from them afterwards described a month nobody was paid -- the header said 3,400 net on a
payslip whose NET line paid 2,800, and the settlement built on it paid 600 too much.

The figures below are worked by hand. A day is the wage over 30.
"""
from datetime import date

from odoo.tests import tagged

from .test_payroll_end_to_end import MONTH_FROM, MONTH_TO, PayrollCase

NEXT_FROM, NEXT_TO = date(2026, 9, 21), date(2026, 10, 20)


@tagged('post_install', '-at_install')
class TestConfirmedPayslipFigures(PayrollCase):

    def _approved_charge(self, employee, **values):
        charge = self.Charge.sudo().create(dict({
            'employee_id': employee.id, 'charge_type': 'deduction',
            'reason_type': 'cashier_shortage', 'reason': "Till short."}, **values))
        charge.state = 'approved'
        return charge

    def _leave_on(self, employee, day):
        """Archive somebody through the Departures screen, the way HR records a leaver."""
        reason = self.env['hr.departure.reason'].search([], limit=1)
        self.env['retail.departure'].create({'line_ids': [(0, 0, {
            'employee_id': employee.id, 'departure_date': day,
            'reason_id': reason.id})]}).action_confirm()

    # ---------------------------------------------------------------- HR scenario S14

    def test_the_final_payslip_reads_what_it_paid_and_the_settlement_pays_it(self):
        """S14: 600 advance in two instalments, a 300 till shortage in the final month, a leaver
        whose last day is Saturday 10 October.

        Final payslip, 21 September - 20 October at 6,000 / 30 = 200 a day: 21 September to 10
        October is 20 calendar days paid.
          BASIC 20 x 200 = 4,000; PEN -300; ADV -300 (the second instalment); NET 3,400.
        Settlement: 3,400 + 21 days of leave x 200 = 4,200 + gratuity 2,000 - other 100 = 9,500.
        """
        employee = self._employee(wage=6000.0)
        advance = self.Charge.sudo().create({
            'employee_id': employee.id, 'charge_type': 'advance', 'reason_type': 'advance',
            'reason': "Advance.", 'amount': 600.0, 'date': date(2026, 8, 25),
            'installment_count': 2})
        advance.state = 'approved'
        self._payslip(employee).action_payslip_done()
        self.assertAlmostEqual(advance.amount_repaid, 300.0)
        self._approved_charge(employee, amount=300.0, date=date(2026, 10, 5))
        self._leave_on(employee, date(2026, 10, 10))

        final = self._payslip(employee, NEXT_FROM, NEXT_TO)
        self.assertEqual(self._lines(final), {
            'BASIC': 4000.0, 'GROSS': 4000.0, 'PEN': -300.0, 'ADV': -300.0, 'NET': 3400.0})
        self.assertAlmostEqual(final.retail_taxable_amount, 3700.0, msg="the advance is not")
        final.action_payslip_done()
        self.env.invalidate_all()

        self.assertAlmostEqual(final.retail_net_amount, 3400.0)
        self.assertAlmostEqual(final.retail_gross_amount, 4000.0)
        self.assertAlmostEqual(final.retail_total_deductions, 600.0)
        self.assertAlmostEqual(final.retail_penalty_amount, 300.0)
        self.assertAlmostEqual(final.retail_advance_amount, 300.0)
        self.assertAlmostEqual(final.retail_taxable_amount, 3700.0,
                               msg="a figure with no line of its own moved after confirming")
        self.assertEqual(final.retail_paid_working_days, 20)

        settlement = self.env['retail.final.settlement'].create({
            'employee_id': employee.id, 'last_working_day': date(2026, 10, 10),
            'gratuity_amount': 2000.0, 'gratuity_note': "HR letter 12/10",
            'other_deductions': 100.0, 'other_note': "Uniform not returned"})
        settlement.action_retail_attach_final_payslip()
        settlement.action_retail_refresh()

        self.assertAlmostEqual(settlement.final_payslip_net, 3400.0)
        self.assertAlmostEqual(settlement.leave_cash_amount, 4200.0)
        self.assertAlmostEqual(settlement.advance_residual, 0.0)
        self.assertAlmostEqual(settlement.total_amount, 9500.0)

    def test_what_a_confirmed_payslip_carried_still_opens_from_it(self):
        """The lists behind the PEN and ADV lines, and the statements to sign, read them: once
        the deductions were posted they used to come back empty."""
        employee = self._employee(wage=5200.0)
        shortage = self._approved_charge(employee, amount=300.0, date=date(2026, 9, 1))
        advance = self.Charge.sudo().create({
            'employee_id': employee.id, 'charge_type': 'advance', 'reason_type': 'advance',
            'reason': "Advance.", 'amount': 400.0, 'date': date(2026, 8, 25)})
        advance.state = 'approved'
        payslip = self._payslip(employee)

        payslip.action_payslip_done()
        self.env.invalidate_all()

        self.assertEqual(payslip.retail_charge_ids, shortage)
        self.assertEqual(payslip.retail_advance_ids, advance)
        self.assertAlmostEqual(payslip.retail_charge_total, 300.0)

    # ---------------------------------------------------------------- HR scenario S16a

    def test_a_journey_paid_by_the_payslip_stays_in_its_gross(self):
        """S16a: 300 fixed transport and a 200 journey that ended in the month. GROSS 5,700, of
        which taxable 5,500 (the journey is an expense); tax (66,000 - 20,000 - 40,000) x 10% /
        12 = 50, borne by the company. Confirming marks the journey paid, and the gross on a
        later screen used to drop to 5,500 with it."""
        employee = self._employee(wage=5200.0, transport=300.0)
        other = self.env['hr.department'].create({
            'name': "Payroll E2E Other Branch",
            'parent_id': self.env.ref('ar_hr.branches_department').id})
        journey = self.env['retail.travel.allowance.request'].sudo().create({
            'employee_id': employee.id, 'travel_type': 'branch',
            'from_department_id': self.branch.id, 'to_department_id': other.id,
            'date_from': date(2026, 9, 1), 'date_to': date(2026, 9, 2),
            'purpose': "Cover the other branch",
            'transfer_allowance': 100.0, 'branch_meal_allowance': 100.0})
        journey.write({'state': 'approved'})
        payslip = self._payslip(employee)
        self.assertEqual(self._lines(payslip)['GROSS'], 5700.0)
        self.assertEqual(self._lines(payslip)['TAX'], 50.0)

        payslip.action_payslip_done()
        self.env.invalidate_all()

        self.assertEqual(journey.state, 'paid')
        self.assertAlmostEqual(payslip.retail_gross_amount, 5700.0)
        self.assertAlmostEqual(payslip.retail_transport_amount, 500.0)
        self.assertAlmostEqual(payslip.retail_travel_total, 200.0)
        self.assertAlmostEqual(payslip.retail_taxable_amount, 5500.0)
        self.assertAlmostEqual(payslip.retail_net_amount, 5700.0)

    # ---------------------------------------------------------------- HR scenario S18a

    def test_the_runs_net_total_is_what_its_payslips_paid(self):
        """S18a: one employee, a 100 penalty. NET 5,100, and the run's Net Total read on a later
        screen said 5,200 -- the penalty had moved to posted and the live figure dropped it."""
        employee = self._employee(wage=5200.0)
        self._approved_charge(employee, reason_type='penalty', amount=100.0,
                              date=date(2026, 9, 1))
        self._close_attendance()
        run = self.env['hr.payslip.run'].create({
            'date_start': MONTH_FROM, 'date_end': MONTH_TO,
            'retail_department_ids': [(6, 0, self.branch.ids)]})
        run.action_retail_generate()
        run.action_retail_confirm_all()
        self.env.invalidate_all()

        self.assertEqual(self._lines(run.slip_ids)['NET'], 5100.0)
        self.assertAlmostEqual(run.slip_ids.retail_net_amount, 5100.0)
        self.assertAlmostEqual(run.retail_net_total, 5100.0)

    def test_the_confirmed_figures_survive_the_records_behind_them_changing(self):
        """Nothing that happens to the sources afterwards reaches a decided month: here the
        overtime is re-paired away and the wage is raised on the same contract version."""
        employee = self._employee(wage=6000.0)
        overtime = self.env['hr.attendance'].sudo().create({
            'employee_id': employee.id,
            'check_in': '2026-09-01 06:00:00', 'check_out': '2026-09-01 17:00:00'})
        overtime.write({'retail_shift_day': date(2026, 9, 1),
                        'retail_overtime_state': 'approved',
                        'retail_overtime_hours': 2.0,
                        'retail_overtime_amount': 50.0})
        payslip = self._payslip(employee)
        payslip.action_payslip_done()

        overtime.write({'retail_overtime_state': 'refused'})
        employee.version_id.sudo().wage = 7800.0
        self.env.invalidate_all()

        self.assertAlmostEqual(payslip.retail_overtime_amount, 50.0)
        self.assertAlmostEqual(payslip.retail_overtime_hours, 2.0)
        self.assertAlmostEqual(payslip.retail_daily_rate, 200.0)
        self.assertAlmostEqual(payslip.retail_net_amount, 6050.0)
