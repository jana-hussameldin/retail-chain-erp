from datetime import date, datetime

from odoo.tests import tagged

from odoo.addons.ar_attendance.tests.common import RetailAttendanceCase


class RegulationCase(RetailAttendanceCase):
    """A 09:00-17:00 branch, rest on Friday. August 2026 in Cairo is UTC+3: 06:00 UTC is 09:00 on
    the wall and 14:00 UTC is 17:00."""

    def setUp(self):
        super().setUp()
        self.branch = self._department(name="Regulation Branch")
        self.device = self._device(department=self.branch, serial_number='REGUL0001')
        self.employee = self._employee(name="Regulation Subject", badge=False)
        self.employee.department_id = self.branch
        self._enrol(self.device, 'R1', self.employee)
        shift = self.env['retail.shift.type'].create({
            'name': 'Regulation 09-17', 'code': 'REGUL_%s' % self.employee.id,
            'shift_family': 'fixed', 'hour_from': 9.0, 'hour_to': 17.0,
            'effective_date': '2024-01-01',
        })
        self.env['retail.branch.policy'].search(
            [('department_id', '=', self.branch.id)]).unlink()
        self.policy = self.env['retail.branch.policy'].create({
            'department_id': self.branch.id, 'shift_policy': 'fixed',
            'fixed_shift_type_id': shift.id, 'rest_dayofweek': '4',
        })
        self.Day = self.env['retail.attendance.day']
        self.Punch = self.env['retail.attendance.punch']

    def _scan(self, *moments):
        for moment in moments:
            self._punch(self.device, 'R1', when=moment)

    def _build(self):
        self.Punch._cron_build_attendances(employee_ids=self.employee.ids)
        self.Day._cron_build_days(employee_ids=self.employee.ids)

    def _day(self, day):
        return self.Day.search([('employee_id', '=', self.employee.id), ('date', '=', day)])

    def _attendances(self, day):
        return self.env['hr.attendance'].search([
            ('employee_id', '=', self.employee.id), ('retail_shift_day', '=', day)],
            order='check_in')


@tagged('post_install', '-at_install')
class TestQuarterDayOnly(RegulationCase):
    """rc_rules: past the permission balance, and for a forgotten punch, a warning the first time
    and a quarter day every time after -- no half day on either ladder, from the regulation's
    date. Four late days spend the 240-minute balance, the fifth is the warning, the sixth a
    quarter, the seventh -- over an hour late -- was half a day and is now a quarter."""

    def _late_month(self):
        late = {'2026-08-01': '06:30:00', '2026-08-02': '06:30:00', '2026-08-03': '06:30:00',
                '2026-08-04': '06:30:00', '2026-08-05': '06:30:00', '2026-08-06': '06:30:00',
                '2026-08-08': '07:10:00'}
        for day, arrival in late.items():
            self._scan('%s %s' % (day, arrival), '%s 14:00:00' % day)
        self._build()

    def test_a_long_lateness_is_a_quarter_day_from_the_date(self):
        self.policy.quarter_day_only_from = date(2026, 8, 1)
        self._late_month()
        self.assertEqual(self._day('2026-08-05').state, 'warning')
        long_late = self._day('2026-08-08')
        self.assertEqual(long_late.state, 'deduction')
        self.assertEqual(long_late.deduction_days, 0.25)
        self.assertEqual(long_late.deduction_step, 'quarter')
        self.assertEqual(long_late.ladder_step,
                         "Violation no. 3: a quarter day deducted (whatever its length)")

    def test_before_the_date_the_old_ladder_stands(self):
        self.policy.quarter_day_only_from = date(2026, 8, 9)
        self._late_month()
        long_late = self._day('2026-08-08')
        self.assertEqual(long_late.deduction_days, 0.5)
        self.assertEqual(long_late.ladder_step,
                         "Violation no. 3: half a day deducted (an hour or more)")

    def test_no_date_keeps_the_half_day(self):
        self.policy.quarter_day_only_from = False
        self._late_month()
        self.assertEqual(self._day('2026-08-08').deduction_days, 0.5)

    def _three_forgotten(self):
        self._scan('2026-08-01 06:00:00', '2026-08-02 06:00:00', '2026-08-03 06:00:00')
        self._build()
        return [self._day(day) for day in ('2026-08-01', '2026-08-02', '2026-08-03')]

    def test_forgotten_punches_stop_at_a_quarter_day(self):
        self.policy.quarter_day_only_from = date(2026, 8, 1)
        first, second, third = self._three_forgotten()
        self.assertTrue(all(day.missing_punch for day in (first, second, third)))
        self.assertEqual(first.state, 'warning')
        self.assertEqual((second.deduction_days, third.deduction_days), (0.25, 0.25))
        self.assertEqual(third.deduction_step, 'quarter')

    def test_forgotten_punches_before_the_date_reach_half_a_day(self):
        first, second, third = self._three_forgotten()
        self.assertEqual(first.state, 'warning')
        self.assertEqual((second.deduction_days, third.deduction_days), (0.25, 0.5))

    def test_hr_is_told_the_ladder_of_the_day(self):
        self.policy.quarter_day_only_from = date(2026, 8, 1)
        first, _second, _third = self._three_forgotten()
        self.assertEqual(
            first._retail_hr_decision_note('forgotten'),
            "On the month's forgotten-punch ladder: a warning the first time, a quarter day "
            "every time after.")


@tagged('post_install', '-at_install')
class TestFirstAndLastScan(RegulationCase):
    """rc_time: the first scan of the day is the check-in and the last the check-out, whatever
    was scanned between; one scan only is a forgotten punch."""

    def setUp(self):
        super().setUp()
        self.policy.first_last_scan_from = date(2026, 8, 1)

    def test_scans_in_the_middle_do_not_count(self):
        self._scan('2026-08-03 06:00:00', '2026-08-03 09:00:00', '2026-08-03 10:00:00',
                   '2026-08-03 14:00:00')
        self._build()
        attendance = self._attendances(date(2026, 8, 3))
        self.assertEqual(len(attendance), 1)
        self.assertEqual(attendance.check_in, datetime(2026, 8, 3, 6, 0))
        self.assertEqual(attendance.check_out, datetime(2026, 8, 3, 14, 0))
        day = self._day('2026-08-03')
        self.assertEqual((day.actual_check_in, day.actual_check_out),
                         (datetime(2026, 8, 3, 6, 0), datetime(2026, 8, 3, 14, 0)))
        self.assertEqual(day.state, 'ok')
        scans = self.Punch.search([('employee_id', '=', self.employee.id)])
        self.assertEqual(set(scans.mapped('state')), {'processed'})
        self.assertEqual(scans.attendance_id, attendance)

    def test_scans_arriving_through_the_day_stretch_the_same_pair(self):
        self._scan('2026-08-03 06:00:00', '2026-08-03 09:00:00')
        self._build()
        self._scan('2026-08-03 10:00:00')
        self._build()
        self._scan('2026-08-03 14:00:00')
        self._build()
        attendance = self._attendances(date(2026, 8, 3))
        self.assertEqual(len(attendance), 1)
        self.assertEqual((attendance.check_in, attendance.check_out),
                         (datetime(2026, 8, 3, 6, 0), datetime(2026, 8, 3, 14, 0)))
        self.assertEqual(self._day('2026-08-03').state, 'ok')

    def test_an_odd_number_of_scans_leaves_nothing_for_review(self):
        self._scan('2026-08-03 06:00:00', '2026-08-03 10:00:00', '2026-08-03 14:00:00')
        self._build()
        attendance = self._attendances(date(2026, 8, 3))
        self.assertEqual(len(attendance), 1)
        self.assertEqual(attendance.check_out, datetime(2026, 8, 3, 14, 0))
        self.assertFalse(self.Punch.search([('employee_id', '=', self.employee.id),
                                            ('state', '=', 'review')]))

    def test_lateness_and_early_leaving_come_from_the_first_and_last_scan(self):
        # In at 09:30, out to lunch and back, last scan 16:00: 30 minutes late, an hour early.
        self._scan('2026-08-03 06:30:00', '2026-08-03 09:00:00', '2026-08-03 10:00:00',
                   '2026-08-03 13:00:00')
        self._build()
        day = self._day('2026-08-03')
        self.assertEqual(day.late_minutes, 30)
        self.assertEqual(day.early_leave_minutes, 60)

    def test_one_scan_is_a_forgotten_punch(self):
        self._scan('2026-08-03 06:00:00')
        self._build()
        self.assertTrue(self._day('2026-08-03').missing_punch)

    def test_two_scans_close_together_are_an_arrival_and_a_departure(self):
        # Read to the letter: the first is the check-in, the last the check-out.
        self._scan('2026-08-03 06:00:00', '2026-08-03 06:10:00')
        self._build()
        attendance = self._attendances(date(2026, 8, 3))
        self.assertEqual((attendance.check_in, attendance.check_out),
                         (datetime(2026, 8, 3, 6, 0), datetime(2026, 8, 3, 6, 10)))
        self.assertFalse(self._day('2026-08-03').missing_punch)

    def test_the_next_day_is_its_own_pair(self):
        self._scan('2026-08-03 06:00:00', '2026-08-03 14:00:00',
                   '2026-08-04 06:00:00', '2026-08-04 14:00:00')
        self._build()
        self.assertEqual(len(self._attendances(date(2026, 8, 3))), 1)
        self.assertEqual(len(self._attendances(date(2026, 8, 4))), 1)

    def test_the_daily_sheet_reads_the_first_and_last_scan(self):
        self._scan('2026-08-03 06:00:00', '2026-08-03 07:00:00')
        self.env['ar.daily.attendance']._record_punches(
            self.Punch.search([('employee_id', '=', self.employee.id)]))
        sheet = self.env['ar.daily.attendance'].search([
            ('employee_id', '=', self.employee.id), ('date', '=', '2026-08-03')])
        self.assertEqual((sheet.check_in, sheet.check_out),
                         (datetime(2026, 8, 3, 6, 0), datetime(2026, 8, 3, 7, 0)))

    def test_before_the_date_scans_pair_two_at_a_time(self):
        self.policy.first_last_scan_from = date(2026, 8, 4)
        self._scan('2026-08-03 06:00:00', '2026-08-03 09:00:00', '2026-08-03 10:00:00',
                   '2026-08-03 14:00:00')
        self._build()
        first, second = self._attendances(date(2026, 8, 3))
        self.assertEqual((first.check_in, first.check_out),
                         (datetime(2026, 8, 3, 6, 0), datetime(2026, 8, 3, 9, 0)))
        self.assertEqual((second.check_in, second.check_out),
                         (datetime(2026, 8, 3, 10, 0), datetime(2026, 8, 3, 14, 0)))


@tagged('post_install', '-at_install')
class TestFirstAndLastScanOpenMonth(RegulationCase):
    """the first and last scan from the financial month open now, which began
    on 21 November 2026, so a day at two branches is not charged as short or as leaving early. No
    date is set here: the branch's own default is the one read. Cairo is UTC+2 in November."""

    def setUp(self):
        super().setUp()
        self.other_device = self._device(department=self._department(name="Second Branch"),
                                         serial_number='REGUL0002')
        self._enrol(self.other_device, 'R2', self.employee)

    def _scan_at(self, device_user, device, moment):
        self._punch(device, device_user, when=moment)

    def test_the_rule_covers_the_open_month(self):
        self.assertEqual(self.policy.first_last_scan_from, date(2026, 11, 21))
        self.assertEqual(self.policy.quarter_day_only_from, date(2026, 11, 21))

    def test_a_long_lateness_in_the_open_month_is_a_quarter_day(self):
        # Changes #21/#22 from the branch's default date. One hour per lateness off the balance,
        # as in August: four spend it, the fifth is the warning, the sixth a quarter, and the
        # seventh -- seventy minutes late -- a quarter too, not half a day.
        self.policy.permission_minutes_from = False
        late = {'2026-11-21': '07:30:00', '2026-11-22': '07:30:00', '2026-11-23': '07:30:00',
                '2026-11-24': '07:30:00', '2026-11-25': '07:30:00', '2026-11-26': '07:30:00',
                '2026-11-28': '08:10:00'}
        for day, arrival in late.items():
            self._scan('%s %s' % (day, arrival), '%s 15:00:00' % day)
        self._build()
        self.assertEqual(self._day('2026-11-25').state, 'warning')
        long_late = self._day('2026-11-28')
        self.assertEqual(long_late.state, 'deduction')
        self.assertEqual(long_late.deduction_days, 0.25)
        self.assertEqual(long_late.deduction_step, 'quarter')

    def test_a_day_at_two_branches_with_no_shift_is_not_short(self):
        self.policy.write({'shift_policy': 'roster', 'fixed_shift_type_id': False})
        # A 09:00-12:00, B 12:40-18:00: three hours and five hours twenty were 40 minutes short.
        self._scan_at('R1', self.device, '2026-11-25 07:00:00')
        self._scan_at('R1', self.device, '2026-11-25 10:00:00')
        self._scan_at('R2', self.other_device, '2026-11-25 10:40:00')
        self._scan_at('R2', self.other_device, '2026-11-25 16:00:00')
        self._build()
        attendance = self._attendances(date(2026, 11, 25))
        self.assertEqual(len(attendance), 1)
        self.assertEqual((attendance.check_in, attendance.check_out),
                         (datetime(2026, 11, 25, 7, 0), datetime(2026, 11, 25, 16, 0)))
        day = self._day('2026-11-25')
        self.assertEqual(day.excess_minutes, 0)
        self.assertEqual(day.deduction_days, 0.0)
        self.assertEqual(day.state, 'review', "nine hours wait for HR to confirm a full day")

    def test_a_shift_day_ends_at_the_last_scan_at_the_other_branch(self):
        # In at A 09:00, a scan at B 12:30, out at B 18:00: the 18:00 is the check-out.
        self._scan_at('R1', self.device, '2026-11-25 07:00:00')
        self._scan_at('R2', self.other_device, '2026-11-25 10:30:00')
        self._scan_at('R2', self.other_device, '2026-11-25 16:00:00')
        self._build()
        attendance = self._attendances(date(2026, 11, 25))
        self.assertEqual(len(attendance), 1)
        self.assertEqual(attendance.check_out, datetime(2026, 11, 25, 16, 0))
        day = self._day('2026-11-25')
        self.assertEqual(day.actual_check_out, datetime(2026, 11, 25, 16, 0))
        self.assertEqual(day.early_leave_minutes, 0)
        self.assertFalse(day.missing_punch)
        self.assertEqual(day.deduction_days, 0.0)
