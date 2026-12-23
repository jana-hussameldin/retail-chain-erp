"""A rostered employee on approved leave is on leave, not absent.

The roster is entered a week ahead and nobody reworks it when a leave request is approved later,
so the attendance engine used to find a rostered day with no scan and deduct a day and a half for
a day the company had itself given off.
"""
from odoo.tests import tagged

from odoo.addons.ar_attendance.tests.common import RetailAttendanceCase
from odoo.addons.ar_attendance.tests.test_absence import AbsenceSetup


@tagged('post_install', '-at_install')
class TestLeaveIsNotAbsence(AbsenceSetup, RetailAttendanceCase):

    def setUp(self):
        super().setUp()
        # Annual leave is due after six months of service (work regulation, clause 10), so the
        # employee needs a hire date well before the day under test.
        self.employee.sudo().hire_date = '2020-01-01'

    def _approved_leave(self):
        leave = self.env['hr.leave'].with_context(leave_skip_state_check=True).create({
            'employee_id': self.employee.id,
            'holiday_status_id': self.env.ref('ar_leave.leave_type_annual').id,
            'request_date_from': self.day,
            'request_date_to': self.day,
        })
        leave.action_approve()
        if leave.state != 'validate':
            leave.action_validate()
        return leave

    def test_an_approved_leave_on_a_rostered_day_is_not_an_absence(self):
        self._roster()
        self._approved_leave()

        self._evaluate()

        record = self._day()
        self.assertEqual(record.state, 'leave')
        self.assertEqual(record.deduction_days, 0.0)

    def test_a_leave_still_waiting_for_approval_does_not_excuse_the_day(self):
        self._roster()
        self.env['hr.leave'].create({
            'employee_id': self.employee.id,
            'holiday_status_id': self.env.ref('ar_leave.leave_type_annual').id,
            'request_date_from': self.day,
            'request_date_to': self.day,
        })

        self._evaluate()

        self.assertEqual(self._day().state, 'absent')

    def test_the_today_board_puts_an_approved_leave_on_leave_not_absent(self):
        from freezegun import freeze_time
        self._roster()
        self._approved_leave()

        with freeze_time('2026-08-05 16:00:00'):          # 19:00 in Cairo, the shift is over
            board = self.env['hr.employee']._retail_today_board()

        self.assertIn(self.employee.id, board['leave'])
        self.assertNotIn(self.employee.id, board['absent'])

    # ------------------------------------------------------------------ the decision reaches the day

    def test_approving_a_leave_after_the_day_was_judged_absent_re_judges_it(self):
        """The payslip charged the same day as an absence and as unpaid leave until the nightly
        run caught up."""
        self._roster()
        self._evaluate()
        self.assertEqual(self._day().state, 'absent')

        self._approved_leave()

        self.assertEqual(self._day().state, 'leave')
        self.assertEqual(self._day().deduction_days, 0.0)
        self.assertFalse(self.env['retail.absence.review'].search(
            [('employee_id', '=', self.employee.id), ('date', '=', self.day),
             ('state', '=', 'submitted')]), "the absence still waits for HR")

    def test_an_absence_already_classified_goes_once_the_leave_is_approved(self):
        """an absence an approved leave covers is settled by itself and never
        waits in the list, nor holds the month's close -- even after HR said what it was."""
        self._roster()
        self._evaluate()
        review = self.env['retail.absence.review'].sudo().search(
            [('employee_id', '=', self.employee.id), ('date', '=', self.day)])
        review.write({'classification': 'unexcused'})

        self._approved_leave()

        self.assertFalse(review.exists(), "nothing left for HR to decide")

    def test_refusing_an_approved_leave_makes_the_day_absent_again(self):
        self._roster()
        leave = self._approved_leave()
        self._evaluate()
        self.assertEqual(self._day().state, 'leave')

        leave.action_refuse()

        self.assertEqual(self._day().state, 'absent')

    def test_cancelling_an_approved_leave_makes_the_day_absent_again(self):
        self._roster()
        leave = self._approved_leave()
        self._evaluate()

        leave.sudo()._action_user_cancel("Plans changed")

        self.assertEqual(self._day().state, 'absent')
        self.assertTrue(self.env['retail.absence.review'].search(
            [('employee_id', '=', self.employee.id), ('date', '=', self.day)]))
