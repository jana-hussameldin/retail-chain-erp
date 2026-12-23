"""One person's month in numbers, shown above the attendance lists."""
from datetime import date

from odoo.addons.ar_attendance.tests.common import RetailAttendanceCase


class TestMonthSummary(RetailAttendanceCase):

    def test_the_summary_adds_up_the_month_and_nothing_outside_it(self):
        employee = self._employee(name="Summary Subject", badge=False)
        Day = self.env['retail.attendance.day']
        Day.create({'employee_id': employee.id, 'date': date(2026, 9, 22), 'state': 'deduction',
                    'late_minutes': 35, 'late_arrival': True, 'deduction_days': 0.25})
        Day.create({'employee_id': employee.id, 'date': date(2026, 9, 23), 'state': 'absent',
                    'deduction_days': 1.5})
        Day.create({'employee_id': employee.id, 'date': date(2026, 9, 24), 'state': 'warning',
                    'missing_punch': True})
        Day.create({'employee_id': employee.id, 'date': date(2026, 9, 10), 'state': 'deduction',
                    'late_minutes': 99, 'late_arrival': True,
                    'deduction_days': 3.0})     # the month before

        lines = {line['key']: line for line in employee.retail_month_summary(
            '2026-09-21', '2026-10-20')}

        self.assertEqual(lines['late']['value'], 35)
        self.assertEqual(lines['absent']['value'], 1)
        self.assertEqual(lines['forgotten']['value'], 1)
        self.assertEqual(lines['deducted']['value'], '1.75')
        self.assertNotIn('amount', lines, "the summary carries no money")


class TestCloseChecks(RetailAttendanceCase):

    def test_the_close_lists_what_is_still_waiting(self):
        """A scan nobody owns inside the month is named on the close before it is fixed."""
        branch = self._department("Close Check Branch")
        device = self._device(department=branch, name="Close Check Terminal")
        scan = self._punch(device, '777', when='2026-08-25 06:00:00')
        self.assertEqual(scan.state, 'unmatched')
        close = self.env['retail.attendance.month.close'].create({
            'date_from': date(2026, 8, 21), 'date_to': date(2026, 9, 20),
            'department_id': branch.id})

        self.assertGreaterEqual(close.pending_count, 1)
        self.assertIn('Punches with no employee', close.pending_html)


class TestOnboarding(RetailAttendanceCase):

    def test_the_checklist_ticks_itself_from_the_employees_own_records(self):
        employee = self._employee(name="Onboarding Subject", badge=False)
        steps = dict((key, ok) for key, _label, ok, _who in employee._retail_onboarding_steps())
        self.assertFalse(steps['documents'])
        self.assertFalse(steps['fingerprint'])
        self.assertTrue(employee.retail_onboarding_open)

        device = self._device(name="Onboarding Terminal")
        self._enrol(device, '88', employee)
        employee.sudo().write({'retail_documents_complete': True})
        employee.invalidate_recordset()
        steps = dict((key, ok) for key, _label, ok, _who in employee._retail_onboarding_steps())
        self.assertTrue(steps['documents'] and steps['fingerprint'])
        # Insurance is optional until it starts: no step for it.
        self.assertNotIn('insurance', steps)
        self.assertIn(employee, self.env['hr.employee']._retail_onboarding_pending(['shift']))
        self.assertNotIn(employee,
                         self.env['hr.employee']._retail_onboarding_pending(['fingerprint']))


class TestDaySummary(RetailAttendanceCase):

    def test_a_forgotten_punch_says_which_one_and_when(self):
        employee = self._employee(name="Summary Punch", badge=False)
        Day = self.env['retail.attendance.day']
        # A 09:00-17:00 shift (UTC+3): one scan at 09:10 local is an arrival, so the departure was
        # the one forgotten.
        morning = Day.create({
            'employee_id': employee.id, 'date': date(2026, 9, 24), 'state': 'warning',
            'missing_punch': True, 'expected_start': '2026-09-24 06:00:00',
            'expected_end': '2026-09-24 14:00:00', 'actual_check_in': '2026-09-24 06:10:00'})
        self.assertEqual(morning.missing_side, 'check_out')
        self.assertIn('09:10', morning.day_summary)
        absent = Day.create({'employee_id': employee.id, 'date': date(2026, 9, 25),
                             'state': 'absent', 'deduction_days': 1.5})
        self.assertTrue(absent.day_summary)
