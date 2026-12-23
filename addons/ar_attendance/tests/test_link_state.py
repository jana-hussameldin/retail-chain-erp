"""The traffic-light state of a terminal: connected, quiet, or stopped."""
from datetime import datetime, timedelta

from odoo import fields
from odoo.tests import tagged

from odoo.addons.ar_attendance.tests.common import RetailAttendanceCase

NOW = datetime(2026, 9, 21, 12, 0, 0)


@tagged('post_install', '-at_install')
class TestLinkState(RetailAttendanceCase):

    def setUp(self):
        super().setUp()
        self.Device = self.env['retail.biometric.device']
        self.branch = self._department("Link State Branch")

    def _state(self, ago):
        """The state for a terminal last heard from `ago` before a fixed NOW."""
        return self.Device._link_state_at(NOW - ago if ago is not None else False, NOW)

    # ------------------------------------------------------------------ the two cut-offs

    def test_the_first_cut_off_is_one_hour_and_it_belongs_to_green(self):
        self.assertEqual(self._state(timedelta(minutes=59)), 'fresh')
        self.assertEqual(self._state(timedelta(hours=1)), 'fresh',
                         "exactly one hour is still 'within the hour'")
        self.assertEqual(self._state(timedelta(hours=1, seconds=1)), 'stale')

    def test_the_second_cut_off_is_a_day_and_it_belongs_to_amber(self):
        self.assertEqual(self._state(timedelta(hours=23, minutes=59)), 'stale')
        self.assertEqual(self._state(timedelta(hours=24)), 'stale',
                         "exactly a day is still 'between an hour and a day'")
        self.assertEqual(self._state(timedelta(hours=24, seconds=1)), 'silent')

    def test_a_terminal_that_never_reported_is_stopped(self):
        self.assertEqual(self._state(None), 'silent')

    def test_a_clock_ahead_of_ours_reads_as_connected_not_as_an_error(self):
        """A terminal stamped a few seconds in the future is one that just delivered."""
        self.assertEqual(self.Device._link_state_at(NOW + timedelta(seconds=30), NOW), 'fresh')

    # ------------------------------------------------------------------ on a real record

    def _terminal(self, serial, last_seen):
        return self._device(department=self.branch, serial_number=serial, last_seen=last_seen)

    def test_the_field_follows_last_seen_on_the_record(self):
        device = self._terminal('GHLINK001', fields.Datetime.now() - timedelta(minutes=10))
        self.assertEqual(device.link_state, 'fresh')

        device.sudo().last_seen = fields.Datetime.now() - timedelta(hours=5)
        self.assertEqual(device.link_state, 'stale')

        device.sudo().last_seen = fields.Datetime.now() - timedelta(days=3)
        self.assertEqual(device.link_state, 'silent')

    def test_a_new_delivery_turns_a_stopped_terminal_connected_again(self):
        device = self._terminal('GHLINK002', fields.Datetime.now() - timedelta(days=3))
        self.assertEqual(device.link_state, 'silent')

        device._update_last_seen('10.0.0.9')

        self.assertEqual(device.link_state, 'fresh')

    # ------------------------------------------------------------------ several terminals

    def test_a_group_is_spoken_for_by_its_quietest_terminal(self):
        live = self._terminal('GHLINK003', NOW - timedelta(minutes=5))
        quiet = self._terminal('GHLINK004', NOW - timedelta(hours=30))
        middling = self._terminal('GHLINK005', NOW - timedelta(hours=3))

        self.assertEqual((live | quiet | middling)._stalest(), quiet,
                         "a working door hid a dead one")

    def test_a_terminal_that_never_reported_is_quieter_than_any_that_did(self):
        old = self._terminal('GHLINK006', NOW - timedelta(days=90))
        never = self._terminal('GHLINK007', False)

        self.assertEqual((old | never)._stalest(), never)
