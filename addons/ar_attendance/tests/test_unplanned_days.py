"""A day nobody planned is read from the scans and judged by HR.

One week of 09:00 to 18:00 rows typed on 24 September was copied forward, unapproved, every week
since, for people who work 17:00 to 02:00. Both of their scans were refused every day and every
day read as a forgotten punch. With no roster, or only a copied one, the scans now pair on their
own, the day goes to HR with nothing deducted, and HR confirms a full day by hand.
"""
from datetime import date

from odoo.exceptions import UserError
from odoo.tests import tagged

from odoo.addons.ar_attendance.tests.common import RetailAttendanceCase
from odoo.addons.ar_attendance.tests.test_absence import AbsenceSetup


@tagged('post_install', '-at_install')
class TestUnplannedDays(AbsenceSetup, RetailAttendanceCase):

    def setUp(self):
        super().setUp()
        self.hr_user = self._user_in('hr.group_hr_user', 'unplanned.hr')
        self.branch_user = self._user_in('ar_hr.group_team_leader', 'unplanned.branch')

    def _copied_roster(self, day=None):
        return self.Roster.with_context(retail_system_write=True).create({
            'employee_id': self.employee.id, 'date': day or self.day,
            'shift_type_id': self.shift.id, 'is_temporary': True})

    def _evening(self, start='14:17:00', end_day='2026-08-05', end='23:00:00'):
        """17:17 to 02:00 Cairo (UTC+3 in August), the evening Ahmed works."""
        check_in = self._punch(self.device, 'D1', when='%s %s' % (self.day, start))
        check_out = self._punch(self.device, 'D1', when='%s %s' % (end_day, end))
        self.Punch._cron_build_attendances(employee_ids=self.employee.ids)
        self._evaluate()
        return check_in, check_out

    def _day_on(self, day):
        return self.Day.search([('employee_id', '=', self.employee.id), ('date', '=', day)])

    # ------------------------------------------------------------------ pairing

    def test_an_evening_on_a_copied_morning_roster_pairs_and_waits_for_hr(self):
        self._copied_roster()
        self._copied_roster(date(2026, 8, 6))

        check_in, check_out = self._evening()

        self.assertTrue(check_in.attendance_id)
        self.assertEqual(check_in.attendance_id, check_out.attendance_id)
        self.assertIn("البصمات", check_in.pairing_warning)
        record = self._day()
        self.assertEqual(record.state, 'review')
        self.assertEqual(record.deduction_days, 0.0)
        self.assertFalse(record.missing_punch)
        self.assertFalse(record.late_arrival)
        self.assertEqual(record.violation_sequence, 0)
        self.assertTrue(record.actual_check_in)
        self.assertIn("copied", record.with_context(lang='en_US').explanation)
        self.assertFalse(self._day_on(date(2026, 8, 6)),
                         "the 02:00 check-out is the evening's, not a forgotten punch of the 6th")

    def test_an_approved_roster_still_decides(self):
        self._roster()

        check_in, _check_out = self._evening()

        self.assertFalse(check_in.attendance_id)
        self.assertEqual(check_in.review_reason, 'outside_shift')

    def test_no_roster_at_all_pairs_on_the_scans(self):
        check_in, check_out = self._evening()

        self.assertEqual(check_in.attendance_id, check_out.attendance_id)
        # 17:17 to 02:00 is 8:43 present: with no shift the day is measured against nine hours and
        # the 17 minutes short are time not worked.
        self.assertEqual(self._day().state, 'ok')
        self.assertEqual(self._day().motammem_minutes, 17)

    def test_an_evening_and_the_next_afternoon_are_not_one_stint(self):
        check_in, check_out = self._evening(start='14:00:00', end_day='2026-08-06',
                                            end='09:00:00')

        self.assertFalse(check_in.attendance_id, "nineteen hours apart is two days, not one")
        self.assertFalse(check_out.attendance_id)

    def test_a_copied_day_with_no_scan_is_no_day(self):
        self._copied_roster()

        self._evaluate()

        self.assertFalse(self._day(), "no plan and no scan: nothing to look at, and no absence")

    # ------------------------------------------------------------------ HR's hand

    def test_hr_confirms_a_full_day_by_hand_and_the_rebuild_keeps_it(self):
        self._copied_roster()
        self._evening(start='14:00:00')                     # 17:00 to 02:00, nine hours
        record = self._day()
        self.assertTrue(record.full_day_confirmable)
        self.assertEqual(record.state, 'review', "never confirmed by itself")

        record.with_user(self.hr_user).action_confirm_full_day()

        self.assertEqual(record.state, 'ok')
        self.assertEqual(record.full_day_confirmed_by, self.hr_user)
        self.assertEqual(record.deduction_days, 0.0)
        self._evaluate()
        self.assertEqual(record.state, 'ok', "a rebuild keeps HR's word")

    def test_a_short_day_cannot_be_confirmed_as_full(self):
        self._copied_roster()
        self._evening(start='17:00:00')                     # 20:00 to 02:00, six hours
        record = self._day()

        self.assertFalse(record.full_day_confirmable)
        with self.assertRaises(UserError):
            record.with_user(self.hr_user).action_confirm_full_day()

    def test_only_hr_confirms_a_full_day(self):
        self._copied_roster()
        self._evening(start='14:00:00')

        with self.assertRaises(UserError):
            self._day().with_user(self.branch_user).action_confirm_full_day()

    # ------------------------------------------------------------------ the repair

    def test_the_repair_counts_first_and_pairs_the_parked_scans_when_applied(self):
        self._roster()
        check_in, check_out = self._evening()
        self.assertFalse(check_in.attendance_id)
        # What the copied week would have been: the same row, unapproved.
        self.Roster.search([('employee_id', '=', self.employee.id)]).sudo().write(
            {'is_temporary': True})

        # Somebody else's scan parked the same way: on a copy of production there are a hundred
        # of them, and the run must speak only for the people it was asked about.
        other = self._employee(name="Unplanned Bystander", badge=False)
        other.department_id = self.branch
        self._enrol(self.device, 'D2', other)
        stray = self._punch(self.device, 'D2', when='%s 08:00:00' % self.day)
        stray.sudo().write({'state': 'review', 'review_reason': 'no_shift'})

        counted = self.Punch._retail_repair_unplanned_days(
            '2026-08-01', employee_ids=self.employee.ids)
        self.assertEqual(counted['employees'], 1)
        self.assertFalse(check_in.attendance_id, "counting changes nothing")

        self.Punch._retail_repair_unplanned_days(
            '2026-08-01', apply=True, employee_ids=self.employee.ids)

        self.assertEqual(check_in.attendance_id, check_out.attendance_id)
        self.assertEqual(self._day().state, 'review')
        self.assertEqual(stray.state, 'review', "nobody else's scan is touched")
