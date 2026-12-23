"""An hourly run that finds nothing changed writes nothing.

The overtime run rewrote every undecided attendance and the day run every judged day, each hour,
setting nothing but write_date: thousands of updates and row locks of 20 to 35 seconds on the rows
managers were approving at that moment.
"""
from contextlib import contextmanager
from unittest.mock import patch

from odoo.tests import tagged

from odoo.addons.ar_attendance.tests.common import RetailAttendanceCase
from odoo.addons.ar_attendance.tests.test_absence import AbsenceSetup


@tagged('post_install', '-at_install')
class TestQuietRerun(AbsenceSetup, RetailAttendanceCase):

    @contextmanager
    def _writes(self):
        """Count the records written on the day and attendance models while inside."""
        written = []
        for model in ('retail.attendance.day', 'hr.attendance'):
            cls = type(self.env[model])
            original = cls.write

            def counting(records, vals, _original=original):
                written.extend(records)
                return _original(records, vals)
            patcher = patch.object(cls, 'write', counting)
            patcher.start()
            self.addCleanup(patcher.stop)
        yield written

    def test_a_second_run_with_nothing_changed_writes_no_row(self):
        self.policy.overtime_eligible = True
        self.employee.sudo().write({'wage': 9000.0})
        for day in ('2026-08-03', '2026-08-04', '2026-08-05'):
            self.Roster.create({'employee_id': self.employee.id, 'date': day,
                                'shift_type_id': self.shift.id})
            self._punch(self.device, 'D1', when='%s 06:20:00' % day)    # 09:20, late
            self._punch(self.device, 'D1', when='%s 17:00:00' % day)    # 20:00, overtime
        self._roster(date='2026-08-06')                                 # absent
        self.Punch._cron_build_attendances(employee_ids=self.employee.ids)
        Attendance = self.env['hr.attendance']
        self.Day._cron_build_days(employee_ids=self.employee.ids)
        Attendance._cron_calculate_overtime(employee_ids=self.employee.ids)
        self.assertTrue(self.Day.search([('employee_id', '=', self.employee.id)]))
        self.assertTrue(Attendance.search([('employee_id', '=', self.employee.id),
                                           ('retail_overtime_hours', '>', 0)]))

        with self._writes() as written:
            self.Day._cron_build_days(employee_ids=self.employee.ids)
            Attendance._cron_calculate_overtime(employee_ids=self.employee.ids)

        self.assertFalse(written, "an unchanged run still wrote %s" % written)
