"""With or without permission is read from HR's decision, never from the price."""
from datetime import date
from unittest.mock import patch

from odoo.tests import tagged

from odoo.addons.ar_leave.models.retail_absence_review import RetailAbsenceReview

from .common import RetailLeaveCase


@tagged('post_install', '-at_install')
class TestAbsenceKind(RetailLeaveCase):

    def setUp(self):
        super().setUp()
        self.branch = self._department(
            "Absence Kind Branch", parent_id=self.env.ref('ar_hr.branches_department').id)
        self.employee = self._employee("Absence Kind Person", department_id=self.branch.id)
        self.employee.sudo().hire_date = date(2026, 8, 1)       # under six months: no balance yet
        self.hr = self.env['res.users'].create({
            'name': "Absence Kind HR", 'login': "absence.kind.hr",
            'group_ids': [(6, 0, [self.env.ref('base.group_user').id,
                                  self.env.ref('hr.group_hr_user').id])]})
        self.Day = self.env['retail.attendance.day'].sudo().with_context(lang='en_US')
        self.Review = self.env['retail.absence.review']
        rejudge = patch.object(RetailAbsenceReview, '_rejudge', lambda self: None)
        rejudge.start()
        self.addCleanup(rejudge.stop)

    def _absent(self, day, **values):
        record = self.Day.create({'employee_id': self.employee.id, 'date': day, 'state': 'absent',
                                  'deduction_days': 1.0, **values})
        self.Review._retail_sync(employee_ids=self.employee.ids)
        return record, self.Review.search([('day_id', '=', record.id)]).with_user(self.hr)

    def _approve(self, review, classification):
        review.write({'classification': classification, 'reason': "Family matter"})
        review.action_approve()

    def test_a_review_excuses_only_once_hr_approves_it(self):
        record, review = self._absent(date(2026, 11, 23))
        self.assertTrue(record._retail_absence_unexcused(), "nobody classified it")
        review.sudo().write({'classification': 'permission', 'reason': "Family matter",
                             'state': 'submitted'})
        self.assertTrue(record._retail_absence_unexcused(), "HR has not answered")
        self.assertIn("Absent without permission", record.ladder_step)
        review.action_approve()
        self.assertEqual(review.outcome, 'salary_day')
        self.assertFalse(record._retail_absence_unexcused())
        self.assertIn("Absent with permission", record.ladder_step)
        self.assertIn("Absent with permission", record.explanation)

    def test_a_refused_or_unexcused_review_is_without_permission(self):
        refused, review = self._absent(date(2026, 11, 23))
        review.write({'classification': 'permission', 'reason': "Family matter",
                      'refusal_reason': "Nobody was told"})
        review.action_refuse()
        unexcused, review = self._absent(date(2026, 11, 24))
        self._approve(review, 'unexcused')
        self.assertTrue(refused._retail_absence_unexcused())
        self.assertTrue(unexcused._retail_absence_unexcused())

    def test_casual_leave_with_no_balance_is_with_permission(self):
        record, review = self._absent(date(2026, 11, 23))
        self._approve(review, 'casual')
        self.assertEqual(review.outcome, 'salary_day')
        self.assertFalse(record._retail_absence_unexcused())

    def test_hrs_decision_on_the_day_is_read_before_the_review(self):
        record, review = self._absent(date(2026, 11, 23))
        self._approve(review, 'permission')
        record.write({'hr_decision': 'unexcused'})
        self.assertTrue(record._retail_absence_unexcused())
        record.write({'hr_decision': 'excused'})
        self.assertFalse(record._retail_absence_unexcused())

    def test_somebody_who_stopped_scanning_is_a_plain_absence_until_hr_decides(self):
        decided, review = self._absent(date(2026, 11, 24), stopped_scanning=True)
        self._approve(review, 'unexcused')
        self.assertTrue(decided._retail_absence_unexcused())
        record, review = self._absent(date(2026, 11, 23), stopped_scanning=True)
        self.assertFalse(record._retail_absence_unexcused())
        self.assertIn("stopped scanning", record.ladder_step)
        self._approve(review, 'permission')
        self.assertFalse(record._retail_absence_unexcused())
        self.assertNotIn("stopped scanning", record.ladder_step)

    def test_the_attendance_report_counts_each_kind_where_both_cost_one_day(self):
        _record, review = self._absent(date(2026, 11, 23))
        self._approve(review, 'permission')
        self._absent(date(2026, 11, 24))
        sheet = self.env['retail.attendance.report'].create({
            'date_from': date(2026, 11, 21), 'date_to': date(2026, 11, 30),
            'department_ids': [(6, 0, self.branch.ids)]})._report_values()
        person = next(person for branch in sheet['branches'] for person in branch['people']
                      if person['name'] == self.employee.name)
        self.assertEqual((person['absent'], person['unexcused']), (2, 1))
