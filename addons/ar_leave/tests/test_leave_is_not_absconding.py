"""Somebody away on approved leave is not offered to HR as having walked out.

The departures screen offers everybody a terminal has not seen for a week, with the reason
"absconded" already filled in. A mother on her 120 days of maternity leave, or anybody on a long
annual or sick leave, has not scanned for a week either, and was offered with the rest.
"""
from freezegun import freeze_time

from odoo.tests import tagged

from odoo.addons.ar_attendance.tests.common import RetailAttendanceCase
from odoo.addons.ar_attendance.tests.test_absence import AbsenceSetup


@tagged('post_install', '-at_install')
class TestLeaveIsNotAbsconding(AbsenceSetup, RetailAttendanceCase):

    def setUp(self):
        super().setUp()
        self.employee.sudo().hire_date = '2020-01-01'
        self.quiet = self._employee(name="Walked Out", badge=False)
        self.quiet.department_id = self.branch
        self._enrol(self.device, 'D2', self.quiet)
        self._punch(self.device, 'D1', when='2026-09-01 07:00:00')
        self._punch(self.device, 'D2', when='2026-09-01 07:00:00')

    def _leave(self, date_from, date_to):
        leave = self.env['hr.leave'].with_context(leave_skip_state_check=True).create({
            'employee_id': self.employee.id,
            'holiday_status_id': self.env.ref('ar_leave.leave_type_annual').id,
            'request_date_from': date_from, 'request_date_to': date_to,
        })
        leave.action_approve()
        if leave.state != 'validate':
            leave.action_validate()
        return leave

    def _suggested(self):
        departure = self.env['retail.departure'].create({})
        departure.action_suggest_absent()
        return departure.line_ids.employee_id

    def test_somebody_on_leave_today_is_not_offered(self):
        self._leave('2026-09-02', '2026-09-20')

        with freeze_time('2026-09-15 10:00:00'):
            suggested = self._suggested()

        self.assertIn(self.quiet, suggested)
        self.assertNotIn(self.employee, suggested)

    def test_somebody_back_from_leave_this_week_is_not_offered_yet(self):
        """Back on the 13th: two days without a scan after a long leave is not a week of it."""
        self._leave('2026-09-02', '2026-09-12')

        with freeze_time('2026-09-15 10:00:00'):
            self.assertNotIn(self.employee, self._suggested())

    def test_somebody_whose_leave_ended_long_ago_is_offered(self):
        self._leave('2026-09-02', '2026-09-05')

        with freeze_time('2026-09-25 10:00:00'):
            self.assertIn(self.employee, self._suggested())
