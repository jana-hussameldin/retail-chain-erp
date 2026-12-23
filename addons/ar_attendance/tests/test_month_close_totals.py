"""The close's totals are added up in the database: the list showed four
of them per row and loaded every day of the month for each."""
from datetime import date

from odoo.tests import tagged

from .common import RetailAttendanceCase


@tagged('post_install', '-at_install')
class TestMonthCloseTotals(RetailAttendanceCase):

    def test_the_totals_count_the_branch_days_of_the_period(self):
        root = self.env.ref('ar_hr.branches_department')
        branch = self._department("Totals Branch", parent_id=root.id)
        other = self._department("Totals Other Branch", parent_id=root.id)
        first = self._employee("Totals One", department_id=branch.id)
        second = self._employee("Totals Two", department_id=branch.id)
        outsider = self._employee("Totals Outsider", department_id=other.id)
        Day = self.env['retail.attendance.day']
        for employee, day, state, deducted, forgotten in (
                (first, date(2026, 8, 25), 'deduction', 0.25, False),
                (first, date(2026, 8, 26), 'deduction', 0.5, True),
                (second, date(2026, 8, 27), 'warning', 0.0, True),
                (second, date(2026, 8, 28), 'ok', 0.0, False),
                (second, date(2026, 9, 25), 'deduction', 0.5, False),   # the next month
                (outsider, date(2026, 8, 25), 'absent', 1.5, False)):
            Day.create({'employee_id': employee.id, 'date': day, 'state': state,
                        'deduction_days': deducted, 'missing_punch': forgotten})
        close = self.env['retail.attendance.month.close'].create({
            'date_from': date(2026, 8, 21), 'date_to': date(2026, 9, 20),
            'department_id': branch.id})

        self.assertEqual((close.day_count, close.employee_count), (4, 2))
        self.assertAlmostEqual(close.deduction_days_total, 0.75)
        self.assertEqual(close.missing_punch_day_count, 2)
        self.assertAlmostEqual(close.missing_punch_deduction_days, 0.5)
        self.assertIn('2', close.missing_punch_warning)

    def test_an_empty_month_reads_zero(self):
        close = self.env['retail.attendance.month.close'].create({
            'date_from': date(2031, 8, 21), 'date_to': date(2031, 9, 20)})
        self.assertEqual((close.day_count, close.employee_count, close.missing_punch_day_count),
                         (0, 0, 0))
        self.assertEqual(close.deduction_days_total, 0.0)
        self.assertFalse(close.missing_punch_warning)
