"""The General Manager's final approval pays the month, each person the way
their own file says."""
import importlib.util
import os
from datetime import date

from odoo.exceptions import UserError
from odoo.tests import tagged

from .test_payroll_end_to_end import MONTH_FROM, MONTH_TO, PayrollCase


@tagged('post_install', '-at_install')
class TestFinalApproval(PayrollCase):

    def setUp(self):
        super().setUp()
        # What holds a month's close is tested in test_month_cost_close. Here the close is only a
        # step, and on a copy of production's data the test month has real leavers to settle.
        self.patch(type(self.env['hr.payslip.run']), '_retail_close_blocker_lines',
                   lambda run: [])
        self.gm = self._user_in('ar_hr.group_ceo', 'rc_final_approval_gm')
        self.hr = self._user_in('hr.group_hr_user', 'rc_final_approval_hr')
        self.Run = self.env['hr.payslip.run']

    def _user_in(self, group, login):
        return self.env['res.users'].create({
            'name': login, 'login': login,
            'group_ids': [(6, 0, [self.env.ref('base.group_user').id, self.env.ref(group).id])]})

    def _paid_by(self, method, account="EG3800190005", branch=None):
        keep, self.branch = self.branch, branch or self.branch
        try:
            employee = self._employee(wage=6000.0)
        finally:
            self.branch = keep
        employee.version_id.sudo().write({
            'retail_payment_method': method,
            'retail_bank_account_number': account if method == 'bank_transfer' else False})
        return employee

    def _confirmed_run(self, *employees):
        run = self.Run.create({'name': "Final approval run", 'date_start': MONTH_FROM,
                               'date_end': MONTH_TO})
        for employee in employees:
            payslip = self._payslip(employee)
            payslip.payslip_run_id = run
            payslip.action_payslip_done()
        self.assertEqual(set(run.slip_ids.mapped('state')), {'done'})
        return run

    def _wizard(self, run, user=None):
        user = user or self.gm
        action = run.with_user(user).action_retail_final_approval()
        return self.env[action['res_model']].with_user(user).browse(action['res_id'])

    def _slip(self, run, employee):
        return run.slip_ids.filtered(lambda slip: slip.employee_id == employee)

    # ------------------------------------------------------------------ paying

    def test_the_final_approval_pays_each_person_the_way_their_file_says(self):
        bank, cash = self._paid_by('bank_transfer'), self._paid_by('cash')
        run = self._confirmed_run(bank, cash)
        self.assertEqual((run.retail_unpaid_count, run.retail_paid_count), (2, 0))
        self.assertEqual(run._retail_cockpit_values()['step'], 4)

        wizard = self._wizard(run)
        bank_net = self._slip(run, bank).retail_net_amount
        cash_net = self._slip(run, cash).retail_net_amount
        self.assertEqual((wizard.bank_count, wizard.cash_count, wizard.count), (1, 1, 2))
        self.assertAlmostEqual(wizard.bank_amount, bank_net)
        self.assertAlmostEqual(wizard.amount, bank_net + cash_net)
        wizard.action_confirm()

        for employee, method in ((bank, 'bank_transfer'), (cash, 'cash')):
            slip = self._slip(run, employee)
            self.assertEqual((slip.retail_pay_state, slip.retail_paid_method,
                              slip.retail_paid_by_id), ('paid', method, self.gm))
            self.assertEqual(slip.retail_paid_on, wizard.date)
        self.assertEqual((run.retail_unpaid_count, run.retail_paid_count), (0, 2))
        values = run._retail_cockpit_values()
        self.assertEqual(values['step'], 5)
        self.assertEqual([name for _n, name in values['steps']][4], "Paid")
        self.assertIn("Final approval by", run.message_ids[0].body)

    def test_a_held_payment_and_a_file_that_does_not_say_how_are_left_out_and_named(self):
        paid = self._paid_by('cash')
        held = self._paid_by('cash')
        no_method = self._employee(wage=6000.0)
        no_account = self._paid_by('bank_transfer', account=False)
        run = self._confirmed_run(paid, held, no_method, no_account)
        self._slip(run, held).write({'retail_payment_hold': True,
                                     'retail_hold_reason': "Hiring papers"})

        wizard = self._wizard(run)
        self.assertEqual(wizard.count, 1)
        for employee in (held, no_method, no_account):
            self.assertIn(employee.name, str(wizard.left_out_html))
        wizard.action_confirm()

        self.assertEqual(self._slip(run, paid).retail_pay_state, 'paid')
        self.assertEqual(self._slip(run, held).retail_pay_state, 'held')
        self.assertEqual(self._slip(run, no_method).retail_pay_state, 'waiting')
        self.assertEqual(self._slip(run, no_account).retail_pay_state, 'waiting')

    def test_the_transfers_and_the_cash_on_different_days(self):
        bank, cash = self._paid_by('bank_transfer'), self._paid_by('cash')
        run = self._confirmed_run(bank, cash)
        wizard = self._wizard(run)
        wizard.write({'pay_cash': False, 'date': date(2026, 9, 24)})
        self.assertEqual(wizard.count, 1)
        wizard.action_confirm()
        self.assertEqual(self._slip(run, bank).retail_pay_state, 'paid')
        self.assertEqual(self._slip(run, cash).retail_pay_state, 'waiting')

        wizard = self._wizard(run)
        wizard.write({'date': date(2026, 9, 25)})
        wizard.action_confirm()
        self.assertEqual(self._slip(run, cash).retail_paid_on, date(2026, 9, 25))
        self.assertEqual(self._slip(run, bank).retail_paid_on, date(2026, 9, 24))

    def test_only_the_branches_chosen(self):
        other = self.env['hr.department'].create({
            'name': "Final Approval Other Branch",
            'parent_id': self.env.ref('ar_hr.branches_department').id})
        here, there = self._paid_by('cash'), self._paid_by('cash', branch=other)
        run = self._confirmed_run(here, there)
        wizard = self._wizard(run)
        wizard.write({'department_ids': [(6, 0, self.branch.ids)]})
        wizard.action_confirm()
        self.assertEqual(self._slip(run, here).retail_pay_state, 'paid')
        self.assertEqual(self._slip(run, there).retail_pay_state, 'waiting')

    # ------------------------------------------------------------------ who

    def test_only_the_general_manager_gives_it(self):
        run = self._confirmed_run(self._paid_by('cash'))
        with self.assertRaises(UserError):
            run.with_user(self.hr).action_retail_final_approval()
        with self.assertRaises(UserError):
            run.slip_ids.with_user(self.hr).write({'retail_paid_on': date(2026, 9, 24)})
        group = self.env.ref('retail_dashboard.group_watch_only', raise_if_not_found=False)
        if group:
            watcher = self._user_in('ar_hr.group_ceo', 'rc_final_approval_watch')
            watcher.group_ids = [(4, group.id)]
            with self.assertRaises(UserError):
                run.with_user(watcher).action_retail_final_approval()
        self.assertEqual(run.slip_ids.retail_pay_state, 'waiting')

    def test_the_general_manager_reads_the_whole_month_before_approving(self):
        employee = self._paid_by('cash')
        self._day(employee, date(2026, 8, 25), 'deduction', 0.5)
        run = self._confirmed_run(employee)
        run_as_gm = run.with_user(self.gm)
        self.assertIn('o_rc_cockpit_steps', run_as_gm.retail_cockpit_html)
        slip = run_as_gm.slip_ids
        self.assertTrue(slip.retail_net_amount)
        line = slip.line_ids.filtered(lambda l: l.code == 'LATE')
        action = line.action_retail_details()
        detail = self.env[action['res_model']].with_user(self.gm).browse(action['res_id'])
        self.assertAlmostEqual(detail.total, -100.0)
        self.assertEqual(len(detail.day_ids), 1)

    def test_nothing_confirmed_nothing_to_approve(self):
        run = self.Run.create({'name': "Draft run", 'date_start': MONTH_FROM,
                               'date_end': MONTH_TO})
        self._payslip(self._paid_by('cash')).payslip_run_id = run
        self.assertEqual(run.retail_unpaid_count, 0)
        action = run.with_user(self.gm).action_retail_final_approval()
        self.assertEqual(action['tag'], 'display_notification')

    # ------------------------------------------------------------------ after

    def test_a_paid_payslip_stays_paid_until_the_payment_is_taken_back(self):
        run = self._confirmed_run(self._paid_by('cash'))
        self._wizard(run).action_confirm()
        slip = run.slip_ids
        with self.assertRaises(UserError):
            slip.action_payslip_cancel()
        with self.assertRaises(UserError):
            slip.write({'retail_payment_hold': True, 'retail_hold_reason': "Late"})
        with self.assertRaises(UserError):
            slip.with_user(self.hr).action_retail_unpay()
        with self.assertRaises(UserError):
            slip.with_user(self.gm)._retail_unpay("  ")

        action = slip.with_user(self.gm).action_retail_unpay()
        self.env[action['res_model']].with_user(self.gm).with_context(action['context']).create(
            {'reason': "Paid to the wrong account"}).action_confirm()
        self.assertEqual((slip.retail_pay_state, slip.retail_paid_on), ('waiting', False))
        self.assertIn("Paid to the wrong account", slip.message_ids[0].body)
        # Held again like any payslip not paid yet.
        slip.write({'retail_payment_hold': True, 'retail_hold_reason': "Late"})
        self.assertEqual(slip.retail_pay_state, 'held')

    def test_a_closed_run_reads_closed(self):
        run = self._confirmed_run(self._paid_by('cash'))
        self._wizard(run).action_confirm()
        run.close_payslip_run()
        self.assertEqual(run._retail_cockpit_values()['step'], 6)

    def test_the_runs_closed_before_the_final_approval_read_paid(self):
        """The upgrade to 19.0.1.50.0: a closed run was paid before the final approval existed; an
        open one waits for it, and a held payment stays held."""
        cash, bank, held = self._paid_by('cash'), self._paid_by('bank_transfer'), self._paid_by('cash')
        closed = self._confirmed_run(cash, bank, held)
        self._slip(closed, held).write({'retail_payment_hold': True,
                                        'retail_hold_reason': "Hiring papers"})
        closed.close_payslip_run()
        still_open = self._confirmed_run(self._paid_by('cash'))

        path = os.path.join(os.path.dirname(__file__), os.pardir, 'migrations', '19.0.1.50.0',
                            'post-paid_before_final_approval.py')
        spec = importlib.util.spec_from_file_location('paid_before_final_approval', path)
        migration = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(migration)
        migration.migrate(self.env.cr, '19.0.1.49.0')
        self.env.invalidate_all()

        self.assertEqual(self._slip(closed, cash).retail_pay_state, 'paid')
        self.assertEqual(self._slip(closed, bank).retail_paid_method, 'bank_transfer')
        self.assertFalse(self._slip(closed, cash).retail_paid_by_id)
        self.assertEqual(self._slip(closed, held).retail_pay_state, 'held')
        self.assertEqual(still_open.slip_ids.retail_pay_state, 'waiting')
        self.assertEqual(closed.retail_unpaid_count, 0)
