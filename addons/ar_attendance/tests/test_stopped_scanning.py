"""Somebody who stops scanning is absent until HR decides.

Two days or more in a row with no shift, no scan and no leave are absences, a day's pay each; a
single day off the branch never rostered is the week's day off, not. Whoever HR marked as having no
fingerprint is paid in full, and a scan, an errand or HR's decision takes the absence away.
"""
from datetime import date, datetime, timedelta
from zoneinfo import ZoneInfo

from odoo import fields
from odoo.tests import tagged

from .common import RetailAttendanceCase

D = date(2026, 11, 22)


@tagged('post_install', '-at_install')
class TestStoppedScanning(RetailAttendanceCase):

    def setUp(self):
        super().setUp()
        self.shift = self.env.ref('ar_attendance.shift_morning_9_6')
        self.branch = self._department(
            "Stopped Branch", parent_id=self.env.ref('ar_hr.branches_department').id)
        self.env['retail.branch.policy'].create({
            'department_id': self.branch.id, 'shift_policy': 'roster'})
        self.device = self._device(department=self.branch)
        self.device.sudo().last_seen = fields.Datetime.now()
        self.employee = self._employee("Stopped Worker", department_id=self.branch.id,
                                       hire_date=date(2026, 1, 1))
        self._enrol(self.device, '901', self.employee)
        self.Day = self.env['retail.attendance.day'].sudo()
        self.Roster = self.env['retail.shift.roster']
        # 22 worked; 23, 24, 25 nothing at all; 26 the roster's rest; 27 nothing; 28 worked.
        for day in (D, D + timedelta(days=6)):
            self.Roster.create({'employee_id': self.employee.id, 'date': day,
                                'shift_type_id': self.shift.id})
            self._worked(day)
        self.Roster.create({'employee_id': self.employee.id, 'date': D + timedelta(days=4),
                            'is_rest': True})

    def _worked(self, day, employee=None):
        employee = employee or self.employee
        tz = employee._punch_activity_timezone()

        def utc(hour):
            local = datetime.combine(day, datetime.min.time()).replace(tzinfo=tz) \
                + timedelta(hours=hour)
            return local.astimezone(ZoneInfo('UTC')).replace(tzinfo=None)

        return self.env['hr.attendance'].create({
            'employee_id': employee.id, 'check_in': utc(9.0), 'check_out': utc(18.0),
            'retail_shift_day': day})

    @property
    def _week(self):
        return [('employee_id', '=', self.employee.id), ('date', '>=', D),
                ('date', '<=', D + timedelta(days=6))]

    def _build(self):
        self.Day._cron_build_days(employee_ids=self.employee.ids, date_from=D,
                                  date_to=D + timedelta(days=6))

    def _days(self):
        days = self.Day.with_context(active_test=False).search(
            [('employee_id', '=', self.employee.id), ('date', '>=', D),
             ('date', '<=', D + timedelta(days=6))], order='date')
        return {(day.date - D).days: (day.state, day.active, day.deduction_days)
                for day in days}

    def test_three_days_with_nothing_are_absences_and_a_lone_day_off_is_not(self):
        self._build()
        days = self._days()
        for n in (1, 2, 3):
            self.assertEqual(days[n], ('absent', True, 1.0), n)
        self.assertEqual(days[5], ('none', False, 0.0), "one day off nobody rostered")
        absences = self.Day.search(self._week + [('stopped_scanning', '=', True)])
        self.assertEqual(len(absences), 3)
        self.assertEqual(sum(absences.mapped('deduction_days')), 3.0,
                         "counted by everything that counts absences: they are active days")

    def test_somebody_with_no_fingerprint_is_paid_in_full(self):
        self.employee.sudo().retail_fingerprint_mode = 'none'
        self._build()
        days = self._days()
        self.assertEqual([days[n][0] for n in (1, 2, 3)], ['none'] * 3)
        self.assertFalse(any(days[n][1] for n in (1, 2, 3)))

    def test_a_scan_in_the_middle_breaks_the_run(self):
        self._build()
        self.Roster.create({'employee_id': self.employee.id, 'date': D + timedelta(days=2),
                            'shift_type_id': self.shift.id})
        self._worked(D + timedelta(days=2))
        self._build()
        days = self._days()
        self.assertEqual(days[2][0], 'ok')
        self.assertEqual((days[1], days[3]), (('none', False, 0.0), ('none', False, 0.0)),
                         "a day on each side is no longer a run")
        self.assertFalse(self.Day.search(self._week + [('stopped_scanning', '=', True)]))

    def test_an_errand_takes_the_absence_away(self):
        self._build()
        self.env['retail.attendance.mission'].create({
            'employee_id': self.employee.id, 'date_from': D + timedelta(days=1),
            'date_to': D + timedelta(days=3), 'destination': "Another branch",
            'reason': "Seconded"})
        self._build()
        days = self._days()
        self.assertEqual([days[n][0] for n in (1, 2, 3)], ['mission'] * 3)
        self.assertEqual(sum(days[n][2] for n in (1, 2, 3)), 0.0)

    def test_a_silent_terminal_is_no_absence(self):
        self.device.sudo().last_seen = datetime(2026, 11, 22, 10)
        self._build()
        days = self._days()
        self.assertEqual([days[n][:2] for n in (1, 2, 3)], [('none', False)] * 3)

    def test_a_terminal_that_goes_silent_later_keeps_the_absences_before_it(self):
        """Production, a terminal stopped, and twelve hours later the next rebuild
        turned its people's absences of the whole month into nothing."""
        self._build()
        # Last heard at noon on the 25th: the 23rd and 24th were delivered, the 25th may not be.
        self.device.sudo().last_seen = datetime(2026, 11, 25, 10)
        self._build()
        days = self._days()
        self.assertEqual([days[n] for n in (1, 2)], [('absent', True, 1.0)] * 2)
        self.assertEqual(days[3], ('none', False, 0.0), "the day it stopped proves nothing")

    def test_a_terminal_never_heard_proves_nothing(self):
        self.device.sudo().last_seen = False
        self._build()
        self.assertFalse(self.Day.search(self._week + [('stopped_scanning', '=', True)]))

    def test_closing_the_month_during_an_outage_keeps_the_absences(self):
        self._build()
        self.device.sudo().last_seen = fields.Datetime.now() - timedelta(days=1)
        close = self.env['retail.attendance.month.close'].sudo().create({
            'date_from': D, 'date_to': D + timedelta(days=6), 'department_id': self.branch.id})
        close._retail_rebuild_period()
        absences = self.Day.search(self._week + [('stopped_scanning', '=', True)])
        self.assertEqual(sum(absences.mapped('deduction_days')), 3.0)

    def test_their_own_branch_terminal_silent_is_no_absence_though_another_branch_works(self):
        """Enrolled on another branch's terminal too, which works: their own one is the one
        that would hold their scans."""
        elsewhere = self._department(
            "Stopped Elsewhere", parent_id=self.env.ref('ar_hr.branches_department').id)
        other = self._device(department=elsewhere)
        other.sudo().last_seen = fields.Datetime.now()
        self._enrol(other, '901', self.employee)
        self.device.sudo().last_seen = datetime(2026, 11, 22, 10)
        self._build()
        days = self._days()
        self.assertEqual([days[n][:2] for n in (1, 2, 3)], [('none', False)] * 3)

    def test_somebody_on_no_terminal_at_all_is_absent_too(self):
        self.env['retail.device.enrolment'].sudo().search(
            [('employee_id', '=', self.employee.id)]).unlink()
        self._build()
        days = self._days()
        self.assertEqual([days[n] for n in (1, 2, 3)], [('absent', True, 1.0)] * 3)

    def test_two_days_in_a_row_are_absences_too(self):
        # 23 and 24 nothing; 25 worked.
        self.Roster.create({'employee_id': self.employee.id, 'date': D + timedelta(days=3),
                            'shift_type_id': self.shift.id})
        self._worked(D + timedelta(days=3))
        self._build()
        days = self._days()
        self.assertEqual([days[n] for n in (1, 2)], [('absent', True, 1.0)] * 2)
        self.assertEqual(days[3][0], 'ok')

    def test_nothing_before_the_rule(self):
        early = date(2026, 11, 10)
        for day in (early, early + timedelta(days=5)):
            self.Roster.create({'employee_id': self.employee.id, 'date': day,
                                'shift_type_id': self.shift.id})
            self._worked(day)
        self.Day._cron_build_days(employee_ids=self.employee.ids, date_from=early,
                                  date_to=early + timedelta(days=5))
        days = self.Day.with_context(active_test=False).search(
            [('employee_id', '=', self.employee.id), ('date', '>', early),
             ('date', '<', early + timedelta(days=5))])
        self.assertEqual(set(days.mapped('state')), {'none'})

    def test_the_day_says_no_shift_and_no_approval(self):
        """HR staging tests, a stopped-scanning day read "no scan at all on a rostered
        day" and "absent with permission, approved by HR", though it had no shift and nobody
        approved anything."""
        self._build()
        day = self.Day.search(self._week + [('stopped_scanning', '=', True)], limit=1)
        self.assertIn("no shift and no scan", day.day_summary)
        self.assertNotIn("rostered day", day.day_summary)
        self.assertIn("stopped scanning", day.ladder_step)
        self.assertNotIn("HR", day.ladder_step)
        self.assertIn("No shift was entered", day.explanation)
        self.assertNotIn("approved by HR", day.explanation)
