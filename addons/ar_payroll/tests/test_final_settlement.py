"""The end-of-service settlement: the three parts the system knows, and the one it refuses to invent.

The money was right up to the last payslip and hand-written after it. These assert that what the
system already holds is computed, and that the gratuity -- whose rules have not been issued -- is
not quietly given a formula.
"""
from datetime import date, timedelta

from psycopg2 import IntegrityError

from odoo import fields
from odoo.exceptions import UserError
from odoo.tests import tagged
from odoo.tools import mute_logger

from .test_payroll_end_to_end import MONTH_FROM, MONTH_TO, PayrollCase

LAST_DAY = date(2026, 9, 15)


@tagged('post_install', '-at_install')
class TestFinalSettlement(PayrollCase):

    def setUp(self):
        super().setUp()
        self.Settlement = self.env['retail.final.settlement']

    def _settlement(self, employee, **extra):
        # A final month confirmed before the settlement, unpaid unless a test says otherwise.
        values = {'employee_id': employee.id, 'last_working_day': LAST_DAY,
                  'final_month_paid': 'unpaid'}
        values.update(extra)
        return self.Settlement.create(values)

    def _settled_payslip(self, employee):
        payslip = self._payslip(employee)
        payslip.action_payslip_done()
        return payslip

    # ---------------------------------------------------------------- the final month's pay

    def test_the_final_payslip_is_found_and_its_net_carried_in(self):
        employee = self._employee(wage=6000.0)
        payslip = self._settled_payslip(employee)
        settlement = self._settlement(employee)

        settlement.action_retail_attach_final_payslip()

        self.assertEqual(settlement.final_payslip_id, payslip)
        self.assertAlmostEqual(settlement.final_payslip_net, payslip.retail_net_amount)

    def _leave_on(self, employee, day, reason='ar_hr.departure_reason_salary'):
        self.env['retail.departure'].create({'line_ids': [(0, 0, {
            'employee_id': employee.id, 'departure_date': day,
            'reason_id': self.env.ref(reason).id})]}).action_confirm()

    def _payslips_of(self, employee):
        return self.env['hr.payslip'].search([('employee_id', '=', employee.id),
                                              ('state', '!=', 'cancel')])

    def test_with_no_payslip_the_settlement_makes_the_final_month(self):
        """Owner: the settlement no longer waits for HR to confirm the last payslip. Left on
        Tuesday 15 September: 21 August to 15 September is 26 calendar days, so 26 x 6,000 / 30
        = 5,200, computed by the engine and confirmed with it."""
        employee = self._employee(wage=6000.0)
        self._leave_on(employee, LAST_DAY)
        settlement = self.Settlement.create({'employee_id': employee.id})
        self.assertEqual(settlement.last_working_day, LAST_DAY,
                         "the last working day is the recorded departure")

        settlement.action_retail_attach_final_payslip()

        payslip = settlement.final_payslip_id
        self.assertTrue(settlement.final_payslip_created_here)
        self.assertIn(payslip.state, ('draft', 'verify'), "open, not confirmed yet")
        self.assertEqual((payslip.date_from, payslip.date_to), (MONTH_FROM, MONTH_TO))
        self.assertEqual(payslip.retail_paid_working_days, 26)
        self.assertAlmostEqual(settlement.final_payslip_net, 5200.0)

        settlement.action_retail_settle()

        self.assertEqual(settlement.state, 'done')
        self.assertEqual(payslip.state, 'done')
        self.assertAlmostEqual(settlement.final_payslip_net, payslip.retail_net_amount)
        self.assertEqual(self._payslips_of(employee), payslip)

    def test_settling_with_no_payslip_makes_it_too(self):
        employee = self._employee(wage=6000.0)
        self._leave_on(employee, LAST_DAY)
        settlement = self._settlement(employee)

        settlement.action_retail_settle()

        self.assertEqual(settlement.final_payslip_id.state, 'done')
        self.assertAlmostEqual(settlement.final_payslip_net, 5200.0)

    def test_an_existing_confirmed_payslip_is_reused_not_doubled(self):
        employee = self._employee(wage=6000.0)
        payslip = self._settled_payslip(employee)
        settlement = self._settlement(employee)

        settlement.action_retail_settle()

        self.assertEqual(settlement.final_payslip_id, payslip)
        self.assertFalse(settlement.final_payslip_created_here)
        self.assertEqual(self._payslips_of(employee), payslip)

    def test_a_final_month_already_paid_is_not_paid_again(self):
        """the month was confirmed and paid with the payroll, then the
        departure was recorded inside it. HR says it was paid, and the settlement does not pay
        its net a second time; until HR says, the settlement is not settled."""
        employee = self._employee(wage=6000.0)
        payslip = self._settled_payslip(employee)
        settlement = self._settlement(employee, other_additions=100.0, other_note="Uniform",
                                      final_month_paid=False)
        settlement.action_retail_attach_final_payslip()
        self.assertTrue(settlement.final_payslip_confirmed_before)
        with self.assertRaises(UserError):
            settlement.action_retail_settle()

        net = payslip.retail_net_amount
        self.assertGreater(net, 0.0)
        settlement.final_month_paid = 'unpaid'
        with_month = settlement.total_amount
        settlement.final_month_paid = 'paid'
        self.assertAlmostEqual(with_month - settlement.total_amount, net)

        settlement.action_retail_settle()
        self.assertEqual(settlement.state, 'done')
        self.assertAlmostEqual(settlement.total_amount, with_month - net)

    def test_a_payslip_the_settlement_made_asks_nothing(self):
        employee = self._employee(wage=6000.0)
        self._leave_on(employee, LAST_DAY)
        settlement = self._settlement(employee)
        settlement.action_retail_settle()
        self.assertFalse(settlement.final_payslip_confirmed_before)
        self.assertFalse(settlement.final_month_paid, "a payslip it made asks nothing")
        self.assertAlmostEqual(settlement.final_payslip_net, 5200.0)

    def test_a_later_last_day_moves_the_contract_end_and_pays_the_days(self):
        """the last day was recorded as the 5th and corrected to the 15th.
        The contract kept ending on the 5th and the final month paid 16 days of 26."""
        employee = self._employee(wage=6000.0)
        settlement = self._settlement(employee, last_working_day=date(2026, 9, 5))
        settlement.action_retail_attach_final_payslip()
        payslip = settlement.final_payslip_id
        self.assertEqual(payslip.retail_paid_working_days, 16)

        settlement.last_working_day = LAST_DAY
        settlement.action_retail_settle()

        self.assertEqual(employee.sudo().contract_date_end, LAST_DAY)
        self.assertEqual(employee.sudo().departure_date, LAST_DAY)
        self.assertEqual(payslip.retail_paid_working_days, 26)
        self.assertAlmostEqual(settlement.final_payslip_net, 5200.0)

    def test_a_contract_ending_on_its_own_date_is_not_stretched(self):
        employee = self._employee(wage=6000.0)
        employee.sudo().contract_date_end = date(2026, 9, 10)
        settlement = self._settlement(employee)
        settlement.action_retail_attach_final_payslip()
        self.assertEqual(employee.sudo().contract_date_end, date(2026, 9, 10))

    def test_an_existing_draft_payslip_is_confirmed_with_the_settlement(self):
        employee = self._employee(wage=6000.0)
        self._leave_on(employee, LAST_DAY)
        payslip = self._payslip(employee)
        settlement = self._settlement(employee)

        settlement.action_retail_settle()

        self.assertEqual(settlement.final_payslip_id, payslip)
        self.assertFalse(settlement.final_payslip_created_here)
        self.assertEqual(payslip.state, 'done')
        self.assertEqual(self._payslips_of(employee), payslip)

    def test_a_payslip_made_after_settling_cannot_be_confirmed(self):
        employee = self._employee(wage=6000.0)
        self._leave_on(employee, LAST_DAY)
        settlement = self._settlement(employee)
        settlement.action_retail_settle()

        late = self._payslip(employee)
        with self.assertRaises(UserError):
            late.action_payslip_done()

    def test_a_settlement_records_the_departure_itself(self):
        """a settlement is made for anybody, with no earlier step to go
        through. It closes the employment itself rather than refusing, so the final month is
        still the days worked and not a whole one."""
        employee = self._employee(wage=6000.0)
        settlement = self._settlement(employee)

        settlement.action_retail_attach_final_payslip()

        self.assertEqual(employee.sudo().departure_date, LAST_DAY)
        self.assertEqual(employee.sudo().version_id.contract_date_end, LAST_DAY)
        self.assertTrue(employee.sudo().active, "leaving is a date, not an archive")
        self.assertTrue(settlement.final_payslip_id)

    def test_a_departure_date_on_an_open_contract_does_not_buy_a_whole_month(self):
        """The shape this repo has already seen: departure_date typed by hand (or carried in from
        the legacy data) while the contract stayed open. The settlement closes it rather than
        refusing, and the final month is the days worked."""
        employee = self._employee(wage=6000.0)
        employee.sudo().departure_date = LAST_DAY
        employee.sudo().version_id.contract_date_end = False
        settlement = self._settlement(employee)

        settlement.action_retail_attach_final_payslip()

        self.assertEqual(employee.sudo().version_id.contract_date_end, LAST_DAY,
                         "the open contract was closed rather than refused")
        self.assertLess(settlement.final_payslip_id.retail_net_amount, 6000.0,
                        "the final month is the days worked, not a whole month")

    def test_a_month_waiting_for_approval_is_sent_again_not_rewritten(self):
        """The month was made before the departure was recorded and sent: the approver was told
        6,000. Drawing up the settlement recomputes it to 5,200, so the figure held has to be
        replaced -- otherwise the Approve dead-ends on a payslip nobody visibly changed. Sent,
, by somebody who does not decide HR's work, and approved by HR."""
        if not self.env.ref('retail_dashboard.group_watch_only', raise_if_not_found=False):
            self.skipTest("retail_dashboard is not installed, so nobody is watch-only")
        watcher = self.env['res.users'].create({
            'name': "Settlement Watcher", 'login': 'rc_settle_watcher',
            'group_ids': [(6, 0, [self.env.ref(xmlid).id for xmlid in (
                'base.group_user', 'hr.group_hr_user',
                'retail_dashboard.group_watch_only')])]})
        finance = self._user_in('ar_hr.group_finance_manager')
        hr = self._user_in('hr.group_hr_user')
        employee = self._employee(wage=6000.0)
        payslip = self._payslip(employee)
        payslip.with_user(watcher).action_payslip_done()
        self.assertEqual(payslip.retail_gm_state, 'pending')
        self.assertAlmostEqual(payslip.retail_gm_net, 6000.0)

        self._leave_on(employee, LAST_DAY)
        settlement = self._settlement(employee)
        settlement.with_user(finance).action_retail_settle()

        self.assertEqual(settlement.final_payslip_id, payslip)
        self.assertEqual(payslip.retail_gm_state, 'pending')
        self.assertAlmostEqual(payslip.retail_gm_net, 5200.0)
        self.assertAlmostEqual(payslip.retail_gm_net, payslip.retail_net_amount)

        settlement.with_user(hr).action_retail_gm_approve()
        self.assertEqual(payslip.state, 'done')
        self.assertEqual(settlement.state, 'done')

    def test_moving_the_last_day_to_another_month_drops_the_draft_it_made(self):
        employee = self._employee(wage=6000.0)
        self._leave_on(employee, LAST_DAY)
        settlement = self._settlement(employee)
        settlement.action_retail_attach_final_payslip()
        made = settlement.final_payslip_id

        # The departure was recorded a week early, and corrected: the last day is Tuesday 22
        # September, in the next cycle.
        employee.sudo().write({'departure_date': date(2026, 9, 22),
                               'contract_date_end': date(2026, 9, 22)})
        settlement.last_working_day = date(2026, 9, 22)
        settlement.action_retail_attach_final_payslip()

        self.assertFalse(made.exists())
        self.assertEqual(settlement.final_payslip_id.date_from, date(2026, 9, 21))

    def test_the_final_payslip_of_a_settled_settlement_cannot_be_cancelled(self):
        employee = self._employee(wage=6000.0)
        self._leave_on(employee, LAST_DAY)
        settlement = self._settlement(employee)
        settlement.action_retail_settle()
        self.env['ir.config_parameter'].sudo().set_param('payroll.allow_cancel_payslips', 'True')

        with self.assertRaises(UserError):
            settlement.final_payslip_id.action_payslip_cancel()
        self.assertEqual(settlement.final_payslip_id.state, 'done')
        # Back to draft its lines are rewritten by the next compute, and the settled figures move
        # with them: the same door, and OCA leaves it open to anybody who may write on a payslip.
        with self.assertRaises(UserError):
            settlement.final_payslip_id.action_payslip_draft()
        self.assertEqual(settlement.final_payslip_id.state, 'done')

    def test_an_unpayable_employee_is_refused_when_sent_not_when_approved(self):
        hr = self._user_in('hr.group_hr_user')
        employee = self._employee(wage=6000.0)
        # Insured with no insurance wage on file: payroll cannot work out the deduction.
        employee.sudo().retail_insurance_status = 'insured'
        self._leave_on(employee, LAST_DAY)
        settlement = self._settlement(employee)

        with self.assertRaises(UserError):
            settlement.with_user(hr).action_retail_settle()
        self.assertFalse(settlement.gm_state)

    def test_one_approval_confirms_the_month_and_the_settlement(self):
        """Sent by Finance, who does not decide HR's work; HR's one approval settles both."""
        finance = self._user_in('ar_hr.group_finance_manager')
        hr = self._user_in('hr.group_hr_user')
        employee = self._employee(wage=6000.0)
        self._leave_on(employee, LAST_DAY)
        settlement = self._settlement(employee)

        settlement.with_user(finance).action_retail_settle()

        self.assertEqual(settlement.gm_state, 'pending')
        self.assertEqual(settlement.state, 'draft')
        self.assertIn(settlement.final_payslip_id.state, ('draft', 'verify'))

        settlement.with_user(hr).action_retail_gm_approve()

        self.assertEqual(settlement.state, 'done')
        self.assertEqual(settlement.final_payslip_id.state, 'done')
        self.assertEqual(len(self._payslips_of(employee)), 1)

    def test_the_advance_instalment_and_the_residual_add_up_to_the_advance(self):
        """900 in three: the final month the settlement makes takes one 300 instalment, the
        settlement the 600 left. Recovered once in full, not 300 twice."""
        employee = self._employee(wage=6000.0)
        advance = self.Charge.sudo().create({
            'employee_id': employee.id, 'charge_type': 'advance', 'amount': 900.0,
            'installment_count': 3, 'date': date(2026, 8, 21), 'reason': "Advance"})
        advance.state = 'approved'
        self._leave_on(employee, LAST_DAY)
        settlement = self._settlement(employee)

        settlement.action_retail_settle()

        self.assertAlmostEqual(settlement.advance_residual, 600.0)
        self.assertAlmostEqual(advance.amount_repaid, 900.0)
        self.assertAlmostEqual(advance.residual, 0.0)

    def test_the_draft_sent_for_approval_shows_the_total_it_settles_on(self):
        """The draft is sent with its final month still open: that month takes one instalment,
        so the draft may not take the whole advance as well. It read 900 owed against the 600
        the settlement recovers, and the approver approved a total 300 short of the one it
        paid. Sent by Finance, HR's own Settle no longer waiting."""
        finance = self._user_in('ar_hr.group_finance_manager')
        employee = self._employee(wage=6000.0)
        advance = self.Charge.sudo().create({
            'employee_id': employee.id, 'charge_type': 'advance', 'amount': 900.0,
            'installment_count': 3, 'date': date(2026, 8, 21), 'reason': "Advance"})
        advance.state = 'approved'
        self._leave_on(employee, LAST_DAY)
        settlement = self._settlement(employee)

        settlement.with_user(finance).action_retail_settle()
        self.assertEqual(settlement.gm_state, 'pending')
        draft_total = settlement.total_amount
        self.assertAlmostEqual(settlement.advance_residual, 600.0)

        settlement.action_retail_gm_approve()

        self.assertEqual(settlement.state, 'done')
        self.assertAlmostEqual(settlement.total_amount, draft_total)

    def test_a_wage_changed_on_the_settlement_is_a_wage_change_like_any(self):
        """The settlement completes a wage missing from the file, and wrote it
        in sudo: a wage already on file, changed there, skipped the approval every other wage
        change goes through. It is written as the user: HR's own change, at once and on record
, never on one's own file."""
        hr = self._user_in('hr.group_hr_user')
        employee = self._employee(wage=6000.0)
        employee.version_id.sudo().contract_date_start = False
        settlement = self._settlement(employee)

        settlement.with_user(hr).employee_wage = 9000.0

        self.assertEqual(employee.version_id.wage, 9000.0)
        self.assertTrue(self.env['retail.wage.change'].search(
            [('version_id', '=', employee.version_id.id), ('new_wage', '=', 9000.0),
             ('gm_state', '=', 'approved'), ('gm_requested_by_id', '=', hr.id)]))

        mine = self._employee(wage=6000.0)
        mine.user_id = hr
        own = self._settlement(mine)
        with self.assertRaises(UserError):
            own.with_user(hr).employee_wage = 9000.0
        self.assertEqual(mine.version_id.wage, 6000.0)

    def test_finance_cannot_change_a_wage_through_the_settlement(self):
        finance = self._user_in('ar_hr.group_finance_manager')
        employee = self._employee(wage=6000.0)
        settlement = self._settlement(employee)

        with self.assertRaises(Exception):
            settlement.with_user(finance).employee_wage = 9000.0
            settlement.flush_recordset()
        self.assertEqual(employee.version_id.sudo().wage, 6000.0)

    # ---------------------------------------------------------------- the reason, one source

    def test_the_reason_for_leaving_is_the_employees(self):
        employee = self._employee(wage=6000.0)
        self._leave_on(employee, LAST_DAY, reason='ar_hr.departure_reason_absconded')
        settlement = self._settlement(employee)

        self.assertEqual(settlement.departure_reason_id,
                         self.env.ref('ar_hr.departure_reason_absconded'))

        employee.sudo().departure_reason_id = self.env.ref('ar_hr.departure_reason_salary')
        self.assertEqual(settlement.departure_reason_id,
                         self.env.ref('ar_hr.departure_reason_salary'))
        self.assertEqual(
            self.Settlement.search([('id', '=', settlement.id),
                                    ('departure_reason_id', '=',
                                     self.env.ref('ar_hr.departure_reason_salary').id)]),
            settlement, "stored, so the list groups and filters by it")

    def test_a_settled_settlement_keeps_its_reason_when_the_person_is_rehired(self):
        employee = self._employee(wage=6000.0)
        self._leave_on(employee, LAST_DAY, reason='ar_hr.departure_reason_absconded')
        settlement = self._settlement(employee)
        settlement.action_retail_settle()
        absconded = self.env.ref('ar_hr.departure_reason_absconded')

        employee = employee.sudo().with_context(active_test=False)
        if not employee.active:
            employee.action_unarchive()
        employee.departure_reason_id = False
        self.assertEqual(settlement.departure_reason_id, absconded)

        employee.departure_reason_id = self.env.ref('ar_hr.departure_reason_salary')
        self.assertEqual(settlement.departure_reason_id, absconded)
        settlement.invalidate_recordset()
        self.assertEqual(settlement.departure_reason_id, absconded)

    # ---------------------------------------------------------------- the advance still owed

    def test_an_advance_never_fully_recovered_is_taken_off_the_settlement(self):
        """Once somebody stops having payslips, nothing else recovers what they owe."""
        employee = self._employee(wage=6000.0)
        advance = self.Charge.sudo().create({
            'employee_id': employee.id, 'charge_type': 'advance', 'amount': 1000.0,
            'installment_count': 4, 'date': date(2026, 8, 21), 'reason': "Test advance"})
        advance.state = 'approved'
        # The final payslip itself recovers this month's instalment, so what is left for the
        # settlement is the advance less that one instalment, not the whole advance.
        self._settled_payslip(employee)
        self.assertAlmostEqual(advance.residual, 750.0, msg="one 250 instalment came off")
        settlement = self._settlement(employee)
        settlement.action_retail_attach_final_payslip()

        self.assertIn(advance, settlement.advance_charge_ids)
        self.assertAlmostEqual(settlement.advance_residual, 750.0)
        self.assertAlmostEqual(
            settlement.total_amount,
            settlement.final_payslip_net + settlement.leave_cash_amount - advance.residual)

    def test_settling_records_the_advance_as_recovered_so_nobody_is_chased_afterwards(self):
        employee = self._employee(wage=6000.0)
        advance = self.Charge.sudo().create({
            'employee_id': employee.id, 'charge_type': 'advance', 'amount': 800.0,
            'installment_count': 4, 'date': date(2026, 8, 21), 'reason': "Test advance"})
        advance.state = 'approved'
        settlement = self._settlement(employee)
        self._settled_payslip(employee)
        settlement.action_retail_attach_final_payslip()

        settlement.action_retail_settle()

        self.assertEqual(settlement.state, 'done')
        self.assertAlmostEqual(advance.residual, 0.0)
        self.assertTrue(advance.is_settled)

    def test_a_fully_repaid_advance_is_not_claimed_again(self):
        employee = self._employee(wage=6000.0)
        advance = self.Charge.sudo().create({
            'employee_id': employee.id, 'charge_type': 'advance', 'amount': 500.0,
            'installment_count': 1, 'date': date(2026, 8, 21), 'reason': "Test advance"})
        advance.state = 'approved'
        self.env['retail.advance.repayment'].sudo().create({
            'advance_id': advance.id, 'amount': 500.0, 'date': date(2026, 9, 1)})
        self._settled_payslip(employee)
        settlement = self._settlement(employee)

        settlement.action_retail_attach_final_payslip()

        self.assertNotIn(advance, settlement.advance_charge_ids)
        self.assertAlmostEqual(settlement.advance_residual, 0.0)

    # ---------------------------------------------------------------- the gratuity is not invented

    def test_the_gratuity_is_zero_until_somebody_enters_it(self):
        """House rule 8: the gratuity rules have not arrived, so nothing works it out. A formula
        invented here would be indistinguishable from one the owner had approved."""
        employee = self._employee(wage=6000.0)
        self._settled_payslip(employee)
        settlement = self._settlement(employee)
        settlement.action_retail_attach_final_payslip()

        self.assertEqual(settlement.gratuity_amount, 0.0)

    def test_an_entered_gratuity_needs_a_note_saying_where_it_came_from(self):
        employee = self._employee(wage=6000.0)
        self._settled_payslip(employee)
        settlement = self._settlement(employee, gratuity_amount=9000.0)
        settlement.action_retail_attach_final_payslip()

        with self.assertRaises(UserError):
            settlement.action_retail_settle()

        settlement.gratuity_note = "Owner's instruction, two months per year of service"
        settlement.action_retail_settle()
        self.assertEqual(settlement.state, 'done')

    def test_the_other_amounts_need_a_reason_too(self):
        employee = self._employee(wage=6000.0)
        self._settled_payslip(employee)
        settlement = self._settlement(employee, other_deductions=250.0)
        settlement.action_retail_attach_final_payslip()

        with self.assertRaises(UserError):
            settlement.action_retail_settle()

    # ---------------------------------------------------------------- the total, and settling once

    def test_the_total_adds_up_to_its_parts(self):
        """Final NET 6,000 (a full month, nothing deducted) + 21 days of leave x 200 = 4,200 +
        gratuity 9,000 + other additions 100 - other deductions 40 = 19,260."""
        employee = self._employee(wage=6000.0)
        self._settled_payslip(employee)
        settlement = self._settlement(
            employee, gratuity_amount=9000.0, gratuity_note="Owner's instruction",
            other_additions=100.0, other_deductions=40.0, other_note="Uniform")
        settlement.action_retail_attach_final_payslip()

        self.assertAlmostEqual(settlement.final_payslip_net, 6000.0)
        self.assertAlmostEqual(settlement.leave_cash_amount, 4200.0)
        self.assertAlmostEqual(settlement.total_amount, 19260.0)

    def test_unused_leave_is_valued_at_the_same_daily_wage_as_the_payslip(self):
        """Two definitions of a day's pay is how a leaver gets a different rate from their own
        last payslip. 6,000 over 30: 200 a day, 21 days owed."""
        employee = self._employee(wage=6000.0)
        payslip = self._settled_payslip(employee)
        settlement = self._settlement(employee)
        settlement.action_retail_attach_final_payslip()

        self.assertAlmostEqual(payslip.retail_daily_rate, 200.0)
        self.assertAlmostEqual(settlement.daily_rate, 200.0)
        self.assertAlmostEqual(settlement.leave_days_unused, 21.0)
        self.assertAlmostEqual(settlement.leave_cash_amount, 4200.0)

    def test_one_settled_settlement_per_person_is_enforced_in_postgres(self):
        employee = self._employee(wage=6000.0)
        self._settled_payslip(employee)
        first = self._settlement(employee)
        first.action_retail_attach_final_payslip()
        first.action_retail_settle()

        second = self._settlement(employee)
        with self.assertRaises(IntegrityError):
            with mute_logger('odoo.sql_db'):
                second.sudo().write({'state': 'done'})
                self.env.flush_all()

    def test_a_cancelled_settlement_does_not_block_a_new_one(self):
        employee = self._employee(wage=6000.0)
        self._settled_payslip(employee)
        first = self._settlement(employee)
        first.action_retail_attach_final_payslip()
        first.action_retail_settle()
        first.action_retail_draft()
        first.action_retail_cancel()

        second = self._settlement(employee)
        second.action_retail_attach_final_payslip()
        second.action_retail_settle()

        self.assertEqual(second.state, 'done')

    def test_a_settled_settlement_takes_a_reference(self):
        employee = self._employee(wage=6000.0)
        self._settled_payslip(employee)
        settlement = self._settlement(employee)
        settlement.action_retail_attach_final_payslip()

        settlement.action_retail_settle()

        self.assertNotEqual(settlement.name, "/")
        self.assertIn("EOS/", settlement.name)

    def test_an_advance_repaid_elsewhere_is_not_recovered_a_second_time(self):
        """The advance figures come from a search, which @api.depends cannot watch, so a stale
        draft can show money as still owed after it was repaid on another screen. Settling must
        read the live residual, or the company takes it twice."""
        employee = self._employee(wage=6000.0)
        advance = self.Charge.sudo().create({
            'employee_id': employee.id, 'charge_type': 'advance', 'amount': 600.0,
            'installment_count': 2, 'date': date(2026, 8, 21), 'reason': "Test advance"})
        advance.state = 'approved'
        self._settled_payslip(employee)
        settlement = self._settlement(employee)
        settlement.action_retail_attach_final_payslip()
        # 600 over two instalments, one of which the final payslip already took.
        self.assertAlmostEqual(settlement.advance_residual, 300.0)

        # Repaid somewhere else, after this settlement was drawn up and read.
        self.env['retail.advance.repayment'].sudo().create({
            'advance_id': advance.id, 'amount': 300.0, 'date': date(2026, 9, 10)})

        settlement.action_retail_settle()

        self.assertAlmostEqual(advance.amount_repaid, 600.0,
                               "the residual was recovered twice")
        self.assertAlmostEqual(advance.residual, 0.0)

    def test_refresh_puts_a_stale_draft_right(self):
        employee = self._employee(wage=6000.0)
        advance = self.Charge.sudo().create({
            'employee_id': employee.id, 'charge_type': 'advance', 'amount': 600.0,
            'installment_count': 2, 'date': date(2026, 8, 21), 'reason': "Test advance"})
        advance.state = 'approved'
        self._settled_payslip(employee)
        settlement = self._settlement(employee)
        settlement.action_retail_attach_final_payslip()
        self.env['retail.advance.repayment'].sudo().create({
            'advance_id': advance.id, 'amount': 300.0, 'date': date(2026, 9, 10)})

        settlement.action_retail_refresh()

        self.assertAlmostEqual(settlement.advance_residual, 0.0)

    # ---------------------------------------------------------------- settled means frozen

    def _with_an_advance(self, amount=900.0, instalments=3):
        """A settlement whose final payslip took one instalment, leaving the rest owed."""
        employee = self._employee(wage=6000.0)
        advance = self.Charge.sudo().create({
            'employee_id': employee.id, 'charge_type': 'advance', 'amount': amount,
            'installment_count': instalments, 'date': date(2026, 8, 21), 'reason': "Advance"})
        advance.state = 'approved'
        self._settled_payslip(employee)
        settlement = self._settlement(employee)
        settlement.action_retail_attach_final_payslip()
        return settlement, advance

    def _figures(self, settlement):
        return (settlement.advance_residual, settlement.advance_charge_ids,
                settlement.total_amount, settlement.leave_days_unused)

    def test_settling_does_not_change_the_figures(self):
        """900 in three: the final payslip took 300 and 600 is owed. NET 6,000 - 300 = 5,700 +
        21 x 200 = 4,200 - 600 = 9,300, before settling, after it, and read fresh from the
        database. Settling recomputed the figures after recording the repayment, so the advance
        vanished from them and the total paid the 600 back to the leaver."""
        settlement, advance = self._with_an_advance()
        before = self._figures(settlement)
        self.assertEqual(before, (600.0, advance, 9300.0, 21.0))

        settlement.action_retail_settle()
        self.assertEqual(self._figures(settlement), before)
        self.env.invalidate_all()
        self.assertEqual(self._figures(settlement), before)
        self.assertAlmostEqual(advance.residual, 0.0)
        self.assertEqual(settlement.repayment_ids.advance_id, advance)

    def test_a_settled_settlement_does_not_move_when_its_final_payslip_does(self):
        settlement, _advance = self._with_an_advance()
        settlement.action_retail_settle()
        before = self._figures(settlement) + (settlement.final_payslip_net, settlement.daily_rate)
        self.env['ir.config_parameter'].sudo().set_param('payroll.allow_cancel_payslips', 'True')

        # Cancelled underneath the settlement that paid it, the month would be paid twice.
        with self.assertRaises(UserError):
            settlement.final_payslip_id.action_payslip_cancel()
        self.env.invalidate_all()

        self.assertEqual(
            self._figures(settlement) + (settlement.final_payslip_net, settlement.daily_rate),
            before)

    def test_what_a_settlement_was_settled_on_cannot_be_changed(self):
        settlement, _advance = self._with_an_advance()
        settlement.action_retail_settle()

        with self.assertRaises(UserError):
            settlement.write({'gratuity_amount': 5000.0, 'gratuity_note': "Later"})
        with self.assertRaises(UserError):
            settlement.with_user(self._user_in('hr.group_hr_user')).write({'state': 'draft'})

    def test_cancelling_a_settled_settlement_gives_the_advance_back(self):
        settlement, advance = self._with_an_advance()
        settlement.action_retail_settle()
        self.assertTrue(advance.is_settled)

        settlement.action_retail_cancel()

        self.assertEqual(settlement.state, 'cancel')
        self.assertFalse(settlement.repayment_ids)
        self.assertAlmostEqual(advance.residual, 600.0)
        self.assertFalse(advance.is_settled)
        self.assertAlmostEqual(settlement.advance_residual, 0.0, msg="it recovered nothing")
        with self.assertRaises(UserError):
            settlement.action_retail_cancel()

    def test_setting_a_settled_settlement_back_to_draft_gives_the_advance_back(self):
        settlement, advance = self._with_an_advance()
        settlement.action_retail_settle()

        settlement.action_retail_draft()

        self.assertAlmostEqual(advance.residual, 600.0)
        self.assertFalse(advance.is_settled)
        self.assertAlmostEqual(settlement.advance_residual, 600.0, msg="owed again")
        self.assertAlmostEqual(settlement.total_amount, 9300.0)
        settlement.action_retail_settle()
        self.assertAlmostEqual(advance.amount_repaid, 900.0, msg="recovered once, not twice")

    def test_a_settled_settlement_cannot_be_deleted(self):
        settlement, advance = self._with_an_advance()
        settlement.action_retail_settle()

        with self.assertRaises(UserError):
            settlement.unlink()

        settlement.action_retail_cancel()
        settlement.unlink()
        self.assertAlmostEqual(advance.residual, 600.0)

    # ---------------------------------------------------------------- the leave actually taken

    def _annual_leave(self, employee, start, end, state):
        return self.env['hr.leave'].sudo().with_context(leave_skip_state_check=True).create({
            'employee_id': employee.id,
            'holiday_status_id': self.env.ref('ar_leave.leave_type_annual').id,
            'request_date_from': start, 'request_date_to': end, 'state': state})

    def test_only_leave_actually_taken_reduces_the_leave_paid(self):
        """HR scenario S22, hired, last day Thursday 10 September 2026: 21 days due
        for 2026; three taken in March; three requested for 6-8 September and never approved;
        three approved for December. Owed: 21 - 3 = 18 days at 200 = 3,600. The pending and the
        December requests were taken off the cash (12 days, 2,400)."""
        employee = self._employee(wage=6000.0)
        self._annual_leave(employee, date(2026, 3, 1), date(2026, 3, 3), 'validate')
        self._annual_leave(employee, date(2026, 9, 6), date(2026, 9, 8), 'confirm')
        self._annual_leave(employee, date(2026, 12, 6), date(2026, 12, 8), 'validate')

        settlement = self._settlement(employee, last_working_day=date(2026, 9, 10))

        self.assertAlmostEqual(settlement.leave_days_unused, 18.0)
        self.assertAlmostEqual(settlement.daily_rate, 200.0)
        self.assertAlmostEqual(settlement.leave_cash_amount, 3600.0)
        self.assertFalse(settlement.leave_balance_unknown)

    def test_last_years_days_still_awaiting_a_decision_are_paid_not_dropped(self):
        """(SE-2): the settlement counted last year's carry-over only once HR had
        decided it, so a leaver lost those days while the decision waited. Carry or cash, they are
        owed either way. Confirming records the decision, so payroll does not pay them again."""
        employee = self._employee(wage=6000.0)
        carryover = self.env['retail.leave.carryover'].sudo().create({
            'employee_id': employee.id, 'year_start': date(2025, 1, 1),
            'year_end': date(2025, 12, 31), 'next_year_start': date(2026, 1, 1), 'days': 5.0})
        self.assertEqual(carryover.state, 'pending')
        self._leave_on(employee, LAST_DAY)
        settlement = self.Settlement.create({'employee_id': employee.id})

        self.assertAlmostEqual(settlement.leave_days_unused, 26.0)        # 21 due + 5 waiting

        settlement.action_retail_attach_final_payslip()
        settlement.action_retail_settle()

        self.assertEqual(settlement.state, 'done')
        self.assertEqual((carryover.state, carryover.decision), ('decided', 'carry'))
        # Worked out again, not read from the stored field: the row is now decided 'carry', and
        # must be counted once, as carried, not again as pending.
        self.assertAlmostEqual(settlement._retail_leave_owed()[0], 26.0,
                               msg="counted once, not twice")

    def _pending_carryover(self, employee, **values):
        return self.env['retail.leave.carryover'].sudo().create({
            'employee_id': employee.id, 'year_start': date(2025, 1, 1),
            'year_end': date(2025, 12, 31), 'next_year_start': date(2026, 1, 1), 'days': 5.0,
            **values})

    def test_a_set_balance_already_holds_the_pending_carry_over(self):
        """Review (SE-A): a "set the balance" adjustment fixes the whole balance from
        paper, against a figure worked out without the rows still pending. Counting those as
        well paid them twice: 21 due + 5 pending + 9 set = 35, for a paper balance of 30."""
        employee = self._employee(wage=6000.0)
        self._pending_carryover(employee)
        self.env['retail.leave.adjustment'].sudo().create({
            'employee_id': employee.id, 'balance_type': 'annual', 'method': 'set',
            'date': date(2026, 6, 1), 'target': 30.0, 'reason': "The paper balance."})
        self._leave_on(employee, LAST_DAY)

        settlement = self.Settlement.create({'employee_id': employee.id})

        self.assertAlmostEqual(settlement.leave_days_unused, 30.0)

        # Settled -- which closes the row as carried -- and set back to draft: the carried row must
        # not come back on top of the set balance.
        settlement.action_retail_attach_final_payslip()
        settlement.action_retail_settle()
        settlement._retail_do_draft()
        self.assertAlmostEqual(settlement._retail_leave_owed()[0], 30.0)

    def test_a_carry_decided_after_a_set_balance_is_not_counted_again(self):
        """Review (SE-R1): HR enters the paper balance, then decides the row still
        pending 'carry'. The paper figure already held those days; the card stays at 30."""
        employee = self._employee(wage=6000.0)
        carryover = self._pending_carryover(employee)
        self.env['retail.leave.adjustment'].sudo().create({
            'employee_id': employee.id, 'balance_type': 'annual', 'method': 'set',
            'date': date(2026, 6, 1), 'target': 30.0, 'reason': "The paper balance."})
        self.assertAlmostEqual(employee._retail_annual_balance_on(date(2026, 6, 2)), 30.0)

        carryover.sudo().write({'decision': 'carry', 'state': 'decided',
                                'decided_on': fields.Datetime.now()})

        self.assertAlmostEqual(employee._retail_annual_balance_on(date(2026, 6, 2)), 30.0)

    def test_a_carry_decided_before_the_set_balance_is_part_of_it(self):
        """The other order is the paper figure being worked out against the carried days."""
        employee = self._employee(wage=6000.0)
        self._pending_carryover(employee, decision='carry', state='decided',
                                decided_on=fields.Datetime.now() - timedelta(days=1))
        self.env['retail.leave.adjustment'].sudo().create({
            'employee_id': employee.id, 'balance_type': 'annual', 'method': 'set',
            'date': date(2026, 6, 1), 'target': 30.0, 'reason': "The paper balance."})
        self.assertAlmostEqual(employee._retail_annual_balance_on(date(2026, 6, 2)), 30.0)

    def test_settling_withdraws_a_cash_request_still_waiting_for_the_gm(self):
        """Review (SE-D): the settlement pays the days and closes the row. A cash
        request still open on the General Manager's board, approved after that, would have had
        payroll pay the same days a second time."""
        employee = self._employee(wage=6000.0)
        carryover = self._pending_carryover(employee, decision='cash', gm_state='pending')
        self._leave_on(employee, LAST_DAY)
        settlement = self.Settlement.create({'employee_id': employee.id})

        settlement.action_retail_attach_final_payslip()
        settlement.action_retail_settle()

        self.assertEqual((carryover.state, carryover.decision), ('decided', 'carry'))
        self.assertFalse(carryover.gm_state, "nothing left for the General Manager to approve")
        self.assertFalse(carryover.gm_approver, "nobody approved it")
        self.assertFalse(carryover.gm_requested_by_id)

    def test_a_leaver_owing_more_than_the_last_month_pays_is_still_settled(self):
        """Review (PAY-1): the refusal of a negative net stopped the very settlement
        built to absorb one -- a leaver has no next month to move a deduction to."""
        employee = self._employee(wage=6000.0)
        shortage = self.Charge.sudo().create({
            'employee_id': employee.id, 'charge_type': 'deduction',
            'reason_type': 'cashier_shortage', 'reason': "Till short.",
            'amount': 6000.0, 'date': date(2026, 9, 1)})
        shortage.state = 'approved'
        self._leave_on(employee, LAST_DAY)
        settlement = self.Settlement.create({'employee_id': employee.id})

        settlement.action_retail_attach_final_payslip()
        self.assertLess(settlement.final_payslip_id.retail_net_amount, 0.0)
        settlement.action_retail_settle()

        self.assertEqual(settlement.state, 'done')
        self.assertLess(settlement.final_payslip_net, 0.0)
        self.assertEqual(settlement.final_payslip_id.state, 'done')

    def _negative_final_month(self):
        employee = self._employee(wage=6000.0)
        shortage = self.Charge.sudo().create({
            'employee_id': employee.id, 'charge_type': 'deduction',
            'reason_type': 'cashier_shortage', 'reason': "Till short.",
            'amount': 6000.0, 'date': date(2026, 9, 1)})
        shortage.state = 'approved'
        self._leave_on(employee, LAST_DAY)
        settlement = self.Settlement.create({'employee_id': employee.id})
        settlement.action_retail_attach_final_payslip()
        return settlement, settlement.final_payslip_id

    def test_hr_chooses_whether_the_final_months_penalties_are_forgiven(self):
        """(PAY-R2): forgiven, the month nets as close to zero as the
        penalties allow; taken from the settlement, they stay on the month and the settlement
        nets them against what it pays."""
        employee = self._employee(wage=3000.0)                 # 100 a day over 30
        for offset in range(10):                               # 500 of penalty inside the cap
            self._day(employee, MONTH_FROM + timedelta(days=offset), 'absent', 1.5)
        shortage = self.Charge.sudo().create({
            'employee_id': employee.id, 'charge_type': 'deduction',
            'reason_type': 'cashier_shortage', 'reason': "Till short.",
            'amount': 3000.0, 'date': date(2026, 9, 1)})
        shortage.state = 'approved'
        self._leave_on(employee, LAST_DAY)
        settlement = self.Settlement.create({'employee_id': employee.id})
        settlement.action_retail_attach_final_payslip()
        forgiven = settlement.final_payslip_id.retail_net_amount

        settlement.penalty_handling = 'settle'

        taken = settlement.final_payslip_id.retail_net_amount
        self.assertLess(taken, forgiven, "the penalties stay on the month")
        self.assertAlmostEqual(settlement.final_payslip_net, taken)
        settlement.action_retail_settle()
        self.assertEqual(settlement.state, 'done')

    def test_a_draft_settlement_does_not_let_its_payslip_go_out_negative(self):
        """Review (PAY-R1, F4): only the settlement's own Settle absorbs a negative
        net. Confirmed on its own -- the payroll run, the General Manager -- it is refused."""
        settlement, payslip = self._negative_final_month()
        self.assertLess(payslip.retail_net_amount, 0.0)
        self.assertTrue(payslip.retail_net_refused, "the form warns")
        with self.assertRaises(UserError):
            payslip.action_payslip_done()
        self.assertNotEqual(payslip.state, 'done')

    def test_a_net_the_settlement_absorbed_is_not_warned_about(self):
        """The payslip of a settlement already settled is confirmed with its negative net, so the
        form must not say it cannot be."""
        settlement, payslip = self._negative_final_month()
        settlement.action_retail_settle()
        self.env.invalidate_all()                              # the form is opened afterwards
        self.assertLess(payslip.retail_net_amount, 0.0)
        self.assertFalse(payslip.retail_net_refused)

    def test_a_cancelled_settlement_does_not_let_its_payslip_go_out_negative(self):
        settlement, payslip = self._negative_final_month()
        settlement._retail_do_cancel()
        with self.assertRaises(UserError):
            payslip.action_payslip_done()

    def test_undoing_a_settlement_reopens_its_negative_final_payslip(self):
        """Nothing nets a negative month once its settlement is undone: back to draft with it."""
        settlement, payslip = self._negative_final_month()
        settlement.action_retail_settle()
        self.assertEqual(payslip.state, 'done')

        settlement._retail_do_cancel()

        self.assertEqual(payslip.state, 'draft')

    def test_forgiven_leave_is_not_taken_off_the_leave_paid(self):
        """Leave the owner forgave outside the balance (Ahmed Hamed's 7 days) is not counted on
        the card, so the cash does not count it either: 21 - 3 taken = 18, not 21 - 3 - 7."""
        employee = self._employee(wage=6000.0)
        self._annual_leave(employee, date(2026, 3, 1), date(2026, 3, 3), 'validate')
        forgiven = self._annual_leave(employee, date(2026, 4, 4), date(2026, 4, 12), 'validate')
        forgiven.sudo().retail_outside_balance = True

        settlement = self._settlement(employee, last_working_day=date(2026, 9, 10))

        self.assertAlmostEqual(settlement.leave_days_unused, 18.0)

    def test_an_unknown_leave_balance_is_said_and_stops_the_settlement(self):
        """No hire date: the leave year cannot be worked out. Zero because unknown is not zero
        because nothing is owed."""
        employee = self._employee(wage=6000.0)
        employee.sudo().hire_date = False
        self._settled_payslip(employee)
        settlement = self._settlement(employee)
        settlement.action_retail_attach_final_payslip()

        self.assertTrue(settlement.leave_balance_unknown)
        self.assertEqual(settlement.leave_days_unused, 0.0)
        with self.assertRaises(UserError):
            settlement.action_retail_settle()

        employee.sudo().hire_date = date(2024, 1, 1)
        settlement.action_retail_refresh()
        self.assertFalse(settlement.leave_balance_unknown)
        settlement.action_retail_settle()
        self.assertEqual(settlement.state, 'done')

    def test_a_daily_wage_that_does_not_divide_is_not_rounded_before_it_is_multiplied(self):
        """7,000 over 30 is 233.3333 a day; 21 days are 4,900.00. Rounded to the piastre first,
        the rate gave 4,899.93."""
        employee = self._employee(wage=7000.0)

        settlement = self._settlement(employee, last_working_day=date(2026, 10, 10))

        self.assertAlmostEqual(settlement.daily_rate, 233.3333, places=4)
        self.assertAlmostEqual(settlement.leave_cash_amount, 4900.0)

    # ---------------------------------------------------------------- where it belongs

    def test_it_belongs_to_the_employees_company_and_branch_and_stays_there(self):
        employee = self._employee(wage=6000.0)
        branch_company = self.env['res.company'].create({'name': "Settlement Branch Co"})
        employee.sudo().company_id = branch_company

        settlement = self._settlement(employee)
        self.assertEqual(settlement.company_id, branch_company)
        self.assertEqual(settlement.department_id, self.branch)

        elsewhere = self.env['hr.department'].create({
            'name': "Settlement Elsewhere", 'company_id': branch_company.id})
        employee.sudo().department_id = elsewhere
        self.env.invalidate_all()
        self.assertEqual(settlement.department_id, self.branch,
                         "a later transfer re-filed the settlement under another branch")

    # ---------------------------------------------------------------- who may see it

    def _user_in(self, xmlid):
        group = self.env.ref(xmlid)
        return self.env['res.users'].create({
            'name': xmlid, 'login': 'rc_settle_%s_%s' % (xmlid, group.id),
            'group_ids': [(6, 0, [self.env.ref('base.group_user').id, group.id])]})

    def test_hr_the_general_manager_and_finance_keep_the_access_they_had(self):
        employee = self._employee(wage=6000.0)
        settlement = self._settlement(employee)
        expected = {
            'hr.group_hr_user': ('read', 'write', 'create'),
            'hr.group_hr_manager': ('read', 'write', 'create', 'unlink'),
            'ar_hr.group_ceo': ('read', 'write', 'create', 'unlink'),
            'ar_hr.group_finance_manager': ('read', 'write', 'create'),
        }
        for xmlid, allowed in expected.items():
            mine = settlement.with_user(self._user_in(xmlid))
            for operation in ('read', 'write', 'create', 'unlink'):
                self.assertEqual(mine.has_access(operation), operation in allowed,
                                 "%s %s" % (xmlid, operation))

    def test_a_branch_role_sees_no_settlement_even_with_an_access_row(self):
        """Today no branch role has an access row. The rule is what keeps it that way the day one
        is added for some other reason: leavers' pay is not branch business."""
        employee = self._employee(wage=6000.0)
        settlement = self._settlement(employee)
        manager = self._user_in('ar_hr.group_team_leader')
        self.assertFalse(settlement.with_user(manager).has_access('read'))

        self.env['ir.model.access'].create({
            'name': "a future branch access row",
            'model_id': self.env.ref('ar_payroll.model_retail_final_settlement').id,
            'group_id': self.env.ref('ar_hr.group_team_leader').id,
            'perm_read': True})

        Settlement = self.env['retail.final.settlement'].with_user(manager)
        self.assertFalse(Settlement.search([('id', '=', settlement.id)]))
        self.assertFalse(settlement.with_user(manager).has_access('read'))

    # ---------------------------------------------------------------- the owner's review,

    def test_a_draft_is_numbered_when_drawn_up(self):
        """: a draft read "/" until it was settled."""
        settlement = self._settlement(self._employee(wage=6000.0))
        self.assertIn("EOS/", settlement.name)

    def test_a_missing_contract_start_is_the_hire_date(self):
        """The file showed the hire date and the settlement said there was no contract start."""
        employee = self._employee(wage=6000.0, start=date(2025, 2, 1))
        employee.version_id.sudo().contract_date_start = False

        self._settlement(employee)

        self.assertEqual(employee.version_id.contract_date_start, date(2025, 2, 1))

    def test_the_wage_entered_on_the_settlement_goes_to_the_file(self):
        """: no wage on file, entered here, worked out at once."""
        employee = self._employee(wage=0.0)
        settlement = self._settlement(employee)
        self.assertTrue(settlement.file_gaps)
        self.assertFalse(settlement.daily_rate)

        settlement.employee_wage = 6000.0

        self.assertEqual(employee.version_id.wage, 6000.0)
        self.assertFalse(settlement.file_gaps)
        self.assertTrue(settlement.daily_rate)

    def test_a_reason_chosen_here_is_kept_and_written_to_the_file(self):
        """."""
        employee = self._employee(wage=6000.0)
        self._settled_payslip(employee)
        settlement = self._settlement(employee)
        self.assertFalse(settlement.departure_on_file)
        absconded = self.env.ref('ar_hr.departure_reason_absconded')

        settlement.departure_reason_id = absconded
        settlement.action_retail_attach_final_payslip()
        settlement.action_retail_settle()

        self.assertEqual(settlement.departure_reason_id, absconded)
        self.assertEqual(employee.departure_reason_id, absconded)
        self.assertEqual(employee.departure_date, LAST_DAY)


@tagged('post_install', '-at_install')
class TestSettlementSetByHand(PayrollCase):
    """any item of the settlement's pay can be changed by hand, with the
    reason -- the final month's lines on its payslip, the settlement's own figures beside the
    system's."""

    def setUp(self):
        super().setUp()
        self.employee = self._employee(wage=6000.0)
        self.settlement = self.env['retail.final.settlement'].create(
            {'employee_id': self.employee.id, 'last_working_day': LAST_DAY})
        self.settlement.action_retail_attach_final_payslip()
        self.Correction = self.env['retail.final.settlement.correction']

    def _set(self, item, value, reason="Agreed with the employee"):
        return self.Correction.create({'settlement_id': self.settlement.id, 'item': item,
                                       'value': value, 'reason': reason})

    def test_the_daily_wage_and_the_leave_days_are_set_by_hand(self):
        settlement = self.settlement
        system_days = settlement.leave_days_unused
        system_rate = settlement.daily_rate
        self._set('leave_days_unused', 10.0)
        self._set('daily_rate', 250.0)
        self.assertEqual((settlement.leave_days_unused, settlement.daily_rate), (10.0, 250.0))
        self.assertEqual((settlement.leave_days_unused_system, settlement.daily_rate_system),
                         (system_days, system_rate))
        self.assertAlmostEqual(settlement.leave_cash_amount, 2500.0)

        again = self._set('leave_days_unused', 12.0, "Recounted")
        self.assertEqual(settlement.correction_ids.filtered(
            lambda c: c.item == 'leave_days_unused'), again, "set again, it replaces")
        self.assertEqual(again.system_value, system_days)
        self.assertAlmostEqual(settlement.leave_cash_amount, 3000.0)

        again.unlink()
        self.assertEqual(settlement.leave_days_unused, system_days, "back to the system's")

    def test_a_reason_is_needed_and_a_settled_one_is_not_changed(self):
        with self.assertRaises(UserError):
            self._set('daily_rate', 250.0, reason="  ")
        correction = self._set('daily_rate', 250.0)
        with self.assertRaises(UserError):
            correction.write({'value': 300.0})
        self.settlement.action_retail_settle()
        with self.assertRaises(UserError):
            self._set('leave_days_unused', 1.0)

    def test_a_line_of_the_final_month_is_corrected_on_its_payslip(self):
        settlement = self.settlement
        before = settlement.final_payslip_net
        self.assertTrue(settlement.final_payslip_open)
        self.assertTrue(settlement.final_payslip_line_ids)
        settlement.write({'final_payslip_adjustment_ids': [(0, 0, {
            'kind': 'deduction', 'amount': 200.0,
            'reason': "Overtime of 5 September counted twice"})]})
        self.assertAlmostEqual(settlement.final_payslip_net, before - 200.0)
        self.assertAlmostEqual(settlement.final_payslip_id.retail_net_amount,
                               before - 200.0, msg="the payslip and the settlement agree")

    def test_the_final_month_net_is_set_by_hand_when_its_payslip_is_confirmed(self):
        employee = self._employee(wage=6000.0)
        payslip = self._payslip(employee)
        payslip.action_payslip_done()
        settlement = self.env['retail.final.settlement'].create(
            {'employee_id': employee.id, 'last_working_day': LAST_DAY,
             'final_month_paid': 'unpaid'})
        settlement.action_retail_attach_final_payslip()
        self.assertFalse(settlement.final_payslip_open)
        self.Correction.create({'settlement_id': settlement.id, 'item': 'final_payslip_net',
                                'value': 1000.0, 'reason': "Paid in part in cash"})
        self.assertAlmostEqual(settlement.final_payslip_net, 1000.0)
        self.assertAlmostEqual(settlement.final_payslip_net_system,
                               payslip.retail_net_amount)
        settlement.action_retail_settle()
        self.assertAlmostEqual(settlement.final_payslip_net, 1000.0, msg="kept once settled")
