"""Reporting a terminal number that belongs to nobody.

The tests build their own terminal and their own numbers. Nothing asserts against the 125 pairs
already on the database, because those are live data that changes every time somebody links a
badge -- a test reading production goes red for reasons unrelated to the code, which has happened
here twice.
"""
from unittest.mock import patch

from odoo.tests import tagged

from odoo.addons.ar_attendance.tests.common import RetailAttendanceCase

SEND = ('odoo.addons.ar_attendance.models.retail_unknown_alert'
        '.RetailUnknownPunchAlert._send')


@tagged('post_install', '-at_install')
class TestUnknownNumberAlert(RetailAttendanceCase):

    def setUp(self):
        super().setUp()
        self.branch = self._department("Alert Branch")
        self.device = self._device(department=self.branch, name="Alert Terminal")
        self.Alert = self.env['retail.unknown.punch.alert']

    def _scan(self, number, when='2026-08-24 06:05:00'):
        return self._punch(self.device, number, when=when)

    def _alerts(self):
        return self.Alert.search([('device_id', '=', self.device.id)])

    def _run(self):
        """Run the cron with the notification stubbed, returning what it would have sent."""
        with patch(SEND) as send:
            self.Alert._cron_notify_unknown_numbers()
        return send

    # ------------------------------------------------------------------ the basic behaviour

    def test_a_number_nobody_is_enrolled_under_is_reported(self):
        self._scan('9001')
        send = self._run()

        alerts = self._alerts()
        self.assertEqual(len(alerts), 1)
        self.assertEqual(alerts.device_user_id, '9001')
        self.assertTrue(send.called, "HR should have been told")

    def test_the_same_number_is_never_reported_twice(self):
        self._scan('9002')
        self._run()
        self.assertEqual(len(self._alerts()), 1)

        self._scan('9002', when='2026-08-25 06:05:00')
        send = self._run()

        self.assertEqual(len(self._alerts()), 1, "one number, one report, forever")
        self.assertFalse(send.called, "nothing new happened, so nothing should be sent")

    def test_several_new_numbers_are_one_message_not_several(self):
        """A run that finds six new numbers is one event for the reader. Six messages saying the
        same sentence is how a notification becomes noise."""
        for number in ('9003', '9004', '9005'):
            self._scan(number)
        send = self._run()

        self.assertEqual(len(self._alerts()), 3)
        self.assertEqual(send.call_count, 1, "one message for the batch")
        reported = send.call_args[0][0]
        self.assertEqual(len(reported), 3, "and it lists all three")

    def test_a_number_somebody_is_enrolled_under_is_not_reported(self):
        employee = self._employee("Alert Known", department_id=self.branch.id)
        self._enrol(self.device, '9006', employee)
        self._scan('9006')

        send = self._run()

        self.assertFalse(self._alerts().filtered(lambda a: a.device_user_id == '9006'),
                         "this number has an owner; there is nothing to report")
        self.assertFalse(send.called)

    def test_nothing_happens_when_nothing_is_unknown(self):
        send = self._run()
        self.assertFalse(send.called)

    # ------------------------------------------------------------------ the state it records

    def test_the_report_says_when_the_number_first_turned_up(self):
        self._scan('9007', when='2026-08-20 07:00:00')
        self._scan('9007', when='2026-08-24 07:00:00')
        self._run()

        alert = self._alerts().filtered(lambda a: a.device_user_id == '9007')
        self.assertEqual(str(alert.first_seen), '2026-08-20 07:00:00',
                         "the first sighting is the useful one, not the latest")

    def test_it_shows_when_the_number_has_since_been_linked(self):
        self._scan('9008')
        self._run()
        alert = self._alerts().filtered(lambda a: a.device_user_id == '9008')
        self.assertFalse(alert.resolved)

        employee = self._employee("Alert Linked", department_id=self.branch.id)
        self._enrol(self.device, '9008', employee)

        alert.invalidate_recordset(['resolved'])
        self.assertTrue(alert.resolved, "somebody has been enrolled under it since")

    def test_the_same_number_on_two_terminals_is_two_reports(self):
        """The identity is the pair. Number 1 at Giza and number 1 at head office are different
        people, so they are different things to tell somebody about."""
        other_branch = self._department("Alert Branch Two")
        other = self._device(department=other_branch, name="Alert Terminal Two")

        self._punch(self.device, '9009', when='2026-08-24 06:05:00')
        self._punch(other, '9009', when='2026-08-24 06:06:00')
        self._run()

        found = self.Alert.search([('device_user_id', '=', '9009')])
        self.assertEqual(len(found), 2)
        self.assertEqual(len(found.mapped('device_id')), 2)

    # ------------------------------------------------------------------ who gets told

    def test_admin_alone_does_not_count_as_having_told_somebody(self):
        """admin and __system__ belong to almost every group by construction. Counting them as
        recipients would make this read as delivered when nobody real was told -- the same reason
        the roles screen excludes them from its counts."""
        self._scan('9010')
        alerts = self.Alert.create({
            'device_id': self.device.id, 'device_user_id': '9010', 'notified': True})

        with patch.object(type(self.env['mail.thread']), 'message_notify') as notify:
            group = self.env.ref('hr.group_hr_user')
            real = group.all_user_ids.filtered(lambda u: u.id > 2)
            self.Alert._send(alerts)
            if real:
                self.assertTrue(notify.called)
            else:
                self.assertFalse(notify.called,
                                 "nobody real in the group means nobody was told")

    def test_the_rows_are_still_written_when_there_is_nobody_to_tell(self):
        """Failing to find a recipient must not lose the fact. The number still shows on the
        Unknown Punches screen either way."""
        self._scan('9011')
        with patch.object(type(self.env['mail.thread']), 'message_notify'):
            self.Alert._cron_notify_unknown_numbers()
        self.assertTrue(self._alerts().filtered(lambda a: a.device_user_id == '9011'))
