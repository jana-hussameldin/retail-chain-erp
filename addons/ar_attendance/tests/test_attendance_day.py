from odoo.exceptions import UserError, ValidationError
from odoo.tests import tagged

from odoo.addons.ar_attendance.tests.common import RetailAttendanceCase


@tagged('post_install', '-at_install')
class TestAttendanceDay(RetailAttendanceCase):
    """The lateness, permission and deduction rules.

    Every assertion here ends in somebody's pay, so the cases that matter most are the ones where
    the answer should be 'nothing is owed': inside the grace period, no shift rostered, a rest day.
    A rule that over-charges is a worse failure than one that under-charges, because the employee
    is the one who has to notice it.

    August 2026 in Cairo is UTC+3, so a punch stored at 06:00 UTC is 09:00 on the wall.
    """

    def setUp(self):
        super().setUp()
        self.branch = self._department(name="Day Branch")
        self.device = self._device(department=self.branch, serial_number='DAYS000001')
        self.employee = self._employee(name="Day Subject", badge=False)
        self.employee.department_id = self.branch
        self._enrol(self.device, 'D1', self.employee)

        self.shift = self.env['retail.shift.type'].create({
            'name': 'Day Test 09-17', 'code': 'DAYTEST_%s' % self.employee.id,
            'shift_family': 'fixed', 'hour_from': 9.0, 'hour_to': 17.0,
            'effective_date': '2024-01-01',
        })
        self.env['retail.branch.policy'].search(
            [('department_id', '=', self.branch.id)]).unlink()
        self.policy = self.env['retail.branch.policy'].create({
            'department_id': self.branch.id,
            'shift_policy': 'fixed',
            'fixed_shift_type_id': self.shift.id,
            'rest_dayofweek': '4',
        })
        self.Punch = self.env['retail.attendance.punch']
        self.Day = self.env['retail.attendance.day']

    # ------------------------------------------------------------ helpers

    def _worked(self, date, in_utc, out_utc):
        """One complete day of attendance, built the way the engine builds it."""
        self._punch(self.device, 'D1', when='%s %s' % (date, in_utc))
        self._punch(self.device, 'D1', when='%s %s' % (date, out_utc))
        self.Punch._cron_build_attendances(employee_ids=self.employee.ids)

    def _evaluate(self):
        return self.Day._cron_build_days(employee_ids=self.employee.ids)

    def _day(self, date):
        return self.Day.search([('employee_id', '=', self.employee.id), ('date', '=', date)])

    def _arabic(self):
        """ar_001 with this module's terms, inside the test's own transaction.

        A fresh database -- the CI one -- has no Arabic, and reading in it raises. Installing it
        database-wide instead turns the admin Arabic and breaks every test that reads an English
        message, so the two tests that need it switch it on for themselves.
        """
        self.env['res.lang']._activate_lang('ar_001')
        self.env['ir.module.module']._load_module_terms(['ar_attendance'], ['ar_001'])
        return 'ar_001'
    # ------------------------------------------------------------ the grace period

    def test_arriving_inside_the_grace_period_costs_nothing(self):
        """09:12 against a 09:00 shift with 16 minutes of grace. Nothing is owed."""
        self._worked('2026-08-01', '06:12:00', '14:00:00')

        self._evaluate()

        day = self._day('2026-08-01')
        self.assertEqual(day.late_minutes, 12)
        self.assertEqual(day.excess_minutes, 0)
        self.assertEqual(day.state, 'ok')
        self.assertEqual(day.deduction_days, 0.0)

    def test_the_grace_boundary_itself_is_not_a_violation(self):
        """Exactly 15 minutes late, and 40 seconds on top of it.

        The seconds are the point. Before this was floored to whole minutes, 09:15:40 crossed a
        15 minute grace period by two thirds of a minute: the explanation read "0 minutes outside
        the shift" and the balance was charged anyway. A deduction nobody can read back to the
        employee is not a deduction, it is a defect.
        """
        self._worked('2026-08-02', '06:15:40', '14:00:00')

        self._evaluate()

        day = self._day('2026-08-02')
        self.assertEqual(day.late_minutes, 15)
        self.assertEqual(day.excess_minutes, 0)
        self.assertEqual(day.state, 'ok')
        self.assertEqual(day.permission_minutes_charged, 0)

    def test_one_minute_past_the_grace_period_is_charged_against_the_balance(self):
        """The regulation says more than 15 minutes, so 16 is the first that counts."""
        self._worked('2026-08-02', '06:16:10', '14:00:00')

        self._evaluate()

        day = self._day('2026-08-02')
        self.assertEqual(day.late_minutes, 16)
        self.assertEqual(day.state, 'permission')
        self.assertEqual(day.permission_minutes_charged, 60)

    def test_grace_applies_to_each_end_of_the_day_separately(self):
        """Twelve minutes late and twelve minutes early is two kept rules, not one broken one."""
        self._worked('2026-08-03', '06:12:00', '13:48:00')

        self._evaluate()

        day = self._day('2026-08-03')
        self.assertEqual(day.late_minutes, 12)
        self.assertEqual(day.early_leave_minutes, 12)
        self.assertEqual(day.excess_minutes, 0, "the two must not be added together")
        self.assertEqual(day.state, 'ok')

    def test_late_past_the_grace_is_one_flag_for_every_screen(self):
        """Inside the grace, on its boundary and leaving early are not late arrivals; one minute
        past it is. The analytics, the dashboard and the monthly report all count this flag."""
        self._worked('2026-08-03', '06:12:00', '14:00:00')    # 09:12, inside the grace
        self._worked('2026-08-04', '06:15:40', '14:00:00')    # the boundary
        self._worked('2026-08-05', '06:16:10', '14:00:00')    # one minute past it
        self._worked('2026-08-06', '06:05:00', '13:20:00')    # on time, left 40 minutes early
        self._evaluate()

        self.assertEqual(
            [self._day(d).late_arrival for d in
             ('2026-08-03', '2026-08-04', '2026-08-05', '2026-08-06')],
            [False, False, True, False])

    def test_days_judged_before_the_flag_get_it_once(self):
        self._worked('2026-08-05', '06:16:10', '14:00:00')
        self._worked('2026-08-06', '06:12:00', '14:00:00')
        self._evaluate()
        self.env.cr.execute("UPDATE retail_attendance_day SET late_arrival = FALSE "
                            "WHERE employee_id = %s", [self.employee.id])
        self.Day.invalidate_model(['late_arrival'])
        self.env['ir.config_parameter'].sudo().set_param(
            'ar_attendance.late_arrival_backfilled', False)

        self.Day._retail_backfill_late_arrival()

        self.assertTrue(self._day('2026-08-05').late_arrival)
        self.assertFalse(self._day('2026-08-06').late_arrival)

    # ------------------------------------------------------------ permissions

    def _late_days(self, *dates, arrival='06:45:00'):
        """Each date is a day arriving 45 minutes late. Past the grace period, under the hour."""
        for date in dates:
            self._worked(date, arrival, '14:00:00')

    def test_each_late_day_takes_an_hour_from_a_balance_of_four(self):
        self._late_days('2026-08-05', '2026-08-06', '2026-08-09', '2026-08-10')

        self._evaluate()

        days = [self._day(d) for d in ('2026-08-05', '2026-08-06', '2026-08-09', '2026-08-10')]
        self.assertEqual([d.state for d in days], ['permission'] * 4)
        self.assertEqual([d.permission_minutes_charged for d in days], [60] * 4)
        self.assertEqual([d.permission_balance_left for d in days], [180, 120, 60, 0])
        self.assertEqual(sum(d.deduction_days for d in days), 0.0)
        self.assertFalse(any(d.permission_requested for d in days),
                         "nobody asked in advance and the balance was still charged")

    def test_the_fifth_late_day_is_a_warning_and_the_sixth_costs_money(self):
        """The escalation HR described, in order, on one month of real shape."""
        dates = ('2026-08-05', '2026-08-06', '2026-08-09', '2026-08-10', '2026-08-11',
                 '2026-08-12')
        self._late_days(*dates)

        self._evaluate()

        self.assertEqual([self._day(d).state for d in dates],
                         ['permission'] * 4 + ['warning', 'deduction'])
        # 45 minutes late, so under an hour: a quarter day.
        self.assertEqual(self._day('2026-08-12').deduction_days, 0.25)

    def test_a_long_absence_costs_half_a_day_rather_than_a_quarter(self):
        self._late_days('2026-08-05', '2026-08-06', '2026-08-09', '2026-08-10', '2026-08-11')
        self._worked('2026-08-12', '08:30:00', '14:00:00')  # 11:30, two and a half hours late

        self._evaluate()

        day = self._day('2026-08-12')
        self.assertEqual(day.state, 'deduction')
        self.assertEqual(day.deduction_days, 0.5)

    def _spent_balance_and_warning(self):
        """Five late days: four spend the balance and the fifth is the warning. The next one costs."""
        self._late_days('2026-08-05', '2026-08-06', '2026-08-09', '2026-08-10', '2026-08-11')

    def test_the_hour_is_measured_on_the_whole_lateness_not_on_what_is_left_after_the_grace(self):
        """Exactly an hour late is half a day. It used to be a quarter, because only the 45
        minutes beyond the grace period were counted and 45 is under the hour."""
        self._spent_balance_and_warning()
        self._worked('2026-08-12', '07:00:00', '14:00:00')    # 10:00, exactly an hour
        self._worked('2026-08-13', '06:59:00', '14:00:00')    # 09:59, a minute under

        self._evaluate()

        hour, under = self._day('2026-08-12'), self._day('2026-08-13')
        self.assertEqual((hour.excess_minutes, hour.deduction_days, hour.deduction_step),
                         (60, 0.5, 'half'))
        self.assertEqual((under.excess_minutes, under.deduction_days, under.deduction_step),
                         (59, 0.25, 'quarter'))

    def test_both_ends_of_a_day_count_in_full_when_each_went_past_the_grace_period(self):
        # 09:30 in and 16:20 out: 30 late and 40 early. The lateness is counted whole for the
        # rules, the early leave whole as «المتمم» -- two figures, not one of 70.
        self._worked('2026-08-05', '06:30:00', '13:20:00')

        self._evaluate()

        day = self._day('2026-08-05')
        self.assertEqual((day.late_minutes, day.early_leave_minutes), (30, 40))
        self.assertEqual((day.excess_minutes, day.motammem_minutes), (30, 40))

    def test_an_end_inside_the_grace_period_adds_nothing_to_the_other(self):
        # 20 minutes late and 10 minutes early: only the lateness went past the 15.
        self._worked('2026-08-05', '06:20:00', '13:50:00')

        self._evaluate()

        day = self._day('2026-08-05')
        self.assertEqual((day.late_minutes, day.early_leave_minutes), (20, 10))
        self.assertEqual(day.excess_minutes, 20)

    def test_a_long_lateness_still_costs_only_the_one_hour_of_balance(self):
        """The regulation charges an hour per occurrence, not the time actually lost.

        Three hours late spends the same hour as forty-five minutes late. Nothing caps it: the
        old two-hour ceiling belonged to the count-based permissions this replaced.
        """
        self._worked('2026-08-05', '09:00:00', '14:00:00')  # 12:00, three hours late

        self._evaluate()

        day = self._day('2026-08-05')
        self.assertEqual(day.state, 'permission')
        self.assertEqual(day.permission_minutes_charged, 60)
        self.assertEqual(day.permission_balance_left, 180)

    def test_the_balance_is_a_branch_setting_not_a_constant(self):
        """Raise it, and a day that was a warning stops being one. No code involved."""
        self._late_days('2026-08-05', '2026-08-06', '2026-08-09', '2026-08-10', '2026-08-11')

        self._evaluate()
        self.assertEqual(self._day('2026-08-11').state, 'warning')

        self.policy.permission_balance_minutes = 300
        self._evaluate()

        self.assertEqual(self._day('2026-08-11').state, 'permission')

    def test_a_balance_that_cannot_cover_another_hour_is_a_violation_not_a_part_payment(self):
        self.policy.permission_balance_minutes = 90
        self._late_days('2026-08-05', '2026-08-06')

        self._evaluate()

        self.assertEqual(self._day('2026-08-05').state, 'permission')
        second = self._day('2026-08-06')
        self.assertEqual(second.state, 'warning')
        self.assertEqual(second.permission_balance_left, 30, "the half hour left is not spent")

    def test_a_policy_that_charges_nothing_covers_nothing(self):
        """A zero charge must not read as unlimited free permissions."""
        self.policy.permission_charge_minutes = 0
        self._late_days('2026-08-05')

        self._evaluate()

        self.assertNotEqual(self._day('2026-08-05').state, 'permission')

    def test_a_request_approved_in_advance_is_charged_the_same_and_recorded_as_requested(self):
        request = self.env['retail.attendance.permission'].create({
            'employee_id': self.employee.id, 'date': '2026-08-05', 'kind': 'late',
            'reason': "Hospital appointment"})
        request.sudo().write({'state': 'approved'})
        self._late_days('2026-08-05', '2026-08-06')

        self._evaluate()

        asked, unasked = self._day('2026-08-05'), self._day('2026-08-06')
        self.assertTrue(asked.permission_requested)
        self.assertFalse(unasked.permission_requested)
        self.assertEqual((asked.permission_minutes_charged, unasked.permission_minutes_charged),
                         (60, 60))
        self.assertEqual(unasked.permission_balance_left, 120)

    def test_a_late_arrival_and_an_early_departure_on_one_day_are_not_both_covered(self):
        """The balance covers the lateness only; the early departure is «المتمم», never the
        balance's."""
        self._worked('2026-08-05', '06:45:00', '13:00:00')   # 09:45 in, 16:00 out

        self._evaluate()

        day = self._day('2026-08-05')
        self.assertEqual((day.state, day.permission_kind), ('permission', 'late'))
        self.assertEqual(day.permission_balance_left, 180, "the lateness's hour, nothing more")
        self.assertEqual(day.motammem_minutes, 60)

    def test_the_balance_starts_again_each_month(self):
        # The financial month runs the 25th to the 25th, not the 1st to the 1st -- this cluster
        # sits inside the window that closes 25 August, and the check day is safely inside the
        # next one, so the reset being tested is the one that actually matters to payroll.
        self._late_days('2026-08-17', '2026-08-18', '2026-08-19', '2026-08-20')
        self._late_days('2026-09-02')

        self._evaluate()

        self.assertEqual(self._day('2026-08-20').permission_balance_left, 0)
        self.assertEqual(self._day('2026-09-02').permission_balance_left, 180)

    # ------------------------------------------------------------ forgotten punches

    def test_one_scan_in_a_day_is_a_warning_the_first_time(self):
        self._punch(self.device, 'D1', when='2026-08-05 06:00:00')
        self.Punch._cron_build_attendances(employee_ids=self.employee.ids)

        self._evaluate()

        day = self._day('2026-08-05')
        self.assertTrue(day.missing_punch)
        self.assertEqual(day.state, 'warning')
        self.assertEqual(day.deduction_days, 0.0)

    def test_a_forgotten_punch_is_a_warning_then_a_quarter_day_then_half_a_day(self):
        dates = ('2026-08-05', '2026-08-06', '2026-08-09', '2026-08-10')
        for date in dates:
            self._punch(self.device, 'D1', when='%s 06:00:00' % date)
        self.Punch._cron_build_attendances(employee_ids=self.employee.ids)

        self._evaluate()

        states = [(self._day(d).state, self._day(d).deduction_days, self._day(d).deduction_step)
                  for d in dates]
        self.assertEqual(states, [('warning', 0.0, False), ('deduction', 0.25, 'quarter'),
                                  ('deduction', 0.5, 'half'), ('deduction', 0.5, 'half')])
        self.assertEqual([self._day(d).violation_sequence for d in dates], [1, 2, 3, 4])

    def test_the_forgotten_punch_count_starts_again_each_month(self):
        # Same financial-month boundary as the balance reset above: the run of forgotten punches
        # sits inside the window closing 25 August, the check day inside the next one.
        for date in ('2026-08-18', '2026-08-19', '2026-08-20', '2026-09-02'):
            self._punch(self.device, 'D1', when='%s 06:00:00' % date)
        self.Punch._cron_build_attendances(employee_ids=self.employee.ids)

        self._evaluate()

        self.assertEqual(self._day('2026-08-20').deduction_days, 0.5)
        self.assertEqual((self._day('2026-09-02').state, self._day('2026-09-02').deduction_days),
                         ('warning', 0.0))

    def test_the_third_forgotten_punch_is_explained_as_half_a_day(self):
        for date in ('2026-08-05', '2026-08-06', '2026-08-09'):
            self._punch(self.device, 'D1', when='%s 06:00:00' % date)
        self.Punch._cron_build_attendances(employee_ids=self.employee.ids)
        self._evaluate()

        sentence = self._day('2026-08-09').with_context(lang='en_US').explanation

        self.assertIn('3 times', sentence)
        self.assertIn('half of a day', sentence)

    def test_a_forgotten_punch_does_not_also_count_as_a_lateness_violation(self):
        """Two separate escalations. One missing scan must not be charged on both ladders."""
        self._punch(self.device, 'D1', when='2026-08-05 06:00:00')
        self.Punch._cron_build_attendances(employee_ids=self.employee.ids)
        self._worked('2026-08-06', '07:00:00', '14:00:00')

        self._evaluate()

        # The late day still has its full permission balance: the missing-punch day spent nothing.
        self.assertEqual(self._day('2026-08-06').state, 'permission')
        self.assertEqual(self._day('2026-08-06').permission_balance_left, 180)

    # ------------------------------------------------------------ nothing is guessed

    def test_a_rest_day_is_not_judged(self):
        """Friday, for a branch whose rest day is Friday."""
        self._worked('2026-08-07', '06:00:00', '14:00:00')   # is a Friday

        self._evaluate()

        day = self._day('2026-08-07')
        self.assertEqual(day.state, 'rest')
        self.assertEqual(day.deduction_days, 0.0)

    def test_an_unrostered_day_is_charged_the_time_short_of_nine_hours(self):
        """a day nobody rostered is measured against the full nine hours.
        the time short is «المتمم», paid back by the minute, never the
        permission balance or a share of the day."""
        self.policy.write({'shift_policy': 'roster', 'fixed_shift_type_id': False,
                           'permission_minutes_from': '2026-01-01'})
        self._worked('2026-08-05', '09:00:00', '14:00:00')   # five hours present

        self._evaluate()

        day = self._day('2026-08-05')
        self.assertEqual(day.shift_source, 'unset')
        self.assertEqual(day.motammem_minutes, 240, "four hours short of nine")
        self.assertEqual(day.state, 'ok')
        self.assertEqual(day.permission_minutes_charged, 0)
        self.assertEqual(day.deduction_days, 0.0)

    def test_nine_hours_with_no_shift_wait_for_hr(self):
        self.policy.write({'shift_policy': 'roster', 'fixed_shift_type_id': False})
        self._worked('2026-08-05', '05:00:00', '14:10:00')   # 9:10 present

        self._evaluate()

        day = self._day('2026-08-05')
        self.assertEqual(day.state, 'review')
        self.assertEqual(day.deduction_days, 0.0)
        self.assertTrue(day.full_day_confirmable)
        self.assertIn(day, self.env['retail.attendance.day'].search(
            [('full_day_confirmable', '=', True)]))

    def test_a_missing_scan_with_no_shift_is_not_a_short_day(self):
        self.policy.write({'shift_policy': 'roster', 'fixed_shift_type_id': False})
        self._punch(self.device, 'D1', when='2026-08-05 06:00:00')   # one scan only
        self.Punch._cron_build_attendances(employee_ids=self.employee.ids)

        self._evaluate()

        day = self.env['retail.attendance.day'].search(
            [('employee_id', '=', self.employee.id), ('date', '=', '2026-08-05')])
        self.assertFalse(day.filtered(lambda d: d.state == 'deduction'))

    def test_rostering_the_day_afterwards_produces_the_verdict(self):
        """The correction path: fill in the roster, rebuild, and the day resolves."""
        self.policy.write({'shift_policy': 'roster', 'fixed_shift_type_id': False})
        self._worked('2026-08-05', '06:12:00', '14:00:00')
        self._evaluate()
        self.assertEqual(self._day('2026-08-05').shift_source, 'unset')

        self.env['retail.shift.roster'].create({
            'employee_id': self.employee.id, 'date': '2026-08-05',
            'shift_type_id': self.shift.id})
        self._evaluate()

        day = self._day('2026-08-05')
        self.assertEqual(day.shift_source, 'roster')
        self.assertEqual(day.state, 'ok')

    def test_the_ramadan_pattern_a_later_version_of_the_same_shift_wins(self):
        """A shift is superseded, never edited, so last month's answers stay reproducible."""
        self.env['retail.shift.type'].create({
            'name': 'Day Test Ramadan', 'code': self.shift.code,
            'shift_family': 'fixed', 'hour_from': 10.0, 'hour_to': 16.0,
            'effective_date': '2026-08-15',
        })
        self._worked('2026-08-05', '07:00:00', '14:00:00')   # 10:00 -- late under 09:00
        self._worked('2026-08-17', '07:00:00', '13:00:00')   # 10:00 -- on time under 10:00

        self._evaluate()

        self.assertEqual(self._day('2026-08-05').late_minutes, 60)
        self.assertEqual(self._day('2026-08-17').late_minutes, 0)
        self.assertEqual(self._day('2026-08-17').state, 'ok')

    def test_days_are_never_hand_editable_by_hr(self):
        """They are calculated. A typed deduction would disagree with the scans behind it."""
        access = self.env['ir.model.access'].search([
            ('model_id.model', '=', 'retail.attendance.day'),
        ])
        self.assertTrue(access, "the model must have explicit access rules")
        self.assertFalse(any(access.mapped('perm_write')))
        self.assertFalse(any(access.mapped('perm_create')))

    # ------------------------------------------------------------ the policy, applied

    def _a_deduction_day(self, day='2026-08-12'):
        """Six late days, which is what it takes to reach the first day that costs money: four
        spend the balance, the fifth is the warning."""
        for d in ('2026-08-05', '2026-08-06', '2026-08-09', '2026-08-10', '2026-08-11', day):
            self._worked(d, '06:45:00', '14:00:00')
        self._evaluate()
        record = self._day(day)
        self.assertEqual(record.state, 'deduction')
        return record

    def test_the_agreed_lateness_rules_are_the_ones_actually_applied(self):
        """The numbers of the regulation, pinned against the engine rather than against a comment.

        Everything else here rests on these: 15 minutes of grace, a monthly balance of four hours
        spent an hour at a time, then a warning, then a quarter day, then a half day past the
        hour. They are settings rather than constants, so a test that only exercised behaviour
        would keep passing after somebody changed the policy record by accident.
        """
        self.assertEqual(self.policy.grace_minutes, 15)
        self.assertEqual(self.policy.permission_balance_minutes, 240)
        self.assertEqual(self.policy.permission_charge_minutes, 60)

        # inside the grace period -> nothing owed
        self._worked('2026-08-01', '06:12:00', '14:00:00')
        self._evaluate()
        self.assertEqual(self._day('2026-08-01').state, 'ok')

        # the four hours of balance, then the warning, then the money
        dates = ('2026-08-05', '2026-08-06', '2026-08-09', '2026-08-10', '2026-08-11',
                 '2026-08-12')
        for d in dates:
            self._worked(d, '06:45:00', '14:00:00')
        self._evaluate()
        self.assertEqual([self._day(d).state for d in dates],
                         ['permission'] * 4 + ['warning', 'deduction'])
        self.assertEqual(self._day('2026-08-12').deduction_days, 0.25)

        # an hour or more past the shift is half a day rather than a quarter
        self._worked('2026-08-13', '08:30:00', '14:00:00')
        self._evaluate()
        self.assertEqual(self._day('2026-08-13').deduction_days, 0.5)

    def test_a_deduction_needs_no_approval_at_all(self):
        """The correction that matters: HR owns the policy, so applying it is not a new decision.

        The figure is final the moment the rules produce it. An approval here would ask HR to sign
        off the output of HR's own rule, which adds no judgement -- and when it was tried it built
        a queue of 948 days that nobody had time to clear, which is the failure a control is
        supposed to prevent.
        """
        day = self._a_deduction_day()

        self.assertEqual(day.deduction_days, 0.25)
        self.assertFalse(
            any(f.startswith('deduction_state') for f in day._fields),
            "the approval state was removed on purpose and must not come back",
        )
        self.assertFalse(day.is_closed, "nothing has been closed yet")

    def test_overtime_still_needs_two_signatures_and_lateness_does_not(self):
        """The asymmetry is the design. A figure from an agreed rule needs a closing date; a
        figure from somebody's judgement needs a second signature."""
        Attendance = self.env['hr.attendance']
        self.assertIn('retail_overtime_state', Attendance._fields,
                      "overtime keeps its approval workflow")
        self.assertNotIn('deduction_state', self.Day._fields,
                         "lateness has none, deliberately")

    # ------------------------------------------------------------ closing the month

    def _close(self, date_from='2026-08-01', date_to='2026-08-31', department=None):
        """A close scoped to this test's own branch unless a test says otherwise.

        Scoped by default deliberately. An unscoped close covers the whole company, which means
        recalculating the live data sitting in the same period and colliding with the hourly cron
        working on the same rows -- both of which a test has no business doing. The rule is
        already recorded: a test builds its own data and never reads the company's.
        """
        return self.env['retail.attendance.month.close'].create({
            'date_from': date_from,
            'date_to': date_to,
            'department_id': (department or self.branch).id,
        })

    def test_hr_asks_and_the_general_manager_closes_the_month(self):
        """HR asks for the close; it waits for the General Manager, who
        closes it or sends it back with a note."""
        close = self._close()
        for group, login in (('ar_hr.group_team_leader', 'close.branch'),
                             ('base.group_user', 'close.plain')):
            with self.assertRaises(UserError):
                close.with_user(self._user_in(group, login)).action_close()
        self.assertEqual(close.state, 'open')

        officer = self._user_in('hr.group_hr_user', 'close.officer')
        close.with_user(officer).action_close()
        self.assertEqual(close.state, 'to_approve')
        self.assertEqual(close.close_requested_by_id, officer)

        gm = self._user_in('ar_hr.group_ceo', 'close.gm')
        close.with_user(gm)._retail_gm_refuse("The forgotten punches are not reviewed yet.")
        self.assertEqual(close.state, 'open')
        self.assertEqual(close.gm_note, "The forgotten punches are not reviewed yet.")

        close.with_user(officer).action_close()
        close.with_user(gm).action_retail_gm_approve()
        self.assertEqual(close.state, 'closed')
        self.assertEqual(close.closed_by, gm)
        self.assertTrue(close.closed_on)

    def test_closing_stamps_the_days_and_stops_them_moving(self):
        """A closed figure has gone to payroll. A corrected roster weeks later must not move it."""
        day = self._a_deduction_day()
        self.assertEqual(day.deduction_days, 0.25)

        close = self._close()
        close.with_user(self._user_in('ar_hr.group_ceo', 'close.freeze')).action_close()
        day.invalidate_recordset()
        self.assertEqual(day.close_id, close)
        self.assertTrue(day.is_closed)

        # Widen the grace period so the same facts would now cost nothing, and rebuild.
        self.policy.grace_minutes = 120
        self._evaluate()
        day.invalidate_recordset()

        self.assertEqual(day.deduction_days, 0.25,
                         "a closed month must not be recalculated")
        self.assertTrue(day.is_closed)

    def test_an_errand_recorded_on_one_day_re_judges_the_days_after_it(self):
        """The 11th was the warning and the 12th the first deduction. An errand on the 11th takes
        it off the ladder, so the 12th is the warning now -- straight away, not after the hourly
        run, which is when the rebuild of the errand's own day alone used to leave it."""
        day = self._a_deduction_day()

        self.env['retail.attendance.mission'].create({
            'employee_id': self.employee.id, 'date_from': '2026-08-11', 'date_to': '2026-08-11',
            'destination': "Head office", 'reason': "Stocktake"})

        self.assertEqual(self._day('2026-08-11').state, 'mission')
        day.invalidate_recordset()
        self.assertEqual((day.state, day.deduction_days), ('warning', 0.0))

    def test_a_closed_month_grows_no_new_days(self):
        """A roster row entered after the close, for a day inside it with no scan, used to add an
        unclosed absence of a day and a half that the next payslip charged."""
        self._a_deduction_day()
        close = self._close()
        close.with_user(self._user_in('ar_hr.group_ceo', 'close.grow')).action_close()

        self.env['retail.shift.roster'].create({
            'employee_id': self.employee.id, 'date': '2026-08-17', 'shift_type_id': self.shift.id})
        self._evaluate()

        self.assertFalse(self._day('2026-08-17'), "the closed month gained an absence")

    def test_reopening_lets_the_figures_move_again(self):
        day = self._a_deduction_day()
        manager = self._user_in('ar_hr.group_ceo', 'close.reopen')
        close = self._close()
        close.with_user(manager).action_close()

        close.with_user(manager).action_reopen()
        day.invalidate_recordset()
        self.assertFalse(day.is_closed)
        self.assertFalse(day.close_id)

        self.policy.grace_minutes = 120
        self._evaluate()
        day.invalidate_recordset()
        self.assertEqual(day.deduction_days, 0.0,
                         "once reopened, the rules speak again")

    def test_closing_recalculates_before_it_fixes(self):
        """A late roster entry arriving the morning of the close has to be included, or the month
        is fixed against data that was already known to be wrong."""
        self._a_deduction_day()
        self.policy.grace_minutes = 120          # the correction arrives before the close

        close = self._close()
        close.with_user(self._user_in('ar_hr.group_ceo', 'close.recalc')).action_close()

        day = self._day('2026-08-10')
        self.assertEqual(day.deduction_days, 0.0,
                         "the close recalculates once more, then fixes that result")
        self.assertTrue(day.is_closed)

    def test_two_closes_cannot_cover_the_same_day(self):
        """A day inside two closes would have two answers to whether it is final."""
        manager = self._user_in('ar_hr.group_ceo', 'close.overlap')
        first = self._close()
        first.with_user(manager).action_close()

        # Refused as soon as it is prepared, not only when it is closed.
        with self.assertRaises(ValidationError):
            self._close('2026-08-15', '2026-09-15')

    def test_a_branch_close_leaves_another_branch_alone(self):
        day = self._a_deduction_day()
        other = self._department(name="Untouched Branch")

        close = self._close(department=other)
        close.with_user(self._user_in('ar_hr.group_ceo', 'close.scoped')).action_close()
        day.invalidate_recordset()

        self.assertFalse(day.is_closed,
                         "closing one branch must not fix another branch's days")

    # ------------------------------------------------------------ closing a backlog, by hand

    def test_an_old_month_can_be_closed_just_like_the_current_one(self):
        """Real data arrives month by month, so the backlog has to be closable.

        There is deliberately no restriction on the period: a month from two years ago closes
        exactly like last month's, because the figures in it are just as much somebody's pay.
        """
        # Six late days: four spend the balance, the fifth is the warning, the sixth costs money.
        for date in ('07', '08', '09', '10', '12', '13'):
            self._worked('2024-10-%s' % date, '06:45:00', '14:00:00')
        self._evaluate()
        old_day = self._day('2024-10-13')
        self.assertEqual(old_day.state, 'deduction')

        close = self._close('2024-10-01', '2024-10-31')
        close.with_user(self._user_in('ar_hr.group_ceo', 'close.backlog')).action_close()

        old_day.invalidate_recordset()
        self.assertEqual(close.state, 'closed')
        self.assertTrue(old_day.is_closed)
        self.assertEqual(old_day.close_id, close)

    def test_months_are_closed_one_at_a_time(self):
        """No button settles a backlog in one go.

        Any month may be closed, but closing means somebody read its figures -- and with no
        approval standing behind these numbers any more, that reading is the only thing keeping
        them honest. Doing several at once would make it a formality.
        """
        manager = self._user_in('ar_hr.group_ceo', 'close.bulk')
        first = self._close('2024-10-01', '2024-10-31')
        second = self._close('2024-11-01', '2024-11-30')
        third = self._close('2024-12-01', '2024-12-31')

        with self.assertRaises(UserError) as caught:
            (first | second | third).with_user(manager).action_close()
        self.assertIn("one month at a time", str(caught.exception))
        self.assertEqual(
            [c.state for c in (first, second, third)], ['open', 'open', 'open'],
            "a refused bulk close must not have closed any of them",
        )

        # One at a time is fine, and is the whole point.
        first.with_user(manager).action_close()
        self.assertEqual(first.state, 'closed')
        self.assertEqual(second.state, 'open')

    def test_only_the_general_manager_reopens_a_month(self):
        close = self._close()
        close.with_user(self._user_in('ar_hr.group_ceo', 'close.reopen.gm')).action_close()
        with self.assertRaises(UserError):
            close.with_user(self._user_in('hr.group_hr_user', 'close.reopen.hr')).action_reopen()
        self.assertEqual(close.state, 'closed')

    def test_reopening_is_also_one_at_a_time(self):
        manager = self._user_in('ar_hr.group_ceo', 'close.bulkreopen')
        first = self._close('2024-10-01', '2024-10-31')
        second = self._close('2024-11-01', '2024-11-30')
        first.with_user(manager).action_close()
        second.with_user(manager).action_close()

        with self.assertRaises(UserError):
            (first | second).with_user(manager).action_reopen()
        self.assertEqual([first.state, second.state], ['closed', 'closed'])

    def test_the_close_screen_counts_forgotten_punches_before_you_close(self):
        """A forgotten check-out is not lateness, and closing settles it as though it were.

        Across the live history 408 of 950 deduction days come from a single scan. The count is
        put in front of whoever is about to close, as a warning and not a block: HR decides
        whether the month is ready, and a gate here would be the approval step that was removed
        coming back under a new name.
        """
        # Three late days to spend the permissions and the warning, then one forgotten punch.
        for d in ('2026-08-05', '2026-08-06', '2026-08-09'):
            self._worked(d, '07:00:00', '14:00:00')
        self._punch(self.device, 'D1', when='2026-08-12 06:00:00')
        self.Punch._cron_build_attendances(employee_ids=self.employee.ids)
        self._evaluate()

        forgotten = self._day('2026-08-12')
        self.assertTrue(forgotten.missing_punch)

        # Scoped to this test's own branch. An unscoped close covers the whole company, so the
        # count would include the live data sitting in the same period -- the trap already
        # recorded against four tests that went red reading production.
        close = self._close()
        self.assertEqual(close.missing_punch_day_count, 1)
        self.assertEqual(close.missing_punch_deduction_days, forgotten.deduction_days)

        # And it is a warning, not a gate: the close still goes through.
        close.with_user(self._user_in('ar_hr.group_ceo', 'close.warned')).action_close()
        self.assertEqual(close.state, 'closed')

    def test_the_forgotten_punch_button_lists_only_those_days(self):
        for d in ('2026-08-05', '2026-08-06'):
            self._worked(d, '07:00:00', '14:00:00')
        self._punch(self.device, 'D1', when='2026-08-12 06:00:00')
        self.Punch._cron_build_attendances(employee_ids=self.employee.ids)
        self._evaluate()

        close = self._close()
        action = close.action_view_missing_punch_days()
        listed = self.Day.search(action['domain'])

        self.assertTrue(listed)
        self.assertTrue(all(listed.mapped('missing_punch')),
                        "the shortcut must show forgotten punches and nothing else")

    # ------------------------------------------------------------ the sentence is built on read

    def test_the_explanation_is_not_stored(self):
        """It used to be, and that fixed its language at calculation time.

        1657 rows sat in English that no amount of translating could reach, and a closed month is
        never recalculated, so they would have stayed English for good.
        """
        self.assertFalse(
            self.Day._fields['explanation'].store,
            "explanation must be built when it is read, not saved as prose",
        )

    def test_one_row_reads_in_two_languages(self):
        """The thing a stored string can never do."""
        self._worked('2026-08-01', '06:12:00', '14:00:00')
        self._evaluate()
        day = self._day('2026-08-01')

        english = day.with_context(lang='en_US').explanation
        arabic = day.with_context(lang=self._arabic()).explanation

        self.assertIn('grace period', english)
        self.assertTrue(english)
        self.assertTrue(arabic)
        # Both are rendered from the same stored evidence, so both quote the same number.
        self.assertIn('15', english)
        self.assertIn('15', arabic)

    def test_the_sentence_quotes_the_policy_the_day_was_judged_under(self):
        """Render-on-read fixes the language. It must not make history follow today's settings.

        The grace period the sentence quotes is stamped onto the day, so widening the policy next
        month cannot make an old day claim it was judged against the new figure -- which would be
        a fresh inconsistency introduced by the very change that removed one.
        """
        self._worked('2026-08-01', '06:12:00', '14:00:00')
        self._evaluate()
        day = self._day('2026-08-01')
        self.assertEqual(day.grace_minutes_applied, 15)
        self.assertIn('15', day.explanation)

        self.policy.grace_minutes = 45

        day.invalidate_recordset()
        self.assertEqual(day.grace_minutes_applied, 15,
                         "the day keeps the grace period it was actually judged against")
        self.assertIn('15', day.explanation)
        self.assertNotIn('45', day.explanation)

    def test_the_refusal_reason_is_stored_as_a_reason_not_a_sentence(self):
        """Why a permission did not cover the day was previously recoverable only from prose."""
        self.policy.permission_balance_minutes = 60
        self._late_days('2026-08-05', '2026-08-06')
        self._evaluate()
        day = self._day('2026-08-06')

        self.assertEqual(day.permission_refusal, 'no_balance')
        self.assertEqual(day.permission_balance_applied, 60)
        english = day.with_context(lang='en_US').explanation
        arabic = day.with_context(lang=self._arabic()).explanation
        self.assertIn('balance', english)
        self.assertNotEqual(arabic, english, "the same row must read in the reader's language")

    def test_the_sentence_says_whether_the_balance_was_charged_by_itself_or_by_request(self):
        self._late_days('2026-08-05')
        self._evaluate()

        sentence = self._day('2026-08-05').with_context(lang='en_US').explanation

        self.assertIn('automatically', sentence)
        self.assertIn('180 of 240 minutes left', sentence)

    def test_the_deduction_step_is_stored_so_the_wording_survives_a_policy_change(self):
        self._late_days('2026-08-05', '2026-08-06', '2026-08-09', '2026-08-10', '2026-08-11')
        self._worked('2026-08-12', '08:30:00', '14:00:00')   # two and a half hours late
        self._evaluate()

        day = self._day('2026-08-12')
        self.assertEqual(day.deduction_step, 'half')
        self.assertEqual(day.deduction_days, 0.5)
        self.assertIn('half', day.with_context(lang='en_US').explanation)

    # ------------------------------------------------------------ expressions the browser runs

    def test_no_view_expression_calls_a_method_the_browser_does_not_have(self):
        """Domains in views are evaluated by py.js, not by Python, and the two are not the same.

        `context_today.replace(day=1)` is valid Python and passes every server-side check --
        get_views returns 200, the module installs, the tests pass -- and then the browser dies
        with "Function.prototype.apply was called on undefined", because Odoo's PyDate implements
        strftime but not replace. Two screens opened straight onto that filter and were unusable.

        Scanned rather than executed, because there is no server-side way to run the client's
        evaluator: the server would happily evaluate the very expression that breaks the browser,
        which is exactly why nothing caught it.
        """
        views = self.env['ir.ui.view'].search([
            ('model', 'in', (
                'retail.attendance.day', 'retail.attendance.punch',
                'retail.attendance.month.close', 'retail.shift.roster',
                'retail.branch.policy', 'retail.biometric.device',
                'retail.device.enrolment', 'retail.overtime.class',
                'retail.overtime.exception', 'hr.attendance',
            )),
        ])
        offenders = []
        for view in views:
            # INSTANCE methods only. datetime.datetime.combine is a static method and IS
            # exported to the evaluator's namespace, so banning it would flag the perfectly good
            # "Today" filter on the punches. strftime is the one instance method py.js defines.
            for method in ('.replace(', '.astimezone(', '.isoformat('):
                if method in (view.arch_db or ''):
                    offenders.append('%s uses %s' % (view.xml_id or view.name, method))
        self.assertFalse(
            offenders,
            "py.js has no such method on a date, so the browser raises "
            "'Function.prototype.apply was called on undefined': %s" % offenders,
        )

    def test_the_this_month_filter_uses_the_idiom_the_browser_understands(self):
        arch = self.env.ref('ar_attendance.view_attendance_day_search').arch
        # The financial month: 20 days back, then the 21st.
        self.assertIn('relativedelta(day=21)', arch)
        self.assertNotIn('replace(day=', arch)

    # ------------------------------------------------------------ every menu goes somewhere real

    def test_every_action_on_our_models_has_a_domain_that_still_works(self):
        """A menu item whose domain names a dropped field is a dead end with no explanation.

        This happened: removing the deduction approval workflow dropped deduction_state, and the
        "Deduction Approvals" action kept filtering on it. Opening it raised ValueError. It
        survived because that migration deleted the action's external ID rather than the action,
        which orphans a record instead of removing it -- and an orphan is invisible to every
        later upgrade, so nothing could ever clean it up on its own.

        Scanned by res_model rather than by module, deliberately: an orphan has no module left to
        be found under, which is exactly why the original went unnoticed.
        """
        import ast

        actions = self.env['ir.actions.act_window'].sudo().search([])
        broken = []
        for action in actions:
            if not (action.res_model or '').startswith('retail.'):
                continue
            if action.res_model not in self.env:
                broken.append('%s -> missing model %s' % (action.name, action.res_model))
                continue
            domain = action.domain or '[]'
            if 'context_today' in domain or 'uid' in domain:
                continue          # evaluated with a context we do not have here
            try:
                self.env[action.res_model].search(ast.literal_eval(domain), limit=1)
            except Exception as exc:
                broken.append('%s -> %s' % (action.name, str(exc).splitlines()[0][:90]))

        self.assertFalse(broken, "actions whose domain no longer works: %s" % broken)

    def test_the_orphaned_deduction_approvals_action_is_gone(self):
        orphans = self.env['ir.actions.act_window'].sudo().search([
            ('res_model', '=', 'retail.attendance.day'),
            ('domain', 'like', '%deduction_state%'),
        ])
        self.assertFalse(
            orphans,
            "the deduction approval workflow was removed, so nothing may still filter on it",
        )
