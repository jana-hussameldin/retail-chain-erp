"""One day missed is an absence without permission; two or more in a row are plain absence days until
HR decides."""
from datetime import date
from unittest.mock import patch

from odoo.tests import tagged

from odoo.addons.ar_leave.models.retail_absence_review import RetailAbsenceReview

from .common import RetailLeaveCase

SUNDAY, MONDAY, TUESDAY, WEDNESDAY = (date(2026, 11, day) for day in (22, 23, 24, 25))


@tagged('post_install', '-at_install')
class TestAbsenceInARow(RetailLeaveCase):

    def setUp(self):
        super().setUp()
        self.employee = self._employee("Absent In A Row")
        self.employee.sudo().hire_date = date(2026, 8, 1)
        self.Day = self.env['retail.attendance.day'].sudo().with_context(lang='en_US')
        rejudge = patch.object(RetailAbsenceReview, '_rejudge', lambda self: None)
        rejudge.start()
        self.addCleanup(rejudge.stop)

    def _days(self, states, cost=1.0):
        return self.Day.create([{
            'employee_id': self.employee.id, 'date': day, 'state': state,
            'deduction_days': cost if state == 'absent' else 0.0}
            for day, state in states.items()]).sorted('date')

    def _unexcused(self, days):
        self.env.invalidate_all()       # the neighbours moved: the next page reads them again
        return [day._retail_absence_unexcused() for day in days]

    def test_one_day_is_without_permission_and_a_run_is_not(self):
        days = self._days({SUNDAY: 'absent'})
        self.assertEqual(self._unexcused(days), [True])
        days += self._days({MONDAY: 'absent', TUESDAY: 'absent'})
        self.assertEqual(self._unexcused(days), [False] * 3, "the first day is in the run too")
        for day in days:
            self.assertIn("in a row", day.ladder_step)
            self.assertIn("until HR decides", day.explanation)
            self.assertEqual(day.deduction_days, 1.0)

    def test_a_day_worked_ends_a_run_and_a_rest_day_does_not(self):
        days = self._days({SUNDAY: 'absent', MONDAY: 'ok', TUESDAY: 'absent'})
        self.assertEqual(self._unexcused(days), [True, False, True])
        days[1].state = 'rest'
        self.assertEqual(self._unexcused(days), [False] * 3)

    def test_hrs_decision_stands_over_the_run(self):
        days = self._days(dict.fromkeys((SUNDAY, MONDAY, TUESDAY, WEDNESDAY), 'absent'))
        days[0].hr_decision = 'unexcused'
        self.assertEqual(self._unexcused(days), [True, False, False, False])
        # Excused, a day ends the run: the one left alone after it is a day missed on its own.
        days[2].hr_decision = 'excused'
        self.assertEqual(self._unexcused(days), [True, False, False, True])

    def test_hrs_answer_to_the_review_decides_its_day(self):
        days = self._days(dict.fromkeys((SUNDAY, MONDAY, TUESDAY), 'absent'))
        Review = self.env['retail.absence.review'].sudo()
        Review._retail_sync(employee_ids=self.employee.ids)
        reviews = Review.search([('day_id', 'in', days.ids)], order='date')
        reviews[0].write({'state': 'approved', 'outcome': 'unexcused'})
        reviews[1].write({'state': 'refused', 'outcome': 'unexcused'})
        self.assertEqual(self._unexcused(days), [True, True, False])

    def test_a_day_before_the_rule_keeps_its_kind(self):
        days = self._days({date(2026, 11, 19): 'absent', date(2026, 11, 20): 'absent'}, cost=1.5)
        self.assertEqual(self._unexcused(days), [True, True])

    def test_many_people_are_read_together(self):
        people = self.employee
        for number in range(5):
            people |= self._employee("Absent In A Row %s" % number)
        days = self.Day.create([{'employee_id': person.id, 'date': day, 'state': 'absent',
                                 'deduction_days': 1.0}
                                for person in people for day in (SUNDAY, MONDAY)])
        self.env.flush_all()
        self.env.invalidate_all()
        days.mapped('state')
        with self.assertQueryCount(3):
            self.assertTrue(all(days.mapped('absence_in_a_row')))
