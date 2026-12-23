"""Undoing a settled settlement.

Cancelling a settled settlement, or setting it back to draft, puts the advance it recovered back as
owed. It waited for the operations manager; HR undoes one itself (owner:
. Anybody else who may change
a settlement -- Finance -- asks with a reason, and HR approves or refuses. Nobody undoes their own,
and the watch-only owner decides nothing.
"""
from datetime import date

from psycopg2 import IntegrityError

from odoo.exceptions import AccessError, UserError
from odoo.tests import Form, tagged
from odoo.tools import mute_logger

from .test_payroll_end_to_end import PayrollCase

LAST_DAY = date(2026, 9, 15)


@tagged('post_install', '-at_install')
class TestSettlementUndo(PayrollCase):

    def setUp(self):
        super().setUp()
        self.hr = self._user('rc_undo_hr', 'hr.group_hr_user')
        self.wael = self._user('rc_undo_ops', 'ar_hr.group_operations_manager')
        self.gm = self._user('rc_undo_gm', 'ar_hr.group_ceo')
        self.finance = self._user('rc_undo_fin', 'ar_hr.group_finance_manager')

    def _user(self, login, *groups):
        group_ids = [self.env.ref('base.group_user').id] + [self.env.ref(g).id for g in groups]
        return self.env['res.users'].create({'name': login, 'login': login,
                                             'group_ids': [(6, 0, group_ids)]})

    def _settled(self):
        """Settled, with 600 of a 900 advance recovered by it."""
        employee = self._employee(wage=5200.0)
        advance = self.Charge.sudo().create({
            'employee_id': employee.id, 'charge_type': 'advance', 'amount': 900.0,
            'installment_count': 3, 'date': date(2026, 8, 21), 'reason': "Advance"})
        advance.state = 'approved'
        self._payslip(employee).action_payslip_done()
        settlement = self.env['retail.final.settlement'].create(
            {'employee_id': employee.id, 'last_working_day': LAST_DAY,
             'final_month_paid': 'unpaid'})
        settlement.action_retail_settle()
        self.assertTrue(advance.is_settled)
        return settlement, advance

    def _ask(self, settlement, user=None, act='cancel', reason="Settled on the wrong figures"):
        user = user or self.finance
        method = 'action_retail_cancel' if act == 'cancel' else 'action_retail_draft'
        action = getattr(settlement.with_user(user), method)()
        self.assertEqual(action['res_model'], 'retail.settlement.undo')
        form = Form(self.env['retail.settlement.undo'].with_user(user)
                    .with_context(action['context']))
        form.reason = reason
        undo = form.save()
        undo.action_send()
        return undo

    # ---------------------------------------------------------------- HR's own undoing

    def test_hr_cancels_a_settled_settlement_at_once(self):
        settlement, advance = self._settled()

        self.assertIs(settlement.with_user(self.hr).action_retail_cancel(), True)

        self.assertEqual(settlement.state, 'cancel')
        self.assertAlmostEqual(advance.residual, 600.0)
        self.assertFalse(advance.is_settled)

    def test_hr_sets_one_back_to_draft_at_once(self):
        settlement, _advance = self._settled()

        settlement.with_user(self.hr).action_retail_draft()

        self.assertEqual(settlement.state, 'draft')
        self.assertAlmostEqual(settlement.advance_residual, 600.0, msg="owed again")

    def test_the_general_manager_and_the_system_act_at_once(self):
        settlement, _advance = self._settled()
        self.assertTrue(settlement.action_retail_cancel())
        self.assertEqual(settlement.state, 'cancel')

        settlement, _advance = self._settled()
        self.assertTrue(settlement.with_user(self.gm).action_retail_cancel())
        self.assertEqual(settlement.state, 'cancel')

    def test_nobody_undoes_their_own(self):
        settlement, _advance = self._settled()
        settlement.employee_id.user_id = self.hr

        with self.assertRaises(UserError):
            settlement.with_user(self.hr).action_retail_cancel()
        self.assertEqual(settlement.state, 'done')

    # ---------------------------------------------------------------- anybody else's request

    def test_finance_cancelling_asks_and_nothing_is_undone_yet(self):
        settlement, advance = self._settled()

        undo = self._ask(settlement)

        self.assertEqual(undo.gm_state, 'pending')
        self.assertEqual(undo.gm_approver, 'hr')
        self.assertEqual(undo.act, 'cancel')
        self.assertEqual(settlement.state, 'done')
        self.assertTrue(settlement.undo_pending)
        self.assertTrue(advance.is_settled)

    def test_hr_approves_and_the_settlement_is_cancelled(self):
        settlement, advance = self._settled()
        undo = self._ask(settlement)

        undo.with_user(self.hr).action_retail_gm_approve()

        self.assertEqual(undo.gm_state, 'approved')
        self.assertEqual(settlement.state, 'cancel')
        self.assertAlmostEqual(advance.residual, 600.0)
        self.assertFalse(advance.is_settled)

    def test_set_to_draft_goes_through_the_same_request(self):
        settlement, _advance = self._settled()
        undo = self._ask(settlement, act='draft')

        self.assertEqual(settlement.state, 'done')
        undo.with_user(self.hr).action_retail_gm_approve()

        self.assertEqual(settlement.state, 'draft')
        self.assertAlmostEqual(settlement.advance_residual, 600.0, msg="owed again")

    def test_hr_refuses_and_the_settlement_stays_settled(self):
        settlement, advance = self._settled()
        undo = self._ask(settlement)

        undo.with_user(self.hr)._retail_gm_refuse("Not without the receipt")

        self.assertEqual(undo.gm_state, 'refused')
        self.assertEqual(settlement.state, 'done')
        self.assertTrue(advance.is_settled)
        self.assertFalse(settlement.undo_pending)

    def test_the_operations_manager_and_the_watch_only_owner_do_not_decide(self):
        settlement, _advance = self._settled()
        undo = self._ask(settlement)
        deciders = [self.wael]
        if self.env.ref('retail_dashboard.group_watch_only', raise_if_not_found=False):
            deciders.append(self._user('rc_undo_owner', 'ar_hr.group_ceo', 'hr.group_hr_user',
                                       'ar_hr.group_operations_manager',
                                       'retail_dashboard.group_watch_only'))
        for user in deciders:
            with self.assertRaises(UserError):
                undo.with_user(user).action_retail_gm_approve()
        self.assertEqual(settlement.state, 'done')
        self.assertEqual(undo.gm_state, 'pending')

    def test_a_request_about_ones_own_settlement_is_another_officers(self):
        settlement, _advance = self._settled()
        undo = self._ask(settlement)
        settlement.employee_id.user_id = self.hr

        with self.assertRaises(UserError):
            undo.with_user(self.hr).action_retail_gm_approve()
        self.assertEqual(settlement.state, 'done')

    def test_a_draft_is_cancelled_at_once(self):
        employee = self._employee(wage=5200.0)
        settlement = self.env['retail.final.settlement'].create(
            {'employee_id': employee.id, 'last_working_day': LAST_DAY})

        self.assertTrue(settlement.with_user(self.finance).action_retail_cancel())
        self.assertEqual(settlement.state, 'cancel')

    def test_one_request_waits_at_a_time(self):
        settlement, _advance = self._settled()
        self._ask(settlement)

        with self.assertRaises(UserError):
            settlement.with_user(self.finance).action_retail_cancel()
        with self.assertRaises(IntegrityError), mute_logger('odoo.sql_db'):
            undo = self.env['retail.settlement.undo'].create({
                'settlement_id': settlement.id, 'act': 'draft', 'reason': "Again"})
            undo.sudo().write({'gm_state': 'pending'})
            self.env.flush_all()

    def test_what_was_sent_cannot_be_changed_or_approved_by_hand(self):
        settlement, _advance = self._settled()
        undo = self._ask(settlement)

        with self.assertRaises(UserError):
            undo.with_user(self.finance).write({'act': 'draft'})
        with self.assertRaises(UserError):
            undo.with_user(self.finance).write({'gm_state': 'approved'})
        with self.assertRaises(UserError):
            self.env['retail.settlement.undo'].with_user(self.finance).create({
                'settlement_id': settlement.id, 'act': 'cancel', 'reason': "x",
                'gm_state': 'approved'})

    def test_a_draft_settlement_takes_no_request(self):
        employee = self._employee(wage=5200.0)
        settlement = self.env['retail.final.settlement'].create(
            {'employee_id': employee.id, 'last_working_day': LAST_DAY})

        with self.assertRaises(UserError):
            self.env['retail.settlement.undo'].with_user(self.finance).create({
                'settlement_id': settlement.id, 'act': 'cancel', 'reason': "x"})

    # ---------------------------------------------------------------- who reads what

    def test_the_operations_manager_reads_the_request_not_the_settlement(self):
        settlement, _advance = self._settled()
        undo = self._ask(settlement)

        mine = undo.with_user(self.wael)
        self.assertTrue(mine.has_access('read'))
        self.assertEqual(mine.settlement_name, settlement.name)
        self.assertFalse(settlement.with_user(self.wael).has_access('read'))
        with self.assertRaises(AccessError):
            settlement.with_user(self.wael).read(['total_amount'])

    def test_a_team_leader_reads_neither(self):
        settlement, _advance = self._settled()
        undo = self._ask(settlement)
        manager = self._user('rc_undo_branch', 'ar_hr.group_team_leader')

        self.assertFalse(undo.with_user(manager).has_access('read'))
        self.assertFalse(settlement.with_user(manager).has_access('read'))

    def test_hr_is_given_the_task(self):
        settlement, _advance = self._settled()
        self._ask(settlement)

        tasks = self.env['retail.task.board'].with_user(self.hr)._retail_tasks()
        task = next(t for t in tasks if t and t['key'] == 'ops_settlement_undo')
        self.assertGreaterEqual(task['count'], 1)
        tasks = self.env['retail.task.board'].with_user(self.wael)._retail_tasks()
        self.assertFalse([t for t in tasks if t and t['key'] == 'ops_settlement_undo'])
