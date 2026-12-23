"""The endpoint the branch collection agents post to.

Why this exists rather than one of the ADMS modules on the market: the terminals are ZKTeco K40
family and IT confirmed they are pull-only -- there is no Cloud Server / ADMS page in their
firmware to point at a URL. Every off-the-shelf attendance connector is built the other way round,
waiting for the device to call in, so none of them can work with this hardware. Instead a small
agent sits on a PC inside each branch, reads the terminal over the LAN on port 4370, and posts
here over HTTPS. The branch needs no fixed address and no VPN, and the terminal is never exposed
to the internet.

Security notes, because this is the one door in this system that opens without a session:

* The credential is a per-terminal agent key, NOT the terminal's comm key. They guard different
  doors: the comm key opens the terminal, this one opens the attendance record. Anyone who can
  walk up to a terminal and read its comm key must not thereby be able to write into payroll.
* An unknown serial and a wrong key produce the identical response, so the endpoint cannot be
  used to discover which serials exist.
* A terminal with no agent key configured refuses everything, rather than accepting everything.
"""
import json
import logging
import re
from pathlib import Path

import psycopg2

from odoo import SUPERUSER_ID, fields, http
from odoo.exceptions import ValidationError
from odoo.http import request
from odoo.tools.misc import file_path

_logger = logging.getLogger(__name__)

# A branch that has been offline for a week has a few thousand punches buffered. Batches are
# capped so one request cannot pin a worker for minutes; the agent splits and comes back.
MAX_RECORDS_PER_REQUEST = 1000

# A full batch of 1000 punches is about 200 KB. Without a cap of its own the route took up to
# Odoo's 128 MiB default, from anybody, before knowing who was sending it.
MAX_BODY_BYTES = 4 * 1024 * 1024

# Same body for "no such serial" and "wrong key", so neither can be told apart from outside.
_UNAUTHORISED = {'ok': False, 'error': 'unauthorised'}

_AGENT_VERSION = re.compile(r"^AGENT_VERSION = '([0-9.]+)'$", re.M)


def _version_key(version):
    try:
        return tuple(int(part) for part in str(version).split('.'))
    except ValueError:
        return ()


def _agent_release():
    """{'version', 'source', 'signature'} of the agent release shipped in this module, or None."""
    try:
        source = Path(file_path('ar_attendance/data/attendance_agent/agent.py')).read_text(
            encoding='utf-8')
        signature = Path(file_path('ar_attendance/data/attendance_agent/agent.py.sig')).read_text(
            encoding='ascii').strip()
    except (OSError, ValueError):
        return None
    version = _AGENT_VERSION.search(source)
    if not (version and signature):
        return None
    return {'version': version.group(1), 'source': source, 'signature': signature}


class RetailAttendanceAgent(http.Controller):

    @http.route(
        '/retail/attendance/agent/v1/punches',
        type='http', auth='none', methods=['POST'], csrf=False, save_session=False,
        # Load-bearing. Odoo 19 runs a route in a READ-ONLY transaction unless told otherwise, and
        # this one writes. Without it every insert fails with ReadOnlySqlTransaction -- and because
        # the storage code below deliberately catches failures per record rather than losing the
        # batch, the errors would have been swallowed and written back as quarantined punches whose
        # stated reason was a database error. The batch would look handled and contain nothing.
        readonly=False,
        max_content_length=MAX_BODY_BYTES,
    )
    def receive_punches(self, **_kwargs):
        """Accept a batch of raw punches from one branch agent.

        Returns a per-record verdict rather than a single pass/fail, because the agent has to know
        exactly which records it may stop re-sending. A batch where one punch is rejected must not
        cost the other nine hundred, and must not jam the agent into re-sending the same bad record
        for ever.
        """
        env = request.env(user=SUPERUSER_ID)
        device, payload, refusal = self._authenticate(env)
        if refusal:
            return refusal
        records = payload.get('punches')
        if not isinstance(records, list):
            return request.make_json_response({'ok': False, 'error': 'malformed_request'}, status=400)
        if len(records) > MAX_RECORDS_PER_REQUEST:
            return request.make_json_response(
                {'ok': False, 'error': 'too_many_records', 'limit': MAX_RECORDS_PER_REQUEST},
                status=413,
            )

        result = self._store(env, device, records)
        device._update_last_seen(request.httprequest.remote_addr)
        _logger.info(
            "Attendance agent %s: %s accepted, %s duplicates, %s quarantined, %s rejected",
            device.serial_number, result['accepted'], result['duplicates'],
            result['quarantined'], len(result['rejected']),
        )
        return request.make_json_response(result, status=200)

    @http.route('/retail/attendance/agent/v1/status', type='http', auth='none',
                methods=['POST'], csrf=False, save_session=False, readonly=False,
                max_content_length=64 * 1024)
    def receive_status(self, **_kwargs):
        """How the branch agent's run went: sent every run, punches or not, so a branch where
        nobody scanned is told apart from one whose terminal or PC is cut off."""
        env = request.env(user=SUPERUSER_ID)
        device, payload, refusal = self._authenticate(env)
        if refusal:
            return refusal
        device._record_agent_status(payload, request.httprequest.remote_addr)
        return request.make_json_response({'ok': True}, status=200)

    @http.route('/retail/attendance/agent/v1/verify', type='http', auth='none',
                methods=['POST'], csrf=False, save_session=False, readonly=True,
                max_content_length=64 * 1024)
    def verify_log(self, **_kwargs):
        """Whether this server holds exactly the records the terminal is about to clear."""
        env = request.env(user=SUPERUSER_ID)
        device, payload, refusal = self._authenticate(env)
        if refusal:
            return refusal
        try:
            verdict = device._verify_terminal_log(payload)
        except (TypeError, ValueError):
            return request.make_json_response({'ok': False, 'error': 'malformed_request'}, status=400)
        return request.make_json_response(dict(verdict, ok=True), status=200)

    @http.route('/retail/attendance/agent/v1/update', type='http', auth='none',
                methods=['POST'], csrf=False, save_session=False, readonly=True,
                max_content_length=64 * 1024)
    def offer_update(self, **_kwargs):
        """The newest agent release, to an agent that runs an older one.

        The release is the agent.py shipped in this module with its signature beside it
        (data/attendance_agent, written by attendance_agent/sign_release.py). The agent checks the
        signature against the key it carries, so this route can only hand out what was signed
        where the release key is kept, never on this server.
        """
        env = request.env(user=SUPERUSER_ID)
        device, payload, refusal = self._authenticate(env)
        if refusal:
            return refusal
        release = _agent_release()
        current = str(payload.get('version') or '')
        if not release or _version_key(release['version']) <= _version_key(current):
            return request.make_json_response({'ok': True, 'update': False}, status=200)
        _logger.info("Attendance agent %s offered release %s (it runs %s)",
                     device.serial_number, release['version'], current or '?')
        return request.make_json_response(dict(release, ok=True, update=True), status=200)

    def _authenticate(self, env):
        """(device, payload, None) for a request from a known terminal's agent, or
        (None, None, response) to send back as it is."""
        presented_key = request.httprequest.headers.get('X-Retail-Agent-Key', '')
        Device = env['retail.biometric.device'].with_context(active_test=False)

        # The key is checked against every terminal before the body is read: the serial it
        # belongs to is inside the body, so the exact match waits for the parse below, but nobody
        # without a key that opens some terminal gets a body parsed at all.
        if not presented_key or not any(
                device._check_agent_key(presented_key) for device in Device.search([])):
            _logger.warning("Attendance agent rejected before reading the body: from %s",
                            request.httprequest.remote_addr)
            return None, None, request.make_json_response(_UNAUTHORISED, status=401)

        try:
            payload = json.loads(request.httprequest.get_data(as_text=True) or '{}')
        except ValueError:
            payload = None
        if not isinstance(payload, dict):
            return None, None, request.make_json_response(
                {'ok': False, 'error': 'malformed_json'}, status=400)

        serial = payload.get('serial')
        serial = serial.strip() if isinstance(serial, str) else ''
        if not serial:
            return None, None, request.make_json_response(
                {'ok': False, 'error': 'malformed_request'}, status=400)

        device = Device.search([('serial_number', '=', serial)], limit=1)

        # Deliberately one branch for both failures. Reporting "unknown serial" separately would
        # turn this into a serial-number oracle for anyone who finds the URL.
        if not device or not device._check_agent_key(presented_key):
            _logger.warning(
                "Attendance agent rejected: serial=%r known=%s from %s",
                serial, bool(device), request.httprequest.remote_addr,
            )
            return None, None, request.make_json_response(_UNAUTHORISED, status=401)

        if not device.active:
            return None, None, request.make_json_response(
                {'ok': False, 'error': 'device_archived'}, status=409,
            )
        return device, payload, None

    def _store(self, env, device, records):
        """Turn the posted records into punches, reporting on each one.

        Three outcomes are all successes from the agent's point of view, because in each case the
        record has been dealt with and must not be sent again:

        accepted stored as a new punch
        duplicates already here -- the terminal replayed it after an outage, which is normal
        quarantined stored with state='error' because the timestamp is impossible; kept as
                     evidence of a clock fault, excluded from pairing, waiting for a human

        Only `rejected` means "this record could not be handled at all".
        """
        Punch = env['retail.attendance.punch']
        rejected = []
        parsed = []

        for index, record in enumerate(records):
            try:
                parsed.append((index, self._to_vals(device, record)))
            except (ValueError, TypeError, AttributeError) as exc:
                rejected.append({'index': index, 'reason': f'unparsable: {exc}'})

        # Duplicates are the common case on any re-send, so they are found with one query rather
        # than by letting several hundred inserts fail one at a time. Archived punches included:
        # the unique index covers them, so a replay of one would fail the whole request instead.
        # And by the time the terminal recorded too: a scan whose time was corrected here is
        # still on the terminal at its old time, and must not come back as a second scan.
        existing = set()
        if parsed:
            times = list({vals['punch_time'] for _i, vals in parsed})
            users = {vals['device_user_id'] for _i, vals in parsed}
            for punch in Punch.with_context(active_test=False).search([
                ('device_id', '=', device.id),
                ('device_user_id', 'in', list(users)),
                '|', ('punch_time', 'in', times), ('terminal_time', 'in', times),
            ]):
                existing.add((punch.device_user_id, punch.punch_time))
                if punch.terminal_time:
                    existing.add((punch.device_user_id, punch.terminal_time))

        duplicates = 0
        fresh = []
        for index, vals in parsed:
            key = (vals['device_user_id'], fields.Datetime.to_datetime(vals['punch_time']))
            if key in existing:
                duplicates += 1
                continue
            existing.add(key)  # guards against the same punch appearing twice inside one batch
            fresh.append((index, vals))

        accepted, quarantined = 0, 0
        if fresh:
            # Fast path first: one create for the whole batch. If anything in it fails, the
            # savepoint rolls the batch back and each record is retried alone, so one bad punch
            # costs one punch rather than the whole delivery.
            try:
                with env.cr.savepoint():
                    Punch.create([vals for _i, vals in fresh])
                accepted = len(fresh)
            except Exception:
                accepted, quarantined, one_by_one = self._store_individually(env, Punch, fresh)
                rejected.extend(one_by_one)

        return {
            'ok': True,
            'device': device.serial_number,
            'received': len(records),
            'accepted': accepted,
            'duplicates': duplicates,
            'quarantined': quarantined,
            'rejected': rejected,
            'server_time': fields.Datetime.now().isoformat(),
        }

    def _store_individually(self, env, Punch, fresh):
        accepted, quarantined, rejected = 0, 0, []
        for index, vals in fresh:
            retry = False
            try:
                with env.cr.savepoint():
                    Punch.create(vals)
                accepted += 1
                continue
            except ValidationError as exc:
                reason = str(exc)
            except psycopg2.Error:
                # A database-level failure is not a bad punch, it is a broken request, and
                # quarantining it would file an infrastructure fault as if it were a clock fault.
                raise
            except Exception as exc:  # noqa: BLE001 -- an unexpected failure must not lose the batch
                # The server's fault, not the scan's: quarantined to keep the batch moving, and
                # tried again by the pairing run (retail.attendance.punch.retry_intake).
                _logger.exception("Attendance agent: a scan failed at intake, kept to try again")
                reason = f'{type(exc).__name__}: {exc}'
                retry = True

            # The record could not be stored as history. Keep it as a quarantined row so the fault
            # is visible and the original is not thrown away; that is the whole reason this model
            # stores raw events instead of writing straight into hr.attendance.
            try:
                with env.cr.savepoint():
                    Punch.create(dict(vals, state='error', error_message=reason,
                                      retry_intake=retry))
                quarantined += 1
            except Exception as exc:  # noqa: BLE001
                rejected.append({'index': index, 'reason': f'{type(exc).__name__}: {exc}'})
        return accepted, quarantined, rejected

    def _to_vals(self, device, record):
        """One posted record -> punch values.

        The agent is responsible for sending UTC. The terminals report local Cairo time and the
        conversion happens at the branch, where the terminal's timezone is actually known.
        """
        if not isinstance(record, dict):
            raise TypeError('record is not an object')

        device_user_id = str(record.get('device_user_id') or '').strip()
        if not device_user_id:
            raise ValueError('device_user_id is empty')

        raw_time = record.get('timestamp')
        if not raw_time:
            raise ValueError('timestamp is empty')
        punch_time = fields.Datetime.to_datetime(str(raw_time).replace('T', ' ').replace('Z', ''))
        if not punch_time:
            raise ValueError(f'timestamp {raw_time!r} is not a datetime')

        punch_type = record.get('punch_type')
        if punch_type not in ('in', 'out'):
            # The K40s report punch=255 for every scan, meaning "no direction given". Guessing
            # would be worse than saying so.
            punch_type = 'unknown'

        return {
            'device_id': device.id,
            'device_user_id': device_user_id,
            'punch_time': punch_time,
            'punch_type': punch_type,
            'raw_payload': json.dumps(record, ensure_ascii=False, default=str),
        }
