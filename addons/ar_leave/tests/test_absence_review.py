"""An absence is classified and decided by HR: an
excused day comes from the leave balance, or costs one day of pay without the penalty when there is
none; casual leave is at most seven days a year; unclassified it stays a day and a half."""
from datetime import date
from unittest.mock import patch

from odoo.exceptions import UserError
from odoo.tests import tagged

from odoo.addons.ar_leave.models.retail_absence_review import RetailAbsenceReview

from .common import RetailLeaveCase


@tagged('post_install', '-at_install')
class TestAbsenceReview(RetailLeaveCase):

    def setUp(self):
        super().setUp()
        root = self.env.ref('ar_hr.branches_department')
        self.branch = self._department("Absence Review Branch", parent_id=root.id)
        self.employee = self._employee("Absent Person", department_id=self.branch.id)
        self.employee.sudo().hire_date = date(2020, 1, 1)
        self.hr = self.env['res.users'].create({
            'name': "Absence HR", 'login': "absence.hr",
            'group_ids': [(6, 0, [self.env.ref('base.group_user').id,
                                  self.env.ref('hr.group_hr_user').id])]})
        self.Day = self.env['retail.attendance.day'].sudo()
        self.Review = self.env['retail.absence.review']
        rejudge = patch.object(RetailAbsenceReview, '_rejudge', lambda self: None)
        rejudge.start()
        self.addCleanup(rejudge.stop)

    def _absent(self, day):
        record = self.Day.create({'employee_id': self.employee.id, 'date': day,
                                  'state': 'absent', 'deduction_days': 1.5})
        self.Review._retail_sync(employee_ids=self.employee.ids)
        return self.Review.search([('day_id', '=', record.id)])

    def _classify(self, review, **values):
        review.with_user(self.hr).write(values)

    def test_only_hr_classifies_and_decides_it(self):
        review = self._absent(date(2026, 9, 15))
        leader = self.env['res.users'].create({
            'name': "Absence Leader", 'login': "absence.leader",
            'group_ids': [(6, 0, [self.env.ref('ar_hr.group_team_leader').id])]})
        self.assertFalse(self.Review.with_user(leader).has_access('read'))
        with self.assertRaises(UserError):
            review.with_user(leader).write({'classification': 'unexcused'})
        with self.assertRaises(UserError):
            review.with_user(leader).action_approve()
        review.with_user(self.hr).write({'classification': 'unexcused'})
        review.with_user(self.hr).action_approve()
        self.assertEqual((review.state, review.decided_by), ('approved', self.hr))

    def test_a_day_carrying_hrs_decision_cannot_be_deleted(self):
        """The review cascades with its day, and HR managers may delete days."""
        review = self._absent(date(2026, 9, 8))
        self._classify(review, classification='unexcused')
        review.with_user(self.hr).action_approve()

        with self.assertRaises(UserError):
            review.day_id.unlink()
        self.assertTrue(review.exists())

    def test_an_undecided_absence_day_can_still_go(self):
        review = self._absent(date(2026, 9, 9))
        review.day_id.unlink()
        self.assertFalse(review.exists())

    def test_an_employee_with_judged_days_is_archived_not_deleted(self):
        """Deleting the employee used to take their days, permissions and decisions with them."""
        self._absent(date(2026, 9, 10))
        with self.assertRaises(Exception), self.env.cr.savepoint():
            self.employee.unlink()
        self.employee.invalidate_recordset()
        self.assertTrue(self.employee.exists())

    def test_every_absence_opens_a_review_and_a_task_for_hr(self):
        review = self._absent(date(2026, 9, 7))
        self.assertEqual(review.state, 'submitted')
        tasks = self.env['retail.task.board'].with_user(self.hr)._retail_tasks()
        task = next(t for t in tasks if t and t['key'] == 'absence_approve')
        self.assertIn(review, self.Review.with_user(self.hr).search(task['domain']))

    def test_with_permission_is_one_day_from_pay_even_with_a_balance(self):
        """A day that should come from the balance is
        classified annual leave, which HR chooses."""
        review = self._absent(date(2026, 9, 7))
        balance = review.leave_balance
        self.assertGreaterEqual(balance, 1.0)
        self._classify(review, classification='permission', reason="Family matter",
                       notified_day_before=True)
        review.with_user(self.hr).action_approve()
        self.assertEqual(review.outcome, 'salary_day')
        self.assertEqual(self.Day._retail_absence_deduction(self.employee, date(2026, 9, 7)),
                         1.0)
        self.assertEqual(self.employee._retail_annual_balance_on(date(2026, 9, 8)),
                         balance, "nothing is taken from the balance")

    def test_casual_leave_with_a_balance_becomes_leave(self):
        review = self._absent(date(2026, 9, 7))
        balance = review.leave_balance
        review.with_user(self.hr).write({'classification': 'casual', 'reason': "Family matter"})
        review.with_user(self.hr).action_approve()
        self.assertEqual(review.outcome, 'balance')
        self.assertTrue(self.Day._retail_on_leave(self.employee, date(2026, 9, 7)))
        self.assertEqual(self.employee._retail_annual_balance_on(date(2026, 9, 8)),
                         balance - 1.0, "the day is taken from the balance")

    def test_with_no_balance_one_day_is_deducted_without_the_penalty(self):
        self.employee.sudo().hire_date = date(2026, 8, 1)   # under six months: no balance yet
        review = self._absent(date(2026, 9, 7))
        self._classify(review, classification='casual', reason="Emergency")
        review.with_user(self.hr).action_approve()
        self.assertEqual(review.outcome, 'salary_day')
        self.assertEqual(self.Day._retail_absence_deduction(self.employee, date(2026, 9, 7)),
                         1.0)

    def test_casual_leave_is_at_most_seven_days_a_year(self):
        for n in range(7):
            review = self._absent(date(2026, 8, 1 + n))
            self._classify(review, classification='casual', reason="Emergency")
            review.with_user(self.hr).action_approve()
            self.assertEqual(review.outcome, 'balance')
        eighth = self._absent(date(2026, 8, 10))
        self._classify(eighth, classification='casual', reason="Emergency")
        eighth.with_user(self.hr).action_approve()
        self.assertEqual(eighth.outcome, 'salary_day')

    def test_unclassified_or_unexcused_stays_a_day_and_a_half(self):
        review = self._absent(date(2026, 9, 7))
        self.assertEqual(self.Day._retail_absence_deduction(self.employee, date(2026, 9, 7)),
                         1.5)
        self._classify(review, classification='unexcused')
        review.with_user(self.hr).action_approve()
        self.assertEqual(review.outcome, 'unexcused')
        self.assertEqual(self.Day._retail_absence_deduction(self.employee, date(2026, 9, 7)),
                         1.5)
