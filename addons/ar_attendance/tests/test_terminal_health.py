"""The branch agent's report on every run, the check before it clears a terminal's log, and the
half-hour alert when a terminal is cut off."""
import hashlib
import json
from datetime import datetime, timedelta
from unittest.mock import patch

from odoo import fields
from odoo.tests import HttpCase, TransactionCase, tagged

AGENT_KEY = 'test-agent-key-not-a-real-one'


def _summary(keys):
    keys = sorted(set(keys))
    times = [key.split('|')[1] for key in keys]
    return {'count': len(keys), 'first': min(times), 'last': max(times),
            'digest': hashlib.sha256("\n".join(keys).encode('utf-8')).hexdigest()}


@tagged('post_install', '-at_install')
class TestAgentStatusEndpoints(HttpCase):

    def setUp(self):
        super().setUp()
        branch = self.env['hr.department'].create({'name': "Health Branch"})
        self.device = self.env['retail.biometric.device'].create({
            'name': "Health Terminal", 'serial_number': 'HEALTH0001', 'department_id': branch.id})
        self.env.cr.flush()

    def _post(self, path, body, key=AGENT_KEY):
        with patch.dict('os.environ', {self.device._agent_key_env_var(): AGENT_KEY}):
            return self.url_open(
                '/retail/attendance/agent/v1/' + path,
                data=json.dumps(dict(body, serial='HEALTH0001')),
                headers={'Content-Type': 'application/json', 'X-Retail-Agent-Key': key},
                timeout=30)

    def test_a_run_is_recorded_with_or_without_punches(self):
        response = self._post('status', {'ok': True, 'records': 1200, 'capacity': 100000})

        self.assertEqual(response.status_code, 200)
        self.device.invalidate_recordset()
        self.assertTrue(self.device.agent_seen)
        self.assertEqual((self.device.health, self.device.log_records), ('ok', 1200))
        self.assertAlmostEqual(self.device.log_used, 1.2)

    def test_a_terminal_that_did_not_answer_is_recorded_as_such(self):
        self._post('status', {'ok': False, 'error': "terminal not reachable"})

        self.device.invalidate_recordset()
        self.assertEqual(self.device.health, 'device')
        self.assertEqual(self.device.agent_error, "terminal not reachable")
        self.assertTrue(self.device.agent_problem_since)

    def test_a_wrong_key_reports_nothing(self):
        response = self._post('status', {'ok': True}, key='not-the-key')

        self.assertEqual(response.status_code, 401)
        self.device.invalidate_recordset()
        self.assertFalse(self.device.agent_seen)

    def test_the_log_matches_only_when_every_record_is_here(self):
        Punch = self.env['retail.attendance.punch']
        times = ['2026-10-20 06:00:00', '2026-10-20 06:05:00']
        for user, when in zip(('7', '8'), times):
            Punch.create({'device_id': self.device.id, 'device_user_id': user,
                          'punch_time': when, 'punch_type': 'unknown'})
        self.env.cr.flush()

        held = self._post('verify', _summary(['7|' + times[0], '8|' + times[1]])).json()
        more = self._post('verify', _summary(['7|' + times[0], '8|' + times[1],
                                              '9|2026-10-20 06:03:00'])).json()

        self.assertTrue(held['match'])
        self.assertFalse(more['match'])
        self.assertEqual(more['server_count'], 2)


@tagged('post_install', '-at_install')
class TestTerminalHealthAlert(TransactionCase):

    def setUp(self):
        super().setUp()
        branch = self.env['hr.department'].create({'name': "Alert Branch"})
        self.device = self.env['retail.biometric.device'].create({
            'name': "Alert Terminal", 'serial_number': 'ALERT0001', 'department_id': branch.id})
        # Only this test's terminal is watched. A database copied from production holds the real
        # terminals, last heard at the moment of the copy, and the alert -- rightly -- reported them
        # too: staging, , five real terminals in every list these tests compare.
        self.env['retail.biometric.device'].search(
            [('id', '!=', self.device.id), ('agent_seen', '!=', False)]).write({'agent_seen': False})
        self.told = []
        patcher = patch.object(type(self.device), '_notify_health',
                               lambda model, devices, now, back=False:
                               self.told.append((back, devices.ids)))
        patcher.start()
        self.addCleanup(patcher.stop)

    def _run_at(self, local_hour):
        """The cron as if it ran at this hour of the company's day."""
        Daily = type(self.env['ar.daily.attendance'])
        with patch.object(Daily, '_local', lambda model, when, tz: datetime(2026, 10, 20,
                                                                             local_hour, 0)):
            return self.device._cron_report_terminal_health()

    def _cut_off_for(self, minutes):
        now = fields.Datetime.now()
        self.device.write({'agent_seen': now - timedelta(minutes=2),
                           'agent_error': "terminal not reachable",
                           'agent_problem_since': now - timedelta(minutes=minutes)})

    def test_half_an_hour_cut_off_in_working_hours_is_told_once(self):
        self._cut_off_for(35)

        self._run_at(11)
        self._run_at(11)

        self.assertEqual(self.told, [(False, self.device.ids)])
        self.assertTrue(self.device.health_alerted)

    def test_a_short_blip_is_not_told(self):
        self._cut_off_for(10)
        self._run_at(11)
        self.assertEqual(self.told, [])

    def test_nothing_is_told_at_night(self):
        self._cut_off_for(120)
        self._run_at(3)
        self.assertEqual(self.told, [])

    def test_a_branch_pc_that_stopped_reporting_is_told(self):
        self.device.agent_seen = fields.Datetime.now() - timedelta(minutes=55)
        self._run_at(11)
        self.assertEqual(self.device.health, 'agent')
        self.assertEqual(self.told, [(False, self.device.ids)])

    def test_coming_back_is_told_and_resets(self):
        self._cut_off_for(35)
        self._run_at(11)
        self.device.write({'agent_seen': fields.Datetime.now(), 'agent_error': False,
                           'agent_problem_since': False})

        self._run_at(11)

        self.assertEqual(self.told[-1], (True, self.device.ids))
        self.assertFalse(self.device.health_alerted)
