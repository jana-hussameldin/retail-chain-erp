"""The close recalculates every day it stamps.

The last recalculation before a branch close ran only for today's members of the branch, while the
close stamped every day dated in it: somebody who moved out during the month, or left, kept what the
last hourly run had left on their days there, frozen for good.
"""
from unittest.mock import patch

from odoo.tests import tagged

from .common import RetailAttendanceCase
from .test_absence import AbsenceSetup


@tagged('post_install', '-at_install')
class TestMonthCloseRebuildsMovers(AbsenceSetup, RetailAttendanceCase):

    def test_a_movers_days_are_recalculated_before_they_are_stamped(self):
        self._roster()
        self._punch(self.device, 'D1', when='%s 06:00:00' % self.day)
        self._punch(self.device, 'D1', when='%s 14:00:00' % self.day)
        self.Punch._cron_build_attendances(employee_ids=self.employee.ids)
        self._evaluate()
        self.assertEqual(self._day().deduction_days, 0.0)
        # What a stale run left on the day: the absence from before the scans came in.
        self._day().sudo().write({'state': 'absent', 'deduction_days': 1.5})

        close = self.env['retail.attendance.month.close'].sudo().create({
            'date_from': '2026-08-01', 'date_to': '2026-08-31',
            'department_id': self.branch.id})
        # The employee is no longer among the branch's members -- moved out, or left -- while
        # the day is still dated in it.
        with patch.object(type(close), '_covered_employee_ids', lambda record: []):
            close.action_close()

        day = self._day()
        self.assertEqual(close.state, 'closed')
        self.assertEqual(day.close_id, close)
        self.assertEqual(day.deduction_days, 0.0, "recalculated before it was fixed")
        self.assertNotEqual(day.state, 'absent')
