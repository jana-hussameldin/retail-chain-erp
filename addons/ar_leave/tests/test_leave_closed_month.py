"""A closed month's days stay as they were closed.

Unpaid, sick and annual leave approved on a closed day used to go through: the day stayed absent at
a day and a half, the payslip then charged the unpaid day as well, and annual leave still used up
the balance. The absence review already refused a closed day; leave now does too. And the review
itself: one waiting for HR could be approved after its day had become leave, and an approved errand
refused later left its mission behind, so the day kept judging as an errand.
"""
from datetime import datetime

from odoo.exceptions import UserError
from odoo.tests import tagged

from odoo.addons.ar_attendance.tests.common import RetailAttendanceCase
from odoo.addons.ar_attendance.tests.test_absence import AbsenceSetup


@tagged('post_install', '-at_install')
class TestLeaveInAClosedMonth(AbsenceSetup, RetailAttendanceCase):

    def setUp(self):
        super().setUp()
        self.employee.sudo().hire_date = '2020-01-01'

    def _close_august(self):
        close = self.env['retail.attendance.month.close'].create({
            'date_from': '2026-08-01', 'date_to': '2026-08-31',
            'department_id': self.branch.id})
        close.sudo().write({'state': 'closed'})
        # What closing does to the days it holds; the close's own checks are not under test.
        self.Day.sudo().search([('employee_id', '=', self.employee.id),
                                ('date', '>=', close.date_from),
                                ('date', '<=', close.date_to)]).write({'close_id': close.id})
        return close

    def _leave(self, xmlid):
        leave = self.env['hr.leave'].with_context(leave_skip_state_check=True).create({
            'employee_id': self.employee.id,
            'holiday_status_id': self.env.ref(xmlid).id,
            'request_date_from': self.day, 'request_date_to': self.day,
            'retail_unpaid_reason': 'personal'
            if xmlid == 'ar_leave.leave_type_unpaid' else False,
        })
        # Sick leave is approved against a document; without one it would be refused for that.
        self.env['ir.attachment'].create({'name': 'note.pdf', 'datas': 'bm90ZQ==',
                                          'res_model': 'hr.leave', 'res_id': leave.id})
        leave.invalidate_recordset()
        return leave

    def _approve(self, leave):
        leave.action_approve()
        if leave.state != 'validate':
            leave.action_validate()

    def test_annual_and_unpaid_leave_cannot_be_approved_on_a_closed_day(self):
        self._roster()
        self._evaluate()
        self._close_august()
        for xmlid in ('ar_leave.leave_type_annual', 'ar_leave.leave_type_unpaid'):
            with self.subTest(leave=xmlid):
                leave = self._leave(xmlid)
                with self.assertRaisesRegex(UserError, "closed"), self.env.cr.savepoint():
                    self._approve(leave)
                self.assertNotEqual(leave.state, 'validate')
                leave.sudo().unlink()
        self.assertEqual(self._day().state, 'absent', "the closed day did not move")

    def test_sick_leave_on_a_closed_day_goes_through_and_hr_settles_it(self):
        """somebody in hospital stayed charged as absent for good. The leave
        is approved, the closed day stays as it was, and every HR officer gets a task to put the
        difference on the next payslip."""
        self._roster()
        self._evaluate()
        self._close_august()
        self._user_in('hr.group_hr_user', 'rc_sick_closed_hr')
        leave = self._leave('ar_leave.leave_type_sick')
        self._approve(leave)
        self.assertEqual(leave.state, 'validate')
        self.assertEqual(self._day().state, 'absent', "the closed day did not move")
        self.assertTrue(leave.activity_ids.filtered(
            lambda activity: 'closed month' in (activity.summary or '')))

    def test_a_fully_paid_leave_is_not_held_by_the_close(self):
        self._roster()
        self._close_august()
        leave = self._leave('ar_leave.leave_type_bereavement')
        self._approve(leave)
        self.assertEqual(leave.state, 'validate')

    def test_an_approved_leave_cannot_be_withdrawn_once_its_month_closes(self):
        self._roster()
        leave = self._leave('ar_leave.leave_type_unpaid')
        self._approve(leave)
        self._close_august()
        with self.assertRaisesRegex(UserError, "closed"):
            leave.action_refuse()

    def test_an_approved_leave_cannot_change_type_or_dates_once_its_month_closes(self):
        """Review (H2): only state, employee and request_date_* were watched, so a new
        type -- annual to unpaid, both held by the close -- or a move through date_from/date_to
        rewrote a settled month without a word."""
        self._roster()
        leave = self._leave('ar_leave.leave_type_annual')
        self._approve(leave)
        self._close_august()
        unpaid = self.env.ref('ar_leave.leave_type_unpaid')
        with self.assertRaisesRegex(UserError, "closed"), self.env.cr.savepoint():
            leave.write({'holiday_status_id': unpaid.id, 'retail_unpaid_reason': 'personal'})
        with self.assertRaisesRegex(UserError, "closed"), self.env.cr.savepoint():
            leave.write({'date_from': datetime(2026, 9, 7, 6, 0),
                         'date_to': datetime(2026, 9, 7, 15, 0)})
        self.assertEqual(leave.holiday_status_id, self.env.ref('ar_leave.leave_type_annual'))
        self.assertEqual(str(leave.request_date_from), self.day)

    def test_moving_an_approved_leave_judges_its_days_again(self):
        self._roster()
        self._evaluate()
        self.assertEqual(self._day().state, 'absent')
        leave = self.env['hr.leave'].with_context(leave_skip_state_check=True).create({
            'employee_id': self.employee.id,
            'holiday_status_id': self.env.ref('ar_leave.leave_type_annual').id,
            'request_date_from': '2026-08-06', 'request_date_to': '2026-08-06'})
        self._approve(leave)
        self.assertEqual(self._day().state, 'absent')

        leave.write({'date_from': datetime(2026, 8, 5, 6, 0),
                     'date_to': datetime(2026, 8, 5, 15, 0)})

        self.assertEqual(str(leave.request_date_from), self.day)
        self.assertEqual(self._day().state, 'leave', "the day it moved onto is leave now")

    def test_an_open_month_is_unaffected(self):
        self._roster()
        leave = self._leave('ar_leave.leave_type_unpaid')
        self._approve(leave)
        self.assertEqual(leave.state, 'validate')


@tagged('post_install', '-at_install')
class TestAbsenceReviewFollowsTheDay(AbsenceSetup, RetailAttendanceCase):

    def setUp(self):
        super().setUp()
        self.employee.sudo().hire_date = '2020-01-01'
        self.hr = self._user('hr.group_hr_user', 'closed.review.hr')
        self.Review = self.env['retail.absence.review']

    def _user(self, group, login):
        return self.env['res.users'].create({
            'name': login, 'login': login,
            'group_ids': [(6, 0, [self.env.ref('base.group_user').id,
                                  self.env.ref(group).id])]})

    def _review(self):
        self._roster()
        self._evaluate()
        review = self.Review.search([('employee_id', '=', self.employee.id),
                                     ('date', '=', self.day)])
        self.assertTrue(review)
        return review

    def test_a_review_whose_day_is_no_longer_absent_cannot_be_approved(self):
        review = self._review()
        review.write({'classification': 'permission', 'reason': "Family matter"})
        review.day_id.sudo().state = 'ok'

        with self.assertRaises(UserError):
            review.with_user(self.hr).action_approve()
        self.assertEqual(review.state, 'submitted')

    def test_a_submitted_review_goes_once_its_day_becomes_leave(self):
        review = self._review()
        review.write({'classification': 'permission', 'reason': "Family matter"})

        leave = self.env['hr.leave'].with_context(leave_skip_state_check=True).create({
            'employee_id': self.employee.id,
            'holiday_status_id': self.env.ref('ar_leave.leave_type_annual').id,
            'request_date_from': self.day, 'request_date_to': self.day})
        leave.action_approve()
        if leave.state != 'validate':
            leave.action_validate()
        self._evaluate()

        self.assertEqual(self._day().state, 'leave')
        self.assertFalse(review.exists(), "nothing is left for HR to decide on that day")

    def test_refusing_an_approved_errand_takes_the_errand_back(self):
        review = self._review()
        review.with_user(self.hr).write({'classification': 'mission', 'reason': "At the bank"})
        review.with_user(self.hr).action_approve()
        mission = review.mission_id
        self.assertEqual(self._day().state, 'mission')

        review.with_user(self.hr).write({'refusal_reason': "He was not sent"})
        review.with_user(self.hr).action_refuse()

        self.assertEqual(mission.state, 'cancelled')
        self.assertEqual(self._day().state, 'absent')
        self.assertEqual(self._day().deduction_days, 1.5)
        self.assertEqual(review.outcome, 'unexcused')
