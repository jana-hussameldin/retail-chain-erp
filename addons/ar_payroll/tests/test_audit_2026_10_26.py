"""The payroll findings of the full audit of 26 October 2026, each one the way it was found.

Every case here passed a green suite before: a part-repaid advance refused or rewritten, an HR
officer raising his own net, a settlement undone that left what its final payslip settled
behind, a transport raise with no General Manager, a settled leaver paid every month after, a day
re-judged under a confirmed payslip, a transfer moving a month's pay to the wrong branch, and a
wage corrected under the General Manager's eyes without telling him.
"""
from datetime import date, datetime, timedelta
from unittest.mock import patch

from odoo.exceptions import UserError
from odoo.tests import tagged

from .test_payroll_end_to_end import MONTH_FROM, MONTH_TO, PayrollCase

NEXT_FROM, NEXT_TO = date(2026, 9, 21), date(2026, 10, 20)
LAST_DAY = date(2026, 9, 15)


class AuditCase(PayrollCase):

    def _user_in(self, login, *groups):
        return self.env['res.users'].create({
            'name': login, 'login': login,
            'group_ids': [(6, 0, [self.env.ref('base.group_user').id]
                           + [self.env.ref(group).id for group in groups])]})


@tagged('post_install', '-at_install')
class TestPartRepaidAdvance(AuditCase):
    """Finding 2: an advance some payslip has taken an instalment of is as settled as a posted
    entry -- refused or reopened, the rest of it was never recovered."""

    def setUp(self):
        super().setUp()
        self.employee = self._employee(wage=6000.0)
        self.hr = self._user_in('rc_audit_adv_hr', 'hr.group_hr_user')
        self.advance = self.Charge.sudo().create({
            'employee_id': self.employee.id, 'charge_type': 'advance', 'reason_type': 'advance',
            'reason': "Advance.", 'amount': 900.0, 'date': date(2026, 8, 1),
            'installment_count': 3, 'first_deduction_date': MONTH_TO})
        self.advance.state = 'approved'
        self._payslip(self.employee).action_payslip_done()
        self.assertEqual((self.advance.state, self.advance.amount_repaid), ('approved', 300.0))

    def test_it_cannot_be_refused(self):
        with self.assertRaisesRegex(UserError, "already been recovered"):
            self.advance.with_user(self.hr).action_refuse()
        self.assertEqual(self.advance.state, 'approved')

    def test_it_cannot_be_reopened(self):
        with self.assertRaisesRegex(UserError, "already been recovered"):
            self.advance.with_user(self.hr).action_reset_to_draft()
        self.assertEqual(self.advance.state, 'approved')

    def test_its_amount_and_instalments_are_frozen(self):
        for values in ({'amount': 300.0}, {'installment_count': 1}):
            with self.subTest(values=values), self.assertRaises(UserError):
                self.advance.sudo().write(values)
        self.assertEqual((self.advance.amount, self.advance.residual), (900.0, 600.0))

    def test_the_next_payslips_still_take_the_rest(self):
        """The payslip flows keep moving it: the state and the link stay writable."""
        for start, end in ((NEXT_FROM, NEXT_TO), (date(2026, 10, 21), date(2026, 11, 20))):
            self._payslip(self.employee, start, end).action_payslip_done()
        self.assertEqual(self.advance.state, 'posted')
        self.assertTrue(self.advance.is_settled)


@tagged('post_install', '-at_install')
class TestNobodyChangesTheirOwnPay(AuditCase):
    """Findings 5, 20 and 42: an adjustment, a waiver or an excluded line on your own payslip."""

    def setUp(self):
        super().setUp()
        self.hr = self._user_in('rc_audit_own_hr', 'hr.group_hr_user')
        self.own = self._employee(wage=6000.0, insured=True, insurance_wage=6000.0)
        self.own.user_id = self.hr
        self.other = self._employee(wage=6000.0, insured=True, insurance_wage=6000.0)
        self.own_slip = self._payslip(self.own)
        self.other_slip = self._payslip(self.other)

    def _adjust(self, payslip, **values):
        return self.env['retail.payslip.adjustment'].with_user(self.hr).create(dict({
            'payslip_id': payslip.id, 'kind': 'addition', 'addition_type': 'other',
            'amount': 3000.0, 'reason': "Inventory night."}, **values))

    def test_an_adjustment_on_your_own_payslip_is_refused(self):
        with self.assertRaisesRegex(UserError, "your own payslip"):
            self._adjust(self.own_slip)
        self.assertNotIn('ADJ_ADD', self._lines(self.own_slip))
        self._adjust(self.other_slip)
        self.assertAlmostEqual(self._lines(self.other_slip)['ADJ_ADD'], 3000.0)

    def test_an_adjustment_cannot_be_moved_onto_or_off_your_own_payslip(self):
        adjustment = self._adjust(self.other_slip)
        with self.assertRaisesRegex(UserError, "your own payslip"):
            adjustment.with_user(self.hr).write({'payslip_id': self.own_slip.id})
        deduction = self.env['retail.payslip.adjustment'].create({
            'payslip_id': self.own_slip.id, 'kind': 'deduction', 'amount': 500.0,
            'reason': "Uniform."})
        with self.assertRaisesRegex(UserError, "your own payslip"):
            deduction.with_user(self.hr).unlink()

    def test_your_own_deduction_is_not_yours_to_waive(self):
        own_day = self._day(self.own, date(2026, 8, 25), 'deduction', 0.5)
        other_day = self._day(self.other, date(2026, 8, 25), 'deduction', 0.5)
        Waiver = self.env['retail.deduction.waiver'].with_user(self.hr)
        with self.assertRaisesRegex(UserError, "Your own deduction"):
            Waiver.create({'day_id': own_day.id, 'reason': "Terminal down."})
        with self.assertRaisesRegex(UserError, "Your own deduction"):
            own_day.with_user(self.hr).action_retail_waive()
        Waiver.create({'day_id': other_day.id, 'reason': "Terminal down."})
        self.assertNotIn('LATE', self._lines(self.other_slip))
        self.assertFalse(self.env['retail.deduction.waiver'].search(
            [('day_id', '=', own_day.id)]), "his own day keeps its deduction")

    def test_the_bulk_waiver_leaves_your_own_rows_and_says_so(self):
        days = self.Day.browse()
        for employee in (self.own, self.other):
            days |= self._day(employee, date(2026, 8, 25), 'deduction', 0.5)
        Day = type(self.Day)
        computed = Day._compute_shift_time

        def full_shift(records):
            # The shift's own figures as they are, and present for all of it.
            computed(records)
            for record in records:
                record.full_shift_worked = True

        with patch.object(Day, '_compute_shift_time', full_shift), \
                patch.object(type(self.env['res.users']), '_retail_tell_general_manager'):
            days.invalidate_recordset()
            result = days.with_user(self.hr).action_retail_waive_full_shift_many()
            waived = self.env['retail.deduction.waiver'].search([('day_id', 'in', days.ids)])
            self.assertEqual(waived.employee_id, self.other)
            self.assertIn("your own", result['params']['message'])
            with self.assertRaisesRegex(UserError, "Your own deduction"):
                days.filtered(lambda d: d.employee_id == self.own).with_user(
                    self.hr).action_retail_waive_full_shift_many()

    def test_a_line_on_your_own_payslip_is_not_yours_to_exclude(self):
        Exclusion = self.env['retail.payslip.line.exclusion'].with_user(self.hr)
        with self.assertRaisesRegex(UserError, "your own payslip"):
            Exclusion.create({'payslip_id': self.own_slip.id, 'code': 'SIEE', 'reason': "x"})
        self.assertLess(self._lines(self.own_slip)['SIEE'], 0)
        Exclusion.create({'payslip_id': self.other_slip.id, 'code': 'SIEE', 'reason': "x"})
        self.assertFalse(self._lines(self.other_slip).get('SIEE'))

    def test_the_approver_is_told_of_manual_additions_and_exclusions(self):
        """Finding 20: only a bonus was named; an 'other' addition sat inside the net total. HR
        approves what is sent, so HR is told -- of payslips sent by somebody
        who does not decide HR's work, here a reader holding HR's group only to watch."""
        if not self.env.ref('retail_dashboard.group_watch_only', raise_if_not_found=False):
            self.skipTest("retail_dashboard is not installed, so nobody is watch-only")
        self._adjust(self.other_slip)
        third = self._employee(wage=6000.0, insured=True, insurance_wage=6000.0)
        third_slip = self._payslip(third)
        self.env['retail.payslip.line.exclusion'].with_user(self.hr).create(
            {'payslip_id': third_slip.id, 'code': 'SIEE', 'reason': "x"})
        payroll = self._user_in('rc_audit_own_watch', 'hr.group_hr_user',
                                'retail_dashboard.group_watch_only')
        with patch.object(type(self.env['retail.task.board']), '_retail_tell_hr') as told:
            (self.other_slip | third_slip).with_user(payroll).action_payslip_done()
        message = told.call_args[0][1]
        self.assertIn("manual additions of 3,000.00", message)
        self.assertIn(self.other.name, message)
        self.assertIn("excluded a line", message)
        self.assertIn(third.name, message)


@tagged('post_install', '-at_install')
class TestUndoneSettlementReleasesItsFinalPayslip(AuditCase):
    """Finding 17: a settlement undone sent its negative final payslip back to draft, and what
    confirming it settled stayed settled -- posted, linked, paid -- under a draft."""

    def _overtime(self, employee, shift_day):
        start = datetime.combine(shift_day, datetime.min.time()) + timedelta(hours=6)
        record = self.env['hr.attendance'].sudo().create({
            'employee_id': employee.id, 'check_in': start, 'check_out': start + timedelta(hours=12)})
        record.write({'retail_shift_day': shift_day, 'retail_overtime_state': 'approved',
                      'retail_overtime_hours': 3.0, 'retail_overtime_amount': 90.0})
        return record

    def test_undoing_releases_the_charges_and_overtime_and_resettling_carries_them(self):
        employee = self._employee(wage=6000.0)
        shortage = self.Charge.sudo().create({
            'employee_id': employee.id, 'charge_type': 'deduction',
            'reason_type': 'cashier_shortage', 'reason': "Till short.",
            'amount': 6000.0, 'date': date(2026, 9, 1)})
        shortage.state = 'approved'
        overtime = self._overtime(employee, date(2026, 9, 1))
        self.env['retail.departure'].create({'line_ids': [(0, 0, {
            'employee_id': employee.id, 'departure_date': LAST_DAY,
            'reason_id': self.env.ref('ar_hr.departure_reason_salary').id})]}).action_confirm()
        settlement = self.env['retail.final.settlement'].create({'employee_id': employee.id})
        settlement.action_retail_attach_final_payslip()
        payslip = settlement.final_payslip_id
        self.assertLess(payslip.retail_net_amount, 0.0)
        settlement.action_retail_settle()
        self.assertEqual((shortage.state, shortage.payslip_id), ('posted', payslip))
        self.assertEqual(overtime.retail_payslip_id, payslip)

        settlement._retail_do_draft()

        self.assertEqual(payslip.state, 'draft')
        self.assertEqual((shortage.state, shortage.payslip_id.id), ('approved', False))
        self.assertFalse(overtime.retail_payslip_id)
        self.assertIn(shortage, payslip.retail_charge_ids, "the draft carries it again")

        settlement.action_retail_settle()

        self.assertEqual(payslip.state, 'done')
        self.assertEqual((shortage.state, shortage.payslip_id), ('posted', payslip))
        self.assertEqual(overtime.retail_payslip_id, payslip)


@tagged('post_install', '-at_install')
class TestTransportAllowanceWaitsForTheGm(AuditCase):
    """Finding 18: the fixed transport allowance is pay, held like the wage. Finding 46: a figure
    corrected while it waits is sent again. Held for the General Manager then; HR changes both
    at once, so what is held here is the change of somebody holding HR's group
    only to watch, and HR approves it."""

    def setUp(self):
        super().setUp()
        if not self.env.ref('retail_dashboard.group_watch_only', raise_if_not_found=False):
            self.skipTest("retail_dashboard is not installed, so nobody is watch-only")
        self.hr = self._user_in('rc_audit_tr_watch', 'hr.group_hr_user',
                                'retail_dashboard.group_watch_only')
        self.gm = self._user_in('rc_audit_tr_hr', 'hr.group_hr_user')
        self.version = self._employee(wage=5200.0).sudo().version_id
        self.Change = self.env['retail.wage.change']

    def test_a_transport_raise_waits_for_the_gm(self):
        self.version.with_user(self.hr).write({'retail_transport_allowance': 3000.0})

        self.assertEqual(self.version.retail_transport_allowance, 0.0,
                         "the payslip keeps the old allowance until it is approved")
        change = self.Change.search([('version_id', '=', self.version.id)])
        self.assertEqual((change.field_name, change.old_wage, change.new_wage, change.gm_state),
                         ('retail_transport_allowance', 0.0, 3000.0, 'pending'))
        self.assertIn("transport allowance", change._retail_gm_summary())
        change.with_user(self.gm).action_retail_gm_approve()
        self.assertEqual(self.version.retail_transport_allowance, 3000.0)
        self.assertEqual(self.version.wage, 5200.0, "the wage is not touched by it")

    def test_wage_and_transport_together_are_two_changes(self):
        self.version.with_user(self.hr).write(
            {'wage': 6000.0, 'retail_transport_allowance': 400.0, 'job_title': "Cashier"})
        changes = self.Change.search([('version_id', '=', self.version.id)])
        self.assertEqual(set(changes.mapped('field_name')),
                         {'wage', 'retail_transport_allowance'})
        self.assertEqual((self.version.wage, self.version.retail_transport_allowance),
                         (5200.0, 0.0))
        self.assertEqual(self.version.job_title, "Cashier", "the rest of the save goes through")

    def test_a_new_version_with_another_transport_waits_for_the_gm(self):
        employee = self.version.employee_id
        self.version.date_version = date(2026, 1, 1)
        new = self.env['hr.version'].with_user(self.hr).create({
            'employee_id': employee.id, 'date_version': date.today(),
            'retail_transport_allowance': 900.0})
        self.assertEqual(new.sudo().retail_transport_allowance, 0.0)
        self.assertTrue(self.Change.search([('version_id', '=', new.id),
                                            ('field_name', '=', 'retail_transport_allowance'),
                                            ('new_wage', '=', 900.0)]))

    def test_an_empty_file_is_completed_at_once(self):
        employee = self.env['hr.employee'].create({
            'name': "Audit Empty File", 'private_phone': '01012345678',
            'identification_id': '29801029900931'})
        version = employee.version_id
        version.with_user(self.hr).write({'wage': 7000.0, 'retail_transport_allowance': 300.0})
        self.assertEqual((version.wage, version.retail_transport_allowance), (7000.0, 300.0))
        self.assertFalse(self.Change.search_count([('version_id', '=', version.id)]))

    def test_a_corrected_figure_is_sent_to_the_gm_again(self):
        Board = type(self.env['retail.task.board'])
        with patch.object(Board, '_retail_chat') as chat:
            self.version.with_user(self.hr).write({'wage': 6000.0})
            self.version.with_user(self.hr).write({'wage': 9000.0})
        bodies = [str(call.args[1]) for call in chat.call_args_list]
        self.assertTrue(any('9,000.00' in body for body in bodies),
                        "the corrected figure reaches his chat")
        change = self.Change.search([('version_id', '=', self.version.id)])
        self.assertEqual((change.new_wage, change.gm_wage), (9000.0, 9000.0))

    def test_a_figure_changed_since_it_was_sent_is_not_applied(self):
        self.version.with_user(self.hr).write({'wage': 6000.0})
        change = self.Change.search([('version_id', '=', self.version.id)])
        change.sudo().write({'new_wage': 9000.0})
        with self.assertRaisesRegex(UserError, "not the 6,000.00"):
            change.with_user(self.gm).action_retail_gm_approve()
        self.assertEqual(self.version.wage, 5200.0)


@tagged('post_install', '-at_install')
class TestSettledLeaverIsNotPaidAgain(AuditCase):
    """Finding 19: settled straight from the settlement, without Departures, the leaver stayed
    active and every later run made him a payslip."""

    def test_the_next_run_leaves_him_out(self):
        stayer = self._employee(wage=6000.0)
        leaver = self._employee(wage=6000.0)
        settlement = self.env['retail.final.settlement'].create(
            {'employee_id': leaver.id, 'last_working_day': LAST_DAY})
        settlement.action_retail_attach_final_payslip()
        settlement.action_retail_settle()
        self.assertEqual(settlement.state, 'done')
        self.assertTrue(leaver.active, "the settlement archives nobody")
        self.assertEqual(leaver.departure_date, LAST_DAY)

        run = self.env['hr.payslip.run'].create({
            'date_start': NEXT_FROM, 'date_end': NEXT_TO,
            'retail_department_ids': [(6, 0, self.branch.ids)]})
        employees = run._retail_employees()

        self.assertIn(stayer, employees)
        self.assertNotIn(leaver, employees)

        same_month = self.env['hr.payslip.run'].create({
            'date_start': MONTH_FROM, 'date_end': MONTH_TO,
            'retail_department_ids': [(6, 0, self.branch.ids)]})
        self.assertIn(leaver, same_month._retail_employees(),
                      "the month he left in is still his")

    def test_somebody_hired_again_is_paid_again(self):
        employee = self._employee(wage=6000.0, start=date(2026, 9, 1))
        employee.sudo().departure_date = date(2026, 3, 1)
        run = self.env['hr.payslip.run'].create({
            'date_start': NEXT_FROM, 'date_end': NEXT_TO,
            'retail_department_ids': [(6, 0, self.branch.ids)]})
        self.assertIn(employee, run._retail_employees())


@tagged('post_install', '-at_install')
class TestConfirmedPayslipHoldsItsDays(AuditCase):
    """Finding 40: leave or an absence review re-judged a day a confirmed payslip had already
    settled, on an open month, and the payslip never heard of it."""

    def setUp(self):
        super().setUp()
        self.employee = self._employee(wage=6000.0)
        self.employee.sudo().hire_date = date(2020, 1, 1)
        self.day = self._day(self.employee, date(2026, 8, 25), 'absent', 1.5)

    def _leave(self, xmlid, day=date(2026, 8, 25)):
        return self.env['hr.leave'].sudo().with_context(leave_skip_state_check=True).create({
            'employee_id': self.employee.id, 'holiday_status_id': self.env.ref(xmlid).id,
            'request_date_from': day, 'request_date_to': day, 'state': 'validate'})

    def test_annual_leave_on_a_confirmed_day_is_refused(self):
        self._payslip(self.employee).action_payslip_done()
        with self.assertRaisesRegex(UserError, "already confirmed"):
            self._leave('ar_leave.leave_type_annual')
        self._leave('ar_leave.leave_type_annual', day=date(2026, 10, 1))

    def test_annual_leave_on_an_open_payslip_still_goes_through(self):
        self._payslip(self.employee)
        self._leave('ar_leave.leave_type_annual')

    def test_withdrawing_leave_under_a_confirmed_payslip_is_refused(self):
        # The leave rebuilds the month, and with no roster every other day of it comes back with
        # no shift and no fingerprint, which holds the payslip (test_unjudged_days). Not
        # fingerprinted, the person is paid, and what is tested is the leave's withdrawal.
        self.employee.sudo().retail_fingerprint_mode = 'none'
        leave = self._leave('ar_leave.leave_type_annual')
        self._payslip(self.employee).action_payslip_done()
        with self.assertRaisesRegex(UserError, "already confirmed"):
            leave.sudo().unlink()

    def test_late_sick_leave_goes_through_and_hr_is_told(self):
        self._payslip(self.employee).action_payslip_done()
        sick = self._leave('ar_leave.leave_type_sick')
        self.assertIn("confirmed payslip already paid",
                      ' '.join(str(body) for body in sick.message_ids.mapped('body')))

    def test_an_absence_review_on_a_confirmed_day_is_refused(self):
        review = self.env['retail.absence.review'].sudo().create({'day_id': self.day.id})
        review._check_open_month()
        self._payslip(self.employee).action_payslip_done()
        with self.assertRaisesRegex(UserError, "already confirmed"):
            review._check_open_month()

    def test_hr_does_not_decide_a_day_a_confirmed_payslip_paid(self):
        """HR's decision by hand on a day re-judges it like a review."""
        hr = self._user_in('rc_audit_decide_hr', 'hr.group_hr_user')
        self._payslip(self.employee).action_payslip_done()
        with self.assertRaisesRegex(UserError, "already confirmed"):
            self.day.with_user(hr)._retail_set_hr_decision('present', "At work all day")
        self.assertFalse(self.day.hr_decision)


@tagged('post_install', '-at_install')
class TestFinanceRequestUsesTheDatedBranch(AuditCase):
    """Finding 41: the per-branch payroll detail read today's branch, so a transfer after the
    close moved the whole month's pay to the new branch's request."""

    def test_a_transfer_after_the_month_keeps_the_pay_with_the_old_branch(self):
        other_branch = self.env['hr.department'].create({
            'name': "Audit Other Branch", 'parent_id': self.env.ref('ar_hr.branches_department').id})
        employee = self._employee(wage=6000.0)
        payslip = self._payslip(employee)
        payslip.action_payslip_done()
        close_a = self._close_attendance()
        close_b = self._close_attendance(other_branch)
        self.env['retail.employee.transfer'].sudo().create({
            'employee_id': employee.id, 'kind': 'transfer', 'date': NEXT_FROM + timedelta(days=1),
            'from_department_id': self.branch.id, 'to_department_id': other_branch.id,
            'reason': "Moved after the close."})._retail_apply()
        self.assertEqual(employee.department_id, other_branch)

        Summary = self.env['retail.payroll.summary'].sudo()

        def summary_of(close):
            return Summary.search([('close_id', '=', close.id)]) or Summary.create({
                'close_id': close.id, 'date_from': close.date_from, 'date_to': close.date_to,
                'department_id': close.department_id.id})
        summary_a, summary_b = summary_of(close_a), summary_of(close_b)
        (summary_a | summary_b).invalidate_recordset(['payslip_ids'])

        self.assertIn(payslip, summary_a.payslip_ids)
        self.assertNotIn(payslip, summary_b.payslip_ids)

    def test_all_branches_leaves_a_branch_closed_before_it_out(self):
        """asked Finance again for every branch's payroll."""
        payslip = self._payslip(self._employee(wage=6000.0))
        payslip.action_payslip_done()
        branch_close = self._close_attendance()
        Close = self.env['retail.attendance.month.close'].sudo()
        # Staging may already hold a company-wide close of these days; a second is refused.
        company = Close.search([('department_id', '=', False),
                                ('date_from', '<=', branch_close.date_to),
                                ('date_to', '>=', branch_close.date_from)], limit=1)             or Close.create({'date_from': branch_close.date_from,
                             'date_to': branch_close.date_to, 'department_id': False})
        Summary = self.env['retail.payroll.summary'].sudo()
        summary = Summary.search([('close_id', '=', company.id)], limit=1) or Summary.create({
            'close_id': company.id, 'date_from': company.date_from, 'date_to': company.date_to})
        summary.invalidate_recordset(['payslip_ids'])

        self.assertNotIn(payslip, summary.payslip_ids)
