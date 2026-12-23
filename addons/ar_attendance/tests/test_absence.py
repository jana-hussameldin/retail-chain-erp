"""Unauthorized absence, labour regulation item 6, at the owner's explicit request --
deferred until real rosters existed to check against. A day and a half's deduction, for somebody
HR actually rostered onto a working day who left no scan of any kind behind, not for anyone judged
against a shift nobody entered by name.
"""
from odoo.tests import tagged

from odoo.addons.ar_attendance.tests.common import RetailAttendanceCase


class AbsenceSetup:
    """One enrolled employee at a rostered branch with a 09:00-17:00 shift. Shared with ar_leave,
    which checks the same day against an approved leave."""

    def setUp(self):
        super().setUp()
        self.branch = self._department(name="Absence Branch")
        self.device = self._device(department=self.branch, serial_number='ABSENCE0001')
        self.employee = self._employee(name="Absence Subject", badge=False)
        self.employee.department_id = self.branch
        self._enrol(self.device, 'D1', self.employee)

        self.shift = self.env['retail.shift.type'].create({
            'name': 'Absence Test 09-17', 'code': 'ABSTEST_%s' % self.employee.id,
            'shift_family': 'fixed', 'hour_from': 9.0, 'hour_to': 17.0,
            'effective_date': '2024-01-01',
        })
        self.env['retail.branch.policy'].search(
            [('department_id', '=', self.branch.id)]).unlink()
        self.policy = self.env['retail.branch.policy'].create({
            'department_id': self.branch.id,
            'shift_policy': 'roster',
            'rest_dayofweek': '4',
        })
        self.Punch = self.env['retail.attendance.punch']
        self.Day = self.env['retail.attendance.day']
        self.Roster = self.env['retail.shift.roster']
        self.day = '2026-08-05'

    def _roster(self, **values):
        return self.Roster.create({
            'employee_id': self.employee.id, 'date': self.day,
            'shift_type_id': self.shift.id, **values,
        })

    def _evaluate(self):
        return self.Day._cron_build_days(employee_ids=self.employee.ids)

    def _day(self):
        return self.Day.search([('employee_id', '=', self.employee.id), ('date', '=', self.day)])


@tagged('post_install', '-at_install')
class TestAbsence(AbsenceSetup, RetailAttendanceCase):

    def test_a_rostered_day_with_no_scan_at_all_is_absent(self):
        self._roster()

        self._evaluate()

        record = self._day()
        self.assertEqual(record.state, 'absent')
        self.assertEqual(record.deduction_days, 1.5)

    def test_somebody_with_no_fingerprint_is_never_absent_or_late(self):
        """A rostered day without a scan is no day,
        and a late scan is no lateness."""
        self.employee.sudo().no_fingerprint_expected = True
        self._roster()

        self._evaluate()

        self.assertFalse(self._day(), "no absence for somebody the terminals do not judge")

        self._punch(self.device, 'D1', when='%s 08:00:00' % self.day)   # 11:00 Cairo, 2 h late
        self._punch(self.device, 'D1', when='%s 14:00:00' % self.day)
        self.Punch._cron_build_attendances(employee_ids=self.employee.ids)
        self._evaluate()

        self.assertEqual(self._day().state, 'ok')
        self.assertEqual(self._day().deduction_days, 0.0)

    def test_the_fingerprint_choice_is_the_no_fingerprint_flag(self):
        employee = self.employee.sudo()
        self.assertEqual(employee.retail_fingerprint_mode, 'linked')
        employee.retail_fingerprint_mode = 'none'
        self.assertTrue(employee.no_fingerprint_expected)
        employee.no_fingerprint_expected = False
        self.assertEqual(employee.retail_fingerprint_mode, 'linked')
        employee.retail_fingerprint_mode = 'check_in'
        self.assertTrue(employee.retail_check_in_only)
        self.assertFalse(employee.no_fingerprint_expected)
        employee.retail_fingerprint_mode = 'linked'
        self.assertFalse(employee.retail_check_in_only)

    # ------------------------------------------------------------------ check-in only

    def test_a_check_in_only_rep_with_one_scan_is_present_in_full(self):
        """the sales reps work outside and scan in once a day. Each such day
        read as a forgotten punch -- 9.25 days off one of them in November."""
        self.employee.sudo().retail_fingerprint_mode = 'check_in'
        self._roster()
        self._punch(self.device, 'D1', when='%s 08:30:00' % self.day)   # 11:30 Cairo, once
        self.Punch._cron_build_attendances(employee_ids=self.employee.ids)

        self._evaluate()

        record = self._day()
        self.assertEqual(record.state, 'ok')
        self.assertFalse(record.missing_punch)
        self.assertEqual(record.deduction_days, 0.0)
        self.assertIn("Check-in only", record.with_context(lang='en_US').explanation)

    def test_a_check_in_only_rep_with_no_scan_at_all_is_absent(self):
        self.employee.sudo().retail_fingerprint_mode = 'check_in'
        self._roster()

        self._evaluate()

        record = self._day()
        self.assertEqual(record.state, 'absent')
        self.assertEqual(record.deduction_days, 1.5)

    def test_check_in_only_does_not_override_hrs_decision_on_the_day(self):
        """A rep's one scan is the day, present in full -- unless HR decided the day otherwise,
        and the decision holds through every rebuild, the scan arriving after it included."""
        self.employee.sudo().retail_fingerprint_mode = 'check_in'
        self._roster()
        self._evaluate()
        record = self._day()
        self.assertEqual(record.state, 'absent')
        hr = self._user_in('hr.group_hr_user', 'check.in.only.hr')
        record.with_user(hr)._retail_set_hr_decision(
            'deduction', "Left the route without a word", days=1.0)

        self._punch(self.device, 'D1', when='%s 08:30:00' % self.day)
        self.Punch._cron_build_attendances(employee_ids=self.employee.ids)
        self._evaluate()

        self.assertEqual((record.state, record.deduction_days), ('deduction', 1.0))
        self.assertEqual(record.auto_state, 'ok', "the system's own result: present in full")
        record.with_user(hr).action_hr_decision_revert()
        self.assertEqual((record.state, record.deduction_days), ('ok', 0.0))

    def test_without_check_in_only_one_scan_is_still_a_forgotten_punch(self):
        self._roster()
        self._punch(self.device, 'D1', when='%s 06:00:00' % self.day)
        self.Punch._cron_build_attendances(employee_ids=self.employee.ids)

        self._evaluate()

        self.assertTrue(self._day().missing_punch)

    def test_a_new_hires_days_before_the_first_enrolment_are_no_absence(self):
        """The trial October close: hired on 23 September, enrolled on 22
        October, and every day between was an absence once the enrolment was made."""
        self.employee.sudo().hire_date = '2026-07-27'   # nine days before the day
        self._roster()

        self._evaluate()

        self.assertEqual(self._day().state, 'review', "the terminal did not know them yet")
        self.assertEqual(self._day().deduction_days, 0.0)

    def test_a_new_hire_who_had_scanned_before_is_absent_as_anybody(self):
        self.employee.sudo().hire_date = '2026-07-27'
        self._punch(self.device, 'D1', when='2026-08-03 06:00:00')
        self._roster()

        self._evaluate()

        self.assertEqual(self._day().state, 'absent')

    def test_a_rostered_rest_day_produces_no_absence(self):
        """A rest day with nothing scanned against it was never going to be judged at all -- the
        same reasoning an unrostered day with no evidence already gets. Excluded from the roster
        scan _retail_roster_scheduled_days feeds into evaluation, so no record appears here,
        and in particular never one reading 'absent'."""
        self._roster(is_rest=True, shift_type_id=False)

        self._evaluate()

        self.assertFalse(self._day())

    def test_a_forgotten_punch_is_still_a_forgotten_punch_not_an_absence(self):
        """The distinction the whole feature depends on: somebody who scanned once, and somebody
        who never scanned at all, are different failures and are priced differently."""
        self._roster()
        self._punch(self.device, 'D1', when='%s 06:00:00' % self.day)   # check-in only
        self.Punch._cron_build_attendances(employee_ids=self.employee.ids)

        self._evaluate()

        record = self._day()
        self.assertTrue(record.missing_punch)
        self.assertNotEqual(record.state, 'absent')

    def test_someone_with_no_enrolment_is_not_judged_as_absent(self):
        """Nothing here can say whether they came in -- there is no terminal that could have
        recognised them -- so this must not silently claim to know."""
        other = self._employee(name="Absence No Enrolment", badge=False)
        other.department_id = self.branch
        self.Roster.create({
            'employee_id': other.id, 'date': self.day, 'shift_type_id': self.shift.id})

        self.Day._cron_build_days(employee_ids=other.ids)

        record = self.Day.search([('employee_id', '=', other.id), ('date', '=', self.day)])
        self.assertNotEqual(record.state, 'absent')

    def test_a_rostered_month_with_no_enrolment_costs_nothing(self):
        """HR scenario S6: rostered for the month, never put on a terminal, so no scan
        could ever arrive. Every day read as a forgotten punch -- 12.25 days off a 5,200 wage, every
        month. Nothing can be said about them, so nothing is deducted, and the day says why."""
        other = self._employee(name="Absence Never Enrolled", badge=False)
        other.department_id = self.branch
        self.Roster.create([{'employee_id': other.id, 'date': '2026-08-%02d' % day,
                             'shift_type_id': self.shift.id} for day in range(1, 13)])

        self.Day._cron_build_days(employee_ids=other.ids)

        # August only: November's stopped-scanning rule has its own tests.
        days = self.Day.search([('employee_id', '=', other.id), ('date', '<', '2026-09-01')])
        self.assertEqual(len(days), 12)
        self.assertEqual(set(days.mapped('state')), {'review'})
        self.assertFalse(days.filtered('missing_punch'))
        self.assertEqual(sum(days.mapped('deduction_days')), 0.0)
        self.assertIn("terminal", days[0].explanation)

    def test_without_an_enrolment_a_scan_still_on_file_is_still_a_forgotten_punch(self):
        """The enrolment only stands in for evidence nobody could have produced. A scan matched
        while the number was still theirs is evidence, and one scan is still a forgotten punch."""
        self._roster()
        self._punch(self.device, 'D1', when='%s 06:00:00' % self.day)
        self.Punch._cron_build_attendances(employee_ids=self.employee.ids)
        self.employee.enrolment_ids.active = False

        self._evaluate()

        self.assertTrue(self._day().missing_punch)

    def test_a_complete_day_of_work_is_never_marked_absent(self):
        self._roster()
        self._punch(self.device, 'D1', when='%s 06:00:00' % self.day)
        self._punch(self.device, 'D1', when='%s 14:00:00' % self.day)
        self.Punch._cron_build_attendances(employee_ids=self.employee.ids)

        self._evaluate()

        self.assertEqual(self._day().state, 'ok')

    # ------------------------------------------------------------------ the disciplinary share

    def test_an_absent_days_disciplinary_share_is_only_the_half_on_top(self):
        """The day and a half an absence charges is two different things: a day's wage withheld
        for work not performed, and a half-day penalty on top of it. Labour Law 14/2025's cap on
        disciplinary deductions counts only the second one."""
        self._roster()

        self._evaluate()

        record = self._day()
        self.assertEqual(record.deduction_days, 1.5)
        self.assertEqual(record._retail_disciplinary_days(), 0.5)

    def test_a_violation_deductions_disciplinary_share_is_all_of_it(self):
        record = self.Day.create({
            'employee_id': self.employee.id, 'date': self.day,
            'state': 'deduction', 'deduction_days': 0.25})

        self.assertEqual(record._retail_disciplinary_days(), 0.25)

    def test_an_ordinary_days_disciplinary_share_is_nothing(self):
        self._roster()
        self._punch(self.device, 'D1', when='%s 06:00:00' % self.day)
        self._punch(self.device, 'D1', when='%s 14:00:00' % self.day)
        self.Punch._cron_build_attendances(employee_ids=self.employee.ids)

        self._evaluate()

        self.assertEqual(self._day()._retail_disciplinary_days(), 0.0)

    def test_a_rostered_shift_that_has_not_ended_yet_is_not_an_absence(self):
        """The roster is entered a week ahead. A day still to come has no scans because it has not
        happened -- it must produce no record at all, not an absence."""
        from datetime import date, timedelta
        self.day = (date.today() + timedelta(days=3)).isoformat()
        self._roster()

        self._evaluate()

        self.assertFalse(self._day())

    def test_an_absent_day_explains_itself(self):
        self._roster()

        self._evaluate()

        self.assertTrue(self._day().explanation)


@tagged('post_install', '-at_install')
class TestFixedShiftAbsence(AbsenceSetup, RetailAttendanceCase):
    """Administration works one fixed shift that never changes: a working day
    with no scan against it is an absence, with no roster to enter first."""

    def setUp(self):
        super().setUp()
        self.policy.write({'shift_policy': 'fixed', 'fixed_shift_type_id': self.shift.id,
                           'rest_dayofweek': '4'})
        self.env['ir.config_parameter'].sudo().set_param(
            'ar_attendance.fixed_shift_absence_from', '2026-08-01')

    def _build(self, day):
        self.Day._cron_build_days(employee_ids=self.employee.ids, date_from=day, date_to=day)
        return self.Day.search([('employee_id', '=', self.employee.id), ('date', '=', day)])

    def test_a_working_day_with_no_scan_is_absent(self):
        self.assertEqual(self._build('2026-08-05').state, 'absent')

    def test_the_weekly_day_off_is_not(self):
        record = self._build('2026-08-07')          # a Friday
        self.assertNotEqual(record.state, 'absent')

    def test_nothing_before_the_rule_took_effect(self):
        self.env['ir.config_parameter'].sudo().set_param(
            'ar_attendance.fixed_shift_absence_from', '2026-08-10')
        self.assertFalse(self._build('2026-08-05'))

    def test_a_fixed_shift_department_owes_no_weekly_roster(self):
        self.assertNotIn(self.branch,
                         self.branch._retail_weekly_roster(),
                         "a fixed shift has no week to enter")

    def test_the_last_day_of_a_range_keeps_its_attendance(self):
        """A month close, a permission or a mission rebuilds a range of days. The last one was
        read with none of its attendance (the filter stopped at midnight UTC) and frozen as a
        forgotten punch."""
        self._roster()
        self._punch(self.device, 'D1', when='%s 06:00:00' % self.day)
        self._punch(self.device, 'D1', when='%s 14:00:00' % self.day)
        self.Punch._cron_build_attendances(employee_ids=self.employee.ids)

        self.Day._cron_build_days(employee_ids=self.employee.ids,
                                  date_from=self.day, date_to=self.day)

        record = self._day()
        self.assertFalse(record.missing_punch)
        self.assertTrue(record.attendance_ids)
        self.assertEqual(record.deduction_days, 0.0)


@tagged('post_install', '-at_install')
class TestTerminalNotDelivered(AbsenceSetup, RetailAttendanceCase):
    """Maryoutia's terminal lost its connection, its ten rostered people became
    ten absences at a day and a half each, and they had all come in. A day whose terminal has not
    delivered waits for it, with nothing deducted, until the terminal speaks for that day."""
    terminals_deliver = False

    def _colleague_scan(self, when='08:00:00'):
        """Somebody else's scan on the same terminal that day: proof it was recording."""
        return self._punch(self.device, 'NOT-ENROLLED-99', when='%s %s' % (self.day, when))

    def test_a_terminal_never_heard_from_leaves_the_day_waiting(self):
        self._roster()
        self._evaluate()
        record = self._day()
        self.assertEqual(record.state, 'awaiting_device')
        self.assertEqual(record.deduction_days, 0.0)
        self.assertIn("terminal", record.with_context(lang='en_US').explanation)

    def test_a_terminal_that_recorded_nobody_that_day_leaves_it_waiting(self):
        """Heard from since, but nothing from that day at all: it was off, not everybody absent."""
        self._roster()
        self._punch(self.device, 'NOT-ENROLLED-99', when='2026-08-07 08:00:00')
        self.assertTrue(self.device.last_seen)
        self._evaluate()
        self.assertEqual(self._day().state, 'awaiting_device')

    def test_a_terminal_silent_since_before_the_shift_ended_leaves_it_waiting(self):
        """It recorded the morning and then lost its connection: a scan at noon may be on it."""
        self._roster()
        self._colleague_scan()
        self.device.sudo().write({'last_seen': '%s 10:00:00' % self.day})
        self._evaluate()
        self.assertEqual(self._day().state, 'awaiting_device')

    def test_a_check_in_before_the_terminal_went_quiet_is_not_a_forgotten_punch(self):
        """they scanned in, the terminal stopped before the shift ended, and
        their check-out may be on it. Waiting, nothing deducted, judged once it delivers."""
        self._roster()
        self._punch(self.device, 'D1', when='%s 06:00:00' % self.day)
        self.Punch._cron_build_attendances(employee_ids=self.employee.ids)
        self.device.sudo().write({'last_seen': '%s 10:00:00' % self.day})

        self._evaluate()

        record = self._day()
        self.assertEqual(record.state, 'awaiting_device')
        self.assertFalse(record.missing_punch)
        self.assertEqual(record.deduction_days, 0.0)

        self.device.sudo().write({'last_seen': '%s 23:00:00' % self.day})
        self._evaluate()
        self.assertTrue(self._day().missing_punch, "a terminal that delivered settles it")

    def test_a_working_terminal_that_saw_others_makes_it_an_absence(self):
        self._roster()
        self._colleague_scan()
        self._evaluate()
        record = self._day()
        self.assertEqual(record.state, 'absent')
        self.assertEqual(record.deduction_days, 1.5)

    def test_the_terminal_delivering_again_judges_the_waiting_day(self):
        """Nobody's own scan marks the day of a person who never scanned: the terminal's does."""
        self._roster()
        self._evaluate()
        self.assertEqual(self._day().state, 'awaiting_device')

        self._colleague_scan()
        marked = self.env['retail.attendance.rejudge'].search(
            [('employee_id', '=', self.employee.id), ('date', '=', self.day)])
        self.assertTrue(marked, "the waiting day is queued for the next hourly run")

        self._evaluate()
        self.assertEqual(self._day().state, 'absent')
