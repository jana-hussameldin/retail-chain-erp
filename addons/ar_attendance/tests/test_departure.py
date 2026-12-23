"""Joining and leaving, as the attendance engine sees them.

A roster is entered for the week or the month, not for the days somebody happens to be employed,
and a departure is usually recorded after the person has stopped coming. Both used to turn days
outside the employment into absences of a day and a half: the day before a contract started, and
every rostered day after a departure -- a leaver's last payslip went negative.
"""
from datetime import date, timedelta

from freezegun import freeze_time

from odoo.exceptions import UserError
from odoo.tests import tagged

from .common import RetailAttendanceCase


@tagged('post_install', '-at_install')
class TestDeparture(RetailAttendanceCase):

    def setUp(self):
        super().setUp()
        self.branch = self._department(name="Departure Branch")
        self.device = self._device(department=self.branch, serial_number='DEPART0001')
        self.shift = self.env['retail.shift.type'].create({
            'name': 'Departure 09-17', 'code': 'DEPART_%s' % self.branch.id,
            'shift_family': 'fixed', 'hour_from': 9.0, 'hour_to': 17.0,
            'effective_date': '2024-01-01'})
        self.env['retail.branch.policy'].search(
            [('department_id', '=', self.branch.id)]).unlink()
        self.env['retail.branch.policy'].create({
            'department_id': self.branch.id, 'shift_policy': 'roster', 'rest_dayofweek': '4'})
        self.Day = self.env['retail.attendance.day']
        self.Roster = self.env['retail.shift.roster']
        self.Punch = self.env['retail.attendance.punch']
        self.reason = self.env.ref('hr.departure_resigned')
        self.person = self._person("Departure Leaver", 'L1')

    def _person(self, name, number, start=date(2024, 1, 1)):
        employee = self._employee(name=name, badge=False, department_id=self.branch.id)
        employee.version_id.sudo().write({'contract_date_start': start})
        self._enrol(self.device, number, employee)
        return employee

    def _roster(self, employee, first, last):
        day, values = first, []
        while day <= last:
            values.append({'employee_id': employee.id, 'date': day,
                           'shift_type_id': self.shift.id})
            day += timedelta(days=1)
        return self.Roster.with_context(retail_defer_pairing=True).create(values)

    def _days(self, employee, first=date(2000, 1, 1), last=date(2100, 1, 1)):
        return self.Day.search([('employee_id', '=', employee.id),
                                ('date', '>=', first), ('date', '<=', last)])

    def _leave_through_the_departures_screen(self, employee, last_day):
        self.env['retail.departure'].create({'line_ids': [(0, 0, {
            'employee_id': employee.id, 'departure_date': last_day,
            'reason_id': self.reason.id})]}).action_confirm()

    # ------------------------------------------------------------------ joining

    def test_a_day_rostered_before_the_contract_starts_is_not_an_absence(self):
        """HR scenario S3b: rostered for the whole week, contract from the Sunday."""
        joiner = self._person("Departure Joiner", 'J1', start=date(2026, 8, 23))
        # Enrolled before the first day, as a joiner is: a day before the first enrolment is
        # not judged an absence for a new hire (test_absence, the trial October close).
        self.env.cr.execute("UPDATE retail_device_enrolment SET create_date = '2026-08-20' "
                            "WHERE employee_id = %s", (joiner.id,))
        joiner.invalidate_recordset()
        self.env['retail.device.enrolment'].invalidate_model(['create_date'])
        self._roster(joiner, date(2026, 8, 22), date(2026, 8, 24))

        self.Day._cron_build_days(employee_ids=joiner.ids)

        self.assertFalse(self._days(joiner, last=date(2026, 8, 22)))
        self.assertEqual(self._days(joiner, first=date(2026, 8, 23)).mapped('state'),
                         ['absent', 'absent'], "inside the contract the rule still holds")

    # ------------------------------------------------------------------ leaving

    def test_the_departures_screen_leaves_no_absence_after_the_last_day(self):
        """HR scenario S3c: rostered to the 20th, last day the 5th, the departure recorded after
        the days were already judged."""
        self._roster(self.person, date(2026, 9, 1), date(2026, 9, 20))
        self.Day._cron_build_days(employee_ids=self.person.ids)
        self.assertTrue(self._days(self.person, first=date(2026, 9, 6)))

        self._leave_through_the_departures_screen(self.person, date(2026, 9, 5))

        self.assertFalse(self._days(self.person, first=date(2026, 9, 6)),
                         "days after the last one are still being charged")
        self.assertFalse(self.Roster.search([('employee_id', '=', self.person.id),
                                             ('date', '>', '2026-09-05')]))
        self.assertEqual(self._days(self.person, first=date(2026, 9, 5),
                                    last=date(2026, 9, 5)).state, 'absent',
                         "the days up to and including the last one are untouched")
        self.Day._cron_build_days(employee_ids=self.person.ids)
        self.assertFalse(self._days(self.person, first=date(2026, 9, 6)),
                         "a later rebuild brings them back")

    def test_the_archive_button_does_the_same(self):
        """Odoo's own archive button opens the same wizard the Departures screen runs."""
        self._roster(self.person, date(2026, 9, 1), date(2026, 9, 10))
        self.Day._cron_build_days(employee_ids=self.person.ids)

        self.env['hr.departure.wizard'].with_context(
            active_ids=self.person.ids, employee_termination=True).create({
                'employee_ids': [(6, 0, self.person.ids)], 'departure_reason_id': self.reason.id,
                'departure_date': date(2026, 9, 5)}).action_register_departure()

        self.assertFalse(self.person.active)
        self.assertFalse(self._days(self.person, first=date(2026, 9, 6)))

    def test_a_leaver_gives_their_terminal_number_back(self):
        """A number reassigned on the terminal kept feeding the archived person: punches,
        attendance and deductions nobody could see in the employee list."""
        self._leave_through_the_departures_screen(self.person, date(2026, 9, 5))

        self.assertFalse(self.person.with_context(active_test=False).enrolment_ids.filtered(
            'active'))
        scan = self._punch(self.device, 'L1', when='2026-09-21 06:00:00')
        self.assertEqual(scan.state, 'unmatched')
        self.assertFalse(scan.employee_id)

    def test_the_number_given_back_passes_to_the_next_person(self):
        self._leave_through_the_departures_screen(self.person, date(2026, 9, 5))
        newcomer = self._employee(name="Departure Newcomer", badge=False,
                                  department_id=self.branch.id)
        scan = self._punch(self.device, 'L1', when='2026-09-21 06:00:00')

        self.env['retail.punch.link.wizard'].with_context(
            active_ids=scan.ids, active_model=scan._name).create({
                'employee_id': newcomer.id}).action_link()

        self.assertEqual(scan.employee_id, newcomer)
        self.assertEqual(newcomer.enrolment_ids.device_user_id, 'L1')

    def test_a_departure_dated_ahead_keeps_the_number_until_the_day_has_passed(self):
        """Until the last day the person still scans in and out; archiving their number then
        would turn those days into absences. The nightly run gives it back afterwards."""
        last = date.today() + timedelta(days=3)
        self.env['hr.departure.wizard'].create({
            'employee_ids': [(6, 0, self.person.ids)], 'departure_reason_id': self.reason.id,
            'departure_date': last}).action_register_departure()
        self.assertTrue(self.person.enrolment_ids.filtered('active'))

        with freeze_time(last + timedelta(days=1)):
            self.env['hr.employee']._retail_archive_departed_enrolments()

        self.assertFalse(self.person.enrolment_ids.filtered('active'))

    # ------------------------------------------------------------------ a cleared resignation

    def test_a_cleared_resignation_ends_the_contract_and_archives(self):
        """HR scenario S3d/S23: the clearance only wrote the departure date, so the contract stayed
        open, the person stayed active, the last payslip paid the whole month and the next month
        paid another one."""
        self._roster(self.person, date(2026, 8, 21), date(2026, 9, 20))
        resignation = self.env['retail.resignation'].create({
            'employee_id': self.person.id, 'submitted_on': date(2026, 8, 21),
            'last_working_day': date(2026, 9, 5), 'reason': "Moving city"})
        hr_manager = self._user_in('hr.group_hr_manager', 'rc_departure_hrm')
        resignation.with_user(hr_manager).action_submit()
        resignation.with_user(hr_manager).action_accept()

        resignation.with_user(hr_manager).action_clear()

        employee = self.person.sudo()
        self.assertFalse(employee.active)
        self.assertEqual(employee.departure_date, date(2026, 9, 5))
        self.assertEqual(employee.version_id.contract_date_end, date(2026, 9, 5))
        self.assertEqual(employee.departure_reason_id, self.reason)
        self.assertIn("Moving city", employee.departure_description)
        self.assertFalse(self.Roster.search([('employee_id', '=', self.person.id),
                                             ('date', '>', '2026-09-05')]))
        self.assertFalse(employee.enrolment_ids.filtered('active'))

    # ------------------------------------------------------------------ coming back
    # A return falls in a later pay cycle than the departure (cycles run from the 21st to the
    # 20th): left on 19 or 20 November, back on 3 December.

    def _leave_on(self, day):
        self.env['hr.departure.wizard'].with_context(
            active_ids=self.person.ids, employee_termination=True).create({
                'employee_ids': [(6, 0, self.person.ids)], 'departure_reason_id': self.reason.id,
                'departure_date': day, 'set_date_end': True,
            }).action_register_departure()

    def _come_back(self, day=date(2026, 12, 3), hr=None):
        request = self.env['retail.employee.return'].create(
            {'employee_id': self.person.id, 'return_date': day})
        request.with_user(hr or self.env.user).action_hr_approve()
        self.assertTrue(self.person.active)
        return request

    def _rebuild(self, date_from=date(2026, 11, 1)):
        with freeze_time('2026-12-08'):
            self.device.sudo().last_seen = '2026-12-08 06:00:00'
            self.Day._cron_build_days(employee_ids=self.person.ids, date_from=date_from)

    def _snapshot(self, last):
        return [(day.date, day.state, day.deduction_days, day.hr_decision, day.active)
                for day in self.Day.with_context(active_test=False).search(
                    [('employee_id', '=', self.person.id), ('date', '<=', last)], order='date')]

    def test_no_absence_between_leaving_and_coming_back(self):
        """HR's change list, item 10 (test 9): somebody taken back through an approved return is
        not absent for the time they were gone, however long nobody scanned. The employment runs
        from the hire date, so without the return every day away was a stopped-scanning
        absence."""
        self.person.sudo().hire_date = date(2024, 1, 1)
        # Days are filled in from the first day judged anywhere.
        other = self._person("Departure Colleague", 'C1')
        self.Day.create({'employee_id': other.id, 'date': date(2026, 11, 1), 'state': 'absent'})
        self._leave_on(date(2026, 11, 20))
        self._come_back()

        self._rebuild(date_from=date(2026, 11, 21))

        self.assertFalse(self._days(self.person, first=date(2026, 11, 21),
                                    last=date(2026, 12, 2)),
                         "the days away are nobody's absence")

    def test_a_decision_before_the_return_survives_the_rebuild(self):
        """The days of the first employment in a month still open keep what they were judged
        and what HR decided: the return takes nothing back."""
        self.person.sudo().hire_date = date(2024, 1, 1)
        self._roster(self.person, date(2026, 11, 16), date(2026, 11, 18))
        with freeze_time('2026-11-19'):
            self.Day._cron_build_days(employee_ids=self.person.ids)
        decided = self._days(self.person, first=date(2026, 11, 17), last=date(2026, 11, 17))
        self.assertEqual(decided.state, 'absent')
        hr = self._user_in('hr.group_hr_user', 'rc_departure_return_hr')
        decided.with_user(hr)._retail_set_hr_decision('present', "Worked at another branch")
        self._leave_on(date(2026, 11, 19))
        before = self._snapshot(date(2026, 11, 19))
        self.assertIn((date(2026, 11, 17), 'ok', 0.0, 'present', True), before)

        self._come_back()
        self._rebuild()

        self.assertEqual(self._snapshot(date(2026, 11, 19)), before)

    def test_a_corrected_leaving_date_judges_the_days_again(self):
        """HR moves the last day back through the correction: the rostered days after it are no
        longer absences of somebody employed."""
        self.person.sudo().hire_date = date(2024, 1, 1)
        self._roster(self.person, date(2026, 11, 16), date(2026, 11, 18))
        self._leave_on(date(2026, 11, 18))
        with freeze_time('2026-11-25'):
            self.Day._cron_build_days(employee_ids=self.person.ids, date_from=date(2026, 11, 16))
        self.assertEqual(len(self._days(self.person, first=date(2026, 11, 17),
                                        last=date(2026, 11, 18))), 2)
        hr = self._user_in('hr.group_hr_user', 'rc_departure_correct_hr')

        with freeze_time('2026-11-25'):
            self.env['retail.leaving.date.correct'].with_user(hr).create({
                'employee_id': self.person.id, 'new_date': date(2026, 11, 16),
                'reason': "Last seen on the 16th"}).action_apply()

        self.assertEqual(self.person.departure_date, date(2026, 11, 16))
        self.assertFalse(self._days(self.person, first=date(2026, 11, 17)),
                         "the days after the corrected date were judged again")
        self.assertFalse(self.Roster.search([('employee_id', '=', self.person.id),
                                             ('date', '>', date(2026, 11, 16))]))

    def test_the_terminal_number_comes_back_with_them(self):
        self._leave_on(date(2026, 11, 20))
        self.assertFalse(self.person.enrolment_ids.filtered('active'))

        self._come_back()

        self.assertEqual(self.person.enrolment_ids.filtered('active').device_user_id, 'L1')

    def _give_number_away(self, number, name="Departure Taker"):
        """A number is one person on its terminal: HR hands the leaver's row to a newcomer."""
        newcomer = self._employee(name=name, badge=False, department_id=self.branch.id)
        self.env['retail.device.enrolment'].with_context(active_test=False).search([
            ('device_id', '=', self.device.id), ('device_user_id', '=', number),
        ]).write({'employee_id': newcomer.id, 'active': True})
        return newcomer

    def test_a_number_given_to_somebody_since_is_left_to_hr(self):
        self._punch(self.device, 'L1', when='2026-11-10 07:00:00')
        self.Punch._cron_build_attendances(employee_ids=self.person.ids)
        self._leave_on(date(2026, 11, 20))
        newcomer = self._give_number_away('L1')
        hr = self._user_in('hr.group_hr_user', 'rc_departure_reenrol_hr')

        self._come_back(hr=hr)

        self.assertFalse(self.person.enrolment_ids.filtered('active'))
        self.assertEqual(newcomer.enrolment_ids.device_user_id, 'L1', "the newcomer keeps it")
        self.assertFalse(newcomer.activity_ids)
        todo = self.person.activity_ids.filtered(lambda a: a.user_id == hr)
        self.assertEqual(len(todo), 1)
        self.assertIn(self.device.name, todo.summary)

    def test_a_returner_back_on_the_terminal_is_not_absent(self):
        self._leave_on(date(2026, 11, 20))
        self._come_back()
        self._roster(self.person, date(2026, 12, 4), date(2026, 12, 4))
        self._punch(self.device, 'L1', when='2026-12-04 07:00:00')
        self._punch(self.device, 'L1', when='2026-12-04 15:00:00')

        with freeze_time('2026-12-08'):
            self.Punch._cron_build_attendances(employee_ids=self.person.ids)
        self._rebuild(date_from=date(2026, 12, 4))

        day = self._days(self.person, first=date(2026, 12, 4), last=date(2026, 12, 4))
        self.assertEqual(len(day), 1)
        self.assertNotEqual(day.state, 'absent')
        self.assertFalse(day.deduction_days)

    # ------------------------------------------------------------------ the screen

    def test_a_line_still_waiting_for_its_reason_does_not_stop_the_suggestion(self):
        """opened from an employee's file the line has no reason yet, and the
        suggestion button failed on saving it with Odoo's "required field" error."""
        quiet = self._person("Departure Quiet", 'Q1')
        self._punch(self.device, 'Q1', when='2026-09-01 07:00:00')
        departure = self.env['retail.departure'].create({'line_ids': [(0, 0, {
            'employee_id': self.person.id})]})

        with freeze_time('2026-10-18'):
            departure.action_suggest_absent()

        self.assertIn(quiet, departure.line_ids.employee_id)
        with self.assertRaises(UserError):
            departure.action_confirm()
        self.assertTrue(self.person.active, "nothing is archived without a reason")
