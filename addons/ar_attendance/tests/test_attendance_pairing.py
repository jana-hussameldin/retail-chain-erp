from datetime import timedelta

from odoo import fields
from odoo.tests import tagged

from odoo.addons.ar_attendance.tests.common import RetailAttendanceCase


@tagged('post_install', '-at_install')
class TestAttendancePairing(RetailAttendanceCase):
    """Turning raw scans into hr.attendance.

    The interesting cases are all the ones where the scans do not come in tidy pairs, because on a
    real terminal they mostly do not.
    """

    def setUp(self):
        super().setUp()
        self.branch = self._department(name="Pairing Branch")
        self.device = self._device(department=self.branch, serial_number='PAIR000001')
        self.employee = self._employee(name="Pairing Subject", badge=False)
        # Without a department the employee resolves to no branch policy at all, and every
        # policy-driven assertion below would silently test the fallback instead.
        self.employee.department_id = self.branch
        self._enrol(self.device, 'P1', self.employee)
        self.Punch = self.env['retail.attendance.punch']

    def _night_shift(self, hour_from=22.0, hour_to=6.0):
        """A rostered night shift for this test's employee, which is what now allows midnight."""
        return self.env['retail.shift.type'].create({
            'name': 'Test Night', 'code': 'TEST_NIGHT_%s' % self.employee.id,
            'shift_family': 'night', 'hour_from': hour_from, 'hour_to': hour_to,
            'effective_date': '2024-01-01',
        })

    def _roster(self, day, shift):
        self.env['retail.branch.policy'].search(
            [('department_id', '=', self.branch.id)]).unlink()
        self.env['retail.branch.policy'].create({
            'department_id': self.branch.id, 'shift_policy': 'roster'})
        return self.env['retail.shift.roster'].create({
            'employee_id': self.employee.id, 'date': day, 'shift_type_id': shift.id})

    def _set(self, key, value):
        self.env['ir.config_parameter'].sudo().set_param(key, value)

    def _attendances(self):
        return self.env['hr.attendance'].search([('employee_id', '=', self.employee.id)])

    def _run(self):
        """Scoped to this test's employee.

        Without the scope every assertion here would drag the whole company's unpaired history
        through the pairing engine -- which on real data is thousands of punches and hundreds of
        attendance rows, per test.
        """
        return self.Punch._cron_build_attendances(employee_ids=self.employee.ids)

    # ------------------------------------------------------------ the ordinary day

    def test_a_check_in_and_a_check_out_become_one_attendance(self):
        entry = self._punch(self.device, 'P1', when='2026-08-01 06:00:00')
        exit_ = self._punch(self.device, 'P1', when='2026-08-01 15:00:00')

        summary = self._run()

        self.assertEqual(summary['attendances_created'], 1)
        attendance = self._attendances()
        self.assertEqual(len(attendance), 1)
        self.assertEqual(attendance.check_in, fields.Datetime.to_datetime('2026-08-01 06:00:00'))
        self.assertEqual(attendance.check_out, fields.Datetime.to_datetime('2026-08-01 15:00:00'))
        self.assertEqual((entry + exit_).mapped('state'), ['processed', 'processed'])

    def test_both_punches_point_back_at_the_attendance_they_produced(self):
        """The audit trail the whole design rests on: from a computed hour back to the raw scan."""
        entry = self._punch(self.device, 'P1', when='2026-08-02 06:00:00')
        exit_ = self._punch(self.device, 'P1', when='2026-08-02 15:00:00')

        self._run()

        attendance = self._attendances()
        self.assertEqual(entry.attendance_id, attendance)
        self.assertEqual(exit_.attendance_id, attendance)

    def test_the_scans_waiting_to_be_paired_have_their_own_index(self):
        """Pairing read every unpaired scan ever stored and filtered afterwards, growing with the
        history. models.Index on a table that cannot take it only logs a warning on -u, so the
        index is checked in the database itself."""
        self.env.cr.execute("""
            SELECT indexdef FROM pg_indexes
             WHERE tablename = 'retail_attendance_punch'
               AND indexname = 'retail_attendance_punch_open_scans_idx'""")
        [definition] = self.env.cr.fetchone()
        self.assertIn('active IS TRUE', definition)
        self.assertIn('attendance_id IS NULL', definition)

    def test_a_paired_attendance_leaves_no_note_in_the_chatter(self):
        """About 41,000 "Attendance created" notes a year, each repeating the create date."""
        self._punch(self.device, 'P1', when='2026-08-03 06:00:00')
        self._punch(self.device, 'P1', when='2026-08-03 15:00:00')

        self._run()

        self.assertFalse(self._attendances().message_ids)

    def test_two_shifts_in_one_day_become_two_attendances(self):
        for when in ('2026-08-03 05:00:00', '2026-08-03 09:00:00',
                     '2026-08-03 14:00:00', '2026-08-03 19:00:00'):
            self._punch(self.device, 'P1', when=when)

        self._run()

        self.assertEqual(len(self._attendances()), 2)

    def test_running_twice_does_not_double_anything(self):
        self._punch(self.device, 'P1', when='2026-08-04 06:00:00')
        self._punch(self.device, 'P1', when='2026-08-04 15:00:00')

        self._run()
        second = self._run()

        self.assertEqual(len(self._attendances()), 1)
        self.assertEqual(second['attendances_created'], 0)

    # ------------------------------------------------------------ the clock does not decide

    def test_arrival_and_departure_times_do_not_have_to_be_round(self):
        """Pairing is by order within the day, never by a window around an expected hour.

        Nobody arrives at exactly 09:00. If the rule were "a check-in must fall between 08:30 and
        09:30" then 09:15 would break it, and a normal day would land in the review pile. These
        cases exist so that a well-meaning future change from ordering to time windows fails here
        rather than in a month of payroll.
        """
        for day, arrive, leave in (
            ('2026-07-01', '06:15:00', '13:50:00'),   # 09:15 -> 16:50 Cairo
            ('2026-07-02', '05:55:00', '14:10:00'),   # 08:55 -> 17:10
            ('2026-07-03', '07:40:00', '12:20:00'),   # 10:40 -> 15:20, late in and early out
            ('2026-07-04', '03:05:00', '11:30:00'),   # 06:05 -> 14:30, an early shift
        ):
            self._punch(self.device, 'P1', when=f'{day} {arrive}')
            self._punch(self.device, 'P1', when=f'{day} {leave}')

        summary = self._run()

        self.assertEqual(summary['attendances_created'], 4,
                         "every one of these is an ordinary day and must pair")
        self.assertEqual(summary['sent_to_review'], 0)

    def test_a_very_short_visit_still_pairs(self):
        """Twenty minutes is odd, but it is one day and two scans, so it is not the pairing
        engine's business to refuse it."""
        self._punch(self.device, 'P1', when='2026-07-05 06:00:00')
        self._punch(self.device, 'P1', when='2026-07-05 06:20:00')

        summary = self._run()

        self.assertEqual(summary['attendances_created'], 1)
        self.assertEqual(summary['sent_to_review'], 0)

    def test_review_is_terminal_and_reprocessing_is_the_way_back(self):
        """A punch parked in review is never revisited by the cron, which is deliberate -- a human
        decided it needs looking at. But when the RULES change, those verdicts are stale, and the
        only way back is an explicit reprocess. This is how 506 punches ended up carrying a verdict
        from a rule that no longer existed."""
        entry = self._punch(self.device, 'P1', when='2026-07-06 06:00:00')
        exit_ = self._punch(self.device, 'P1', when='2026-07-06 14:00:00')
        (entry + exit_).write({'state': 'review', 'error_message': "a rule that no longer exists"})

        self.assertEqual(self._run()['attendances_created'], 0,
                         "the cron must leave review alone")

        (entry + exit_).action_rebuild_attendances()

        self.assertEqual((entry + exit_).mapped('state'), ['processed', 'processed'])
        self.assertEqual(len(self._attendances()), 1)

    # ------------------------------------------------------------ the messy reality

    def test_a_finger_read_twice_is_one_arrival_not_a_four_second_shift(self):
        """The failure that matters most: pairing the repeat as a check-out would produce a shift
        of seconds AND push every later scan one position out of step, so check-ins and check-outs
        swap for the rest of the day."""
        self._punch(self.device, 'P1', when='2026-08-05 06:00:00')
        self._punch(self.device, 'P1', when='2026-08-05 06:00:12')   # same arrival, second beep
        self._punch(self.device, 'P1', when='2026-08-05 15:00:00')

        summary = self._run()

        self.assertEqual(summary['duplicates_absorbed'], 1)
        attendance = self._attendances()
        self.assertEqual(len(attendance), 1)
        self.assertEqual(attendance.check_in, fields.Datetime.to_datetime('2026-08-05 06:00:00'))
        self.assertEqual(attendance.check_out, fields.Datetime.to_datetime('2026-08-05 15:00:00'))

    def test_an_absorbed_repeat_is_still_linked_to_the_attendance(self):
        """It is evidence too. Marking it processed without a link would lose which day it was."""
        first = self._punch(self.device, 'P1', when='2026-08-06 06:00:00')
        repeat = self._punch(self.device, 'P1', when='2026-08-06 06:00:20')
        self._punch(self.device, 'P1', when='2026-08-06 15:00:00')

        self._run()

        self.assertEqual(repeat.state, 'processed')
        self.assertEqual(repeat.attendance_id, first.attendance_id)

    def test_a_forgotten_check_out_goes_to_review_not_into_the_hours(self):
        self._punch(self.device, 'P1', when='2026-08-07 06:00:00')

        summary = self._run()

        self.assertEqual(summary['attendances_created'], 0)
        self.assertEqual(summary['sent_to_review'], 1)
        self.assertFalse(self._attendances())
        punch = self.Punch.search([('device_user_id', '=', 'P1')])
        self.assertEqual(punch.state, 'review')
        self.assertTrue(punch.error_message)

    def test_somebody_still_at_work_is_left_alone_rather_than_flagged(self):
        """A lone check-in from this morning is not a mistake, it is a person who has not left.
        Flagging them would fill the review list every single day, by lunchtime."""
        recent = fields.Datetime.now() - timedelta(hours=2)
        self._punch(self.device, 'P1', when=recent)

        summary = self._run()

        self.assertEqual(summary['left_open'], 1)
        self.assertEqual(summary['sent_to_review'], 0)
        self.assertEqual(self.Punch.search([('device_user_id', '=', 'P1')]).state, 'matched')

    def test_scans_on_different_days_are_never_paired(self):
        """The rule. Two scans on different days are two unfinished stories, not one shift.

        Both end up in review: the first has no partner on its own day, and the second is then a
        lone scan too old to be somebody still at work.
        """
        first = self._punch(self.device, 'P1', when='2026-08-08 06:00:00')
        second = self._punch(self.device, 'P1', when='2026-08-10 06:00:00')

        summary = self._run()

        self.assertEqual(summary['attendances_created'], 0)
        self.assertEqual(summary['sent_to_review'], 2)
        self.assertEqual((first + second).mapped('state'), ['review', 'review'])
        self.assertFalse(self._attendances())

    def test_an_evening_departure_is_not_paired_with_the_next_mornings_arrival(self):
        """The bug this rule replaced, in its exact real-world shape.

        On a day with an odd number of scans the evening departure has no partner. The old logic
        took the next scan available -- the following morning's arrival -- and recorded a fifteen
        hour shift. Sixteen of those existed in real data: 1.4% of records, 3.2% of the hours.
        """
        # 14:15 UTC is 17:15 in Cairo, the end of a 9-to-5 day.
        departure = self._punch(self.device, 'P1', when='2026-08-20 14:15:00')
        # 06:05 UTC the next day is 09:05 in Cairo, the start of the next one.
        arrival = self._punch(self.device, 'P1', when='2026-08-21 06:05:00')

        summary = self._run()

        self.assertEqual(summary['attendances_created'], 0,
                         "an evening departure and a morning arrival are not one shift")
        self.assertEqual((departure + arrival).mapped('state'), ['review', 'review'])

    def test_a_rostered_night_shift_may_cross_midnight(self):
        """22:00 to 06:00 is one stretch of work, and the roster is what says so.

        This used to be allowed by an hour threshold -- open after 18:00, run no more than ten
        hours. That threshold refused three of the eight shift patterns HR actually runs, all of
        which cross midnight from a start earlier than 18:00. The shift itself now supplies its
        own end, so crossing midnight is not a special case at all.
        """
        # 19:00 UTC = 22:00 Cairo; 03:00 UTC next day = 06:00 Cairo. Eight hours.
        self._roster('2026-08-22', self._night_shift())
        self._punch(self.device, 'P1', when='2026-08-22 19:00:00')
        self._punch(self.device, 'P1', when='2026-08-23 03:00:00')

        summary = self._run()

        self.assertEqual(summary['attendances_created'], 1)
        self.assertEqual(summary['night_shifts_paired'], 1)
        attendance = self._attendances()
        self.assertEqual(len(attendance), 1)
        # One night of work is one working day, and it is the day the shift STARTED.
        self.assertEqual(str(attendance.retail_shift_day), '2026-08-22')

    def test_a_midnight_shift_started_just_before_midnight_is_the_next_day(self):
        """The trial October close: a 00:00-09:00 night shift scanned in at
        23:47 went on the day before, whose shift had ended at nine that morning -- 24 hours of
        overtime a night, and the real day left with no scans."""
        shift = self._night_shift(hour_from=0.0, hour_to=9.0)
        self._roster('2026-08-25', shift)
        self._roster('2026-08-26', shift)
        self._punch(self.device, 'P1', when='2026-08-25 20:47:00')   # 23:47 Cairo
        self._punch(self.device, 'P1', when='2026-08-26 06:41:00')   # 09:41 Cairo

        self._run()

        attendance = self._attendances()
        self.assertEqual(len(attendance), 1)
        self.assertEqual(str(attendance.retail_shift_day), '2026-08-26')

    def test_an_evening_shift_starting_before_six_still_crosses_midnight(self):
        """The case the old rule got wrong, kept as a test so it cannot come back.

        16:00 to 01:00 is a real Retail Chain branch shift. Under the removed rule its check-in was
        too early to qualify as a night shift, so the pair was refused and both scans went to
        review -- every single evening shift at every branch.
        """
        shift = self._night_shift(hour_from=16.0, hour_to=1.0)
        self._roster('2026-08-24', shift)
        self._punch(self.device, 'P1', when='2026-08-24 13:00:00')   # 16:00 Cairo
        self._punch(self.device, 'P1', when='2026-08-24 22:00:00')   # 01:00 Cairo next day

        summary = self._run()

        self.assertEqual(summary['attendances_created'], 1)
        self.assertEqual(str(self._attendances().retail_shift_day), '2026-08-24')

    def test_a_cross_midnight_pair_with_no_shift_assigned_is_read_from_the_scans(self):
        """An unrostered day is never measured against a guessed shift -- but its scans are what
        they are: they pair, say so, and the day goes to HR unjudged."""
        self.env['retail.branch.policy'].search(
            [('department_id', '=', self.branch.id)]).unlink()
        self.env['retail.branch.policy'].create({
            'department_id': self.branch.id, 'shift_policy': 'roster'})
        entry = self._punch(self.device, 'P1', when='2026-08-10 19:00:00')
        exit_ = self._punch(self.device, 'P1', when='2026-08-11 03:00:00')

        summary = self._run()

        self.assertEqual(summary['attendances_created'], 1)
        self.assertEqual(summary['paired_on_scans_alone'], 1)
        self.assertEqual(entry.attendance_id, exit_.attendance_id)
        self.assertIn('لا يوجد جدول معتمد', entry.pairing_warning)

    def test_a_long_same_day_shift_is_paired_with_a_warning_not_refused(self):
        """Length is a guideline now, not a rule. Once two scans belong to one working day, an
        unusual length is something for a human to glance at -- not grounds to throw the pair
        away and leave the employee with no record of the day at all."""
        entry = self._punch(self.device, 'P1', when='2026-08-24 03:00:00')   # 06:00 Cairo
        exit_ = self._punch(self.device, 'P1', when='2026-08-24 17:00:00')   # 20:00 Cairo, 14h

        summary = self._run()

        self.assertEqual(summary["attendances_created"], 1, "it is still one working day")
        self.assertEqual(summary['flagged_long'], 1)
        self.assertTrue(entry.pairing_warning)
        self.assertEqual(entry.state, 'processed')
        self.assertEqual(exit_.attendance_id, entry.attendance_id)

    def test_a_flagged_pair_shows_up_in_the_review_report(self):
        """A warning nobody can find is not a warning."""
        self._punch(self.device, 'P1', when='2026-08-25 03:00:00')
        self._punch(self.device, 'P1', when='2026-08-25 17:00:00')
        self._run()

        flagged = self.Punch.search([
            ('employee_id', '=', self.employee.id),
            ('pairing_warning', '!=', False),
        ])
        self.assertTrue(flagged)
        # and the report's own domain must reach them
        action = self.env.ref('ar_attendance.action_punches_needing_review')
        self.assertIn('pairing_warning', action.domain)

    def test_the_scan_after_an_unpairable_one_is_reconsidered_as_a_check_in(self):
        """One missing check-out must not knock the rest of the week out of step."""
        self._punch(self.device, 'P1', when='2026-08-11 06:00:00')   # never scanned out
        self._punch(self.device, 'P1', when='2026-08-13 06:00:00')   # next real check-in
        self._punch(self.device, 'P1', when='2026-08-13 15:00:00')   # its check-out

        self._run()

        attendance = self._attendances()
        self.assertEqual(len(attendance), 1)
        self.assertEqual(attendance.check_in, fields.Datetime.to_datetime('2026-08-13 06:00:00'))

    # ------------------------------------------------------------ what must never be paired

    def test_a_quarantined_punch_is_never_turned_into_hours(self):
        """It exists to record that a terminal's clock is broken. Paying it would be worse than
        losing it."""
        entry = self._punch(self.device, 'P1', when='2026-08-14 06:00:00')
        entry.write({'state': 'error', 'error_message': "clock fault"})

        summary = self._run()

        self.assertEqual(summary['attendances_created'], 0)
        self.assertFalse(self._attendances())

    def test_an_unmatched_punch_is_never_turned_into_hours(self):
        """Nobody to pay. It belongs in the unknown list until somebody says who it is."""
        other = self._punch(self.device, 'NOBODY-P', when='2026-08-15 06:00:00')
        self._punch(self.device, 'NOBODY-P', when='2026-08-15 15:00:00')
        self.assertEqual(other.state, 'unmatched')

        self._run()

        self.assertFalse(self.env['hr.attendance'].search([]).filtered(
            lambda a: a.employee_id == self.employee))

    # ------------------------------------------------------------ configuration

    def test_the_duplicate_window_is_configuration_not_code(self):
        self._set('ar_attendance.duplicate_window_seconds', '5')
        self._punch(self.device, 'P1', when='2026-08-16 06:00:00')
        self._punch(self.device, 'P1', when='2026-08-16 06:00:12')   # outside a 5s window now
        self._punch(self.device, 'P1', when='2026-08-16 15:00:00')

        summary = self._run()

        self.assertEqual(summary['duplicates_absorbed'], 0)
        self.assertEqual(summary['attendances_created'], 1)

    def test_the_shift_length_warning_is_configuration_not_code(self):
        """And it warns rather than refuses, whatever it is set to."""
        self._set('ar_attendance.shift_length_warning_hours', '4')
        entry = self._punch(self.device, 'P1', when='2026-08-17 06:00:00')
        self._punch(self.device, 'P1', when='2026-08-17 15:00:00')   # 9h, over the guideline

        summary = self._run()

        self.assertEqual(summary["attendances_created"], 1, "still paired -- it is one day")
        self.assertEqual(summary['flagged_long'], 1)
        self.assertTrue(entry.pairing_warning)

    def test_the_shift_definition_is_data_not_code(self):
        """A shorter rostered shift changes the answer, with no code involved.

        The same two scans, the same roster day, a shorter shift put on it. This is the property
        the whole redesign exists for: Ramadan, a new branch, or a change of hours is a data
        change, and a data change is all it takes. The new hours are a shift of their own: a
        shift already rostered keeps its hours.
        """
        shift = self._night_shift()
        line = self._roster('2026-08-18', shift)
        self._punch(self.device, 'P1', when='2026-08-18 19:00:00')   # 22:00 Cairo
        self._punch(self.device, 'P1', when='2026-08-19 03:00:00')   # 06:00 Cairo, 8h

        self.assertEqual(self._run()['attendances_created'], 1)

        # Rebuild the same scans against a shift that ends four hours earlier, plus the late
        # margin. 06:00 is now well past the end of the shift, so it is a different shift.
        self._attendances().unlink()
        punches = self.Punch.search([('employee_id', '=', self.employee.id)])
        punches.write({'state': 'matched', 'attendance_id': False, 'error_message': False})
        shorter = self.env['retail.shift.type'].create({
            'name': 'Test Night Short', 'code': 'TEST_NIGHT_SHORT_%s' % self.employee.id,
            'shift_family': 'night', 'hour_from': 22.0, 'hour_to': 23.0,   # one hour
            'effective_date': '2024-01-01'})
        line.write({'shift_type_id': shorter.id})
        self.env['retail.branch.policy'].search(
            [('department_id', '=', self.branch.id)]).write({'late_leave_margin_hours': 1})

        summary = self._run()

        self.assertEqual(summary['attendances_created'], 0)
        # Two scans that no longer belong together are two unfinished stories.
        self.assertEqual(summary['sent_to_review'], 2)

    def test_a_nonsense_parameter_falls_back_instead_of_crashing_the_cron(self):
        """A typo in a system parameter must not stop attendance being built company-wide."""
        self._set('ar_attendance.shift_length_warning_hours', 'not a number')
        self._punch(self.device, 'P1', when='2026-08-18 06:00:00')
        self._punch(self.device, 'P1', when='2026-08-18 15:00:00')

        summary = self._run()

        self.assertEqual(summary['attendances_created'], 1)

    # ------------------------------------------------------------ the roster arriving late The giza
    # branch, an evening worker (17:00-02:00) scans at 02:00, 17:08 and 02:02. Paired before the
    # roster was right, the 02:00 check-out of the night before was joined to the 17:08 arrival as
    # one "15.1 hour" shift, and that night's real 02:02 check-out was left alone. Entering the
    # roster afterwards released only the 02:02 scan, so it was paired wrongly again. Times are UTC;
    # Cairo is UTC+3 in September.

    def _evening(self):
        return self.env['retail.shift.type'].create({
            'name': 'Test Evening', 'code': 'TEST_EVENING_%s' % self.employee.id,
            'shift_family': 'evening', 'hour_from': 17.0, 'hour_to': 2.0,
            'effective_date': '2024-01-01',
        })

    def _giza_night_scans(self):
        return (self._punch(self.device, 'P1', when='2026-09-25 23:00:00'),   # 02:00 on the 26th
                self._punch(self.device, 'P1', when='2026-09-26 14:08:00'),   # 17:08 on the 26th
                self._punch(self.device, 'P1', when='2026-09-26 23:02:00'))   # 02:02 on the 27th

    def _paired_by_hand(self, entry, exit_, **values):
        """The state an earlier run left behind, made directly rather than by reproducing that
        run's rules."""
        attendance = self.env['hr.attendance'].create({
            'employee_id': self.employee.id, 'check_in': entry.punch_time,
            'check_out': exit_.punch_time, **values})
        (entry + exit_).write({'attendance_id': attendance.id, 'state': 'processed'})
        return attendance

    def test_an_arrival_long_before_the_shift_is_not_that_shifts_arrival(self):
        """02:00 is fifteen hours before a 17:00 start: it is the night before's check-out, and
        that night has no roster, so it goes to review saying so -- not paired with 17:08."""
        night_before, arrival, departure = self._giza_night_scans()
        self._roster('2026-09-26', self._evening())
        self._run()

        attendance = self._attendances()
        self.assertEqual(len(attendance), 1)
        self.assertEqual(attendance.check_in, arrival.punch_time)
        self.assertEqual(attendance.check_out, departure.punch_time)
        self.assertEqual(night_before.state, 'review')
        self.assertIn('2026-09-25', night_before.error_message)

    def test_entering_the_roster_late_repairs_a_pair_made_without_it(self):
        night_before, arrival, departure = self._giza_night_scans()
        wrong = self._paired_by_hand(night_before, arrival)
        departure.write({'state': 'review', 'error_message': "outside the shift"})

        self._roster('2026-09-26', self._evening())

        self.assertFalse(wrong.exists(), "the guessed pair is taken apart")
        attendance = self._attendances()
        self.assertEqual(len(attendance), 1)
        self.assertEqual((attendance.check_in, attendance.check_out),
                         (arrival.punch_time, departure.punch_time))
        self.assertEqual((arrival.punch_type, departure.punch_type), ('in', 'out'),
                         "the 17:08 arrival reads as a check-in and the 02:02 as a check-out")
        self.assertEqual(night_before.state, 'review')

    def test_a_pair_hr_confirmed_by_hand_survives_a_roster_change(self):
        night_before, arrival, departure = self._giza_night_scans()
        confirmed = self._paired_by_hand(night_before, arrival, retail_manually_confirmed=True)

        self._roster('2026-09-26', self._evening())

        self.assertTrue(confirmed.exists())
        self.assertEqual(night_before.attendance_id, confirmed)

    def test_a_pair_whose_overtime_was_decided_survives_a_roster_change(self):
        night_before, arrival, departure = self._giza_night_scans()
        decided = self._paired_by_hand(night_before, arrival)
        decided.sudo().write({'retail_overtime_state': 'approved'})

        self._roster('2026-09-26', self._evening())

        self.assertTrue(decided.exists())

    def test_every_scan_shows_the_shift_it_is_measured_against(self):
        night_before, arrival, departure = self._giza_night_scans()
        self._roster('2026-09-26', self._evening())

        # 02:02 on the 27th belongs to the evening of the 26th; 02:00 on the 26th to the 25th,
        # which nobody has rostered.
        self.assertIn('2026-09-26', departure.retail_shift_label)
        self.assertIn('Test Evening', departure.retail_shift_label)
        self.assertIn('2026-09-25', night_before.retail_shift_label)
