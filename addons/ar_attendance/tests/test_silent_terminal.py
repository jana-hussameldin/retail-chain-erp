"""Reporting a terminal that has stopped delivering punches."""
from datetime import timedelta
from unittest.mock import patch

from odoo import fields
from odoo.tests import tagged

from odoo.addons.ar_attendance.tests.common import RetailAttendanceCase

NOTIFY = ('odoo.addons.ar_attendance.models.retail_biometric_device'
          '.RetailBiometricDevice._notify_silent')


@tagged('post_install', '-at_install')
class TestSilentTerminal(RetailAttendanceCase):

    def setUp(self):
        super().setUp()
        self.Device = self.env['retail.biometric.device']
        self.device = self._device(department=self._department("Silent Branch"),
                                   name="Silent Terminal")
        self.env['ir.config_parameter'].sudo().set_param(
            'ar_attendance.silent_terminal_hours', '12')

    def _last_seen(self, device, hours_ago):
        device.sudo().write({'last_seen': fields.Datetime.now() - timedelta(hours=hours_ago)})

    def _run(self):
        """Run the cron with the message stubbed. The database may carry real terminals with real
        silences, so assertions look for this test's terminal rather than counting."""
        with patch(NOTIFY) as notify:
            self.Device._cron_report_silent_terminals()
        return notify

    def _reported(self, notify, device):
        return any(device in call.args[0] for call in notify.call_args_list)

    def test_a_terminal_quiet_past_the_threshold_is_reported(self):
        self._last_seen(self.device, 13)

        notify = self._run()

        self.assertTrue(self._reported(notify, self.device))
        self.assertTrue(self.device.silence_reported)

    def test_a_terminal_inside_the_threshold_is_not(self):
        self._last_seen(self.device, 11)

        self.assertFalse(self._reported(self._run(), self.device))

    def test_one_outage_is_one_report(self):
        """Hourly runs must not repeat the same news every hour while the terminal stays down."""
        self._last_seen(self.device, 13)
        self._run()

        self.assertFalse(self._reported(self._run(), self.device))

    def test_a_delivery_rearms_the_report_for_the_next_outage(self):
        self._last_seen(self.device, 13)
        self._run()

        self.device._update_last_seen('10.0.0.1')
        self.assertFalse(self.device.silence_reported, "a delivery ends the outage")

        self._last_seen(self.device, 14)
        self.assertTrue(self._reported(self._run(), self.device),
                        "a second outage is new news")

    def test_a_terminal_that_never_delivered_is_left_alone(self):
        """Unopened branches have registered terminals with nothing delivered yet. Reporting them
        daily as broken would bury the one report that matters."""
        self.assertFalse(self.device.last_seen)

        self.assertFalse(self._reported(self._run(), self.device))

    def test_an_archived_terminal_is_left_alone(self):
        self._last_seen(self.device, 30)
        self.device.active = False

        self.assertFalse(self._reported(self._run(), self.device))

    def test_the_message_goes_to_real_people_only(self):
        """admin belongs to every group; a message only admin received was delivered to nobody."""
        officer = self._user_in('hr.group_hr_user', 'silent.terminal.officer')
        self._last_seen(self.device, 13)
        with patch('odoo.addons.ar_hr.models.retail_task_board.RetailTaskBoard'
                   '._retail_chat', autospec=True) as sent:
            self.Device._cron_report_silent_terminals()

        self.assertTrue(sent.called)
        told = self.env['res.users'].union(*(call.args[1] for call in sent.call_args_list))
        self.assertFalse(told.filtered(lambda u: u.id <= 2))
        self.assertIn(officer, told, "HR is told whether or not IT has anybody")
