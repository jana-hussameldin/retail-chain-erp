from datetime import datetime, time, timedelta
from zoneinfo import ZoneInfo

from odoo.tests import new_test_user, tagged

from odoo.addons.ar_attendance.tests.common import RetailAttendanceCase

CAIRO = ZoneInfo('Africa/Cairo')
UTC = ZoneInfo('UTC')


@tagged('post_install', '-at_install')
class TestPunchActivityToday(RetailAttendanceCase):
    """The live "is this person here today" indicator.

    It is read from the raw punch table and must stay independent of hr.attendance, which only
    gains a record once a shift closes. The whole reason this exists is that somebody who scanned
    in this morning and has not left yet has no attendance record and reads as absent.
    """

    def setUp(self):
        super().setUp()
        self.branch = self._department(name="Activity Branch")
        self.device = self._device(department=self.branch, serial_number='ACT0000001')
        self.employee = self._employee(name="Activity Subject", badge=False)
        self._enrol(self.device, 'A1', self.employee)

    def _cairo_today_at(self, hour, minute=0):
        """A UTC datetime for a given wall-clock time in Cairo, today."""
        local = datetime.combine(datetime.now(CAIRO).date(), time(hour, minute), tzinfo=CAIRO)
        return local.astimezone(UTC).replace(tzinfo=None)

    def _refresh(self):
        self.employee.invalidate_recordset()
        return self.employee

    # ------------------------------------------------------------ the basic reading

    def test_an_employee_with_no_punch_today_reads_as_none(self):
        employee = self._refresh()
        self.assertEqual(employee.punch_activity_today, 'none')
        self.assertEqual(employee.punch_count_today, 0)
        self.assertFalse(employee.last_punch_today)

    def test_a_punch_today_shows_immediately(self):
        """Immediately, with no attendance record anywhere -- that is the point."""
        when = self._cairo_today_at(9, 16)
        self._punch(self.device, 'A1', when=when)

        employee = self._refresh()
        # One scan is an odd count, so the last one took them in: the field now separates
        # 'still here' from 'came and went', which is what the kanban badge shows.
        self.assertEqual(employee.punch_activity_today, 'in')
        self.assertEqual(employee.punch_count_today, 1)
        self.assertEqual(employee.last_punch_today, when)
        self.assertEqual(
            self.env['hr.attendance'].search_count([('employee_id', '=', employee.id)]), 0,
            "a single punch produces no attendance, which is exactly why this field exists")

    def test_the_label_shows_the_local_time_not_utc(self):
        """09:16 in Cairo is 06:16 stored. A supervisor reads the wall clock, in the format
        their language sets -- 09:16 AM here, 09:16 ص in Arabic, and 09:16 either way."""
        self._punch(self.device, 'A1', when=self._cairo_today_at(9, 16))

        self.assertIn('09:16', self._refresh().punch_activity_label)

    def test_the_latest_punch_wins(self):
        self._punch(self.device, 'A1', when=self._cairo_today_at(9, 0))
        self._punch(self.device, 'A1', when=self._cairo_today_at(14, 30))

        employee = self._refresh()
        self.assertEqual(employee.punch_count_today, 2)
        self.assertIn('02:30 PM', employee.punch_activity_label)

    def test_the_badge_reads_the_same_for_a_person_as_for_the_superuser(self):
        """The test this file was missing, and the bug it let through for as long as the field
        existed.

        Every other test here reads the field as root. The punches are grouped on a sudo model,
        so the employee records that come back belong to the SUDO environment; writing the computed
        value onto one of those fills a cache the reader never looks at, and the record in the
        reader's own environment keeps the "no punch today" set at the top of the compute. Root and
        the sudo environment happen to be the same one, so it was correct for exactly the person
        who never looks at the employee board, and wrong for all nine branches.
        """
        self._punch(self.device, 'A1', when=self._cairo_today_at(9, 16))
        reader = self._user_in('hr.group_hr_user', 'punch_badge_reader')

        as_person = self.employee.with_user(reader)
        as_person.invalidate_recordset()

        self.assertEqual(as_person.punch_activity_today, 'in',
                         "the badge must not depend on who is reading it")
        self.assertIn('09:16', as_person.punch_activity_label)
        self.assertEqual(as_person.punch_count_today, 1)

    # ------------------------------------------------------------ the shift on the record

    def test_the_employee_record_says_which_shift_is_expected_today(self):
        """Asked in the same breath as "is he here", and it used to live two menus away."""
        shift = self.env['retail.shift.type'].create({
            'name': 'Record 14-22', 'code': 'RECTEST_%s' % self.employee.id,
            'shift_family': 'fixed', 'hour_from': 14.0, 'hour_to': 22.0,
            'effective_date': '2024-01-01',
        })
        self.env['retail.shift.roster'].create({
            'employee_id': self.employee.id,
            'date': datetime.now(CAIRO).date(),
            'shift_type_id': shift.id,
        })

        label = self._refresh().shift_today_label
        self.assertIn('02:00 PM-10:00 PM', label)
        self.assertIn('roster', label, "where the shift came from is part of the answer")

    def test_an_employee_with_no_branch_policy_is_told_so_rather_than_given_a_shift(self):
        """The same refusal the lateness engine makes: a shift nobody assigned is not a shift,
        and the reason it is missing is part of the answer -- an unconfigured branch and an
        unrostered day are two different jobs for two different people."""
        self.assertEqual(self._refresh().shift_today_label,
                         "The branch has no attendance policy yet")

    # ------------------------------------------------- what "no punch today" actually means

    def test_the_label_names_the_shift_the_person_is_measured_against(self):
        """"Present" on its own does not say present for what.

        A supervisor reading the board is checking people against the shift they were given, so
        the badge carries it. It is resolved only for the people who actually scanned, which is
        why the board stays one query plus a handful.
        """
        shift = self.env['retail.shift.type'].create({
            'name': 'Activity 09-17', 'code': 'ACTTEST_%s' % self.employee.id,
            'shift_family': 'fixed', 'hour_from': 9.0, 'hour_to': 17.0,
            'effective_date': '2024-01-01',
        })
        self.env['retail.shift.roster'].create({
            'employee_id': self.employee.id,
            'date': datetime.now(CAIRO).date(),
            'shift_type_id': shift.id,
        })
        self._punch(self.device, 'A1', when=self._cairo_today_at(9, 16))

        label = self._refresh().punch_activity_label
        self.assertIn('09:16', label)
        self.assertIn('09:00 AM-05:00 PM', label,
                      "the badge has to say which shift is being read")

    def test_an_employee_on_no_terminal_says_so_instead_of_reading_as_absent(self):
        """A person nobody enrolled cannot produce a punch under any circumstances.

        Their card would say "no punch today" every day forever, and it would look exactly like
        somebody who did not turn up. It is a setup task, not an absence, and the only way it ever
        gets done is if the card says which one it is.
        """
        stranger = self._employee(name="Never Enrolled", badge=False)

        self.assertEqual(stranger.punch_activity_today, 'none')
        self.assertIn('Not linked', stranger.punch_activity_label)

    def test_an_employee_who_is_not_meant_to_have_a_fingerprint_is_not_nagged(self):
        """"Not linked to any terminal" is a to-do, and for these people it is already done.

        The operations manager spends the day between branches and the sheet says so. Asking every
        morning for a link nobody intends to make is how a board teaches people to ignore it.
        """
        excused = self._employee(name="No Finger Expected", badge=False,
                                 no_fingerprint_expected=True)

        self.assertEqual(excused.punch_activity_today, 'none')
        self.assertEqual(excused.punch_activity_label, "No fingerprint (by decision)")

    def test_no_fingerprint_expected_is_hrs_and_the_branch_board_still_reads_it(self):
        """With no groups and no hr.employee.public twin, the field was asked for by screens that
        read employees as somebody outside HR -- Time Off's overview -- and raised. The full
        overview is a web client screen and is not driven from here; the field's own access is."""
        branch = self._department(name="No Finger Branch")
        excused = self._employee(name="No Finger Board", badge=False,
                                 no_fingerprint_expected=True, department_id=branch.id)
        manager = self._employee(name="No Finger Manager", badge=False, department_id=branch.id)
        branch.manager_id = manager
        manager.user_id = self._user_in('ar_hr.group_team_leader', 'nofinger.bm')
        plain = self._user_in('base.group_user', 'nofinger.plain')

        Employee = self.env['hr.employee']
        self.assertFalse(Employee.with_user(plain)._has_field_access(
            Employee._fields['no_fingerprint_expected'], 'read'))
        self.assertEqual(excused.with_user(manager.user_id).punch_activity_label,
                         "No fingerprint (by decision)")

    def test_a_silent_terminal_is_not_reported_as_an_absent_employee(self):
        """The branch agent stopping and the branch staying home look identical on a card.

        Only one of them is the employee's doing, and marking a working day against somebody
        because a PC in a branch was switched off is the failure this sentence exists to prevent.
        """
        self.device.last_seen = self._cairo_today_at(0, 30) - timedelta(hours=2)

        employee = self._refresh()
        self.assertEqual(employee.punch_activity_today, 'none')
        self.assertIn('Nothing received', employee.punch_activity_label)

    def test_a_reporting_terminal_and_no_punch_is_a_plain_absence(self):
        """The terminal spoke today and said nothing about this person. That is the real case."""
        self.device.last_seen = self._cairo_today_at(8, 0)

        employee = self._refresh()
        self.assertEqual(employee.punch_activity_today, 'none')
        self.assertEqual(employee.punch_activity_label, "No punch today")

    # ------------------------------------------------------------ the day boundary

    def test_yesterdays_punch_does_not_count_as_today(self):
        yesterday_evening = self._cairo_today_at(0, 30) - timedelta(hours=1)   # 23:30 yesterday
        self._punch(self.device, 'A1', when=yesterday_evening)

        self.assertEqual(self._refresh().punch_activity_today, 'none')

    def test_a_punch_just_after_local_midnight_counts_as_today(self):
        """The boundary is midnight in Cairo, not on the server. Using the server's midnight would
        cut the day in the wrong place for every branch."""
        self._punch(self.device, 'A1', when=self._cairo_today_at(0, 30))

        # One scan is an odd count, so the last one took them in: the field now separates
        # 'still here' from 'came and went', which is what the kanban badge shows.
        self.assertEqual(self._refresh().punch_activity_today, 'in')

    # ------------------------------------------------------------ what must not count

    def test_a_quarantined_punch_does_not_make_somebody_present(self):
        """A punch with an impossible clock is evidence of a fault, not evidence of a person."""
        punch = self._punch(self.device, 'A1', when=self._cairo_today_at(10, 0))
        punch.write({'state': 'error', 'error_message': "clock fault"})

        self.assertEqual(self._refresh().punch_activity_today, 'none')

    def test_somebody_elses_punch_does_not_count(self):
        other = self._employee(name="Someone Else Entirely", badge=False)
        self._enrol(self.device, 'A2', other)
        self._punch(self.device, 'A2', when=self._cairo_today_at(9, 0))

        self.assertEqual(self._refresh().punch_activity_today, 'none')

    # ------------------------------------------------------------ independence from attendance

    def test_it_does_not_read_hr_attendance_at_all(self):
        """An attendance record with no punch behind it -- the systray button makes these -- must
        not show up here. This indicator answers for the terminals only."""
        self.env['hr.attendance'].create({
            'employee_id': self.employee.id,
            'check_in': self._cairo_today_at(9, 0),
            'check_out': self._cairo_today_at(17, 0),
        })

        self.assertEqual(self._refresh().punch_activity_today, 'none')

    # ------------------------------------------------------------ the filters

    def test_the_board_can_be_filtered_to_who_has_punched(self):
        self._punch(self.device, 'A1', when=self._cairo_today_at(9, 0))
        absent = self._employee(name="Not In Today", badge=False)

        seen = self.env['hr.employee'].search([('punch_activity_today', 'in', ('seen', 'in'))])
        self.assertIn(self.employee, seen)
        self.assertNotIn(absent, seen)

    def test_the_board_can_be_filtered_to_who_has_not(self):
        self._punch(self.device, 'A1', when=self._cairo_today_at(9, 0))
        absent = self._employee(name="Also Not In Today", badge=False)

        none = self.env['hr.employee'].search([('punch_activity_today', '=', 'none')])
        self.assertIn(absent, none)
        self.assertNotIn(self.employee, none)

    def test_the_two_filters_do_not_overlap(self):
        self._punch(self.device, 'A1', when=self._cairo_today_at(9, 0))
        Employee = self.env['hr.employee']
        seen = Employee.search([('punch_activity_today', 'in', ('seen', 'in'))])
        none = Employee.search([('punch_activity_today', '=', 'none')])

        self.assertFalse(seen & none, "an employee cannot be both")
        self.assertEqual(len(seen | none), Employee.search_count([]),
                         "and everybody must be in exactly one of them")


@tagged('post_install', '-at_install')
class TestPunchActivityLateAndOut(RetailAttendanceCase):
    """At what time each one scanned, late by how much, and when they left,
    on the card senior management reads as well as HR."""

    def setUp(self):
        super().setUp()
        self.branch = self._department(name="Late Card Branch")
        self.device = self._device(department=self.branch, serial_number='LATECARD01')
        shift = self.env['retail.shift.type'].create({
            'name': 'Card 00-09', 'code': 'CARDLATE', 'shift_family': 'fixed',
            'hour_from': 0.0, 'hour_to': 9.0, 'effective_date': '2024-01-01'})
        self.env['retail.branch.policy'].search(
            [('department_id', '=', self.branch.id)]).unlink()
        self.env['retail.branch.policy'].create({
            'department_id': self.branch.id, 'shift_policy': 'fixed', 'grace_minutes': 10,
            'fixed_shift_type_id': shift.id, 'rest_dayofweek': False})
        self.employee = self._employee(name="Late Card Subject", badge=False,
                                       department_id=self.branch.id)
        self._enrol(self.device, 'L1', self.employee)

    def _at(self, minutes_after_midnight):
        local = datetime.combine(datetime.now(CAIRO).date(), time.min, tzinfo=CAIRO) + timedelta(
            minutes=minutes_after_midnight)
        return local.astimezone(UTC).replace(tzinfo=None)

    def _read(self):
        self.employee.invalidate_recordset()
        return self.employee

    def test_a_scan_past_the_grace_is_late_by_its_minutes(self):
        self._punch(self.device, 'L1', when=self._at(24))
        employee = self._read()
        self.assertEqual(employee.punch_late_minutes_today, 24)
        self.assertIn('24', employee.punch_activity_label)

    def test_within_the_grace_is_on_time(self):
        self._punch(self.device, 'L1', when=self._at(10))
        self.assertEqual(self._read().punch_late_minutes_today, 0)

    def test_after_leaving_the_card_says_both_times(self):
        self._punch(self.device, 'L1', when=self._at(5))
        self._punch(self.device, 'L1', when=self._at(9))
        employee = self._read()
        self.assertEqual(employee.punch_activity_today, 'seen')
        self.assertIn('12:05 AM', employee.punch_activity_label)
        self.assertIn('12:09 AM', employee.punch_activity_label)

    def test_senior_management_sees_the_badge_on_the_card(self):
        for groups in ('base.group_user,ar_hr.group_ceo', 'base.group_user,ar_hr.group_executive_viewer'):
            user = new_test_user(self.env, login='rc_card_%s' % groups[-6:], groups=groups)
            arch = self.env['hr.employee'].with_user(user).get_views([(False, 'kanban')])[
                'views']['kanban']['arch']
            self.assertIn('o_retail_punch_activity', arch, groups)
            self.assertIn('o_rc_people_month', arch, groups)

    def test_senior_management_reads_the_card_without_an_access_error(self):
        self._punch(self.device, 'L1', when=self._at(24))
        for groups in ('base.group_user,ar_hr.group_ceo', 'base.group_user,ar_hr.group_executive_viewer'):
            user = new_test_user(self.env, login='rc_card_read_%s' % groups[-6:], groups=groups)
            employee = self.employee.with_user(user)
            employee.invalidate_recordset()
            values = employee.read(['punch_activity_today', 'punch_activity_label',
                                    'punch_late_minutes_today', 'retail_month_absent_days',
                                    'retail_month_late_minutes',
                                    'retail_permission_left_minutes'])[0]
            self.assertEqual(values['punch_late_minutes_today'], 24, groups)
