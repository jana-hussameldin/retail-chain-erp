"""An absence without permission costs a day and a half: the day not worked and half a day's
penalty. HR took the half off from 21 November 2026 and put it back
on every day, so a day either side of that date costs the same."""
from datetime import date

from odoo.tests import tagged

from odoo.addons.ar_attendance.models.retail_attendance_day import ABSENCE_DEDUCTION_DAYS

from .common import RetailAttendanceCase
from .test_absence import AbsenceSetup

LAST_OLD, FIRST_NEW = date(2026, 11, 20), date(2026, 11, 21)


@tagged('post_install', '-at_install')
class TestAbsencePrice(AbsenceSetup, RetailAttendanceCase):

    def _absent_on(self, day):
        self.day = day
        self._roster()
        self._evaluate()
        record = self._day().with_context(lang='en_US')
        self.assertEqual(record.state, 'absent')
        return record

    def _alone_on(self, day):
        """An absence on its own: the two dates follow each other, and two absences in a row are
        another kind (ar_leave)."""
        mine = [('employee_id', '=', self.employee.id)]
        self.Roster.search(mine).unlink()           # or the build makes the first day again
        self.Day.search(mine).with_context(retail_rebuild=True).unlink()
        return self._absent_on(day)

    def test_a_day_and_a_half_on_either_side_of_the_21st_of_november(self):
        self.assertEqual(ABSENCE_DEDUCTION_DAYS, 1.5)
        self.assertEqual(self._absent_on(LAST_OLD).deduction_days, 1.5)
        self.assertEqual(self._absent_on(FIRST_NEW).deduction_days, 1.5)

    def test_the_half_day_is_the_penalty(self):
        for day in (LAST_OLD, FIRST_NEW):
            record = self._alone_on(day)
            self.assertEqual(record._retail_disciplinary_days(), 0.5)
            self.assertIn("absence without permission", record.explanation)
            self.assertIn("half a day's penalty", record.explanation)

    def test_an_absence_nobody_excused_is_without_permission_whatever_it_costs(self):
        for day in (LAST_OLD, FIRST_NEW):
            record = self._alone_on(day)
            self.assertTrue(record._retail_absence_unexcused())
            self.assertIn("Absent without permission", record.ladder_step)

    def test_hrs_own_decision_costs_the_same_as_the_systems(self):
        hr = self._user_in('hr.group_hr_user', 'absence.price.hr')
        for day in (LAST_OLD, FIRST_NEW):
            record = self._absent_on(day).with_user(hr)
            self.assertIn("A day and a half", record._retail_hr_decision_note('unexcused'))
            record._retail_set_hr_decision('unexcused', "Did not come")
            self.assertEqual((record.state, record.deduction_days), ('absent', 1.5))
            self.assertTrue(record._retail_absence_unexcused())
            self.assertIn("absent without permission", record.explanation)

    def test_stopped_scanning_and_a_held_absence_are_not_without_permission(self):
        """Somebody who stopped scanning is a plain absence until HR decides. A
        roster never confirmed deducts nothing, so it is neither kind yet."""
        stopped = self.Day.create({
            'employee_id': self.employee.id, 'date': date(2026, 11, 24), 'state': 'absent',
            'deduction_days': 1.0, 'stopped_scanning': True})
        held = self.Day.create({
            'employee_id': self.employee.id, 'date': date(2026, 11, 25), 'state': 'absent',
            'deduction_days': 0.0, 'roster_unapproved': True})
        self.assertFalse(stopped._retail_absence_unexcused())
        self.assertIn("Absent, stopped scanning", stopped.with_context(lang='en_US').ladder_step)
        stopped.write({'hr_decision': 'unexcused'})
        self.assertTrue(stopped._retail_absence_unexcused(), "HR decided it")
        self.assertFalse(held._retail_absence_unexcused())
