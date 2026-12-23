"""A terminal whose clock is off is found within the hour: Egypt leaves
summer time, and a terminal that does not follow records every scan an hour off."""
from datetime import timedelta
from unittest.mock import patch

from odoo.tests import tagged

from .common import RetailAttendanceCase



@tagged('post_install', '-at_install')
class TestDeviceClock(RetailAttendanceCase):

    def _scans(self, device, minutes_ago, count=6):
        now = self.env.cr.now().replace(tzinfo=None)
        prefix = self._unique_badge_prefix()
        for n in range(count):
            self._punch(device, prefix + str(n), when=now - timedelta(minutes=minutes_ago + n))

    def test_an_hour_behind_is_reported_once(self):
        device = self._device(serial_number='CLOCK00001')
        self._scans(device, 70)
        Device = self.env['retail.biometric.device']
        with patch.object(type(Device), '_notify_wrong_clock', return_value=True) as notify:
            self.assertEqual(Device._cron_check_clocks(), 1)
            self.assertEqual(Device._cron_check_clocks(), 0, "the same wrong clock twice")
        notify.assert_called_once()
        self.assertTrue(device.clock_wrong)
        self.assertGreaterEqual(device.clock_offset, 60)

    def test_an_hour_ahead_is_reported_too(self):
        device = self._device(serial_number='CLOCK00002')
        self._scans(device, -60)
        self.env['retail.biometric.device']._cron_check_clocks()
        self.assertTrue(device.clock_wrong)
        self.assertLess(device.clock_offset, -50)

    def test_the_fifteen_minute_delivery_gap_is_not_a_wrong_clock(self):
        device = self._device(serial_number='CLOCK00003')
        self._scans(device, 10)
        self.env['retail.biometric.device']._cron_check_clocks()
        self.assertFalse(device.clock_wrong)
        self.assertTrue(device.clock_checked_at)

    def test_a_few_scans_say_nothing(self):
        device = self._device(serial_number='CLOCK00004')
        self._scans(device, 70, count=2)
        self.env['retail.biometric.device']._cron_check_clocks()
        self.assertFalse(device.clock_checked_at)

    def test_the_overseers_are_told(self):
        device = self._device(serial_number='CLOCK00005')
        self._scans(device, 70)
        self._user_in('hr.group_hr_user', 'rc_clock_hr')
        with patch.object(type(self.env['retail.task.board']), '_retail_chat') as chat:
            self.env['retail.biometric.device']._cron_check_clocks()
        self.assertTrue(chat.called)
        self.assertIn(device.name, chat.call_args.args[1])
