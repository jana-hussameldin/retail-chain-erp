"""The leave findings of the audit of, each pinned where it went wrong.

  #4 leave paid in full, approved after its month closed, was silently ignored
  #6, #13 an HR officer raised their own balance, or decided their own unused leave
  #11, #39 the close's own last rebuild opened absences after the gate had passed
  #12 an absence "from the balance" kept its day after the day was worked, or became leave
  #14 the unused days of a leave year were frozen the day after it ended
  #15 a run of absences was cut where a month closed
  #45 an errand approver approved their own errand
"""
from datetime import date, timedelta
from unittest.mock import patch

from odoo.exceptions import UserError, ValidationError
from odoo.tests import tagged

from odoo.addons.ar_attendance.tests.common import RetailAttendanceCase
from odoo.addons.ar_attendance.tests.test_absence import AbsenceSetup
from odoo.addons.ar_leave.models.retail_absence_review import RetailAbsenceReview

from .common import RetailLeaveCase


def _user(env, login, *groups):
    return env['res.users'].create({
        'name': login, 'login': login,
        'group_ids': [(6, 0, [env.ref('base.group_user').id]
                       + [env.ref(group).id for group in groups])]})


class _NoRejudge:
    """The days here are written by hand, with no roster behind them: judged again, the engine
    would take them away. What the approval does to the day is not under test."""

    def setUp(self):
        super().setUp()
        rejudge = patch.object(RetailAbsenceReview, '_rejudge', lambda self: None)
        rejudge.start()
        self.addCleanup(rejudge.stop)
        self.Day = self.env['retail.attendance.day'].sudo()
        self.Review = self.env['retail.absence.review']

    def _absent(self, employee, day):
        record = self.Day.create({'employee_id': employee.id, 'date': day,
                                  'state': 'absent', 'deduction_days': 1.5})
        self.Review._retail_sync(employee_ids=employee.ids)
        return self.Review.search([('day_id', '=', record.id)])


# ---------------------------------------------------------------------------------------- #4

@tagged('post_install', '-at_install')
class TestPaidLeaveApprovedAfterTheClose(AbsenceSetup, RetailAttendanceCase):

    def setUp(self):
        super().setUp()
        self.employee.sudo().write({'hire_date': '2020-01-01', 'sex': 'female'})

    def _close_august(self):
        close = self.env['retail.attendance.month.close'].create({
            'date_from': '2026-08-01', 'date_to': '2026-08-31',
            'department_id': self.branch.id})
        close.sudo().write({'state': 'closed'})
        self.Day.sudo().search([('employee_id', '=', self.employee.id),
                                ('date', '>=', close.date_from),
                                ('date', '<=', close.date_to)]).write({'close_id': close.id})

    def _approve(self, xmlid):
        leave = self.env['hr.leave'].with_context(leave_skip_state_check=True).create({
            'employee_id': self.employee.id, 'holiday_status_id': self.env.ref(xmlid).id,
            'request_date_from': self.day, 'request_date_to': self.day})
        leave.action_approve()
        if leave.state != 'validate':
            leave.action_validate()
        return leave

    def test_maternity_leave_over_a_charged_closed_day_asks_hr_to_settle_it(self):
        self._roster()
        self._evaluate()
        self.assertEqual(self._day().deduction_days, 1.5)
        self._close_august()
        self._user_in('hr.group_hr_user', 'rc_audit_maternity_hr')

        leave = self._approve('ar_leave.leave_type_maternity')

        self.assertEqual(leave.state, 'validate')
        self.assertEqual(self._day().state, 'absent', "the closed day did not move")
        task = leave.activity_ids.filtered(lambda a: 'closed month' in (a.summary or ''))
        self.assertTrue(task, "HR is told to give the deduction back")
        self.assertIn(leave.holiday_status_id.name, task[0].summary)

    def test_a_paid_leave_over_closed_days_that_cost_nothing_asks_nothing(self):
        self._roster(is_rest=True, shift_type_id=False)
        self._close_august()
        self._user_in('hr.group_hr_user', 'rc_audit_bereavement_hr')

        leave = self._approve('ar_leave.leave_type_bereavement')

        self.assertEqual(leave.state, 'validate')
        self.assertFalse(leave.activity_ids.filtered(
            lambda a: 'closed month' in (a.summary or '')))


# ------------------------------------------------------------------------------------ #6, #13

@tagged('post_install', '-at_install')
class TestNobodyAdjustsTheirOwnLeave(RetailLeaveCase):

    def setUp(self):
        super().setUp()
        self.hr = _user(self.env, 'audit.own.hr', 'hr.group_hr_user')
        self.other_hr = _user(self.env, 'audit.own.hr2', 'hr.group_hr_user')
        self.own = self._employee("Audit Own HR", user_id=self.hr.id)
        self.own.sudo().hire_date = date(2020, 3, 10)
        self.Adjustment = self.env['retail.leave.adjustment']

    def _adjust(self, user):
        return self.Adjustment.with_user(user).create({
            'employee_id': self.own.id, 'balance_type': 'annual', 'method': 'add',
            'days': 40.0, 'date': date(2026, 9, 1), 'reason': "Paper file"})

    def test_an_hr_officer_cannot_adjust_their_own_balance(self):
        for kind in ('annual', 'holiday'):
            with self.subTest(balance=kind), self.assertRaises(UserError):
                self.Adjustment.with_user(self.hr).create({
                    'employee_id': self.own.id, 'balance_type': kind, 'method': 'set',
                    'target': 60.0, 'date': date(2026, 9, 1), 'reason': "Paper file"})
        self.assertEqual(self._adjust(self.other_hr).days, 40.0, "another officer may")

    def test_an_hr_officer_cannot_decide_their_own_unused_leave(self):
        row = self.env['retail.leave.carryover'].sudo().create({
            'employee_id': self.own.id, 'year_start': date(2025, 3, 10),
            'year_end': date(2026, 3, 9), 'next_year_start': date(2026, 3, 10), 'days': 5.0})
        with self.assertRaises(UserError):
            row.with_user(self.hr).write({'days': 50.0})
        with self.assertRaises(UserError):
            row.with_user(self.hr).write({'decision': 'carry'})
        row.sudo().decision = 'carry'
        with self.assertRaises(UserError):
            row.with_user(self.hr).action_decide()
        self.assertEqual((row.state, row.days), ('pending', 5.0))

        row.with_user(self.other_hr).action_decide()
        self.assertEqual(row.state, 'decided')


# ----------------------------------------------------------------------------------- #11, #39

@tagged('post_install', '-at_install')
class TestTheCloseChecksWhatItsRebuildOpened(AbsenceSetup, RetailAttendanceCase):

    def test_an_absence_the_last_rebuild_opens_holds_the_close(self):
        """No day judged yet when the General Manager approves, so nothing waits; the close's
        own rebuild then finds the rostered day absent. Through sudo, as his approval runs."""
        self._roster()
        # Entering the roster judges the day at once; take that back, so the day is what the
        # hourly run has not reached yet.
        self._day().sudo().with_context(retail_rebuild=True).unlink()
        Review = self.env['retail.absence.review'].sudo()
        self.assertFalse(Review.search([('employee_id', '=', self.employee.id)]))
        close = self.env['retail.attendance.month.close'].sudo().create({
            'date_from': '2026-08-01', 'date_to': '2026-08-31',
            'department_id': self.branch.id})

        with self.assertRaisesRegex(UserError, "waiting"):
            close.action_close()

        self.assertNotEqual(close.state, 'closed')
        self.assertFalse(self._day().close_id)


# ---------------------------------------------------------------------------------------- #12

@tagged('post_install', '-at_install')
class TestABalanceDayFollowsItsDay(_NoRejudge, RetailLeaveCase):

    def setUp(self):
        super().setUp()
        self.employee = self._employee("Audit Balance Person")
        self.employee.sudo().hire_date = date(2020, 1, 1)
        self.hr = _user(self.env, 'audit.balance.hr', 'hr.group_hr_user')
        self.on = date(2026, 9, 7)

    def _taken_from_the_balance(self):
        review = self._absent(self.employee, self.on)
        before = self.employee._retail_annual_balance_on(self.on)
        review.with_user(self.hr).write({'classification': 'casual', 'reason': "Family"})
        review.with_user(self.hr).action_approve()
        self.assertEqual(review.outcome, 'balance')
        self.assertEqual(self.employee._retail_annual_balance_on(self.on), before - 1.0)
        return review, before

    def test_a_day_that_became_worked_gives_its_balance_day_back(self):
        review, before = self._taken_from_the_balance()
        review.day_id.write({'state': 'ok', 'deduction_days': 0.0})
        self.assertEqual(self.employee._retail_annual_balance_on(self.on), before)

    def test_annual_leave_over_the_day_takes_it_once(self):
        review, before = self._taken_from_the_balance()
        Leave = type(self.env['hr.leave'])
        with patch.object(Leave, '_retail_rejudge_days', lambda leaves, spans=None: None):
            leave = self.env['hr.leave'].sudo().with_context(leave_skip_state_check=True).create({
                'employee_id': self.employee.id,
                'holiday_status_id': self.env.ref('ar_leave.leave_type_annual').id,
                'request_date_from': self.on, 'request_date_to': self.on, 'state': 'validate'})
        self.assertTrue(review.exists())
        self.assertEqual(self.employee._retail_annual_balance_on(self.on),
                         before - leave.number_of_days)


# ---------------------------------------------------------------------------------------- #14

@tagged('post_install', '-at_install')
class TestUnusedDaysFollowTheOldYear(_NoRejudge, RetailLeaveCase):

    def setUp(self):
        super().setUp()
        self.employee = self._employee("Audit Carryover Person")
        self.employee.sudo().hire_date = date(2020, 3, 10)
        self.hr = _user(self.env, 'audit.carry.hr', 'hr.group_hr_user')
        self.gm = _user(self.env, 'audit.carry.gm', 'ar_hr.group_ceo')
        Carryover = self.env['retail.leave.carryover']
        with patch('odoo.fields.Date.context_today', return_value=date(2026, 3, 12)):
            Carryover._cron_close_leave_years()
        self.row = Carryover.search([('employee_id', '=', self.employee.id)])
        self.assertEqual((self.row.days, self.row.balance_at_close), (21.0, 21.0))

    def _excused(self, day):
        review = self._absent(self.employee, day)
        review.with_user(self.hr).write({'classification': 'casual', 'reason': "Family"})
        review.with_user(self.hr).action_approve()
        return review

    def test_an_absence_approved_after_the_year_ended_is_not_paid_again(self):
        self.assertEqual(self._excused(date(2026, 3, 5)).outcome, 'balance')

        self.row.with_user(self.hr).write({'decision': 'carry'})
        self.row.with_user(self.hr).action_decide()

        self.assertEqual(self.row.state, 'decided')
        self.assertEqual(self.row.days, 20.0, "the day the absence took is not carried too")

    def test_nothing_more_is_drawn_from_a_year_once_decided(self):
        self.row.with_user(self.hr).write({'decision': 'carry'})
        self.row.with_user(self.hr).action_decide()

        self.assertEqual(self._excused(date(2026, 3, 5)).outcome, 'salary_day')
        with self.assertRaisesRegex(ValidationError, "carried or paid"):
            self.env['hr.leave'].sudo().with_context(leave_skip_state_check=True).create({
                'employee_id': self.employee.id,
                'holiday_status_id': self.env.ref('ar_leave.leave_type_annual').id,
                'request_date_from': date(2026, 3, 2), 'request_date_to': date(2026, 3, 2),
                'state': 'validate'})

    def test_the_general_manager_approves_the_figure_he_was_shown(self):
        self._excused(date(2026, 3, 4))
        self.row.with_user(self.hr).write({'decision': 'cash'})
        self.row.with_user(self.hr).action_decide()
        self.assertEqual((self.row.gm_state, self.row.days), ('pending', 20.0))

        self._excused(date(2026, 3, 5))
        with self.assertRaises(UserError):
            self.row.with_user(self.gm).action_retail_gm_approve()
        self.assertEqual(self.row.state, 'pending')


# ---------------------------------------------------------------------------------------- #15

@tagged('post_install', '-at_install')
class TestARunOutlivesItsMonthsClose(RetailLeaveCase):

    def setUp(self):
        super().setUp()
        root = self.env.ref('ar_hr.branches_department')
        self.branch = self._department("Audit Run Branch", parent_id=root.id)
        self.employee = self._employee("Audit Run Person", department_id=self.branch.id)
        self.employee.sudo().hire_date = date(2020, 1, 1)
        self.Day = self.env['retail.attendance.day'].sudo()
        self.Streak = self.env['retail.absence.streak']

    def _absent_from(self, first, count):
        for offset in range(count):
            self.Day.create({'employee_id': self.employee.id,
                             'date': first + timedelta(days=offset),
                             'state': 'absent', 'deduction_days': 1.5})
        self.Streak._retail_sync(employee_ids=self.employee.ids)

    def _close(self, last):
        close = self.env['retail.attendance.month.close'].sudo().create({
            'date_from': date(2026, 8, 1), 'date_to': last, 'department_id': self.branch.id})
        close.write({'state': 'closed'})
        self.Day.search([('employee_id', '=', self.employee.id),
                         ('date', '<=', last)]).write({'close_id': close.id})
        self.assertTrue(self.Day.search([('employee_id', '=', self.employee.id),
                                         ('date', '=', date(2026, 8, 3))]).is_closed)
        self.Streak._retail_sync(employee_ids=self.employee.ids)

    def _open(self):
        return self.Streak.search([('employee_id', '=', self.employee.id), ('state', '=', 'open')])

    def test_a_run_across_the_close_keeps_its_first_day(self):
        self._absent_from(date(2026, 8, 3), 5)
        streak = self._open()
        self.assertEqual(streak.date_from, date(2026, 8, 3))

        self._close(date(2026, 8, 5))

        self.assertEqual(self._open(), streak, "the same task, not a new one")
        self.assertEqual((streak.date_from, streak.date_to, streak.day_count),
                         (date(2026, 8, 3), date(2026, 8, 7), 5))
        hr = _user(self.env, 'audit.run.hr', 'hr.group_hr_user')
        action = streak.with_user(hr).action_left_the_job()
        self.assertEqual(action['context']['default_line_ids'][0][2]['departure_date'],
                         '2026-08-02', "the day before the first absence")

    def test_a_run_inside_the_closed_month_stays_on_the_board(self):
        self._absent_from(date(2026, 8, 3), 3)
        streak = self._open()
        self.assertTrue(streak)

        self._close(date(2026, 8, 10))

        self.assertEqual(self._open(), streak)


# ---------------------------------------------------------------------------------------- #45

@tagged('post_install', '-at_install')
class TestNobodyApprovesTheirOwnErrand(_NoRejudge, RetailLeaveCase):

    def setUp(self):
        super().setUp()
        self.hr = _user(self.env, 'audit.errand.hr', 'hr.group_hr_user')
        self.gm = _user(self.env, 'audit.errand.gm', 'ar_hr.group_ceo')
        self.other_gm = _user(self.env, 'audit.errand.gm2', 'ar_hr.group_ceo')
        self.gm_employee = self._employee("Audit Errand GM", user_id=self.gm.id)
        self.gm_employee.sudo().hire_date = date(2020, 1, 1)

    def _asked(self):
        """An errand HR sent to the General Manager before it approved errands itself
: one may still be waiting for him."""
        review = self._absent(self.gm_employee, date(2026, 9, 14))
        review.sudo().write({'classification': 'mission', 'reason': "At the bank",
                             'state': 'errand', 'errand_approver_role': 'ceo'})
        return review

    def test_the_general_manager_cannot_approve_his_own_errand(self):
        review = self._asked()
        with self.assertRaises(UserError):
            review.with_user(self.gm).action_approve_errand()
        self.assertEqual(review.state, 'errand')
        review.with_user(self.other_gm).action_approve_errand()
        self.assertEqual(review.state, 'approved')

    def test_hr_never_records_its_own_errand(self):
        own = self._employee("Audit Errand HR", user_id=self.hr.id)
        own.sudo().hire_date = date(2020, 1, 1)
        review = self._absent(own, date(2026, 9, 15))
        review.sudo().write({'classification': 'mission', 'reason': "At the bank"})
        with self.assertRaises(UserError):
            review.with_user(self.hr).action_approve()
        self.assertEqual(review.state, 'submitted')
        other_hr = _user(self.env, 'audit.errand.hr2', 'hr.group_hr_user')
        review.with_user(other_hr).action_approve()
        self.assertEqual((review.state, review.outcome), ('approved', 'mission'))
