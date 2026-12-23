from datetime import datetime

from odoo.tests import tagged

from odoo.addons.ar_attendance.tests.common import RetailAttendanceCase


@tagged('post_install', '-at_install')
class TestHrCompletesForgottenPunch(RetailAttendanceCase):
    """HR enters the scan that was missing so the day's hours are right, and chooses whether the
    day is still a forgotten punch. A 09:00-17:00 branch; August 2026 in Cairo is UTC+3, so
    06:00 UTC is 09:00 on the wall and 14:00 UTC 17:00."""

    def setUp(self):
        super().setUp()
        self.branch = self._department(name="Completion Branch")
        self.device = self._device(department=self.branch, serial_number='COMPL0001')
        self.employee = self._employee(name="Completion Subject", badge=False)
        self.employee.department_id = self.branch
        self._enrol(self.device, 'C1', self.employee)
        shift = self.env['retail.shift.type'].create({
            'name': 'Completion 09-17', 'code': 'COMPL_%s' % self.employee.id,
            'shift_family': 'fixed', 'hour_from': 9.0, 'hour_to': 17.0,
            'effective_date': '2024-01-01',
        })
        self.env['retail.branch.policy'].search(
            [('department_id', '=', self.branch.id)]).unlink()
        self.env['retail.branch.policy'].create({
            'department_id': self.branch.id, 'shift_policy': 'fixed',
            'fixed_shift_type_id': shift.id, 'rest_dayofweek': '4',
        })
        self.hr_user = self._user_in('hr.group_hr_user', 'completion.hr')
        self.Day = self.env['retail.attendance.day']
        self.Punch = self.env['retail.attendance.punch']

    def _forgotten(self, day, *moments):
        """A day with only the scans given, built and judged."""
        for moment in moments or ('%s 06:00:00' % day,):
            self._punch(self.device, 'C1', when=moment)
        self.Punch._cron_build_attendances(employee_ids=self.employee.ids)
        self.Day._cron_build_days(employee_ids=self.employee.ids)
        return self.Punch.search([('employee_id', '=', self.employee.id),
                                  ('punch_time', '>=', '%s 00:00:00' % day),
                                  ('punch_time', '<=', '%s 23:59:59' % day)])

    def _wizard(self, punches):
        return self.env['retail.manual.attendance.wizard'].with_user(
            self.hr_user).with_context(active_ids=punches.ids)

    def _complete(self, punches, counts, check_in, check_out):
        wizard = self._wizard(punches).create({
            'note': "The terminal beeped but the check-out did not register.",
            'check_in': check_in, 'check_out': check_out,
            'counts_as_forgotten': counts,
        })
        wizard.action_confirm()

    def _day(self, day):
        return self.Day.search([('employee_id', '=', self.employee.id), ('date', '=', day)])

    def test_the_tick_starts_ticked_for_one_scan(self):
        punch = self._forgotten('2026-08-03')
        self.assertTrue(self._wizard(punch).default_get(['counts_as_forgotten'])
                        ['counts_as_forgotten'])

    def test_the_tick_starts_unticked_for_more_scans(self):
        punches = self._forgotten('2026-08-03', '2026-08-03 06:00:00', '2026-08-03 06:30:00')
        punches.write({'state': 'review', 'attendance_id': False})
        self.assertFalse(self._wizard(punches).default_get(['counts_as_forgotten'])
                         ['counts_as_forgotten'])

    def test_completed_and_still_a_forgotten_punch(self):
        punch = self._forgotten('2026-08-03')
        self.assertTrue(self._day('2026-08-03').missing_punch)

        self._complete(punch, True, datetime(2026, 8, 3, 6, 0), datetime(2026, 8, 3, 14, 0))

        day = self._day('2026-08-03')
        self.assertTrue(day.missing_punch)
        self.assertEqual(day.state, 'warning')
        self.assertEqual((day.actual_check_in, day.actual_check_out),
                         (datetime(2026, 8, 3, 6, 0), datetime(2026, 8, 3, 14, 0)))
        self.assertTrue(punch.attendance_id.retail_counts_as_forgotten)
        self.assertEqual(day.day_summary,
                         "A forgotten punch completed by HR: in at 09:00, out at 17:00")

    def test_completed_ones_climb_the_ladder(self):
        self._forgotten('2026-08-01')
        punch = self._forgotten('2026-08-03')
        self._complete(punch, True, datetime(2026, 8, 3, 6, 0), datetime(2026, 8, 3, 14, 0))
        day = self._day('2026-08-03')
        self.assertEqual(day.violation_sequence, 2)
        self.assertEqual(day.state, 'deduction')
        self.assertEqual(day.deduction_days, 0.25)

    def test_unticked_the_day_is_ordinary(self):
        punch = self._forgotten('2026-08-03')
        self._complete(punch, False, datetime(2026, 8, 3, 6, 0), datetime(2026, 8, 3, 14, 0))
        day = self._day('2026-08-03')
        self.assertFalse(day.missing_punch)
        self.assertEqual(day.state, 'ok')
        self.assertFalse(punch.attendance_id.retail_counts_as_forgotten)

    def test_one_penalty_only_not_a_lateness_on_top(self):
        # HR types an arrival 40 minutes late: the day is the forgotten punch, not a lateness.
        punch = self._forgotten('2026-08-03', '2026-08-03 14:00:00')
        self._complete(punch, True, datetime(2026, 8, 3, 6, 40), datetime(2026, 8, 3, 14, 0))
        day = self._day('2026-08-03')
        self.assertTrue(day.missing_punch)
        self.assertEqual(day.state, 'warning')
        self.assertFalse(day.permission_used)
        self.assertEqual(day.deduction_days, 0.0)

    def test_a_waiting_request_carries_the_choice(self):
        punch = self._forgotten('2026-08-03')
        request = self.env['retail.manual.attendance.request'].sudo().create({
            'employee_id': self.employee.id, 'punch_ids': [(6, 0, punch.ids)],
            'shift_day': '2026-08-03',
            'check_in': datetime(2026, 8, 3, 6, 0), 'check_out': datetime(2026, 8, 3, 14, 0),
            'note': "Terminal lost the check-out.", 'requested_by_id': self.hr_user.id,
            'counts_as_forgotten': True,
        })
        request.action_confirm()
        self.assertTrue(punch.attendance_id.retail_counts_as_forgotten)
        self.assertTrue(self._day('2026-08-03').missing_punch)
