from psycopg2 import IntegrityError

from odoo.exceptions import ValidationError
from odoo.tests import tagged
from odoo.tools import mute_logger

from odoo.addons.ar_attendance.tests.common import RetailAttendanceCase


@tagged('post_install', '-at_install')
class TestAttendancePunch(RetailAttendanceCase):

    def test_a_punch_finds_its_employee_through_the_terminal_enrolment(self):
        """Matching reads (device, number), not the company-wide badge field."""
        device = self._device()
        employee = self._employee(name="Cashier", badge=False)
        self._enrol(device, 'DEV1001', employee)

        punch = self._punch(device, 'DEV1001')

        self.assertEqual(punch.employee_id, employee)
        self.assertEqual(punch.state, 'matched')

    def test_an_unknown_finger_is_kept_not_dropped(self):
        """Somebody enrolled on the terminal but not in Odoo yet. The punch is evidence that a
        person was at the branch, so losing it would lose the only trace of them."""
        punch = self._punch(self._device(), 'NOTENROLLED')

        self.assertFalse(punch.employee_id)
        self.assertEqual(punch.state, 'unmatched')
        self.assertTrue(punch.exists())

    def test_matching_can_be_retried_once_hr_fills_the_badge_in(self):
        """The normal repair path: the punch arrives first, the employee record catches up.

        Only one terminal is reporting this number, so the pairing is unambiguous and the
        badge is enough to enrol them. With two terminals reporting it the badge would say
        nothing about which of them this person is, and nothing would be created.
        """
        device = self._device()
        punch = self._punch(device, 'LATEBADGE')
        self.assertEqual(punch.state, 'unmatched')

        employee = self._employee(name="Latecomer", badge='LATEBADGE')
        punch.action_resolve_employee()

        self.assertEqual(punch.employee_id, employee)
        self.assertEqual(punch.state, 'matched')

    def test_numbers_are_compared_without_surrounding_space(self):
        device = self._device()
        employee = self._employee(name="Padded", badge=False)
        self._enrol(device, 'PAD7', employee)

        punch = self._punch(device, '  PAD7  ')

        self.assertEqual(punch.employee_id, employee)

    def test_leading_zeros_are_not_the_same_badge(self):
        """'007' and '7' are different enrolments on the terminal and must stay different here.

        The badges are namespaced rather than written as bare '7' and '007'. Badge ids are unique
        across the whole database, and real terminals enrol their staff from 1 upwards, so a bare
        numeric fixture is a collision waiting for the next device to be connected -- which is
        exactly how this test broke the first time real staff were imported.
        """
        device = self._device()
        base = self._unique_badge_prefix()
        seven = self._employee(name="Seven", badge=False)
        double_oh = self._employee(name="Double Oh Seven", badge=False)
        self._enrol(device, f'{base}7', seven)
        self._enrol(device, f'{base}007', double_oh)

        punch = self._punch(device, f'{base}7')

        self.assertEqual(punch.employee_id, seven)

    @mute_logger('odoo.sql_db')
    def test_the_same_scan_cannot_be_recorded_twice(self):
        """A branch that lost its connection replays what the terminal buffered. Without this the
        replay would double every punch of the outage, and pairing would invent shifts."""
        device = self._device()
        self._punch(device, 'REPLAY1', when='2026-08-01 08:00:00')

        with self.assertRaises(IntegrityError):
            self._punch(device, 'REPLAY1', when='2026-08-01 08:00:00')
            self.env.flush_all()

    def test_the_same_person_may_punch_twice_at_different_times(self):
        device = self._device()
        self._punch(device, 'TWICE', when='2026-08-01 08:00:00')
        self._punch(device, 'TWICE', when='2026-08-01 17:00:00')

        self.assertEqual(
            self.env['retail.attendance.punch'].search_count([('device_user_id', '=', 'TWICE')]),
            2,
        )

    def test_two_branches_may_use_the_same_device_user_id(self):
        """The uniqueness is per device, not global: two terminals number their staff from 1."""
        first = self._device(serial_number='BRANCH-A')
        second = self._device(serial_number='BRANCH-B')
        self._punch(first, '1', when='2026-08-01 08:00:00')
        self._punch(second, '1', when='2026-08-01 08:00:00')

        # Scoped to the two terminals this test created. Counting every punch in the database
        # with that device user id passed only while the table was empty -- the first real
        # terminal to be connected enrolled its staff from 1 too, and the count became a hundred.
        self.assertEqual(
            self.env['retail.attendance.punch'].search_count([
                ('device_user_id', '=', '1'),
                ('device_id', 'in', (first + second).ids),
            ]),
            2,
        )

    def test_a_dead_clock_battery_is_refused_loudly(self):
        """Terminals with a flat battery report the year 2000 silently. Those punches would drag
        every date-range report backwards, and nothing on screen would say why."""
        with self.assertRaises(ValidationError):
            self._punch(self._device(), 'FLATBATTERY', when='2001-01-01 08:00:00')

    def test_a_punch_from_the_future_is_refused(self):
        with self.assertRaises(ValidationError):
            self._punch(self._device(), 'TIMETRAVEL', when='2099-01-01 08:00:00')

    def test_the_branch_is_frozen_onto_the_punch(self):
        """Copied at creation, not a related field: moving a terminal to another branch must not rewrite
        where last year's punches happened."""
        first = self._department(name="Origin Branch")
        second = self._department(name="New Branch")
        device = self._device(department=first)
        punch = self._punch(device, 'MOVED')
        self.assertEqual(punch.department_id, first)

        device.department_id = second
        punch.invalidate_recordset()

        self.assertEqual(
            punch.department_id, first,
            "a past punch must keep the branch it actually happened in",
        )

    def test_an_archived_employee_still_matches(self):
        """An employee archived mid-month still has punches for the days they worked."""
        device = self._device()
        employee = self._employee(name="Gone", badge=False)
        self._enrol(device, 'ARCHIVED1', employee)
        employee.active = False

        punch = self._punch(device, 'ARCHIVED1')

        self.assertEqual(punch.employee_id, employee)

    # ------------------------------------------------------------------ the register is reachable

    def test_the_punch_list_can_be_widened_to_everything(self):
        """"Show me everything this person scanned" has to be answerable from the punch screen.

        The list opens filtered to unfinished work, which is what somebody usually came for. But a
        punch that has already become an attendance record is the evidence behind that record, and
        a screen that can only ever show the backlog cannot answer a payroll query. The widening is
        a filter on the same screen rather than a second menu entry, so there is one register and
        one place to look at it.
        """
        arch = self.env.ref('ar_attendance.view_attendance_punch_search').arch
        self.assertIn(
            'name="all_punches"', arch,
            "the punch search view must offer a way back to the whole register",
        )

        action = self.env.ref('ar_attendance.action_attendance_punch')
        self.assertIn(
            'search_default_unprocessed', action.context,
            "the screen should still open on the work that is not finished",
        )

    def test_a_processed_punch_is_hidden_by_default_and_found_by_all(self):
        """The default filter hides it; the All filter brings it back. Both, on one screen."""
        device = self._device()
        employee = self._employee(name="Mona Register", badge=False)
        self._enrol(device, 'REG0001', employee)
        punch = self._punch(device, 'REG0001')
        punch.state = 'processed'

        Punch = self.env['retail.attendance.punch']
        default_domain = [('state', '!=', 'processed')]
        self.assertNotIn(
            punch, Punch.search(default_domain),
            "a punch that has become an attendance record is not outstanding work",
        )
        # The All filter contributes an empty domain, which is what widens the list.
        self.assertIn(
            punch, Punch.search([]),
            "and it must still be findable, or the raw evidence has no screen",
        )
