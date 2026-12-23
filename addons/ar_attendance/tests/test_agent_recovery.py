# Terminals that stopped delivering for days needed somebody at the branch to press «Connect». The
# agent now recovers by itself and updates itself from this server; these are the server's half:
# what it records, the release it hands out, and the reason it gives HR.
import base64
import json
import re
from datetime import timedelta
from pathlib import Path
from unittest.mock import patch

from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey

from odoo import fields
from odoo.tests import HttpCase, TransactionCase, tagged
from odoo.tools.misc import file_path

AGENT_KEY = 'test-agent-key-not-a-real-one'


def _release():
    source = Path(file_path('ar_attendance/data/attendance_agent/agent.py')).read_text(
        encoding='utf-8')
    signature = Path(file_path('ar_attendance/data/attendance_agent/agent.py.sig')).read_text(
        encoding='ascii').strip()
    return source, signature


@tagged('post_install', '-at_install')
class TestAgentReleaseAndStatus(HttpCase):

    def setUp(self):
        super().setUp()
        branch = self.env['hr.department'].create({'name': "Recovery Branch"})
        self.device = self.env['retail.biometric.device'].create({
            'name': "Recovery Terminal", 'serial_number': 'RECOVER001', 'department_id': branch.id})
        self.env.cr.flush()

    def _post(self, path, body, key=AGENT_KEY):
        with patch.dict('os.environ', {self.device._agent_key_env_var(): AGENT_KEY}):
            return self.url_open(
                '/retail/attendance/agent/v1/' + path,
                data=json.dumps(dict(body, serial='RECOVER001')),
                headers={'Content-Type': 'application/json', 'X-Retail-Agent-Key': key},
                timeout=30)

    def test_the_shipped_release_is_signed_by_the_key_it_carries(self):
        source, signature = _release()
        public = re.search(r"^UPDATE_PUBLIC_KEY = '([^']+)'$", source, re.M).group(1)
        # Raises InvalidSignature when the file was changed after signing.
        Ed25519PublicKey.from_public_bytes(base64.b64decode(public)).verify(
            base64.b64decode(signature), source.encode('utf-8'))

    def test_an_older_agent_is_offered_the_release(self):
        source, signature = _release()

        answer = self._post('update', {'version': '2026.1.1.1'}).json()

        self.assertTrue(answer['update'])
        self.assertEqual((answer['source'], answer['signature']), (source, signature))
        self.assertIn(f"AGENT_VERSION = '{answer['version']}'", source)

    def test_an_agent_already_on_the_release_is_offered_nothing(self):
        version = re.search(r"^AGENT_VERSION = '([0-9.]+)'$", _release()[0], re.M).group(1)

        answer = self._post('update', {'version': version}).json()

        self.assertFalse(answer['update'])
        self.assertNotIn('source', answer)

    def test_no_release_without_the_terminal_s_key(self):
        response = self._post('update', {'version': '2026.1.1.1'}, key='not-the-key')

        self.assertEqual(response.status_code, 401)
        self.assertNotIn('source', response.json())

    def test_the_agent_says_its_release_and_where_it_found_the_terminal(self):
        self._post('status', {'ok': True, 'agent_version': '2026.11.19.1',
                              'terminal_ip': '192.168.1.57',
                              'note': "terminal answered at 192.168.1.57, not at 192.168.1.20"})

        self.device.invalidate_recordset()
        self.assertEqual((self.device.agent_version, self.device.terminal_ip),
                         ('2026.11.19.1', '192.168.1.57'))
        self.assertIn('192.168.1.57', self.device.agent_note)

        self._post('status', {'ok': True, 'agent_version': '2026.11.19.1',
                              'terminal_ip': '192.168.1.57', 'note': None})
        self.device.invalidate_recordset()
        self.assertFalse(self.device.agent_note, "a run with nothing to note clears the note")

    def test_an_older_agent_s_report_keeps_what_was_said_before(self):
        self.device.sudo().write({'agent_version': '2026.11.19.1', 'agent_note': 'kept'})

        self._post('status', {'ok': True, 'records': 10})

        self.device.invalidate_recordset()
        self.assertEqual((self.device.agent_version, self.device.agent_note),
                         ('2026.11.19.1', 'kept'))


@tagged('post_install', '-at_install')
class TestSilenceReason(TransactionCase):

    def setUp(self):
        super().setUp()
        branch = self.env['hr.department'].create({'name': "Reason Branch"})
        self.device = self.env['retail.biometric.device'].create({
            'name': "Reason Terminal", 'serial_number': 'REASON0001', 'department_id': branch.id})
        self.ar = self.device.with_context(lang='en_US').env

    def test_an_agent_that_stopped_reporting_points_at_the_branch_pc(self):
        self.device.write({'agent_seen': fields.Datetime.now() - timedelta(days=3),
                           'agent_error': False})

        reason = self.device._silence_reason(self.ar)

        self.assertIn("branch PC is off", reason)

    def test_an_agent_that_reports_but_cannot_reach_the_terminal_says_why(self):
        self.device.write({'agent_seen': fields.Datetime.now(),
                           'agent_error': "terminal not reachable at 192.168.1.20 after 4 attempt(s)"})

        line = self.device._silence_line(self.ar, "Reason Terminal, last heard 2026-11-16 22:30")

        self.assertIn("cannot reach the terminal", line)
        self.assertIn("192.168.1.20", line)

    def test_a_working_agent_adds_nothing(self):
        self.device.write({'agent_seen': fields.Datetime.now(), 'agent_error': False})

        self.assertEqual(self.device._silence_line(self.ar, "line"), "line")
