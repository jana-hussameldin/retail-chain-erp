"""The kanban circle answers from the scans, because it could never answer from an attendance.

The pairing only ever writes CLOSED attendances -- Odoo allows one open record per employee and
one of those blocks that person's next import outright -- so attendance_state was 'checked_out'
for a branch full of people who had scanned in that morning.
"""
from datetime import datetime, time, timedelta

import pytz

from odoo.tests import tagged

from .common import RetailAttendanceCase


@tagged('post_install', '-at_install')
class TestPresenceFromScans(RetailAttendanceCase):

    def setUp(self):
        super().setUp()
        self.branch = self._department("Presence Branch", branch_code='ZP')
        self.device = self._device(self.branch)
        self.person = self._employee("Present Person", department_id=self.branch.id)
        self._enrol(self.device, '3', self.person)
        self.zone = pytz.timezone('Africa/Cairo')

    def _today_at(self, hour, minute=0):
        """A local time today, stored as the naive UTC the model keeps."""
        local = self.zone.localize(
            datetime.combine(datetime.now(self.zone).date(), time(hour, minute)))
        return local.astimezone(pytz.utc).replace(tzinfo=None)

    def test_nobody_who_has_not_scanned_is_shown_as_present(self):
        self.assertNotEqual(self.person.hr_presence_state, 'present')

    def test_one_scan_today_shows_the_person_as_present(self):
        self._punch(self.device, '3', when=self._today_at(9))
        self.person.invalidate_recordset(['hr_presence_state'])
        self.assertEqual(self.person.hr_presence_state, 'present',
                         "arrived and not seen leaving is what the evidence says")

    def test_a_second_scan_takes_them_back_out(self):
        self._punch(self.device, '3', when=self._today_at(9))
        self._punch(self.device, '3', when=self._today_at(17))
        self.person.invalidate_recordset(['hr_presence_state'])
        self.assertNotEqual(self.person.hr_presence_state, 'present')

    def test_a_third_scan_puts_them_back_in(self):
        for hour in (9, 13, 14):
            self._punch(self.device, '3', when=self._today_at(hour))
        self.person.invalidate_recordset(['hr_presence_state'])
        self.assertEqual(self.person.hr_presence_state, 'present')

    def test_yesterdays_scan_does_not_make_somebody_present_today(self):
        yesterday = self._today_at(9) - timedelta(days=1)
        self._punch(self.device, '3', when=yesterday)
        self.person.invalidate_recordset(['hr_presence_state'])
        self.assertNotEqual(self.person.hr_presence_state, 'present')

    def test_a_dead_terminal_clock_does_not_put_anybody_in_the_building(self):
        self._punch(self.device, '3', when=self._today_at(9), state='error')
        self.person.invalidate_recordset(['hr_presence_state'])
        self.assertNotEqual(self.person.hr_presence_state, 'present',
                            "a quarantined scan is a broken battery, not an arrival")

    def test_the_attendance_machinery_is_left_exactly_as_odoo_computes_it(self):
        self._punch(self.device, '3', when=self._today_at(9))
        self.person.invalidate_recordset(['hr_presence_state', 'attendance_state'])
        self.assertEqual(self.person.hr_presence_state, 'present')
        self.assertEqual(
            self.person.attendance_state, 'checked_out',
            "telling the check in/out machinery somebody is in, with no open record to close, "
            "produces a check-out against nothing")
