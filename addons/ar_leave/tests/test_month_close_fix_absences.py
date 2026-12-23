"""The absences on «حلّ مشاكل قفل الشهر».

Red, as on the close itself: the month waits for every one. HR says
what the absence was and approves or refuses it on the row, through the review's own buttons.
"""
from datetime import date
from unittest.mock import patch

from odoo.exceptions import UserError
from odoo.tests import tagged

from odoo.addons.ar_attendance.models.retail_attendance_close import RetailCloseHeld
from odoo.addons.ar_leave.models.retail_absence_review import RetailAbsenceReview

from .common import RetailLeaveCase


@tagged('post_install', '-at_install')
class TestMonthCloseFixAbsences(RetailLeaveCase):

    def setUp(self):
        super().setUp()
        root = self.env.ref('ar_hr.branches_department')
        self.branch = self._department("Fix Branch", parent_id=root.id)
        self.employee = self._employee("Fix Absent", department_id=self.branch.id)
        self.employee.sudo().hire_date = date(2020, 1, 1)
        self.hr = self._user("fix.hr", 'hr.group_hr_user')
        self.Day = self.env['retail.attendance.day'].sudo()
        self.Review = self.env['retail.absence.review']
        self.Fix = self.env['retail.month.close.fix']
        rejudge = patch.object(RetailAbsenceReview, '_rejudge', lambda self: None)
        rejudge.start()
        self.addCleanup(rejudge.stop)
        self.close = self.env['retail.attendance.month.close'].sudo().create({
            'date_from': date(2026, 8, 21), 'date_to': date(2026, 9, 20),
            'department_id': self.branch.id})

    def _user(self, login, group):
        return self.env['res.users'].create({
            'name': login, 'login': login,
            'group_ids': [(6, 0, [self.env.ref('base.group_user').id,
                                  self.env.ref(group).id])]})

    def _absent(self, day, employee=None):
        employee = employee or self.employee
        record = self.Day.create({'employee_id': employee.id, 'date': day,
                                  'state': 'absent', 'deduction_days': 1.5})
        self.Review._retail_sync(employee_ids=employee.ids)
        return self.Review.search([('day_id', '=', record.id)])

    def _classified(self, day):
        review = self._absent(day)
        review.with_user(self.hr).write({'classification': 'unexcused'})
        return review

    def _screen(self, user, close=None):
        action = (close or self.close).with_user(user).action_retail_fix()
        return self.Fix.with_user(user).browse(action['res_id'])

    # ------------------------------------------------------------------ the error

    def test_the_absence_error_carries_the_button(self):
        self._absent(date(2026, 9, 14))
        with self.assertRaises(UserError) as caught:
            self.close.with_user(self.hr).action_close()
        self.assertIsInstance(caught.exception, RetailCloseHeld)
        self.assertEqual(caught.exception.args[3], {'retail_fix_close_id': self.close.id})

    # ------------------------------------------------------------------ the rows

    def test_hr_approves_an_absence_already_classified(self):
        review = self._classified(date(2026, 9, 14))
        screen = self._screen(self.hr)
        self.assertEqual(screen.absence_count, 1)
        self.assertEqual(screen.blocking_count, 1)
        line = screen.absence_line_ids
        self.assertEqual((line.decide, line.classify, line.may_refuse), ('approve', True, True))
        self.assertEqual(line.classification, 'unexcused')

        line.action_fix_line_approve()

        self.assertEqual(review.state, 'approved')
        self.assertEqual(review.outcome, 'unexcused')
        self.assertEqual(self._screen(self.hr).blocking_count, 0)

    def test_hr_classifies_on_the_row(self):
        """HR picks the type and the reason on the row, and approves it."""
        office = self._department("Fix Head Office")
        clerk = self._employee("Fix Clerk", department_id=office.id)
        clerk.sudo().hire_date = date(2020, 1, 1)
        review = self._absent(date(2026, 9, 14), clerk)
        close = self.env['retail.attendance.month.close'].sudo().create({
            'date_from': date(2026, 8, 21), 'date_to': date(2026, 9, 20),
            'department_id': office.id})
        screen = self._screen(self.hr, close)
        line = screen.absence_line_ids
        self.assertEqual((line.decide, line.classify), ('approve', True))

        line.write({'classification': 'permission', 'reason': "Family matter"})
        line.action_fix_line_approve()

        self.assertEqual(review.classification, 'permission')
        self.assertEqual(review.reason, "Family matter")
        self.assertEqual(review.state, 'approved')

    def test_a_refusal_needs_its_reason(self):
        review = self._classified(date(2026, 9, 14))
        screen = self._screen(self.hr)
        with self.assertRaises(UserError):
            screen.absence_line_ids.action_fix_line_refuse()

        screen.absence_reason = "No permission was asked"
        screen.absence_line_ids.action_fix_line_refuse()

        self.assertEqual(review.state, 'refused')
        self.assertEqual(review.refusal_reason, "No permission was asked")

    def test_nobody_decides_their_own_absence_from_the_screen(self):
        review = self._classified(date(2026, 9, 14))
        self.employee.sudo().user_id = self.hr
        line = self._screen(self.hr).absence_line_ids
        self.assertFalse(line.decide)
        self.assertIn("own", line.note)
        with self.assertRaises(UserError):
            line.wizard_id._retail_fix_run(line, 'approve')
        self.assertEqual(review.state, 'submitted')

    def test_the_month_closes_from_the_screen_once_the_absences_are_decided(self):
        self._classified(date(2026, 9, 14))
        screen = self._screen(self.hr)
        with self.assertRaises(UserError):
            screen.action_fix_close_month()

        screen.with_context(retail_fix_kind='absence').action_fix_approve()
        self._screen(self.hr).action_fix_close_month()

        self.assertEqual(self.close.state, 'to_approve')
