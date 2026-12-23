"""A day with no shift keeps the grace period, and its shortfall is «المتمم».

on a day of 16:04 to 01:00 with no shift that cost 0.01 of a day:. the four-hour monthly permission
balance by the minute first, then a warning, then a quarter of a day under an hour and half a day
from an hour -- never a share of the day like 0.14 -- and eight hours for the accountants.
"""
from odoo.tests import tagged

from odoo.addons.ar_attendance.tests.common import RetailAttendanceCase
from odoo.addons.ar_attendance.tests.test_absence import AbsenceSetup


@tagged('post_install', '-at_install')
class TestNoShiftGrace(AbsenceSetup, RetailAttendanceCase):

    def setUp(self):
        super().setUp()
        self.hr_user = self._user_in('hr.group_hr_user', 'noshift.hr')
        # The balance is spent by the minute, as on every branch.
        self.policy.permission_minutes_from = '2026-01-01'

    def _stay(self, start, end='23:00:00', day=None, end_day=None):
        """Cairo is UTC+3 in August: 23:00 UTC is 02:00 the next morning."""
        day = day or self.day
        end_day = end_day or {'2026-08-05': '2026-08-05', '2026-08-06': '2026-08-06'}[day]
        self._punch(self.device, 'D1', when='%s %s' % (day, start))
        self._punch(self.device, 'D1', when='%s %s' % (end_day, end))
        self.Punch._cron_build_attendances(employee_ids=self.employee.ids)
        self._evaluate()

    def _day_on(self, day):
        return self.Day.search([('employee_id', '=', self.employee.id), ('date', '=', day)])

    # ------------------------------------------------------------------ the grace period

    def test_five_minutes_short_is_inside_the_grace_and_nothing_is_deducted(self):
        self._stay('14:04:00')                       # 17:04 to 02:00: 8:56, four minutes short
        record = self._day()

        self.assertEqual(record.state, 'review', "waits for HR, like nine hours")
        self.assertEqual(record.deduction_days, 0.0)
        self.assertTrue(record.full_day_confirmable)
        self.assertIn("grace", record.with_context(lang='en_US').nine_hour_cover)

        record.with_user(self.hr_user).action_confirm_full_day()
        self.assertEqual(record.state, 'ok')

    def test_exactly_the_grace_short_is_still_a_full_day(self):
        self._stay('14:15:00')                       # 8:45, fifteen minutes short
        self.assertEqual(self._day().state, 'review')
        self.assertEqual(self._day().deduction_days, 0.0)

    def test_one_minute_past_the_grace_is_the_whole_shortfall_as_time_not_worked(self):
        self._stay('14:16:00')                       # 8:44, sixteen minutes short
        record = self._day()

        self.assertEqual(record.state, 'ok')
        self.assertEqual(record.motammem_minutes, 16)
        self.assertEqual((record.excess_minutes, record.permission_minutes_charged), (0, 0))
        self.assertEqual(record.deduction_days, 0.0)
        self.assertFalse(record.full_day_confirmable)

    def test_a_wider_grace_on_the_branch_is_the_one_used(self):
        self.policy.grace_minutes = 30
        self._stay('14:25:00')                       # 25 minutes short
        self.assertEqual(self._day().state, 'review')

    # ------------------------------------------------------------------ never the ladder Since the
    # time short of a day with no shift is «المتمم»: paid back by the minute, never the permission
    # balance, a warning or a quarter or half day.

    def test_the_shortfall_is_time_not_worked_and_spends_no_balance(self):
        self._stay('15:00:00')                       # 18:00 to 02:00: an hour short
        record = self._day()

        self.assertEqual((record.state, record.motammem_minutes), ('ok', 60))
        self.assertEqual(record.deduction_days, 0.0)
        self.assertEqual(record.permission_minutes_charged, 0)
        self.assertIn("time not worked", record.with_context(lang='en_US').explanation)

    def test_the_balance_is_untouched_for_the_next_day(self):
        self._stay('15:00:00')
        self._stay('15:00:00', day='2026-08-06', end_day='2026-08-06')

        second = self._day_on('2026-08-06')
        self.assertEqual((second.state, second.motammem_minutes), ('ok', 60))
        self.assertEqual(second.permission_minutes_charged, 0)

    def test_with_the_balance_used_up_there_is_still_no_warning_or_deduction(self):
        self.policy.permission_balance_minutes = 0
        self._stay('14:30:00')                       # thirty minutes short
        self._stay('16:00:00', day='2026-08-06', end_day='2026-08-06')   # two hours short
        first, second = self._day(), self._day_on('2026-08-06')
        self.assertEqual((first.state, first.motammem_minutes, first.deduction_days),
                         ('ok', 30, 0.0))
        self.assertEqual((second.state, second.motammem_minutes, second.deduction_days),
                         ('ok', 120, 0.0))

    def test_no_share_of_a_day_is_ever_deducted(self):
        self.policy.permission_balance_minutes = 0
        for day, start in (('2026-08-05', '14:20:00'), ('2026-08-06', '14:40:00')):
            self._stay(start, day=day, end_day=day)
        days = self.Day.search([('employee_id', '=', self.employee.id),
                                ('shift_source', '=', 'unset'), ('date', '<', '2026-09-01')])
        self.assertTrue(set(days.mapped('deduction_days')) <= {0.0, 0.25, 0.5})

    # ------------------------------------------------------------------ the accountants

    def test_an_accountant_is_measured_against_eight_hours(self):
        job = self.env['hr.job'].create({'name': "Accountant", 'retail_full_day_hours': 8.0})
        self.employee.job_id = job
        self._stay('16:00:00')                       # 19:00 to 02:00: seven hours, an hour short
        record = self._day()

        self.assertEqual(record.motammem_minutes, 60)
        self.assertEqual(record.permission_minutes_charged, 0)

    def test_eight_hours_is_a_full_day_for_an_accountant(self):
        job = self.env['hr.job'].create({'name': "Accountant", 'retail_full_day_hours': 8.0})
        self.employee.job_id = job
        self._stay('15:00:00')                       # 18:00 to 02:00: eight hours
        record = self._day()

        self.assertEqual(record.state, 'review')
        self.assertTrue(record.full_day_confirmable)

    # ------------------------------------------------------------------ the forgotten punch

    def _scan(self, when):
        """One scan, paired as the hourly run would pair it. Cairo is UTC+3 in August."""
        self._punch(self.device, 'D1', when=when)
        self.Punch._cron_build_attendances(employee_ids=self.employee.ids)

    def test_a_lone_scan_on_a_day_with_no_shift_is_a_forgotten_punch_on_the_ladder(self):
        """on a branch day
        nobody rostered too: the first a warning, the second a quarter, the third half a day."""
        expected = [('warning', 0.0), ('deduction', 0.25), ('deduction', 0.5)]
        for offset, (state, days) in enumerate(expected):
            day = '2026-08-%02d' % (3 + offset)
            self._scan('%s 06:00:00' % day)                 # 09:00, and nothing after it
            self._evaluate()
            record = self._day_on(day)
            self.assertTrue(record.missing_punch, day)
            self.assertEqual((record.state, record.deduction_days), (state, days), day)
            self.assertEqual(record.shift_source, 'unset')

    def test_a_finger_read_twice_is_one_scan(self):
        self._scan('%s 06:00:00' % self.day)
        self._scan('%s 06:00:05' % self.day)
        self._evaluate()
        record = self._day()
        self.assertTrue(record.missing_punch)
        self.assertEqual(record.state, 'warning')

    def test_two_scans_left_unpaired_go_to_hr_charged_nothing(self):
        """Two scans nine hours apart that pairing left alone are a pairing to look at, not a
        forgotten punch."""
        first = self._punch(self.device, 'D1', when='%s 05:10:00' % self.day)
        second = self._punch(self.device, 'D1', when='%s 14:11:00' % self.day)
        (first | second).write({'state': 'review', 'review_reason': 'outside_shift'})
        self._evaluate()
        record = self._day()
        self.assertEqual(record.state, 'review')
        self.assertEqual(record.deduction_days, 0.0)

    def test_a_check_in_parked_for_want_of_a_shift_pairs_when_its_check_out_arrives(self):
        """, a branch whose PC sent its scans late: 08:09 arrived, the next scan then on
        file was the next morning's, so it was parked 'no shift'; 17:11 arrived after and was
        parked too. The pair the scans alone make never formed."""
        # Delivered together, so pairing weighs 08:09 against the next morning's 09:30 and parks
        # it for want of a shift on the day.
        self._punch(self.device, 'D1', when='%s 05:09:00' % self.day)          # 08:09
        self._punch(self.device, 'D1', when='2026-08-06 06:30:00')            # next morning
        self.Punch._cron_build_attendances(employee_ids=self.employee.ids)
        parked = self.Punch.search([('employee_id', '=', self.employee.id),
                                    ('punch_time', '=', '%s 05:09:00' % self.day)])
        self.assertFalse(parked.attendance_id)
        self.assertEqual(parked.review_reason, 'no_shift')
        self._scan('%s 14:11:00' % self.day)                  # 17:11, delivered late
        self.assertTrue(parked.attendance_id, "the check-in is paired with its late check-out")
        self.assertEqual(parked.attendance_id.check_out.strftime('%H:%M'), '14:11')
        self._evaluate()
        self.assertFalse(self._day().missing_punch)

