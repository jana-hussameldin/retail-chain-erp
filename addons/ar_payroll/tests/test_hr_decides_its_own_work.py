"""HR approves its own work:, and of pay,.

An HR officer's wage change, payslip, penalty of any size, settlement and the undoing of one take
effect at once, with nobody after him; nobody decides about their own pay; what was already
waiting is HR's to decide; and what the General Manager keeps -- an advance above the cap, an HR
officer's own advance -- still waits for him. The month's close and leave paid out in cash, his
too, are tested in ar_attendance and ar_leave, which own them.

Daily wage 6,000 / 30 = 200.
"""
import importlib.util
import os
from datetime import date

from odoo.exceptions import UserError
from odoo.tests import Form, tagged

from .test_payroll_end_to_end import MONTH_FROM, MONTH_TO, PayrollCase

LAST_DAY = date(2026, 9, 15)


@tagged('post_install', '-at_install')
class TestHrDecidesItsOwnWork(PayrollCase):

    def setUp(self):
        super().setUp()
        self.hr = self._user('rc_own_work_hr', 'hr.group_hr_user')
        self.hr_second = self._user('rc_own_work_hr2', 'hr.group_hr_user')
        self.gm = self._user('rc_own_work_gm', 'ar_hr.group_ceo')
        self.finance = self._user('rc_own_work_fin', 'ar_hr.group_finance_manager')
        self.Change = self.env['retail.wage.change']

    def _user(self, login, *groups):
        return self.env['res.users'].create({
            'name': login, 'login': login,
            'group_ids': [(6, 0, [self.env.ref('base.group_user').id]
                           + [self.env.ref(group).id for group in groups])]})

    def _own(self, user, wage=6000.0):
        employee = self._employee(wage=wage)
        employee.user_id = user
        return employee

    def _waiting_change(self, employee, new, level='hr'):
        """A wage change as one still waiting from before the upgrade, or from somebody who does
        not decide HR's work."""
        version = employee.version_id
        change = self.Change.sudo().create({
            'version_id': version.id, 'old_wage': version.wage, 'new_wage': new})
        change.write({'gm_state': 'pending', 'gm_approver': level, 'gm_wage': new,
                      'gm_requested_by_id': self.finance.id})
        return change

    # ---------------------------------------------------------------- who decides

    def test_hr_and_the_general_manager_decide_hrs_work(self):
        self.assertTrue(self.hr._retail_decides_hr_work())
        self.assertTrue(self.gm._retail_decides_hr_work())
        self.assertFalse(self.finance._retail_decides_hr_work())
        self.assertFalse(self.hr._retail_is_gm_approver(), "HR does not become the GM")

    # ---------------------------------------------------------------- wages

    def test_hr_changes_a_wage_at_once_and_the_change_is_on_record(self):
        employee = self._employee(wage=5000.0)

        employee.version_id.with_user(self.hr).write({'wage': 5600.0})

        self.assertEqual(employee.version_id.wage, 5600.0)
        change = self.Change.search([('version_id', '=', employee.version_id.id)])
        self.assertEqual(
            (change.old_wage, change.new_wage, change.gm_state, change.gm_approver,
             change.gm_requested_by_id), (5000.0, 5600.0, 'approved', 'hr', self.hr),
            "listed in the wage changes as HR's own approved change")

    def test_hr_changes_the_transport_allowance_at_once(self):
        employee = self._employee(wage=5000.0, transport=300.0)

        employee.version_id.with_user(self.hr).write({'retail_transport_allowance': 450.0})

        self.assertEqual(employee.version_id.retail_transport_allowance, 450.0)

    def test_a_wage_typed_where_there_was_none_is_not_a_change(self):
        employee = self._employee(wage=0.0)

        employee.version_id.with_user(self.hr).write({'wage': 5000.0})

        self.assertEqual(employee.version_id.wage, 5000.0)
        self.assertFalse(self.Change.search([('version_id', '=', employee.version_id.id)]))

    def test_nobody_changes_their_own_pay(self):
        employee = self._own(self.hr, wage=5000.0)
        for values in ({'wage': 9000.0}, {'retail_transport_allowance': 900.0}):
            with self.assertRaises(UserError):
                employee.version_id.with_user(self.hr).write(values)
        self.assertEqual(employee.version_id.wage, 5000.0)

        employee.version_id.with_user(self.hr_second).write({'wage': 5500.0})

        self.assertEqual(employee.version_id.wage, 5500.0)

    def test_a_wage_change_still_waiting_is_hrs_to_approve(self):
        employee = self._employee(wage=5000.0)
        change = self._waiting_change(employee, 5400.0)

        change.with_user(self.hr).action_retail_gm_approve()

        self.assertEqual(change.gm_state, 'approved')
        self.assertEqual(employee.version_id.wage, 5400.0)

    def test_a_waiting_change_of_ones_own_wage_is_another_officers(self):
        employee = self._own(self.hr, wage=5000.0)
        change = self._waiting_change(employee, 7000.0)

        with self.assertRaises(UserError):
            change.with_user(self.hr).action_retail_gm_approve()
        with self.assertRaises(UserError):
            change.with_user(self.hr).action_retail_gm_refuse()
        self.assertEqual(employee.version_id.wage, 5000.0)

        change.with_user(self.hr_second).action_retail_gm_approve()
        self.assertEqual(employee.version_id.wage, 7000.0)

    def test_a_waiting_change_older_than_the_wage_is_refused_not_applied(self):
        """HR changed the wage straight while an older change waited: approving the older one
        would undo it."""
        employee = self._employee(wage=5000.0)
        change = self._waiting_change(employee, 5400.0)
        employee.version_id.with_user(self.hr).write({'wage': 6000.0})

        with self.assertRaises(UserError):
            change.with_user(self.hr_second).action_retail_gm_approve()
        self.assertEqual(employee.version_id.wage, 6000.0)

    def test_somebody_who_does_not_decide_hrs_work_still_asks_hr(self):
        watch = self.env.ref('retail_dashboard.group_watch_only', raise_if_not_found=False)
        if not watch:
            self.skipTest("retail_dashboard is not installed")
        watcher = self._user('rc_own_work_watch', 'hr.group_hr_user',
                             'retail_dashboard.group_watch_only')
        self.assertFalse(watcher._retail_decides_hr_work())
        employee = self._employee(wage=5000.0)

        employee.version_id.with_user(watcher).write({'wage': 5800.0})

        self.assertEqual(employee.version_id.wage, 5000.0, "held")
        change = self.Change.search([('version_id', '=', employee.version_id.id)])
        self.assertEqual((change.gm_state, change.gm_approver), ('pending', 'hr'))
        change.with_user(self.hr).action_retail_gm_approve()
        self.assertEqual(employee.version_id.wage, 5800.0)

    # ---------------------------------------------------------------- payslips

    def test_hr_confirms_a_payslip_at_once(self):
        payslip = self._payslip(self._employee(wage=6000.0))

        payslip.with_user(self.hr).action_payslip_done()

        self.assertEqual(payslip.state, 'done')
        self.assertFalse(payslip.retail_gm_state, "nobody was asked")

    def test_nobody_confirms_their_own_payslip(self):
        payslip = self._payslip(self._own(self.hr))

        with self.assertRaises(UserError):
            payslip.with_user(self.hr).action_payslip_done()
        self.assertNotEqual(payslip.state, 'done')

        payslip.with_user(self.hr_second).action_payslip_done()
        self.assertEqual(payslip.state, 'done')

    def test_confirm_all_leaves_the_officers_own_payslip_to_another(self):
        self._close_attendance()
        mine = self._own(self.hr)
        theirs = self._employee(wage=5200.0)
        run = self.env['hr.payslip.run'].create({
            'date_start': MONTH_FROM, 'date_end': MONTH_TO,
            'retail_department_ids': [(6, 0, self.branch.ids)]})
        run.action_retail_generate()

        run.with_user(self.hr).action_retail_confirm_all()

        slips = {slip.employee_id: slip for slip in run.slip_ids}
        self.assertEqual(slips[theirs].state, 'done')
        self.assertNotEqual(slips[mine].state, 'done')
        self.assertIn(mine.name, run.retail_skipped_html)

    def test_a_payslip_still_waiting_is_hrs_to_approve(self):
        payslip = self._payslip(self._employee(wage=6000.0))
        payslip._retail_send_to_gm()
        self.assertEqual(payslip.retail_gm_state, 'pending')

        payslip.with_user(self.hr).action_retail_gm_approve()

        self.assertEqual(payslip.state, 'done')
        self.assertEqual(payslip.retail_gm_state, 'approved')

    def test_a_waiting_payslip_of_ones_own_is_another_officers(self):
        payslip = self._payslip(self._own(self.hr))
        payslip._retail_send_to_gm()

        with self.assertRaises(UserError):
            payslip.with_user(self.hr).action_retail_gm_approve()
        with self.assertRaises(UserError):
            payslip.with_user(self.hr).action_retail_gm_refuse()
        self.assertEqual(payslip.retail_gm_state, 'pending')

        payslip.with_user(self.hr_second).action_retail_gm_approve()
        self.assertEqual(payslip.state, 'done')

    # ---------------------------------------------------------------- penalties

    def _violation(self, employee, kind='assault'):
        return self.env['retail.violation'].create({
            'employee_id': employee.id, 'violation_type': kind, 'date': date(2026, 9, 1),
            'description': "Seen by the shift supervisor."})

    def test_hr_approves_a_violation_of_several_days_alone(self):
        violation = self._violation(self._employee(wage=6000.0))
        self.assertGreater(violation.penalty_days, 1.0)

        violation.with_user(self.hr).action_approve()

        self.assertEqual(violation.state, 'approved')
        self.assertFalse(violation.gm_state, "not held for anybody")
        self.assertEqual(violation.charge_id.state, 'approved')
        self.assertEqual(violation.charge_id.approved_hr_by, self.hr)

    def test_a_violation_still_waiting_is_hrs_to_approve(self):
        violation = self._violation(self._employee(wage=6000.0))
        violation.sudo().write({'gm_state': 'pending', 'gm_approver': 'hr',
                                'gm_requested_by_id': self.hr_second.id})

        violation.with_user(self.hr).action_retail_gm_approve()

        self.assertEqual(violation.state, 'approved')
        self.assertEqual(violation.charge_id.state, 'approved')

    def _penalty(self, employee, amount, note="Investigated and found."):
        charge = self.Charge.with_user(self.hr).create({
            'employee_id': employee.id, 'charge_type': 'deduction', 'reason_type': 'penalty',
            'reason': "Left the till open.", 'amount': amount, 'date': date(2026, 9, 1),
            'investigation_note': note})
        charge.with_user(self.hr).action_confirm()
        return charge

    def test_a_penalty_over_a_day_is_hrs_alone_whoever_it_is_on(self):
        cashier = self._employee(wage=6000.0)
        manager = self._employee(wage=6000.0)
        self.branch.manager_id = manager
        head_office = self._employee(wage=6000.0)
        head_office.department_id = self.env['hr.department'].create(
            {'name': "Own Work Head Office"})
        for employee in (cashier, manager, head_office):
            with self.subTest(employee=employee.name):
                charge = self._penalty(employee, 400.0)
                self.assertFalse(charge.gm_required)
                self.assertFalse(charge.operations_required)
                self.assertEqual(charge.state, 'approved')

    def test_the_five_day_cap_and_the_written_investigation_still_hold(self):
        employee = self._employee(wage=6000.0)
        with self.assertRaises(UserError):
            self._penalty(employee, 1200.0)
        with self.assertRaises(UserError):
            self._penalty(employee, 400.0, note=False)

    # ---------------------------------------------------------------- what the GM keeps

    def test_an_advance_above_the_cap_still_waits_for_the_general_manager(self):
        """20% of 6,000 is 1,200."""
        advance = self.Charge.with_user(self.hr).create({
            'employee_id': self._employee(wage=6000.0).id, 'charge_type': 'advance',
            'reason_type': 'advance', 'reason': "Emergency.", 'amount': 2000.0,
            'date': date(2026, 9, 1)})
        advance.with_user(self.hr).action_confirm()

        self.assertEqual(advance.state, 'to_approve')
        self.assertTrue(advance.gm_required)
        with self.assertRaises(UserError):
            advance.with_user(self.hr_second).action_approve_gm()
        advance.with_user(self.gm).action_approve_gm()
        self.assertEqual(advance.state, 'approved')

    def test_an_hr_officers_own_advance_still_waits_for_the_general_manager(self):
        advance = self.Charge.with_user(self.hr).create({
            'employee_id': self._own(self.hr).id, 'charge_type': 'advance',
            'reason_type': 'advance', 'reason': "School fees.", 'amount': 500.0,
            'date': date(2026, 9, 1)})
        advance.with_user(self.hr).action_confirm()

        self.assertEqual(advance.state, 'to_approve')
        self.assertTrue(advance.gm_required)
        advance.with_user(self.hr_second).action_approve_hr()
        self.assertEqual(advance.state, 'to_approve', "another officer's signature is not enough")
        advance.with_user(self.gm).action_approve_gm()
        self.assertEqual(advance.state, 'approved')

    # ---------------------------------------------------------------- settlements

    def _settlement(self, employee):
        return self.env['retail.final.settlement'].create(
            {'employee_id': employee.id, 'last_working_day': LAST_DAY})

    def _settled(self, employee=None):
        settlement = self._settlement(employee or self._employee(wage=5200.0))
        settlement.action_retail_settle()
        return settlement

    def test_hr_settles_at_once(self):
        settlement = self._settlement(self._employee(wage=5200.0))

        settlement.with_user(self.hr).action_retail_settle()

        self.assertEqual(settlement.state, 'done')
        self.assertFalse(settlement.gm_state, "nobody was asked")
        self.assertEqual(settlement.final_payslip_id.state, 'done')

    def test_nobody_settles_their_own(self):
        settlement = self._settlement(self._own(self.hr, wage=5200.0))

        with self.assertRaises(UserError):
            settlement.with_user(self.hr).action_retail_settle()
        self.assertEqual(settlement.state, 'draft')

    def test_a_settlement_still_waiting_is_hrs_to_approve(self):
        settlement = self._settlement(self._employee(wage=5200.0))
        settlement.with_user(self.finance).action_retail_settle()
        self.assertEqual((settlement.gm_state, settlement.gm_approver), ('pending', 'hr'),
                         "Finance does not decide HR's work: it asks HR")

        settlement.with_user(self.hr).action_retail_gm_approve()

        self.assertEqual(settlement.state, 'done')

    def test_hr_undoes_a_settled_settlement_at_once(self):
        settlement = self._settled()

        result = settlement.with_user(self.hr).action_retail_draft()

        self.assertIs(result, True, "no request to fill in")
        self.assertEqual(settlement.state, 'draft')
        self.assertFalse(self.env['retail.settlement.undo'].search(
            [('settlement_id', '=', settlement.id)]))

    def test_anybody_else_asks_hr_to_undo_one(self):
        settlement = self._settled()
        action = settlement.with_user(self.finance).action_retail_cancel()
        form = Form(self.env['retail.settlement.undo'].with_user(self.finance)
                    .with_context(action['context']))
        form.reason = "Settled on the wrong figures"
        undo = form.save()
        undo.action_send()
        self.assertEqual((undo.gm_state, undo.gm_approver), ('pending', 'hr'))

        undo.with_user(self.hr).action_retail_gm_approve()

        self.assertEqual(settlement.state, 'cancel')

    def test_nobody_undoes_their_own_settlement(self):
        settlement = self._settled(self._own(self.hr, wage=5200.0))

        with self.assertRaises(UserError):
            settlement.with_user(self.hr).action_retail_cancel()
        with self.assertRaises(UserError):
            settlement.with_user(self.hr).action_retail_draft()
        self.assertEqual(settlement.state, 'done')

    # ---------------------------------------------------------------- the upgrade

    def _migrate(self):
        path = os.path.join(os.path.dirname(__file__), os.pardir, 'migrations', '19.0.1.45.0',
                            'post-hr_decides_its_own_work.py')
        spec = importlib.util.spec_from_file_location('hr_decides_its_own_work', path)
        migration = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(migration)
        migration.migrate(self.env.cr, '19.0.1.44.0')
        self.env.invalidate_all()

    def test_the_upgrade_hands_what_waits_to_hr(self):
        """Held for the General Manager or the operations manager under the old rule: HR decides
        it from the upgrade on, and a penalty HR had already signed is approved by that
        signature."""
        employee = self._employee(wage=5000.0)
        change = self._waiting_change(employee, 5400.0, level='gm')
        with self.assertRaises(UserError):
            change.with_user(self.hr).action_retail_gm_approve()
        penalty = self.Charge.create({
            'employee_id': self._employee(wage=6000.0).id, 'charge_type': 'deduction',
            'reason_type': 'penalty', 'reason': "Left the till open.", 'amount': 400.0,
            'date': date(2026, 9, 1), 'investigation_note': "Investigated and found."})
        penalty.sudo().write({'state': 'to_approve', 'approved_hr_by': self.hr.id})
        self.env.flush_all()
        self.env.cr.execute(
            "UPDATE retail_salary_charge SET operations_required = TRUE WHERE id = %s",
            (penalty.id,))
        penalty.invalidate_recordset()
        self.assertFalse(penalty._has_required_approvals(), "waiting for operations")

        self._migrate()

        self.assertEqual(change.gm_approver, 'hr')
        change.with_user(self.hr).action_retail_gm_approve()
        self.assertEqual(employee.version_id.wage, 5400.0)
        self.assertFalse(penalty.operations_required)
        self.assertEqual(penalty.state, 'approved')

    def test_the_upgrade_keeps_two_signed_penalties_inside_the_cap(self):
        """Two three-day penalties on one person in one month, both signed by HR and waiting for
        the operations manager: six days, against five. The first by date is approved; the
        second no longer fits once it is, and goes back to HR unsigned."""
        employee = self._employee(wage=6000.0)
        penalties = self.Charge.browse()
        for day in (2, 3):
            penalty = self.Charge.create({
                'employee_id': employee.id, 'charge_type': 'deduction', 'reason_type': 'penalty',
                'reason': "Left the till open.", 'amount': 600.0, 'date': date(2026, 9, day),
                'investigation_note': "Investigated and found."})
            penalty.sudo().write({'state': 'to_approve', 'approved_hr_by': self.hr.id})
            penalties |= penalty
        self.env.flush_all()
        self.env.cr.execute(
            "UPDATE retail_salary_charge SET operations_required = TRUE WHERE id IN %s",
            (tuple(penalties.ids),))
        penalties.invalidate_recordset()

        self._migrate()

        first, second = penalties
        self.assertEqual(first.state, 'approved')
        self.assertEqual(second.state, 'to_approve')
        self.assertFalse(second.approved_hr_by, "back with HR, unsigned")

    # ---------------------------------------------------------------- watching is not deciding

    def _watcher(self):
        watch = self.env.ref('retail_dashboard.group_watch_only', raise_if_not_found=False)
        if not watch:
            self.skipTest("retail_dashboard is not installed")
        return self._user('rc_own_work_watcher', 'hr.group_hr_user',
                          'retail_dashboard.group_watch_only')

    def test_somebody_who_only_watches_approves_no_violation(self):
        watcher = self._watcher()
        violation = self._violation(self._employee(wage=6000.0))
        for act in ('action_approve', 'action_refuse'):
            with self.subTest(act=act), self.assertRaises(UserError):
                violation.refusal_reason = "Not proven."
                getattr(violation.with_user(watcher), act)()
        with self.assertRaises(UserError):
            violation.with_user(watcher).write({'state': 'approved'})
        self.assertEqual(violation.state, 'draft')
        self.assertFalse(violation.charge_id)

    def test_somebody_who_only_watches_signs_no_penalty(self):
        watcher = self._watcher()
        charge = self.Charge.create({
            'employee_id': self._employee(wage=6000.0).id, 'charge_type': 'deduction',
            'reason_type': 'penalty', 'reason': "Left the till open.", 'amount': 400.0,
            'date': date(2026, 9, 1), 'investigation_note': "Investigated and found."})
        charge.sudo().write({'state': 'to_approve'})
        with self.assertRaises(UserError):
            charge.with_user(watcher).action_approve_hr()
        self.assertFalse(charge.with_user(watcher)._retail_may_decide())
        self.assertEqual(charge.state, 'to_approve')
        self.assertFalse(charge.approved_hr_by)

        charge.with_user(self.hr).action_approve_hr()
        self.assertEqual(charge.state, 'approved')

    def test_the_month_close_screen_leaves_a_violation_to_hr_not_to_a_watcher(self):
        watcher = self._watcher()
        violation = self._violation(self._employee(wage=6000.0))
        violation.with_user(self.hr).action_submit()
        Line = self.env['retail.month.close.fix.violation']
        self.assertFalse(Line.with_user(watcher).new({'violation_id': violation.id}).decide)
        self.assertEqual(Line.with_user(self.hr).new({'violation_id': violation.id}).decide,
                         'approve')

    # ---------------------------------------------------------------- waivers

    def _waiver(self, employee, state='pending'):
        day = self.env['retail.attendance.day'].create({
            'employee_id': employee.id, 'date': date(2026, 9, 7), 'state': 'deduction',
            'deduction_days': 0.5})
        waiver = self.env['retail.deduction.waiver'].create(
            {'day_id': day.id, 'reason': "The terminal was down."})
        waiver.with_context(retail_waiver_decision=True).write({'state': state})
        return waiver

    def test_a_waiver_still_waiting_is_hrs_to_decide(self):
        """Waivers HR made while the General Manager was still asked first (4-7 October) are
        HR's to confirm or refuse now, and the board puts them in front of HR."""
        waiver = self._waiver(self._employee(wage=6000.0))
        tasks = self.env['retail.task.board'].with_user(self.hr)._retail_tasks()
        self.assertIn('waivers_to_confirm', [task['key'] for task in tasks if task])

        waiver.with_user(self.hr).action_confirm()

        self.assertEqual((waiver.state, waiver.decided_by_id), ('confirmed', self.hr))

    def test_nobody_decides_a_waiver_of_their_own_deduction(self):
        waiver = self._waiver(self._own(self.hr))
        with self.assertRaises(UserError):
            waiver.with_user(self.hr).action_confirm()
        with self.assertRaises(UserError):
            waiver.with_user(self.hr).action_refuse()
        self.assertEqual(waiver.state, 'pending')
        waiver.with_user(self.hr_second).action_confirm()
        self.assertEqual(waiver.state, 'confirmed')

    def test_somebody_who_only_watches_waives_nothing(self):
        watcher = self._watcher()
        waiver = self._waiver(self._employee(wage=6000.0))
        with self.assertRaises(UserError):
            waiver.with_user(watcher).action_confirm()
        day = self.env['retail.attendance.day'].create({
            'employee_id': self._employee(wage=6000.0).id, 'date': date(2026, 9, 8),
            'state': 'deduction', 'deduction_days': 0.5})
        with self.assertRaises(UserError):
            self.env['retail.deduction.waiver'].with_user(watcher).create(
                {'day_id': day.id, 'reason': "Watching."})

    # ---------------------------------------------------------------- refusing is deciding too

    def test_nobody_refuses_a_violation_of_their_own(self):
        violation = self._violation(self._own(self.hr))
        violation.refusal_reason = "Not proven."
        with self.assertRaises(UserError) as caught:
            violation.with_user(self.hr).action_refuse()
        self.assertIn("against you", str(caught.exception))
        self.assertEqual(violation.state, 'draft')
        violation.with_user(self.hr_second).action_refuse()
        self.assertEqual(violation.state, 'refused')

    def test_nobody_decides_a_held_violation_of_their_own(self):
        violation = self._violation(self._own(self.hr))
        violation.sudo().write({'gm_state': 'pending', 'gm_approver': 'hr',
                                'gm_requested_by_id': self.hr_second.id})
        for act in ('action_retail_gm_refuse', 'action_retail_gm_approve'):
            with self.subTest(act=act), self.assertRaises(UserError):
                getattr(violation.with_user(self.hr), act)()
        self.assertEqual(violation.gm_state, 'pending')

    def test_nobody_refuses_a_deduction_of_their_own(self):
        charge = self.Charge.with_user(self.hr_second).create({
            'employee_id': self._own(self.hr).id, 'charge_type': 'deduction',
            'reason_type': 'penalty', 'reason': "Left the till open.", 'amount': 100.0,
            'date': date(2026, 9, 1), 'refusal_reason': "Not proven."})
        charge.with_user(self.hr_second).action_confirm()
        self.assertEqual(charge.state, 'approved')
        with self.assertRaises(UserError) as caught:
            charge.with_user(self.hr).action_refuse()
        self.assertIn("against you", str(caught.exception))
        self.assertEqual(charge.state, 'approved')

    # ---------------------------------------------------------------- a run's approval

    def test_a_runs_approval_leaves_the_officers_own_payslip_and_approves_the_rest(self):
        """Raised inside the loop, the officer's own payslip rolled back every other approval of
        the same click."""
        mine = self._payslip(self._own(self.hr))
        theirs = self._payslip(self._employee(wage=5200.0))
        (mine | theirs)._retail_send_to_gm()

        result = (mine | theirs).with_user(self.hr).action_retail_gm_approve()

        self.assertEqual(theirs.state, 'done')
        self.assertEqual(mine.retail_gm_state, 'pending')
        self.assertIn(mine.employee_id.name, result['params']['message'])

        action = mine.with_user(self.hr_second).action_retail_gm_approve()
        self.assertEqual(mine.state, 'done')
        self.assertTrue(action)

    def test_a_runs_refusal_leaves_the_officers_own_payslip(self):
        mine = self._payslip(self._own(self.hr))
        theirs = self._payslip(self._employee(wage=5200.0))
        (mine | theirs)._retail_send_to_gm()

        action = (mine | theirs).with_user(self.hr).action_retail_gm_refuse()
        wizard = self.env['retail.gm.refuse.wizard'].with_user(self.hr).browse(
            action['res_id'])
        wizard.note = "Recompute after the bonus."
        wizard.action_refuse()

        self.assertEqual(theirs.retail_gm_state, 'refused')
        self.assertEqual(mine.retail_gm_state, 'pending')

    # ---------------------------------------------------------------- who is asked

    def test_only_those_who_decide_and_never_the_subject_are_asked(self):
        """A held wage change is announced to HR: not to somebody who only watches, and not to
        the officer whose own wage it is."""
        Board = self.env['retail.task.board']
        mine = self._own(self.hr)
        asked = Board._retail_hr_deciders(mine)
        self.assertIn(self.hr_second, asked)
        self.assertNotIn(self.hr, asked, "never about one's own pay")
        change = self._waiting_change(mine, 6400.0)
        self.assertNotIn(self.hr, change._retail_gm_approver_users('hr'))
        watch = self.env.ref('retail_dashboard.group_watch_only', raise_if_not_found=False)
        if watch:
            watcher = self._user('rc_own_work_told_watch', 'hr.group_hr_user',
                                 'retail_dashboard.group_watch_only')
            self.assertNotIn(watcher, Board._retail_hr_deciders())
            self.assertNotIn(watcher, change._retail_gm_approver_users('hr'))
