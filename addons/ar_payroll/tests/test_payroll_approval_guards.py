"""What is approved is what gets paid, and nothing but the approver's own action approves it.

Each test here is a gap the audit found: a context key that stood in for an approval, a
payslip that moved after it was sent, a settlement a watch-only reader could cancel, money a
cancelled or late-confirmed payslip never carried, and a deduction outside the employment. The
approver was the General Manager then; HR approves its own work at once, so what
is sent for approval here comes from somebody who does not decide HR's work -- Finance on a
settlement, a reader holding HR's group only to watch -- and HR approves it.
"""
from datetime import date, timedelta
from unittest.mock import patch

from odoo.exceptions import AccessError, UserError
from odoo.tests import tagged

from .test_payroll_end_to_end import MONTH_FROM, MONTH_TO, PayrollCase

NEXT_FROM, NEXT_TO = date(2026, 9, 21), date(2026, 10, 20)


@tagged('post_install', '-at_install')
class TestPayrollApprovalGuards(PayrollCase):

    def setUp(self):
        super().setUp()
        self.hr_user = self._user('hr.group_hr_user', 'rc_guard_hr')
        self.gm = self._user('ar_hr.group_ceo', 'rc_guard_gm')
        # Who still sends for approval: Finance on a settlement, and on a payslip somebody holding
        # HR's group only to watch (self._watch_only).
        self.finance = self._user('ar_hr.group_finance_manager', 'rc_guard_finance_mgr')
        # The advance tests sit on the owner's cap; pinned so they do not move with a database
        # where the company has tuned it.
        self.env['ir.config_parameter'].sudo().set_param('ar_payroll.advance_max_percent', '20')

    def _user(self, group, login, *more):
        groups = [self.env.ref('base.group_user'), self.env.ref(group)]
        groups += [self.env.ref(xmlid) for xmlid in more]
        return self.env['res.users'].create({
            'name': login, 'login': login, 'group_ids': [(6, 0, [g.id for g in groups])]})

    def _watch_only(self, login):
        """The owner as he is set up: the CEO and HR groups, to read everything, and watch-only."""
        if not self.env.ref('retail_dashboard.group_watch_only', raise_if_not_found=False):
            self.skipTest("retail_dashboard is not installed, so nobody is watch-only")
        return self._user('ar_hr.group_ceo', login, 'hr.group_hr_user',
                          'retail_dashboard.group_watch_only')

    # ---------------------------------------------------------------- no context approves

    def test_the_approving_context_key_confirms_no_payslip(self):
        payslip = self._payslip(self._employee(wage=5200.0))

        payslip.with_user(self._watch_only('rc_guard_watch_key')).with_context(
            retail_gm_approving=True).action_payslip_done()

        self.assertNotEqual(payslip.state, 'done')
        self.assertEqual(payslip.retail_gm_state, 'pending')

    def test_the_approving_context_key_applies_no_wage(self):
        version = self._employee(wage=5200.0).sudo().version_id

        version.with_user(self._watch_only('rc_guard_watch_wage')).with_context(
            retail_gm_approving=True).write({'wage': 99999.0})

        self.assertEqual(version.wage, 5200.0)
        self.assertTrue(self.env['retail.wage.change'].search(
            [('version_id', '=', version.id), ('gm_state', '=', 'pending')]))

    def test_a_watch_only_reader_confirms_no_payslip(self):
        owner = self._watch_only('rc_guard_owner')
        payslip = self._payslip(self._employee(wage=5200.0))

        payslip.with_user(owner).action_payslip_done()

        self.assertNotEqual(payslip.state, 'done', "he reads what the GM reads, not approves it")
        with self.assertRaises(UserError):
            payslip.with_user(owner).action_retail_gm_approve()

    def test_hr_cannot_mark_a_payslip_approved_by_writing_it(self):
        payslip = self._payslip(self._employee(wage=5200.0))

        with self.assertRaises(UserError):
            payslip.with_user(self.hr_user).write({'retail_gm_state': 'approved'})

    def test_hr_cannot_confirm_a_payslip_by_writing_its_state(self):
        """(SEC-2): state='done' written straight skipped the General Manager and
        everything confirming settles, so the next month took the same deductions again."""
        payslip = self._payslip(self._employee(wage=5200.0))

        for state in ('done', 'cancel', 'verify'):
            with self.subTest(state=state), self.assertRaises(UserError):
                payslip.with_user(self.hr_user).write({'state': state})
        self.assertEqual(payslip.state, 'draft')

    def test_a_default_state_in_the_context_makes_no_confirmed_payslip(self):
        """Review (SEC2-01): the create guard read the values only, and a missing
        state is filled from default_state in the context afterwards."""
        employee = self._employee(wage=5200.0)

        payslip = self.env['hr.payslip'].with_user(self.hr_user).with_context(
            default_state='done').create({
                'employee_id': employee.id, 'date_from': MONTH_FROM, 'date_to': MONTH_TO})

        self.assertEqual(payslip.state, 'draft')

    def test_no_default_in_the_context_makes_a_payslip_look_approved(self):
        """The other keys stripped with default_state: a payslip created
        with a General Manager's approval nobody gave, or with figures nobody confirmed."""
        employee = self._employee(wage=5200.0)

        payslip = self.env['hr.payslip'].with_user(self.hr_user).with_context(
            default_retail_gm_state='approved', default_retail_gm_net=99.0,
            default_retail_confirmed_figures={'net': 1}).create({
                'employee_id': employee.id, 'date_from': MONTH_FROM, 'date_to': MONTH_TO})

        self.assertNotEqual(payslip.retail_gm_state, 'approved')
        self.assertFalse(payslip.retail_gm_net)
        self.assertFalse(payslip.retail_confirmed_figures)

    def test_no_payslip_is_created_already_confirmed(self):
        employee = self._employee(wage=5200.0)

        with self.assertRaises(UserError):
            self.env['hr.payslip'].with_user(self.hr_user).create({
                'employee_id': employee.id, 'date_from': MONTH_FROM, 'date_to': MONTH_TO,
                'state': 'done'})

    def test_a_confirmed_payslip_is_not_reopened(self):
        payslip = self._payslip(self._employee(wage=5200.0))
        payslip.with_user(self.hr_user).action_payslip_done()
        self.assertEqual(payslip.state, 'done')

        with self.assertRaises(UserError):
            payslip.with_user(self.hr_user).write({'state': 'draft'})
        # The header has no button for it, but OCA's method is callable over RPC.
        with self.assertRaises(UserError):
            payslip.with_user(self.hr_user).action_payslip_draft()
        self.assertEqual(payslip.state, 'done')

    def test_computing_still_moves_a_payslip_on(self):
        """The guard stops a state written by hand, not OCA's own steps."""
        payslip = self._payslip(self._employee(wage=5200.0))

        payslip.with_user(self.hr_user).compute_sheet()

        self.assertEqual(payslip.state, 'verify')

    # ---------------------------------------------------------------- what was sent is paid

    def test_a_payslip_waiting_for_approval_cannot_be_adjusted(self):
        payslip = self._payslip(self._employee(wage=5200.0))
        payslip.with_user(self._watch_only('rc_guard_watch_adjust')).action_payslip_done()
        self.assertEqual(payslip.retail_gm_state, 'pending')

        with self.assertRaises(UserError):
            self.env['retail.payslip.adjustment'].with_user(self.hr_user).create({
                'payslip_id': payslip.id, 'kind': 'addition', 'amount': 20000.0,
                'reason': "After it was sent"})
        with self.assertRaises(UserError):
            payslip.with_user(self.hr_user).write({'retail_insurance_wage': 9000.0})

    def test_a_net_that_moved_after_sending_is_refused_back_not_paid(self):
        employee = self._employee(wage=5200.0)
        payslip = self._payslip(employee)
        payslip.with_user(self._watch_only('rc_guard_watch_net')).action_payslip_done()
        sent = payslip.retail_gm_net
        self.assertAlmostEqual(sent, payslip.retail_net_amount)

        # Something behind the figures moved without touching the payslip itself.
        self._day(employee, date(2026, 8, 25), 'deduction', 1.0)
        with self.assertRaisesRegex(UserError, 'has to be sent again'):
            payslip.with_user(self.hr_user).action_retail_gm_approve()

        self.assertNotEqual(payslip.state, 'done')

    def test_hr_approving_what_it_was_sent_pays_it(self):
        payslip = self._payslip(self._employee(wage=5200.0))
        payslip.with_user(self._watch_only('rc_guard_watch_pay')).action_payslip_done()

        payslip.with_user(self.hr_user).action_retail_gm_approve()

        self.assertEqual(payslip.state, 'done')
        self.assertEqual(payslip.retail_gm_state, 'approved')

    # ---------------------------------------------------------------- wage changes

    def test_retyping_a_held_wage_corrects_the_waiting_change(self):
        version = self._employee(wage=5200.0).sudo().version_id
        watcher = self._watch_only('rc_guard_watch_retype')

        version.with_user(watcher).write({'wage': 6000.0})
        version.with_user(watcher).write({'wage': 6500.0})

        changes = self.env['retail.wage.change'].search([('version_id', '=', version.id)])
        self.assertEqual(len(changes), 1, "one contract, one question to the approver")
        self.assertEqual(changes.new_wage, 6500.0)

    def _assert_held(self, employee, new_version):
        self.assertEqual(new_version.wage, 5200.0)
        self.assertEqual(employee.sudo().version_id.wage, 5200.0, "the wage the payslip reads")
        changes = self.env['retail.wage.change'].search(
            [('version_id.employee_id', '=', employee.id), ('gm_state', '=', 'pending')])
        self.assertEqual(len(changes), 1)
        self.assertEqual(changes.new_wage, 99999.0)

    def test_a_version_created_directly_with_another_wage_waits_for_approval(self):
        employee = self._employee(wage=5200.0)
        old = employee.sudo().version_id
        old.date_version = date(2026, 1, 1)

        new = self.env['hr.version'].with_user(self._watch_only('rc_guard_watch_new')).create({
            'employee_id': employee.id, 'date_version': date.today(), 'wage': 99999.0})

        self._assert_held(employee, new)

    def test_a_version_copied_with_another_wage_waits_for_approval(self):
        employee = self._employee(wage=5200.0)
        old = employee.sudo().version_id
        old.date_version = date(2026, 1, 1)

        new = old.with_user(self._watch_only('rc_guard_watch_copy')).copy(
            {'wage': 99999.0, 'date_version': date.today()})

        self._assert_held(employee, new)

    def test_the_gm_creates_a_version_with_a_new_wage_directly(self):
        employee = self._employee(wage=5200.0)
        employee.sudo().version_id.date_version = date(2026, 1, 1)

        gm = self._user('ar_hr.group_ceo', 'rc_guard_gm_hr', 'hr.group_hr_user')

        new = self.env['hr.version'].with_user(gm).create({
            'employee_id': employee.id, 'date_version': date.today(), 'wage': 6000.0})

        self.assertEqual(new.wage, 6000.0)

    def test_the_new_wage_is_not_written_in_the_employees_chatter(self):
        """The branch account reads the employee's chatter, and never sees pay."""
        employee = self._employee(wage=5200.0)
        version = employee.sudo().version_id

        version.with_user(self.hr_user).write({'wage': 6000.0})

        bodies = ' '.join(employee.sudo().message_ids.mapped(lambda m: str(m.body)))
        self.assertNotIn('6,000', bodies)
        change = self.env['retail.wage.change'].search([('version_id', '=', version.id)])
        self.assertIn('6,000', ' '.join(change.message_ids.mapped(lambda m: str(m.body))))

    # ---------------------------------------------------------------- settlements

    def _settlement(self):
        employee = self._employee(wage=5200.0)
        self._payslip(employee).action_payslip_done()
        settlement = self.env['retail.final.settlement'].create(
            {'employee_id': employee.id, 'last_working_day': date(2026, 9, 15),
             'final_month_paid': 'unpaid'})
        settlement.action_retail_attach_final_payslip()
        return settlement

    def test_a_watch_only_reader_cannot_settle_cancel_or_redraft(self):
        owner = self._watch_only('rc_guard_owner_settle')
        settlement = self._settlement()

        with self.assertRaises(AccessError):
            settlement.with_user(owner).action_retail_settle()
        settlement.action_retail_settle()
        for action in ('action_retail_cancel', 'action_retail_draft'):
            with self.assertRaises(AccessError):
                getattr(settlement.with_user(owner), action)()
        self.assertEqual(settlement.state, 'done')

    def test_a_read_only_viewer_cannot_cancel_a_settlement(self):
        viewer = self._user('ar_hr.group_executive_viewer', 'rc_guard_viewer')
        settlement = self._settlement()
        settlement.action_retail_settle()

        with self.assertRaises(AccessError):
            settlement.with_user(viewer).action_retail_cancel()
        self.assertEqual(settlement.state, 'done')

    def test_hr_still_cancels_a_draft_settlement(self):
        settlement = self._settlement()

        settlement.with_user(self.hr_user).action_retail_cancel()

        self.assertEqual(settlement.state, 'cancel')

    def test_hr_cancels_a_settled_settlement_and_anybody_else_asks(self):
        settlement = self._settlement()
        settlement.action_retail_settle()

        action = settlement.with_user(self.finance).action_retail_cancel()
        self.assertEqual(action['res_model'], 'retail.settlement.undo')
        self.assertEqual(settlement.state, 'done')

        settlement.with_user(self.hr_user).action_retail_cancel()
        self.assertEqual(settlement.state, 'cancel')

    def _sent_settlement(self):
        """A settlement Finance sent for approval, its final month not yet confirmed."""
        employee = self._employee(wage=5200.0)
        settlement = self.env['retail.final.settlement'].create(
            {'employee_id': employee.id, 'last_working_day': date(2026, 9, 15)})
        settlement.with_user(self.finance).action_retail_settle()
        self.assertEqual(settlement.gm_state, 'pending')
        self.assertEqual(settlement.state, 'draft')
        return settlement

    def test_a_settlement_waiting_for_approval_cannot_be_raised(self):
        settlement = self._sent_settlement()

        with self.assertRaises(UserError):
            settlement.with_user(self.finance).write(
                {'gratuity_amount': 50000.0, 'gratuity_note': "After it was sent"})
        with self.assertRaises(UserError):
            self.env['retail.payslip.adjustment'].with_user(self.hr_user).create({
                'payslip_id': settlement.final_payslip_id.id, 'kind': 'addition',
                'amount': 20000.0, 'reason': "After it was sent"})

    def test_hr_approving_a_settlement_pays_what_it_was_sent(self):
        settlement = self._sent_settlement()
        sent = settlement.total_amount

        settlement.with_user(self.hr_user).action_retail_gm_approve()

        self.assertEqual(settlement.state, 'done')
        self.assertAlmostEqual(settlement.total_amount, sent)

    def test_a_settlement_that_moved_after_sending_is_refused_back_not_paid(self):
        settlement = self._sent_settlement()

        # Something behind the final month moved without touching the settlement itself.
        self._day(settlement.employee_id, date(2026, 9, 1), 'deduction', 1.0)
        with self.assertRaisesRegex(UserError, 'has to be sent again'):
            settlement.with_user(self.hr_user).action_retail_gm_approve()

        self.assertEqual(settlement.state, 'draft')

    # ---------------------------------------------------------------- money no payslip carried

    def _travel(self, employee, date_to):
        other = self.env['hr.department'].create({
            'name': "Guard Other Branch",
            'parent_id': self.env.ref('ar_hr.branches_department').id})
        request = self.env['retail.travel.allowance.request'].sudo().create({
            'employee_id': employee.id, 'travel_type': 'branch',
            'date_from': date_to, 'date_to': date_to,
            'purpose': "Covering the other branch.",
            'from_department_id': self.branch.id, 'to_department_id': other.id,
            'transfer_allowance': 100.0, 'branch_meal_allowance': 100.0,
        })
        request.write({'state': 'approved'})
        return request

    def test_cancelling_a_payslip_makes_its_travel_owed_again(self):
        employee = self._employee(wage=5200.0)
        request = self._travel(employee, date(2026, 9, 1))
        payslip = self._payslip(employee)
        payslip.action_payslip_done()
        self.assertEqual(request.state, 'paid')
        self.env['ir.config_parameter'].sudo().set_param('payroll.allow_cancel_payslips', 'True')

        payslip.action_payslip_cancel()

        self.assertEqual(request.state, 'approved')
        self.assertFalse(request.payslip_id)
        again = self._payslip(employee)
        self.assertIn(request, again.retail_travel_ids, "the month redone pays it")

    def test_a_deduction_approved_after_its_month_was_paid_reaches_the_next_payslip(self):
        employee = self._employee(wage=5200.0)
        self._payslip(employee).action_payslip_done()
        late = self.Charge.sudo().create({
            'employee_id': employee.id, 'charge_type': 'deduction',
            'reason_type': 'cashier_shortage', 'reason': "Till short, approved late.",
            'amount': 300.0, 'date': date(2026, 9, 15)})
        late.state = 'approved'

        following = self._payslip(employee, NEXT_FROM, NEXT_TO)

        self.assertIn(late, following.retail_charge_ids)
        following.action_payslip_done()
        self.assertEqual(late.state, 'posted')
        self.assertEqual(late.payslip_id, following)

    def test_a_deduction_of_an_unpaid_earlier_month_stays_with_that_month(self):
        """Nothing settled that month yet: its own payslip carries it, not this one too."""
        employee = self._employee(wage=5200.0)
        charge = self.Charge.sudo().create({
            'employee_id': employee.id, 'charge_type': 'deduction',
            'reason_type': 'cashier_shortage', 'reason': "Till short.",
            'amount': 300.0, 'date': date(2026, 9, 15)})
        charge.state = 'approved'

        following = self._payslip(employee, NEXT_FROM, NEXT_TO)

        self.assertNotIn(charge, following.retail_charge_ids)

    def test_a_journey_approved_after_its_month_was_paid_reaches_the_next_payslip(self):
        employee = self._employee(wage=5200.0)
        self._payslip(employee).action_payslip_done()
        late = self._travel(employee, date(2026, 9, 18))

        following = self._payslip(employee, NEXT_FROM, NEXT_TO)

        self.assertIn(late, following.retail_travel_ids)

    # ---------------------------------------------------------------- the employment window

    def test_no_absence_is_deducted_before_the_contract_starts(self):
        employee = self._employee(wage=5200.0, start=date(2026, 9, 1))
        employee.sudo().hire_date = date(2026, 8, 24)
        self._day(employee, date(2026, 8, 25), 'deduction', 1.5)
        self._day(employee, date(2026, 9, 5), 'deduction', 0.5)

        payslip = self._payslip(employee)

        self.assertEqual(payslip.retail_lateness_days, 0.5)

    def test_no_absence_is_deducted_after_the_departure(self):
        employee = self._employee(wage=5200.0)
        self._day(employee, date(2026, 9, 1), 'deduction', 0.5)
        self._day(employee, date(2026, 9, 17), 'deduction', 1.5)
        employee.sudo().departure_date = date(2026, 9, 16)

        payslip = self._payslip(employee)

        self.assertEqual(payslip.retail_lateness_days, 0.5)

    def test_a_leaver_is_paid_to_the_departure_whether_or_not_the_contract_was_closed(self):
        """(DE-02): the basic stopped at the contract's end only, so a leaver
        whose contract was left open was paid the whole month (owner: never). Two people who left
        on the same day are paid the same."""
        left_open = self._employee(wage=5200.0)
        left_open.sudo().departure_date = date(2026, 9, 16)
        closed = self._employee(wage=5200.0)
        closed.sudo().departure_date = date(2026, 9, 16)
        closed.sudo().version_id.contract_date_end = date(2026, 9, 16)

        open_basic = self._payslip(left_open).retail_basic_amount
        closed_basic = self._payslip(closed).retail_basic_amount

        self.assertLess(open_basic, 5200.0, "not the whole month")
        self.assertAlmostEqual(open_basic, closed_basic)

    # ---------------------------------------------------------------- the advance's 10%

    def _advance_line_ok(self, payslip):
        # English labels on purpose: looking a check up by its source text on a database running
        # in Arabic is the mistake that failed seven tests on staging.
        checks = payslip.with_context(lang='en_US')._retail_regulation_checks()
        return next(ok for label, ok, _detail in checks if 'Article 113' in label)

    def test_an_advance_taken_once_in_its_month_is_not_a_loan(self):
        """an advance is taken once, in its month -- that month's wage paid
        early, under the owner's 20% cap, outside Article 113's 10% for loans."""
        employee = self._employee(wage=5000.0)
        advance = self.Charge.sudo().create({
            'employee_id': employee.id, 'charge_type': 'advance', 'reason_type': 'advance',
            'reason': "Advance.", 'amount': 1000.0, 'date': date(2026, 8, 25)})   # 20%, once
        advance.state = 'approved'
        payslip = self._payslip(employee)
        payslip.compute_sheet()

        self.assertFalse(advance.installment_above_legal_share)
        self.assertTrue(self._advance_line_ok(payslip))

    def test_a_confirmed_payslip_is_checked_against_what_it_took(self):
        """Review (PAY-4): read from the advance's schedule as it stands today, a
        fully repaid advance showed nothing, and the payslip the General Manager signs passed
        whatever it took. A confirmed payslip is checked against its own repayments."""
        employee = self._employee(wage=5000.0)
        advance = self.Charge.sudo().create({
            'employee_id': employee.id, 'charge_type': 'advance', 'reason_type': 'advance',
            'reason': "Advance.", 'amount': 1200.0, 'date': date(2026, 8, 25),
            'installment_count': 2,                                             # 600 a month, 12%
            'approved_hr_by': self.env.uid, 'approved_gm_by': self.env.uid})
        advance.state = 'approved'
        first = self._payslip(employee)
        first.action_payslip_done()
        self._payslip(employee, NEXT_FROM, NEXT_TO).action_payslip_done()
        self.assertAlmostEqual(advance.residual, 0.0, msg="repaid in full by now")

        self.assertFalse(self._advance_line_ok(first), "it took 600, above 10% of 5,000")

    def test_a_short_month_lengthens_the_schedule_instead_of_loading_the_last(self):
        """Review (PAY-5): an instalment taken in part used up a whole slot, so the
        last one carried the whole shortfall, above 10%. The schedule goes by the amount repaid."""
        employee = self._employee(wage=5000.0)
        advance = self.Charge.sudo().create({
            'employee_id': employee.id, 'charge_type': 'advance', 'reason_type': 'advance',
            'reason': "Advance.", 'amount': 900.0, 'date': date(2026, 8, 25),
            'installment_count': 3})                                            # 300 a month
        advance.state = 'approved'
        Repayment = self.env['retail.advance.repayment'].sudo()
        for amount in (100.0, 300.0):              # a short month, then a full one
            Repayment.create({'advance_id': advance.id, 'date': date(2026, 9, 20),
                              'amount': amount})

        self.assertAlmostEqual(advance._retail_installment_due(date(2026, 11, 20)), 300.0,
                               msg="a regular instalment, not the 500 left")
        Repayment.create({'advance_id': advance.id, 'date': date(2026, 11, 20), 'amount': 300.0})
        self.assertAlmostEqual(advance._retail_installment_due(date(2026, 12, 20)), 200.0)

    def test_an_advance_in_instalments_above_ten_percent_is_still_flagged(self):
        employee = self._employee(wage=5000.0)
        advance = self.Charge.sudo().create({
            'employee_id': employee.id, 'charge_type': 'advance', 'reason_type': 'advance',
            'reason': "Advance.", 'amount': 1600.0, 'date': date(2026, 8, 25),
            'installment_count': 2,                                             # 800 a month, 16%
            # Above the owner's 20%, so approved the way production approves one: by HR and the
            # General Manager. Without them the cap's own constraint refuses it first.
            'approved_hr_by': self.env.uid, 'approved_gm_by': self.env.uid})
        advance.state = 'approved'
        payslip = self._payslip(employee)
        payslip.compute_sheet()

        self.assertTrue(advance.installment_above_legal_share)
        self.assertFalse(self._advance_line_ok(payslip))

    # ---------------------------------------------------------------- never a negative salary

    def test_the_advance_gives_way_and_what_it_did_not_take_is_still_owed(self):
        """the net never goes below zero. The advance gives way first, and
        confirming records only what was deducted, so the rest is still owed -- not forgiven."""
        employee = self._employee(wage=3000.0)                 # 100 a day over 30
        for offset in range(25):                               # unpaid days, no penalty share
            self._day(employee, MONTH_FROM + timedelta(days=offset), 'absent', 1.0)
        advance = self.Charge.sudo().create({
            'employee_id': employee.id, 'charge_type': 'advance', 'reason_type': 'advance',
            'reason': "Advance.", 'amount': 600.0, 'date': date(2026, 8, 25)})
        advance.state = 'approved'
        payslip = self._payslip(employee)

        self.assertAlmostEqual(payslip.retail_net_amount, 0.0)
        self.assertAlmostEqual(payslip.retail_advance_amount, 500.0)

        payslip.action_payslip_done()

        self.assertEqual(payslip.state, 'done')
        self.assertAlmostEqual(advance.amount_repaid, 500.0)
        self.assertAlmostEqual(advance.residual, 100.0, msg="still owed, not forgiven")

        # The next month takes what this one held back, and the advance is then settled.
        following = self._payslip(employee, NEXT_FROM, NEXT_TO)
        self.assertAlmostEqual(following.retail_advance_amount, 100.0)
        following.action_payslip_done()
        self.assertAlmostEqual(advance.residual, 0.0)
        self.assertEqual(advance.state, 'posted')

    def test_the_penalties_give_way_when_there_is_no_advance_to(self):
        """The floor's second step: no advance, so the penalties still inside Article 143's five
        days are forgiven as far as the net needs -- and no further."""
        employee = self._employee(wage=3000.0)                 # 100 a day over 30
        for offset in range(26):                               # 1.5 each: 1 unpaid, 0.5 penalty
            self._day(employee, MONTH_FROM + timedelta(days=offset), 'absent', 1.5)
        payslip = self._payslip(employee)

        # 3,900 deducted for the days, penalties 1,300 of which 800 is over the cap and given
        # back: the net is -100 before the floor. Forgiving 100 more brings it to 0.
        self.assertAlmostEqual(payslip.retail_net_amount, 0.0)
        self.assertAlmostEqual(payslip.retail_penalty_cap_relief, 900.0)

    def test_the_penalties_give_way_to_what_the_later_layers_take(self):
        """The floor runs after every layer: unpaid leave taken off after
        the attendance days pushes the net lower, and the penalties forgiven grow with it. Inside
        the base computation the floor ran before the leave and forgave too little."""
        employee = self._employee(wage=3000.0)
        for offset in range(10):                               # 15 days, 5 of them penalty
            self._day(employee, MONTH_FROM + timedelta(days=offset), 'absent', 1.5)
        before = self._payslip(employee)
        relief_before = before.retail_penalty_cap_relief
        before.unlink()

        self.env['hr.leave'].sudo().with_context(leave_skip_state_check=True).create({
            'employee_id': employee.id,
            'holiday_status_id': self.env.ref('ar_leave.leave_type_unpaid').id,
            'retail_unpaid_reason': 'personal', 'state': 'validate',
            'request_date_from': MONTH_FROM + timedelta(days=12), 'request_date_to': MONTH_TO})
        payslip = self._payslip(employee)

        self.assertAlmostEqual(payslip.retail_net_amount, 0.0)
        self.assertGreater(payslip.retail_penalty_cap_relief, relief_before)

    def test_a_recovery_bigger_than_the_month_is_refused_not_paid_negative(self):
        """A till shortage is money owed and cannot be taken in part, so the payslip is refused
        rather than confirmed with a net below zero."""
        employee = self._employee(wage=3000.0)
        shortage = self.Charge.sudo().create({
            'employee_id': employee.id, 'charge_type': 'deduction',
            'reason_type': 'cashier_shortage', 'reason': "Till short.",
            'amount': 4000.0, 'date': date(2026, 9, 1)})
        shortage.state = 'approved'
        payslip = self._payslip(employee)
        self.assertLess(payslip.retail_net_amount, 0.0)

        with self.assertRaises(UserError):
            payslip.action_payslip_done()
        self.assertNotEqual(payslip.state, 'done')

    # ---------------------------------------------------------------- the month's request

    def test_the_payroll_request_follows_its_payslips_and_drops_a_stale_signature(self):
        finance = self._user('ar_expense_approval.group_expense_approver', 'rc_guard_finance')
        close = self.env['retail.attendance.month.close'].create({
            'date_from': MONTH_FROM, 'date_to': MONTH_TO, 'department_id': self.branch.id})
        close.with_user(self.gm).action_close()
        request = close.expense_approval_id
        self.assertEqual(request.total_amount, 0.0)
        request.with_user(finance).action_approve()
        self.assertEqual(request.approved_finance_by, finance)

        payslip = self._payslip(self._employee(wage=5200.0))
        payslip.action_payslip_done()

        self.assertAlmostEqual(request.total_amount, payslip.retail_net_amount, places=2)
        self.assertFalse(request.approved_finance_by,
                         "his signature was given on zero, not on this figure")

    def test_confirm_all_brings_the_request_up_to_date_once(self):
        """Refreshed after every payslip, 157 of them ran past the server's limit."""
        close = self.env['retail.attendance.month.close'].create({
            'date_from': MONTH_FROM, 'date_to': MONTH_TO, 'department_id': self.branch.id})
        close.with_user(self.gm).action_close()
        request = close.expense_approval_id
        run = self.env['hr.payslip.run'].create({'date_start': MONTH_FROM, 'date_end': MONTH_TO})
        slips = self._payslip(self._employee(wage=5200.0)) | self._payslip(self._employee(wage=6100.0))
        slips.write({'payslip_run_id': run.id})
        slips.compute_sheet()

        Payslip = type(self.env['hr.payslip'])
        with patch.object(Payslip, '_retail_refresh_expense_requests', autospec=True,
                          side_effect=Payslip._retail_refresh_expense_requests) as refresh:
            run.action_retail_confirm_all()

        self.assertEqual(set(slips.mapped('state')), {'done'})
        self.assertEqual(refresh.call_count, 1)
        self.assertAlmostEqual(request.total_amount, sum(slips.mapped('retail_net_amount')),
                               places=2)

    def _decided_month(self):
        close = self.env['retail.attendance.month.close'].create({
            'date_from': MONTH_FROM, 'date_to': MONTH_TO, 'department_id': self.branch.id})
        close.with_user(self.gm).action_close()
        close.expense_approval_id.sudo().write({'state': 'approved'})
        return close

    def test_no_payslip_is_confirmed_into_a_month_finance_has_decided(self):
        """Finance signed the month at zero, then 900,000 of payslips were confirmed into it with
        no request covering them."""
        close = self._decided_month()
        payslip = self._payslip(self._employee(wage=5200.0))

        with self.assertRaisesRegex(UserError, 'Finance has already decided'):
            payslip.action_payslip_done()
        self.assertNotEqual(payslip.state, 'done')
        self.assertEqual(close.expense_approval_id.total_amount, 0.0)

    def test_a_decided_request_shows_the_detail_it_was_decided_on(self):
        close = self._decided_month()
        summary = close._retail_payroll_summary()
        with patch.object(type(summary), '_refresh_breakdown') as rebuilt:
            close._retail_expense_detail_action()
        rebuilt.assert_not_called()

    def test_a_watch_only_reader_gives_no_expense_signature(self):
        owner = self._watch_only('rc_guard_owner_expense')
        request = self.env['retail.expense.approval']._retail_raise_request(
            expense_type='payroll', description="Guard month", period_from=MONTH_FROM,
            period_to=MONTH_TO, total_amount=1000.0)

        with self.assertRaises(UserError):
            request.with_user(owner).action_approve()
        self.assertFalse(request.approved_gm_by)
