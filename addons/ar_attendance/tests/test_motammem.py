"""«المتمم»: the minutes at the end of the working day that were not worked.

Golden figures from the paper forms: form 1 (open shift, May 2026, total 5:16) and form 2 (shift
«18» ending 19:00, October 2026, total 277 minutes).: a day of nine hours
that left before the shift's end is still charged, as the old system did (form 2, 10/11 and 10/26).
"""
from datetime import date, datetime
from zoneinfo import ZoneInfo

from odoo.tests import tagged

from odoo.addons.ar_attendance.tests.common import RetailAttendanceCase
from odoo.addons.ar_attendance.tests.test_absence import AbsenceSetup

# Form 2: (day, check-in, check-out, المتمم). Every row with a scan; 10/03 is a lone check-out.
FORM_2 = [
    ('2026-10-01', '10:22', '20:47', 0),
    ('2026-10-03', None, '19:21', 0),
    ('2026-10-04', '10:04', '19:04', 0),
    ('2026-10-05', '10:05', '21:10', 0),
    ('2026-10-07', '10:12', '19:26', 0),
    ('2026-10-08', '10:09', '19:48', 0),
    ('2026-10-10', '10:30', '18:38', 22),
    ('2026-10-11', '09:23', '18:26', 34),     # 9:03 worked, still charged
    ('2026-10-12', '10:20', '18:18', 42),
    ('2026-10-13', '10:37', '19:00', 0),
    ('2026-10-14', '10:07', '19:02', 0),
    ('2026-10-15', '10:19', '19:01', 0),
    ('2026-10-17', '10:09', '19:01', 0),
    ('2026-10-18', '09:16', '18:11', 49),
    ('2026-10-19', '10:14', '18:16', 44),
    ('2026-10-20', '10:07', '20:07', 0),
    ('2026-10-21', '10:10', '18:57', 0),      # 3 minutes early: inside the grace
    ('2026-10-22', '10:10', '20:31', 0),
    ('2026-10-24', '09:30', '19:01', 0),
    ('2026-10-25', '09:24', '18:06', 54),
    ('2026-10-26', '09:16', '18:28', 32),     # 9:12 worked, still charged
]
FORM_2_REST = ('2026-10-02', '2026-10-09', '2026-10-16', '2026-10-23')
FORM_2_LEAVE = '2026-10-06'

# Form 1, open shift: (day, check-in, check-out); None where the form has no scan. A check-out
# after midnight is given as (next day, time). Absent days have no row.
FORM_1 = [
    ('2026-05-05', '10:29', None),
    ('2026-05-06', '10:22', None),
    ('2026-05-09', None, '21:22'),
    ('2026-05-10', None, ('2026-05-11', '00:13')),
    ('2026-05-11', None, '20:36'),
    ('2026-05-12', '10:55', '20:58'),
    ('2026-05-14', None, '20:03'),
    ('2026-05-17', None, '23:18'),
    ('2026-05-18', '10:55', '20:04'),
    ('2026-05-20', '09:28', '20:07'),
    ('2026-05-21', '10:24', None),
    ('2026-05-22', None, '22:42'),
    ('2026-05-23', '10:28', None),
    ('2026-05-25', '10:44', '23:08'),
    ('2026-05-26', '10:57', None),
    # 05/27, 07:51 to 01:50 (+1), 17:59 worked and المتمم 0, is left out: no shift says what
    # that stint was, and two scans that far apart are not paired on their own
    # (SCANS_ALONE_MAX_HOURS, 14). Its 01:50 would then pair with 05/28's 15:27.
    ('2026-05-28', '15:27', '20:00'),
    ('2026-05-29', '11:15', None),
    ('2026-05-30', '10:12', None),
    ('2026-05-31', '10:12', '18:23'),
]
FORM_1_MOTAMMEM = {date(2026, 5, 28): 267, date(2026, 5, 31): 49}   # 4:27 and 0:49


class MotammemSetup(AbsenceSetup):
    """The absence fixture's rostered branch: grace 15, one enrolled employee."""

    def _utc(self, day, clock):
        """Cairo wall-clock time as the naive UTC the punches are stored in."""
        tz = self.env['retail.attendance.punch']._pairing_settings()['tz']
        layout = '%Y-%m-%d %H:%M:%S' if clock.count(':') == 2 else '%Y-%m-%d %H:%M'
        local = datetime.strptime('%s %s' % (day, clock), layout).replace(tzinfo=tz)
        return local.astimezone(ZoneInfo('UTC')).replace(tzinfo=None)

    def _scan(self, day, clock):
        if isinstance(clock, tuple):
            day, clock = clock
        self._punch(self.device, 'D1', when=self._utc(day, clock))

    def _build(self):
        self.Punch._cron_build_attendances(employee_ids=self.employee.ids)
        self._evaluate()

    def _on(self, day):
        return self.Day.search([('employee_id', '=', self.employee.id), ('date', '=', day)])

    def _shift(self, hour_from, hour_to, name):
        return self.env['retail.shift.type'].create({
            'name': name, 'code': '%s_%s' % (name, self.employee.id), 'shift_family': 'fixed',
            'hour_from': hour_from, 'hour_to': hour_to, 'effective_date': '2024-01-01'})

    def _rostered_day(self, day, check_in, check_out, shift=None):
        self.Roster.create({'employee_id': self.employee.id, 'date': day,
                            'shift_type_id': (shift or self.shift).id})
        if check_in:
            self._scan(day, check_in)
        if check_out:
            self._scan(day, check_out)


@tagged('post_install', '-at_install')
class TestMotammemForm2(MotammemSetup, RetailAttendanceCase):
    """Form 2, shift «18» (10:00 to 19:00): المتمم is the shift's end less the check-out."""

    def setUp(self):
        super().setUp()
        self.shift = self._shift(10.0, 19.0, 'Form2Shift18')
        on_leave = date(2026, 10, 6)
        self.patch(type(self.Day), '_retail_on_leave', lambda _self, _e, day: day == on_leave)

    def test_every_row_of_form_2_and_its_total(self):
        for day, check_in, check_out, _minutes in FORM_2:
            self._rostered_day(day, check_in, check_out)
        for day in FORM_2_REST:
            self.Roster.create({'employee_id': self.employee.id, 'date': day, 'is_rest': True})
        self.Roster.create({'employee_id': self.employee.id, 'date': FORM_2_LEAVE,
                            'shift_type_id': self.shift.id})
        self._build()

        got = {day: self._on(day).motammem_minutes for day, *_rest in FORM_2}
        self.assertEqual(got, {day: minutes for day, _i, _o, minutes in FORM_2})
        for day in FORM_2_REST:
            self.assertIn(self._on(day).state, (False, 'rest'), "a rest day is no working day")
            self.assertEqual(self._on(day).motammem_minutes, 0)
        leave = self._on(FORM_2_LEAVE)
        self.assertEqual((leave.state, leave.motammem_minutes), ('leave', 0))
        self.assertTrue(self._on('2026-10-03').missing_punch)
        days = self.Day.search([('employee_id', '=', self.employee.id),
                                ('date', '>=', '2026-10-01'), ('date', '<=', '2026-10-26')])
        self.assertEqual(sum(days.mapped('motammem_minutes')), 277)

    def test_nine_hours_worked_but_left_before_the_end_is_still_charged(self):
        """: no "a full day is enough" exception."""
        self._rostered_day('2026-10-11', '09:23', '18:26')
        self._rostered_day('2026-10-26', '09:16', '18:28')
        self._build()

        for day, minutes in (('2026-10-11', 34), ('2026-10-26', 32)):
            record = self._on(day)
            span = record.actual_check_out - record.actual_check_in
            self.assertGreaterEqual(span.total_seconds() / 60, 540)
            self.assertEqual(record.motammem_minutes, minutes)
            self.assertEqual(record.state, 'ok', "early leave is not on the lateness ladder")
            self.assertEqual(record.excess_minutes, 0)
            self.assertFalse(record.permission_used)
            self.assertIn("time not worked", record.with_context(lang='en_US').explanation)

    def test_the_grace_boundary(self):
        """At the grace nothing; one minute past it, the whole time (form 2: 3 → 0, 22 → 22)."""
        self._rostered_day('2026-10-10', '10:00', '18:45')     # 15 minutes early
        self._rostered_day('2026-10-11', '10:00', '18:44')     # 16 minutes early
        self._build()

        self.assertEqual(self._on('2026-10-10').motammem_minutes, 0)
        self.assertEqual(self._on('2026-10-11').motammem_minutes, 16)

    def test_seconds_never_decide_a_minute(self):
        """Each time is floored to its minute before the subtraction, as on a day with no shift:
        19:00 less 18:38:30 is 22 (the form's 10/10), and 18:44:30 is 16, past the grace."""
        self._rostered_day('2026-10-10', '10:00', '18:38:30')
        self._rostered_day('2026-10-11', '10:00', '18:44:30')
        self._rostered_day('2026-10-12', '10:00', '18:45:59')     # 15: inside the grace
        self._build()

        self.assertEqual(self._on('2026-10-10').motammem_minutes, 22)
        self.assertEqual(self._on('2026-10-11').motammem_minutes, 16)
        self.assertEqual(self._on('2026-10-12').motammem_minutes, 0)

    def test_a_late_arrival_and_an_early_leave_are_two_separate_figures(self):
        self.policy.permission_minutes_from = '2026-01-01'
        self._rostered_day('2026-10-10', '10:30', '18:20')     # 30 late, 40 early
        self._build()

        record = self._on('2026-10-10')
        self.assertEqual((record.late_minutes, record.early_leave_minutes), (30, 40))
        self.assertEqual(record.excess_minutes, 30, "only the lateness goes to the balance")
        self.assertEqual(record.permission_minutes_charged, 30)
        self.assertEqual(record.motammem_minutes, 40)
        self.assertIn("time not worked", record.with_context(lang='en_US').explanation)

    def test_an_approved_permission_to_leave_early_takes_its_minutes_off(self):
        """An explicit permission reduces it; the monthly balance is never spent."""
        Permission = self.env['retail.attendance.permission']
        Permission.create({'employee_id': self.employee.id, 'date': '2026-10-10',
                           'kind': 'early', 'minutes': 30})
        Permission.create({'employee_id': self.employee.id, 'date': '2026-10-11',
                           'kind': 'early', 'minutes': 0})
        self._rostered_day('2026-10-10', '10:00', '18:00')     # 60 early, 30 permitted
        self._rostered_day('2026-10-11', '10:00', '18:00')     # a permission with no length
        self._build()

        partly = self._on('2026-10-10')
        self.assertEqual(partly.motammem_minutes, 30)
        self.assertEqual(self._on('2026-10-11').motammem_minutes, 0)
        self.assertEqual(partly.permission_minutes_charged, 0)
        explanation = partly.with_context(lang='en_US').explanation
        self.assertIn("Left 60 minutes before the end of the shift", explanation)
        self.assertIn("An approved permission covers 30 of them; the other 30", explanation)

    def test_the_rebuild_reads_the_permissions_once(self):
        """The permissions are read once per employee for a rebuild, not once a day."""
        for n in range(10, 20):
            self._rostered_day('2026-10-%02d' % n, '10:00', '18:00')
        self.Punch._cron_build_attendances(employee_ids=self.employee.ids)
        self.env.flush_all()
        cr = self.env.cr
        execute = type(cr).execute
        reads = []

        def counted(cursor, query, *args, **kwargs):
            if 'FROM "retail_attendance_permission"' in str(query):
                reads.append(query)
            return execute(cursor, query, *args, **kwargs)

        self.patch(type(cr), 'execute', counted)
        self._evaluate()
        self.assertEqual(self._on('2026-10-19').motammem_minutes, 60)
        self.assertLessEqual(len(reads), 2, "one read per employee, not one per day")

    def test_days_that_give_nothing(self):
        Mission = self.env['retail.attendance.mission']
        Mission.create({'employee_id': self.employee.id, 'date_from': '2026-10-12',
                        'date_to': '2026-10-12', 'mission_type': 'full',
                        'destination': "Supplier", 'reason': "Stock"})
        Mission.create({'employee_id': self.employee.id, 'date_from': '2026-10-13',
                        'date_to': '2026-10-13', 'mission_type': 'half',
                        'half_period': 'second_half', 'destination': "Supplier",
                        'reason': "Stock"})
        self._rostered_day('2026-10-10', None, None)               # absent
        self._rostered_day('2026-10-11', '10:00', None)            # a lone scan
        self._rostered_day('2026-10-12', '10:00', '15:00')         # full-day errand
        self._rostered_day('2026-10-13', '10:00', '15:00')         # errand for the second half
        self.Roster.create({'employee_id': self.employee.id, 'date': '2026-10-14',
                            'is_rest': True})
        self._scan('2026-10-14', '10:00')                          # worked on a rest day
        self._scan('2026-10-14', '15:00')
        self._build()

        expected = {'2026-10-10': 'absent', '2026-10-12': 'mission', '2026-10-14': 'rest'}
        for day in ('2026-10-10', '2026-10-11', '2026-10-12', '2026-10-13', '2026-10-14'):
            record = self._on(day)
            self.assertEqual(record.motammem_minutes, 0, day)
            if day in expected:
                self.assertEqual(record.state, expected[day], day)
        self.assertTrue(self._on('2026-10-11').missing_punch)

    def test_an_hr_decision_clears_it(self):
        self._rostered_day('2026-10-10', '10:00', '18:00')
        self._build()
        record = self._on('2026-10-10')
        self.assertEqual(record.motammem_minutes, 60)

        record.sudo().write({'hr_decision': 'present', 'hr_decision_reason': "Sent home"})
        self._evaluate()
        self.assertEqual(record.motammem_minutes, 0)


@tagged('post_install', '-at_install')
class TestMotammemNightShift(MotammemSetup, RetailAttendanceCase):

    def test_a_check_out_after_midnight_belongs_to_the_evening_it_started(self):
        night = self._shift(16.0, 1.0, 'MotammemNight')            # 16:00 to 01:00
        self._rostered_day('2026-10-10', '16:00', ('2026-10-11', '00:30'), shift=night)
        self._rostered_day('2026-10-12', '16:00', ('2026-10-13', '00:50'), shift=night)
        self._build()

        self.assertEqual(self._on('2026-10-10').motammem_minutes, 30)
        self.assertEqual(self._on('2026-10-12').motammem_minutes, 0, "ten minutes: in the grace")
        self.assertFalse(self._on('2026-10-11'), "the 00:30 check-out made no day of its own")


@tagged('post_install', '-at_install')
class TestMotammemOpenShift(MotammemSetup, RetailAttendanceCase):
    """Form 1, «وردية مفتوحة»: no shift, so المتمم is the full nine hours less the time worked."""

    def test_every_row_of_form_1_and_its_total(self):
        for day, check_in, check_out in FORM_1:
            if check_in:
                self._scan(day, check_in)
            if check_out:
                self._scan(day, check_out)
        self._build()

        days = self.Day.search([('employee_id', '=', self.employee.id),
                                ('date', '>=', '2026-05-01'), ('date', '<=', '2026-05-31')])
        got = {day.date: day.motammem_minutes for day in days if day.motammem_minutes}
        self.assertEqual(got, FORM_1_MOTAMMEM)
        self.assertEqual(sum(days.mapped('motammem_minutes')), 316, "5:16")
        for day in (date(2026, 5, 28), date(2026, 5, 31)):
            record = days.filtered(lambda d, day=day: d.date == day)
            self.assertEqual(record.state, 'ok', "never the balance, a warning or a quarter day")
            self.assertEqual((record.excess_minutes, record.deduction_days), (0, 0.0))
            self.assertEqual(record.permission_minutes_charged, 0)

    def test_the_grace_boundary_on_a_day_with_no_shift(self):
        self._scan('2026-05-12', '10:00')
        self._scan('2026-05-12', '18:45')                       # 8:45, fifteen short
        self._scan('2026-05-13', '10:00')
        self._scan('2026-05-13', '18:44')                       # 8:44, sixteen short
        self._build()

        self.assertEqual((self._on('2026-05-12').state, self._on('2026-05-12').motammem_minutes),
                         ('review', 0), "inside the grace it waits for HR, as before")
        self.assertEqual(self._on('2026-05-13').motammem_minutes, 16)

    def test_eight_hours_for_an_accountant(self):
        self.employee.job_id = self.env['hr.job'].create(
            {'name': "Motammem Accountant", 'retail_full_day_hours': 8})
        self._scan('2026-05-12', '10:00')
        self._scan('2026-05-12', '17:30')                       # 7:30 of eight
        self._build()

        self.assertEqual(self._on('2026-05-12').motammem_minutes, 30)


@tagged('post_install', '-at_install')
class TestMotammemLeavesLatenessAlone(MotammemSetup, RetailAttendanceCase):
    """A day with no early leave is judged exactly as before: the same minutes, the same ladder."""

    def test_lateness_and_the_quarter_day_are_unchanged(self):
        self.policy.permission_balance_minutes = 0
        self.shift = self._shift(10.0, 19.0, 'MotammemLate')
        self._rostered_day('2026-10-10', '10:30', '19:00')     # 30 late: the warning
        self._rostered_day('2026-10-11', '10:30', '19:05')     # 30 late again: a quarter day
        self._rostered_day('2026-10-12', '11:10', '19:00')     # 70 late: half a day
        self._build()

        first, second, third = (self._on(d) for d in ('2026-10-10', '2026-10-11', '2026-10-12'))
        self.assertEqual((first.late_minutes, first.excess_minutes, first.state), (30, 30, 'warning'))
        self.assertEqual((second.excess_minutes, second.state, second.deduction_days),
                         (30, 'deduction', 0.25))
        self.assertEqual((third.excess_minutes, third.deduction_days, third.deduction_step),
                         (70, 0.5, 'half'))
        self.assertEqual(sum((first | second | third).mapped('motammem_minutes')), 0)
