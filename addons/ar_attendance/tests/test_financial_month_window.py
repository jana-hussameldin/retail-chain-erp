"""The violation/forgotten-punch reset window and the permission-balance window both move to the
financial month (21st to 20th) at the owner's request, so payroll, the monthly close and both dashboards can never disagree
with attendance about which days a month covers."""
from datetime import date

from odoo.tests import tagged

from .common import RetailAttendanceCase


@tagged('post_install', '-at_install')
class TestFinancialMonthWindow(RetailAttendanceCase):

    def test_reset_window_start_uses_the_financial_month_not_the_calendar_month(self):
        Day = self.env['retail.attendance.day']
        # The 10th of September belongs to the window that opened on the 21st of August, not the
        # 1st of September -- a lateness on the 10th must not reset a count the pay period it is
        # charged against has not rolled over yet.
        start = Day._reset_window_start(None, date(2026, 9, 10))
        self.assertEqual(start, date(2026, 8, 21))

    def test_reset_window_rolls_over_the_day_after_the_20th(self):
        Day = self.env['retail.attendance.day']
        start = Day._reset_window_start(None, date(2026, 9, 21))
        self.assertEqual(start, date(2026, 9, 21))

    def test_yearly_and_never_modes_are_unaffected(self):
        Day = self.env['retail.attendance.day']
        department = self._department()
        policy = self.env['retail.branch.policy'].create({
            'department_id': department.id, 'warning_reset': 'yearly'})
        self.assertEqual(Day._reset_window_start(policy, date(2026, 9, 10)), date(2026, 1, 1))
        never_policy = self.env['retail.branch.policy'].create({
            'department_id': self._department().id, 'warning_reset': 'never'})
        self.assertEqual(Day._reset_window_start(never_policy, date(2026, 9, 10)), date(1900, 1, 1))

    def test_permission_balance_window_uses_the_financial_month(self):
        employee = self._employee()
        Day = self.env['retail.attendance.day']
        self.env['retail.attendance.day'].create({
            'employee_id': employee.id,
            'date': date(2026, 8, 22),
            'permission_used': True,
            'permission_minutes_charged': 60,
        })
        # The 10th of September looks back into the window starting 21 August, so the charge
        # above (22 August) still counts against this month's balance.
        used = Day._permission_minutes_used_in_month(employee, date(2026, 9, 10))
        self.assertEqual(used, 60)

    def test_permission_balance_window_does_not_reach_into_the_previous_financial_month(self):
        employee = self._employee()
        Day = self.env['retail.attendance.day']
        self.env['retail.attendance.day'].create({
            'employee_id': employee.id,
            'date': date(2026, 8, 20),
            'permission_used': True,
            'permission_minutes_charged': 60,
        })
        # 20 August sits in the financial month that ended 20 August, so a check on 10 September
        # (window starting 21 August) must not see it.
        used = Day._permission_minutes_used_in_month(employee, date(2026, 9, 10))
        self.assertEqual(used, 0)

    def test_month_close_defaults_to_the_financial_month(self):
        close = self.env['retail.attendance.month.close'].new({})
        expected_from, expected_to = self.env.company._retail_financial_month()
        self.assertEqual(close.date_from, expected_from)
        self.assertEqual(close.date_to, expected_to)

    # ------------------------------------------------------------------ end to end, across the
    # boundary itself: the 20th and the 21st are one day apart on the calendar and a full cycle
    # apart for the engine. Owner's rule: each month must stand alone in practice, not only in the
    # helper that computes its window.

    def test_lateness_on_the_20th_and_the_21st_are_judged_in_separate_cycles(self):
        branch = self._department(name="Boundary Branch")
        device = self._device(department=branch, serial_number='BOUND00001')
        employee = self._employee(name="Boundary Subject", badge=False)
        employee.department_id = branch
        self._enrol(device, 'B1', employee)

        shift = self.env['retail.shift.type'].create({
            'name': 'Boundary 09-17', 'code': 'BOUNDARY_%s' % employee.id,
            'shift_family': 'fixed', 'hour_from': 9.0, 'hour_to': 17.0,
            'effective_date': '2024-01-01',
        })
        self.env['retail.branch.policy'].search(
            [('department_id', '=', branch.id)]).unlink()
        self.env['retail.branch.policy'].create({
            'department_id': branch.id, 'shift_policy': 'fixed',
            'fixed_shift_type_id': shift.id, 'rest_dayofweek': '4',
        })
        Punch = self.env['retail.attendance.punch']
        Day = self.env['retail.attendance.day']

        def worked(day_str, in_utc, out_utc):
            self.env['retail.attendance.punch'].create({
                'device_id': device.id, 'device_user_id': 'B1',
                'punch_time': '%s %s' % (day_str, in_utc)})
            self.env['retail.attendance.punch'].create({
                'device_id': device.id, 'device_user_id': 'B1',
                'punch_time': '%s %s' % (day_str, out_utc)})
            Punch._cron_build_attendances(employee_ids=employee.ids)

        # Four latenesses inside the cycle that ends on the 20th of September, each arriving 06:20
        # UTC (09:20 local, 20 minutes past a 09:00 shift), exhausting the 240 minute balance at
        # 60 minutes each -- deliberately landing the last one ON the 20th itself, the boundary day.
        for day_str in ('2026-09-01', '2026-09-08', '2026-09-15', '2026-09-20'):
            worked(day_str, '06:20:00', '14:00:00')
        Day._cron_build_days(employee_ids=employee.ids)
        for day_str in ('2026-09-01', '2026-09-08', '2026-09-15', '2026-09-20'):
            day = Day.search([('employee_id', '=', employee.id), ('date', '=', day_str)])
            self.assertEqual(day.state, 'permission',
                             "%s should still be covered -- the balance is not exhausted until "
                             "the fourth one" % day_str)

        # The 21st opens the next cycle. If the balance carried over, this fifth lateness would
        # find it empty and become a violation; since it starts fresh, it is covered exactly like
        # the first one of the month before.
        worked('2026-09-21', '06:20:00', '14:00:00')
        Day._cron_build_days(employee_ids=employee.ids)
        day_21 = Day.search([('employee_id', '=', employee.id), ('date', '=', '2026-09-21')])
        self.assertEqual(day_21.state, 'permission')
        # And it is the first cycle charged by the minute: twenty minutes late takes twenty, where
        # the four before it on the old cycle took an hour each.
        self.assertEqual(day_21.permission_balance_left, 220,
                         "a fresh 240 minute balance, less the 20 just charged")
