from odoo.exceptions import UserError
from odoo.tests import tagged

from odoo.addons.ar_attendance.tests.common import RetailAttendanceCase


@tagged('post_install', '-at_install')
class TestRosterWizard(RetailAttendanceCase):
    """Filling a branch's roster, one week or a span of them.

    A branch on fixed shift assignment says the same sentence about every week, and a terminal
    that has just been connected hands over years of scans that mean nothing until each of their
    days has a shift. Both are the same statement repeated, so the screen has to be able to take
    it once -- entering it a hundred times is how a roster stops being filled in, and an empty
    roster makes the engine refuse to judge anything.

    is a Saturday, which is where the Retail Chain week starts.
    """

    def setUp(self):
        super().setUp()
        self.branch = self._department(name="Roster Branch")
        self.alice = self._employee(name="Roster Alice", badge=False)
        self.bob = self._employee(name="Roster Bob", badge=False)
        (self.alice + self.bob).write({'department_id': self.branch.id})

        self.morning = self.env['retail.shift.type'].create({
            'name': 'Roster Test 08-17', 'code': 'ROSTERAM_%s' % self.alice.id,
            'shift_family': 'morning', 'hour_from': 8.0, 'hour_to': 17.0,
            'effective_date': '2024-01-01',
        })
        self.Roster = self.env['retail.shift.roster']
        self.Wizard = self.env['retail.roster.wizard']

    # ------------------------------------------------------------ helpers

    def _wizard(self, employees=None, **values):
        employees = employees if employees is not None else self.alice
        return self.Wizard.create({
            'department_id': self.branch.id,
            'week_start': '2026-01-03',
            # This week is long since started relative to any date this suite actually runs on --
            # the point of these tests is the pattern the wizard writes, not the deadline, so a
            # reason is supplied the same way HR would to enter or correct a past week.
            'lock_override_reason': "Test fixture",
            'employee_ids': [(6, 0, employees.ids)],
            'sat_shift_id': self.morning.id,
            'sun_shift_id': self.morning.id,
            'mon_shift_id': self.morning.id,
            'tue_shift_id': self.morning.id,
            'wed_shift_id': self.morning.id,
            'thu_shift_id': self.morning.id,
            'fri_rest': True,
            **values,
        })

    def _rows(self, employee=None):
        return self.Roster.search([
            ('employee_id', '=', (employee or self.alice).id)], order='date')

    # ------------------------------------------------------------ one week, unchanged

    def test_without_an_end_date_only_that_week_is_written(self):
        """The original behaviour. An empty `repeat_until` must still mean one week."""
        self._wizard().action_apply()

        rows = self._rows()
        self.assertEqual(len(rows), 7)
        self.assertEqual(str(rows[0].date), '2026-01-03')
        self.assertEqual(str(rows[-1].date), '2026-01-09')

    def test_the_rest_day_is_written_as_a_row_not_left_out(self):
        """Silence and 'not expected in' are different answers, so Friday gets a row."""
        self._wizard().action_apply()

        friday = self.Roster.search([
            ('employee_id', '=', self.alice.id), ('date', '=', '2026-01-09')])
        self.assertTrue(friday.is_rest)
        self.assertFalse(friday.shift_type_id)

    # ------------------------------------------------------------ a span of weeks

    def test_an_end_date_repeats_the_same_pattern_week_after_week(self):
        self._wizard(repeat_until='2026-01-30').action_apply()

        rows = self._rows()
        # Saturdays 03, 10, 17 and 24 January; the 31st falls past the end date.
        self.assertEqual(len(rows), 28)
        self.assertEqual(str(rows[0].date), '2026-01-03')
        self.assertEqual(str(rows[-1].date), '2026-01-30')

    def test_every_employee_selected_gets_the_whole_span(self):
        self._wizard(employees=self.alice + self.bob, repeat_until='2026-01-30').action_apply()

        self.assertEqual(len(self._rows(self.alice)), 28)
        self.assertEqual(len(self._rows(self.bob)), 28)

    def test_the_last_week_is_trimmed_to_the_end_date(self):
        """Writing the whole final week would roster days nobody asked about."""
        self._wizard(repeat_until='2026-01-13').action_apply()

        rows = self._rows()
        self.assertEqual(str(rows[-1].date), '2026-01-13')
        self.assertEqual(len(rows), 11)

    def test_the_rest_day_repeats_across_the_span_too(self):
        self._wizard(repeat_until='2026-01-30').action_apply()

        rests = self._rows().filtered('is_rest')
        self.assertEqual(
            [str(row.date) for row in rests],
            ['2026-01-09', '2026-01-16', '2026-01-23', '2026-01-30'])

    # ------------------------------------------------------------ running it twice

    def test_re_running_the_same_span_updates_rather_than_duplicating(self):
        self._wizard(repeat_until='2026-01-30').action_apply()
        self._wizard(repeat_until='2026-01-30').action_apply()

        self.assertEqual(len(self._rows()), 28)

    def test_with_overwrite_off_days_already_rostered_are_left_alone(self):
        self._wizard().action_apply()
        other = self.env['retail.shift.type'].create({
            'name': 'Roster Test 17-02', 'code': 'ROSTERPM_%s' % self.alice.id,
            'shift_family': 'evening', 'hour_from': 17.0, 'hour_to': 2.0,
            'crosses_midnight': True, 'effective_date': '2024-01-01',
        })

        wizard = self._wizard(repeat_until='2026-01-30', overwrite=False)
        for key in ('sat', 'sun', 'mon', 'tue', 'wed', 'thu'):
            wizard[f'{key}_shift_id'] = other
        wizard.action_apply()

        first_week = self._rows()[:6]
        self.assertEqual(set(first_week.mapped('shift_type_id')), {self.morning})
        # The weeks that were not already written still got the new shift.
        self.assertEqual(len(self._rows()), 28)

    # ------------------------------------------------------------ the guards

    def test_an_end_date_before_the_week_is_refused(self):
        with self.assertRaises(UserError):
            self._wizard(repeat_until='2025-12-01').action_apply()

    def test_an_absurd_span_is_refused_rather_than_built(self):
        """A mistyped year should be an error, not an outage."""
        with self.assertRaises(UserError):
            self._wizard(repeat_until='2040-01-01').action_apply()

    def test_a_day_both_rested_and_rostered_is_refused(self):
        with self.assertRaises(UserError):
            self._wizard(repeat_until='2026-01-30', fri_shift_id=self.morning.id).action_apply()

    def test_a_completely_empty_pattern_is_refused(self):
        wizard = self._wizard(repeat_until='2026-01-30')
        for key in ('sat', 'sun', 'mon', 'tue', 'wed', 'thu'):
            wizard[f'{key}_shift_id'] = False
        wizard.fri_rest = False

        with self.assertRaises(UserError):
            wizard.action_apply()

    # ------------------------------------------------------------ the label

    def test_the_label_covers_the_whole_span_not_just_the_first_week(self):
        wizard = self._wizard(repeat_until='2026-01-30')

        self.assertEqual(wizard.week_label, '2026-01-03 to 2026-01-30')

    def test_the_label_shows_one_week_when_no_end_date_is_given(self):
        self.assertEqual(self._wizard().week_label, '2026-01-03 to 2026-01-09')

    # ------------------------------------------------------------ the branch picker

    def test_the_branch_picker_offers_branches_not_their_own_sections(self):
        """Reported as "showing job titles instead of branches": the field had no
        domain at all, so every department in the company was offered, sections included."""
        domain = self.Wizard._fields['department_id'].domain
        resolved = domain(self.Wizard) if callable(domain) else domain
        Department = self.env['hr.department']
        branches = Department.search(Department._retail_branches_domain())

        # The branches that work from a roster: the fixed-shift ones are left out.
        self.assertEqual(Department.search(resolved), branches._retail_weekly_roster())


@tagged('post_install', '-at_install')
class TestRosterWizardReleasesParkedScans(RetailAttendanceCase):
    """What a filled roster does to the scans that were waiting on it.

    A scan on a day nobody rostered is parked in review rather than judged against a guess. The
    roster arriving has to un-park it, or HR would have corrected the cause without touching the
    consequence. Over a span that release is thousands of scans at once, so building attendance
    out of them is left to the scheduled run -- but the release itself still happens, because a
    scan still claiming it has no shift after the shift was entered is simply wrong.
    """

    def setUp(self):
        super().setUp()
        self.branch = self._department(name="Parked Branch")
        self.device = self._device(department=self.branch, serial_number='PARKED0001')
        self.employee = self._employee(name="Parked Subject", badge=False)
        self.employee.department_id = self.branch
        self._enrol(self.device, 'P1', self.employee)

        self.shift = self.env['retail.shift.type'].create({
            'name': 'Parked 08-17', 'code': 'PARKED_%s' % self.employee.id,
            'shift_family': 'morning', 'hour_from': 8.0, 'hour_to': 17.0,
            'effective_date': '2024-01-01',
        })
        self.env['retail.branch.policy'].search(
            [('department_id', '=', self.branch.id)]).unlink()
        self.env['retail.branch.policy'].create({
            'department_id': self.branch.id,
            'shift_policy': 'roster',
            'rest_dayofweek': '4',
        })
        self.Punch = self.env['retail.attendance.punch']

    def _park_a_day(self, date):
        """A worked day on a date nobody had rostered, parked the way pairing parked it until
        . Unrostered scans now pair on their own (_pairs_on_scans_alone); the ones
        parked before that are still waiting in production, and the roster still releases them.
        Cairo is UTC+2 in January."""
        self._punch(self.device, 'P1', when='%s 06:05:00' % date)
        self._punch(self.device, 'P1', when='%s 15:00:00' % date)
        parked = self.Punch.search([('employee_id', '=', self.employee.id)])
        parked.sudo().write({'state': 'review', 'review_reason': 'no_shift',
                             'error_message': "لا توجد وردية محددة ليوم %s" % date})
        self.assertEqual(set(parked.mapped('state')), {'review'})
        return parked

    def _wizard(self, **values):
        return self.env['retail.roster.wizard'].create({
            'department_id': self.branch.id,
            'week_start': '2026-01-03',
            'lock_override_reason': "Test fixture",
            'employee_ids': [(6, 0, self.employee.ids)],
            'sat_shift_id': self.shift.id,
            'sun_shift_id': self.shift.id,
            'mon_shift_id': self.shift.id,
            'tue_shift_id': self.shift.id,
            'wed_shift_id': self.shift.id,
            'thu_shift_id': self.shift.id,
            'fri_rest': True,
            **values,
        })

    def test_a_single_week_builds_the_attendance_there_and_then(self):
        parked = self._park_a_day('2026-01-05')

        self._wizard().action_apply()

        self.assertTrue(all(parked.mapped('attendance_id')))

    def test_a_span_releases_the_scans_but_leaves_the_build_to_the_scheduled_run(self):
        parked = self._park_a_day('2026-01-05')

        self._wizard(repeat_until='2026-01-30').action_apply()

        self.assertEqual(set(parked.mapped('state')), {'matched'},
                         "a released scan must not still claim it has no shift")
        self.assertFalse(any(parked.mapped('attendance_id')),
                         "the expensive rebuild belongs to the cron, not to the request")

    def test_the_scheduled_run_then_finishes_the_job(self):
        parked = self._park_a_day('2026-01-05')
        self._wizard(repeat_until='2026-01-30').action_apply()

        self.Punch._cron_build_attendances(employee_ids=self.employee.ids)

        self.assertTrue(all(parked.mapped('attendance_id')))


@tagged('post_install', '-at_install')
class TestRosterRecalculatesTheDays(TestRosterWizardReleasesParkedScans):
    """Saving the roster judges the days again there and then.

    A branch manager who has just entered the week should see the lateness and the deductions for
    it, not last week's "not rostered" for another hour. is a Monday; the shift starts
    08:00 and Cairo is UTC+2, so a scan at 06:05 UTC is 08:05 and one at 07:30 UTC is 09:30.
    """

    def _day(self, date='2026-01-05'):
        return self.env['retail.attendance.day'].search([
            ('employee_id', '=', self.employee.id), ('date', '=', date)])

    def _park_and_judge(self, first='06:05:00', last='15:00:00'):
        date = '2026-01-05'
        self._punch(self.device, 'P1', when='%s %s' % (date, first))
        self._punch(self.device, 'P1', when='%s %s' % (date, last))
        self.Punch._cron_build_attendances(employee_ids=self.employee.ids)
        self.env['retail.attendance.day']._cron_build_days(employee_ids=self.employee.ids)
        return self._day()

    def test_a_day_that_was_not_rostered_is_judged_the_moment_the_week_is_saved(self):
        day = self._park_and_judge(first='07:30:00')          # 09:30, an hour and a half late
        # With no shift the day is measured against nine hours: 7:30 present, the 90 minutes short
        # are time not worked.
        self.assertEqual((day.shift_source, day.state), ('unset', 'ok'))
        self.assertEqual(day.motammem_minutes, 90)

        self._wizard().action_apply()

        day = self._day()
        self.assertEqual(day.state, 'permission')
        self.assertEqual(day.late_minutes, 90)

    def test_a_long_span_leaves_the_recalculation_to_the_scheduled_run(self):
        self._park_and_judge(first='07:30:00')

        self._wizard(repeat_until='2026-01-30').action_apply()

        self.assertEqual(self._day().shift_source, 'unset',
                         "years of history are not rebuilt inside the request that saved them")
        self.Punch._cron_build_attendances(employee_ids=self.employee.ids)
        self.env['retail.attendance.day']._cron_build_days(employee_ids=self.employee.ids)
        self.assertEqual(self._day().state, 'permission')

    def test_correcting_a_shift_changes_the_lateness_at_once(self):
        self._park_and_judge(first='07:30:00')
        self._wizard().action_apply()
        self.assertEqual(self._day().late_minutes, 90)
        later = self.env['retail.shift.type'].create({
            'name': 'Recalc 09-18', 'code': 'RECALC_%s' % self.employee.id,
            'shift_family': 'morning', 'hour_from': 9.0, 'hour_to': 18.0,
            'effective_date': '2024-01-01'})

        self.env['retail.shift.roster'].search(
            [('employee_id', '=', self.employee.id), ('date', '=', '2026-01-05')]
        ).write({'shift_type_id': later.id})

        day = self._day()
        self.assertEqual(day.late_minutes, 30)
        self.assertEqual(day.shift_type_id, later)

    def test_the_days_after_a_change_are_chained_again_within_the_month(self):
        """A day that stops being late gives its hour of balance back to the days after it."""
        dates = ('2026-01-03', '2026-01-04', '2026-01-05', '2026-01-06', '2026-01-07')
        for date in dates:
            self._punch(self.device, 'P1', when='%s 07:30:00' % date)
            self._punch(self.device, 'P1', when='%s 15:00:00' % date)
        self.Punch._cron_build_attendances(employee_ids=self.employee.ids)
        self._wizard().action_apply()
        self.assertEqual(self._day('2026-01-06').permission_balance_left, 0,
                         "the balance of four hours is gone after four late days")
        self.assertEqual(self._day('2026-01-07').state, 'warning')

        # The first day's entry is corrected to a shift that made nobody late: the hour is freed.
        easy = self.env['retail.shift.type'].create({
            'name': 'Recalc 09:30', 'code': 'RECALCB_%s' % self.employee.id,
            'shift_family': 'morning', 'hour_from': 9.5, 'hour_to': 17.0,
            'effective_date': '2024-01-01'})
        self.env['retail.shift.roster'].search(
            [('employee_id', '=', self.employee.id), ('date', '=', '2026-01-03')]
        ).write({'shift_type_id': easy.id})

        self.assertEqual(self._day('2026-01-03').state, 'ok')
        self.assertEqual(self._day('2026-01-07').state, 'permission')
