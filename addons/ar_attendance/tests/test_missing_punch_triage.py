"""The forgotten-punch queue marks each day's likely cause: nobody else at the
branch scanned around the missing time -- the terminal; others did -- the person."""
from datetime import date, datetime, timedelta

from odoo.tests import tagged

from .common import RetailAttendanceCase

DAY = date(2026, 9, 15)
END = datetime(2026, 9, 15, 15, 0)   # UTC, the missing scan out


@tagged('post_install', '-at_install')
class TestMissingPunchTriage(RetailAttendanceCase):

    def setUp(self):
        super().setUp()
        self.branch = self._department(name="Triage Branch")
        self.device = self._device(department=self.branch)
        self.person = self._employee(name="Triage Person", department_id=self.branch.id)
        self.colleague = self._employee(name="Triage Colleague", department_id=self.branch.id)
        self._enrol(self.device, 'T1', self.colleague)
        self.day = self.env['retail.attendance.day'].create({
            'employee_id': self.person.id, 'date': DAY, 'state': 'warning',
            'missing_punch': True, 'expected_start': END - timedelta(hours=8),
            'expected_end': END})

    def test_nobody_scanned_around_it_the_terminal(self):
        self._punch(self.device, 'T1', when=END - timedelta(hours=3))
        self.assertEqual(self.day.missing_punch_cause, 'terminal')

    def test_a_colleague_scanned_around_it_the_person(self):
        self._punch(self.device, 'T1', when=END + timedelta(minutes=10))
        self.assertEqual(self.day.missing_punch_cause, 'person')
        Day = self.env['retail.attendance.day']
        self.assertIn(self.day, Day.search([('missing_punch_cause', '=', 'person')]))
        self.assertNotIn(self.day, Day.search([('missing_punch_cause', '=', 'terminal')]))

    def test_a_day_with_both_scans_has_no_cause(self):
        self.day.missing_punch = False
        self.assertFalse(self.day.missing_punch_cause)
