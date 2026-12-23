import json
from unittest.mock import patch

from odoo.tests import HttpCase, tagged

URL = '/retail/attendance/agent/v1/punches'

# Invented, like every other credential in these tests. Real ones live in .env on the server.
AGENT_KEY = 'test-agent-key-not-a-real-one'


@tagged('post_install', '-at_install')
class TestAgentEndpoint(HttpCase):
    """The one door in this system that opens without a session, so the refusals are the tests
    that matter most."""

    def setUp(self):
        super().setUp()
        self.branch = self.env['hr.department'].create({'name': "Endpoint Branch"})
        self.device = self.env['retail.biometric.device'].create({
            'name': "Endpoint Terminal",
            'serial_number': 'ENDPOINT0001',
            'department_id': self.branch.id,
        })
        self.env.cr.flush()

    def _with_key(self, value=AGENT_KEY, device=None):
        device = device or self.device
        return patch.dict('os.environ', {device._agent_key_env_var(): value})

    def _post(self, body, key=AGENT_KEY, raw=None):
        headers = {'Content-Type': 'application/json'}
        if key is not None:
            headers['X-Retail-Agent-Key'] = key
        return self.url_open(
            URL,
            data=raw if raw is not None else json.dumps(body),
            headers=headers,
            timeout=30,
        )

    def _punch(self, user_id='7', when='2026-08-24 09:00:00'):
        return {'device_user_id': user_id, 'timestamp': when, 'punch_type': 'unknown'}

    # ---------------------------------------------------------------- refusals

    def test_a_wrong_key_is_refused(self):
        with self._with_key():
            response = self._post({'serial': 'ENDPOINT0001', 'punches': [self._punch()]},
                                  key='not-the-key')
        self.assertEqual(response.status_code, 401)
        self.assertEqual(self.env['retail.attendance.punch'].search_count(
            [('device_id', '=', self.device.id)]), 0)

    def test_a_missing_key_is_refused(self):
        with self._with_key():
            response = self._post({'serial': 'ENDPOINT0001', 'punches': [self._punch()]}, key=None)
        self.assertEqual(response.status_code, 401)

    def test_a_terminal_with_no_key_configured_refuses_everything(self):
        """No environment variable for this terminal, so nothing may be posted for it -- including
        an empty key, which is what a blank == blank comparison would have waved through."""
        for attempt in ('', 'anything', AGENT_KEY):
            response = self._post({'serial': 'ENDPOINT0001', 'punches': [self._punch()]},
                                  key=attempt)
            self.assertEqual(response.status_code, 401, f'key {attempt!r} should not have worked')

    def test_an_unknown_serial_looks_exactly_like_a_wrong_key(self):
        """Otherwise the endpoint is a serial-number oracle for anyone who finds the URL."""
        with self._with_key():
            unknown = self._post({'serial': 'NO-SUCH-TERMINAL', 'punches': []})
            wrong_key = self._post({'serial': 'ENDPOINT0001', 'punches': []}, key='wrong')
        self.assertEqual(unknown.status_code, wrong_key.status_code)
        self.assertEqual(unknown.json(), wrong_key.json())

    def test_the_comm_key_does_not_open_this_door(self):
        """The two secrets guard different things. Whoever can read a terminal's comm key must not
        be able to write into the attendance record with it."""
        with patch.dict('os.environ', {
            self.device._comm_key_env_var(): 'the-comm-key',
            self.device._agent_key_env_var(): AGENT_KEY,
        }):
            response = self._post({'serial': 'ENDPOINT0001', 'punches': [self._punch()]},
                                  key='the-comm-key')
        self.assertEqual(response.status_code, 401)

    def test_malformed_json_is_refused_without_a_traceback(self):
        with self._with_key():
            response = self._post(None, raw='{not json at all')
        self.assertEqual(response.status_code, 400)
        self.assertEqual(response.json()['error'], 'malformed_json')

    def test_a_serial_that_is_not_text_is_refused_without_a_traceback(self):
        with self._with_key():
            for serial in (12345, ['ENDPOINT0001'], {'id': 1}, True):
                response = self._post({'serial': serial, 'punches': [self._punch()]})
                self.assertEqual(response.status_code, 400, serial)
                self.assertEqual(response.json()['error'], 'malformed_request')

    def test_an_oversized_batch_is_refused(self):
        with self._with_key():
            response = self._post({
                'serial': 'ENDPOINT0001',
                'punches': [self._punch(when='2026-08-24 09:00:00')] * 1001,
            })
        self.assertEqual(response.status_code, 413)

    # ---------------------------------------------------------------- accepting

    def test_a_valid_batch_is_stored(self):
        with self._with_key():
            response = self._post({'serial': 'ENDPOINT0001', 'punches': [
                self._punch('7', '2026-08-24 09:00:00'),
                self._punch('8', '2026-08-24 09:01:00'),
            ]})
        self.assertEqual(response.status_code, 200)
        body = response.json()
        self.assertEqual(body['accepted'], 2)
        self.assertEqual(body['duplicates'], 0)
        self.assertEqual(body['rejected'], [])

        punches = self.env['retail.attendance.punch'].search(
            [('device_id', '=', self.device.id)])
        self.assertEqual(len(punches), 2)
        self.assertEqual(punches.mapped('department_id'), self.branch)

    def test_a_replayed_batch_is_counted_as_duplicate_not_stored_twice(self):
        """A terminal that reconnects after an outage replays what it buffered. That must be a
        no-op, not a doubled month."""
        batch = {'serial': 'ENDPOINT0001', 'punches': [self._punch('7', '2026-08-24 09:00:00')]}
        with self._with_key():
            first = self._post(batch)
            second = self._post(batch)
        self.assertEqual(first.json()['accepted'], 1)
        self.assertEqual(second.json()['accepted'], 0)
        self.assertEqual(second.json()['duplicates'], 1)
        self.assertEqual(self.env['retail.attendance.punch'].search_count(
            [('device_id', '=', self.device.id)]), 1)

    def test_a_replayed_punch_that_was_archived_is_a_duplicate(self):
        """The unique index covers archived punches too. Missed by the duplicate lookup, the replay
        went to create, the index refused it, and the whole batch failed with a 500 -- which the
        agent spools and retries before anything new, so the branch stopped delivering."""
        batch = {'serial': 'ENDPOINT0001', 'punches': [
            self._punch('7', '2026-08-24 09:00:00'),
            self._punch('8', '2026-08-24 09:01:00'),
        ]}
        with self._with_key():
            self._post({'serial': 'ENDPOINT0001', 'punches': batch['punches'][:1]})
            self.env['retail.attendance.punch'].search(
                [('device_id', '=', self.device.id)]).active = False
            self.env.cr.flush()
            response = self._post(batch)
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()['duplicates'], 1)
        self.assertEqual(response.json()['accepted'], 1)
        punches = self.env['retail.attendance.punch'].with_context(active_test=False).search(
            [('device_id', '=', self.device.id)])
        self.assertEqual(len(punches), 2)
        self.assertEqual(punches.filtered(lambda p: p.device_user_id == '7').active, False,
                         "a replay must not bring an archived punch back")

    def test_the_same_punch_twice_inside_one_batch_is_deduplicated(self):
        with self._with_key():
            response = self._post({'serial': 'ENDPOINT0001', 'punches': [
                self._punch('7', '2026-08-24 09:00:00'),
                self._punch('7', '2026-08-24 09:00:00'),
            ]})
        self.assertEqual(response.json()['accepted'], 1)
        self.assertEqual(response.json()['duplicates'], 1)

    def test_a_punch_matches_the_employee_enrolled_on_that_terminal(self):
        employee = self.env['hr.employee'].create({
            'name': "Endpoint Employee",
            'private_phone': '01012345678',
            'identification_id': '29801029123456',
        })
        self.env['retail.device.enrolment'].create({
            'device_id': self.device.id,
            'device_user_id': 'EP7',
            'employee_id': employee.id,
        })
        with self._with_key():
            self._post({'serial': 'ENDPOINT0001',
                        'punches': [self._punch('EP7', '2026-08-24 09:00:00')]})
        punch = self.env['retail.attendance.punch'].search(
            [('device_id', '=', self.device.id)])
        self.assertEqual(punch.state, 'matched')
        self.assertEqual(punch.employee_id, employee)

    def test_an_unknown_finger_is_kept_as_unmatched(self):
        with self._with_key():
            self._post({'serial': 'ENDPOINT0001',
                        'punches': [self._punch('NOBODY', '2026-08-24 09:00:00')]})
        punch = self.env['retail.attendance.punch'].search(
            [('device_id', '=', self.device.id)])
        self.assertEqual(punch.state, 'unmatched')

    # ---------------------------------------------------------------- the bad ones

    def test_a_flat_battery_timestamp_is_quarantined_not_dropped(self):
        """The whole point of storing raw events: a punch with an impossible clock is evidence of
        a fault, and destroying it destroys the only sign that the fault exists."""
        with self._with_key():
            response = self._post({'serial': 'ENDPOINT0001', 'punches': [
                self._punch('7', '2000-01-01 00:00:00'),
            ]})
        body = response.json()
        self.assertEqual(body['accepted'], 0)
        self.assertEqual(body['quarantined'], 1)
        self.assertEqual(body['rejected'], [])

        punch = self.env['retail.attendance.punch'].search(
            [('device_id', '=', self.device.id)])
        self.assertEqual(punch.state, 'error')
        self.assertTrue(punch.error_message)
        self.assertFalse(punch.retry_intake, "a clock fault is the scan's own: not tried again")

    def test_a_typo_in_the_timezone_setting_does_not_quarantine_scans(self):
        """with a trailing space, or a misspelt zone, failed
        every scan at intake, and every branch's scans went to quarantine."""
        self.env['ir.config_parameter'].sudo().set_param('ar_attendance.timezone', 'Africa/Ciaro ')
        self.env.cr.flush()
        with self._with_key():
            response = self._post({'serial': 'ENDPOINT0001', 'punches': [self._punch('7')]})
        body = response.json()
        self.assertEqual((body['accepted'], body['quarantined']), (1, 0))
        punch = self.env['retail.attendance.punch'].search(
            [('device_id', '=', self.device.id)])
        self.assertNotEqual(punch.state, 'error')

    def test_a_scan_the_server_failed_on_is_stored_again_by_the_pairing_run(self):
        """A fault of the server's own quarantines the scan to keep the batch moving, and the
        next pairing run stores it again once the fault is gone."""
        Punch = type(self.env['retail.attendance.punch'])

        def broken(punches):
            if punches.filtered(lambda p: p.state != 'error'):
                raise RuntimeError("the server's fault")

        with self._with_key(), patch.object(Punch, '_retail_assign_direction', broken):
            response = self._post({'serial': 'ENDPOINT0001', 'punches': [self._punch('7')]})
        self.assertEqual(response.json()['quarantined'], 1)
        punch = self.env['retail.attendance.punch'].search(
            [('device_id', '=', self.device.id)])
        self.assertEqual((punch.state, punch.retry_intake), ('error', True))

        self.env['retail.attendance.punch']._cron_build_attendances()
        self.assertEqual((punch.state, punch.retry_intake, punch.error_message),
                         ('unmatched', False, False))

    def test_one_bad_punch_does_not_cost_the_rest_of_the_batch(self):
        """A branch offline for a week sends thousands at once. Losing all of them because one
        has a broken clock would be the worst possible failure mode."""
        with self._with_key():
            response = self._post({'serial': 'ENDPOINT0001', 'punches': [
                self._punch('7', '2026-08-24 09:00:00'),
                self._punch('8', '2000-01-01 00:00:00'),
                self._punch('9', '2026-08-24 09:02:00'),
            ]})
        body = response.json()
        self.assertEqual(body['accepted'], 2)
        self.assertEqual(body['quarantined'], 1)
        self.assertEqual(self.env['retail.attendance.punch'].search_count(
            [('device_id', '=', self.device.id), ('state', '!=', 'error')]), 2)

    def test_an_unparsable_record_is_reported_by_index(self):
        """The agent has to know which record to stop re-sending, not merely that something
        somewhere failed."""
        with self._with_key():
            response = self._post({'serial': 'ENDPOINT0001', 'punches': [
                self._punch('7', '2026-08-24 09:00:00'),
                {'device_user_id': '', 'timestamp': ''},
            ]})
        body = response.json()
        self.assertEqual(body['accepted'], 1)
        self.assertEqual(len(body['rejected']), 1)
        self.assertEqual(body['rejected'][0]['index'], 1)

    # ---------------------------------------------------------------- who last delivered

    def test_a_delivery_records_the_address_it_came_from(self):
        """last_seen answers 'something authenticated'. Only the address answers 'who'.

        The field was declared, labelled on the form and documented as recorded from the last
        punch -- and never written. A branch read a fresh last_seen, stamped by a test made from
        the server, as proof its own agent had connected. Twice.
        """
        with self._with_key():
            response = self._post({'serial': 'ENDPOINT0001', 'punches': [self._punch()]})

        self.assertEqual(response.status_code, 200)
        self.device.invalidate_recordset(['last_seen', 'ip_address'])
        self.assertTrue(self.device.last_seen)
        self.assertTrue(
            self.device.ip_address,
            "a delivery that stamps the time and not the address leaves the field that says who "
            "connected empty, which is the reading that misled twice")

    def test_a_refused_delivery_leaves_the_terminal_untouched(self):
        """A rejected key is not a sign of life, so it must not look like one."""
        with self._with_key():
            self._post({'serial': 'ENDPOINT0001', 'punches': [self._punch()]}, key='not-the-key')

        self.device.invalidate_recordset(['last_seen', 'ip_address'])
        self.assertFalse(self.device.last_seen)
        self.assertFalse(self.device.ip_address)

    def test_an_archived_terminal_is_refused_with_its_own_status(self):
        with self._with_key():
            self.device.active = False
            self.env.cr.flush()
            response = self._post({'serial': 'ENDPOINT0001', 'punches': [self._punch()]})
        self.assertEqual(response.status_code, 409)
        self.assertEqual(response.json()['error'], 'device_archived')

    # ---------------------------------------------------------------- before the body is read

    def test_a_wrong_key_is_refused_before_the_body_is_parsed(self):
        """The serial is inside the body, so the exact match needs a parse; nobody whose key
        opens no terminal at all gets one."""
        with self._with_key():
            response = self._post(None, raw='{not json at all', key='not-the-key')
        self.assertEqual(response.status_code, 401)
        self.assertEqual(response.json(), {'ok': False, 'error': 'unauthorised'})

    def test_a_body_over_the_cap_is_refused(self):
        with self._with_key():
            response = self._post(None, raw='x' * (4 * 1024 * 1024 + 1))
        self.assertEqual(response.status_code, 413)
