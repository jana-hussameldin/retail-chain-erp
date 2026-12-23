"""Odoo's own overtime engine stays off: only retail_overtime_* counts."""
from odoo.tests import tagged

from .common import RetailAttendanceCase


@tagged('post_install', '-at_install')
class TestCoreOvertimeOff(RetailAttendanceCase):

    def test_a_long_day_makes_no_overtime_line_of_odoos(self):
        employee = self._employee("Core Overtime Off", badge=False)
        attendance = self.env['hr.attendance'].create({
            'employee_id': employee.id, 'check_in': '2026-09-07 05:00:00',
            'check_out': '2026-09-07 19:00:00'})
        self.assertFalse(self.env['hr.attendance.overtime.line'].search(
            [('employee_id', '=', employee.id)]))
        self.assertFalse(attendance.overtime_hours)
