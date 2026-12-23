import hashlib
import hmac
import logging
import os
import re
from datetime import datetime, timedelta

from markupsafe import Markup

from odoo import _, api, fields, models
from odoo.exceptions import ValidationError

# Comm keys are access secrets for the terminals, not descriptive data, so they are never stored
# in this database and never committed. Each terminal's key lives in one environment variable on
# the server, injected from deploy/.env, and is read at the moment it is needed. Consequences that
# are deliberate: the key survives a database restore into a machine that does not have it (it
# simply reads as missing), and a database dump handed to anyone carries no way into the devices.
_COMM_KEY_ENV_PREFIX = 'RETAIL_COMM_KEY_'

# The agent's key is a different secret with a different job, and the two must not be
# confused: the comm key opens the *terminal*, while the agent key opens *Odoo*. Reusing one
# for both would mean anyone who can read a terminal can also post into the attendance record.
_AGENT_KEY_ENV_PREFIX = 'RETAIL_AGENT_KEY_'

_SERIAL_UNSAFE = re.compile(r'[^A-Z0-9]')

_logger = logging.getLogger(__name__)

# How long a terminal that has delivered before may go without delivering again before somebody
# is told. The agent only posts when there are new punches, so this is a gap in scans rather than
# in connectivity, and it has to be longer than a branch's longest normal quiet spell. Twelve hours
# clears an overnight closure; the parameter exists because branch hours have not been given yet.
SILENT_HOURS_PARAM = 'ar_attendance.silent_terminal_hours'
DEFAULT_SILENT_HOURS = 12

# The traffic light on the dashboard: green within the hour, amber within the day, red beyond that
# or never. Constants and not a parameter like the notification above -- these are the cut-offs the
# business asked for, and they only mean anything if every screen draws the line in the same
# place. Which is also why the dashboard reads link_state instead of comparing hours itself.
LINK_FRESH_HOURS = 1

# The branch agent reports every quarter of an hour, punches or not. Twenty minutes without a
# report is a missed run; a problem that lasts half an hour inside working hours is told to people.
AGENT_FRESH_MINUTES = 20
HEALTH_ALERT_MINUTES = 30
# Hours of the company's day in which a cut-off terminal is worth telling anybody about: a branch
# PC switched off at night is not news. "start-end", 24-hour clock.
ALERT_HOURS_PARAM = 'ar_attendance.terminal_alert_hours'
DEFAULT_ALERT_HOURS = (8, 24)
LINK_STALE_HOURS = 24


class RetailBiometricDevice(models.Model):
    """One physical fingerprint terminal.

    There are ten of them: one per branch plus one in head office, and the branch count grows, so
    nothing here is keyed to a fixed number of devices or branches.

    The device is tied to a department rather than to a work location even though both exist. The
    department is the branch's identity in this database -- work locations are derived from it by
    ar_hr -- so pointing at the department keeps a single source of truth and survives a
    work location being archived and recreated.
    """
    _name = 'retail.biometric.device'
    _description = "Biometric Attendance Device"
    _order = 'department_id, name'

    name = fields.Char(required=True, help="How staff refer to the terminal, e.g. 'Maryoutia - main door'.")
    active = fields.Boolean(default=True, help="Archive a terminal that has been taken out of service.")

    # The serial number is how a pushing device identifies itself: it is the only field in the
    # payload that is guaranteed present before we know which employee punched. Unique, because two
    # terminals claiming one serial would silently file each other's punches.
    serial_number = fields.Char(
        required=True,
        copy=False,
        help="Printed on the label behind the terminal. The device sends this with every punch, so "
             "it has to match exactly.",
    )

    department_id = fields.Many2one(
        'hr.department',
        string="Branch",
        required=True,
        ondelete='restrict',
        help="The branch this terminal stands in. Its punches are recorded under the "
             "same branch.",
    )
    work_location_id = fields.Many2one(
        'hr.work.location',
        string="Work Location",
        compute='_compute_work_location_id',
        store=True,
        readonly=True,
        help="Filled from the branch, which ar_hr keeps in step with the department.",
    )

    # Brand and model are deliberately free text: the terminals were bought before this project and
    # nobody has read the labels yet. Once they are known this may become a Selection that drives
    # the protocol, but guessing the list now would only have to be undone.
    brand = fields.Char(help="Manufacturer, e.g. ZKTeco, Hikvision, Suprema.")
    device_model = fields.Char(string="Model", help="Model name exactly as printed on the label.")

    # Three fields, one secret. `comm_key` is the secret itself and is gated on the device
    # administrator group; the other two carry no secret at all, so everyone who may see the
    # registry can tell whether a branch is wired up and what IT still has to supply.
    comm_key = fields.Char(
        string="Comm Key",
        compute='_compute_comm_key',
        groups='ar_attendance.group_device_administrator',
        help="The shared secret the terminal quotes when it pushes punches. Read from the server "
             "environment, never stored here and never editable from this screen: the .env file on "
             "the server is the only source. Changing it there needs a container restart.",
    )
    comm_key_env_var = fields.Char(
        string="Environment Variable",
        compute='_compute_comm_key_env_var',
        help="The exact variable name to add to deploy/.env on the server for this terminal. "
             "Derived from the serial number, so it changes if the serial is corrected.",
    )
    comm_key_state = fields.Selection(
        [('configured', "Configured"), ('missing', "Awaiting Comm Key")],
        string="Comm Key",
        compute='_compute_comm_key_state',
        search='_search_comm_key_state',
        help="Whether this terminal's comm key has been supplied on the server. A terminal that is "
             "still awaiting one cannot be connected, and will reject every push.",
    )

    # The branch agent's credential for posting punches. Held the same way as the comm key and for
    # the same reason: it is an access secret, so it lives in the server environment and never in
    # this database or this repository.
    agent_key = fields.Char(
        string="Agent Key",
        compute='_compute_agent_key',
        groups='ar_attendance.group_device_administrator',
        help="The secret the branch collection agent quotes when it posts punches to this server. "
             "Not the terminal's comm key -- a different secret guarding a different door.",
    )
    agent_key_env_var = fields.Char(
        string="Agent Key Variable",
        compute='_compute_agent_key_env_var',
        help="The exact variable name to add to .env on the server for this terminal's agent.",
    )
    agent_key_state = fields.Selection(
        [('configured', "Configured"), ('missing', "Awaiting Agent Key")],
        string="Agent Key",
        compute='_compute_agent_key_state',
        search='_search_agent_key_state',
        help="Whether a collection agent has been issued a key for this terminal. Until one is, "
             "the endpoint refuses everything this terminal's agent sends.",
    )

    ip_address = fields.Char(
        string="Last Known IP",
        readonly=True,
        help="Recorded from the last punch received. Informational only -- branches are on dynamic "
             "addresses, so this is never used to reach the device.",
    )
    last_seen = fields.Datetime(
        readonly=True,
        help="When this terminal last delivered successfully. A branch that stops reporting is "
             "the failure this field exists to make visible. Read it together with the address "
             "beside it: any accepted delivery stamps this, a test from the server included, so "
             "the time alone does not say the branch was the one that connected.",
    )
    link_state = fields.Selection(
        [('fresh', "Connected"), ('stale', "Quiet"), ('silent', "Stopped")],
        string="Link",
        compute='_compute_link_state',
        help="Connected: a delivery arrived within the last hour. Quiet: the last one was between "
             "one hour and a day ago. Stopped: more than a day, or none ever. Worked out when the "
             "record is read, so it is never a day old. The agent only posts when there are new "
             "punches, which makes this the time since the last scan reached us, not a test of "
             "the connection: a branch that is shut overnight reads Quiet by morning.",
    )
    silence_reported = fields.Boolean(
        string="Silence Reported",
        readonly=True,
        copy=False,
        help="Set when this terminal was reported as having stopped delivering, and cleared the "
             "next time it delivers. It is what keeps one outage to one notification.",
    )
    agent_seen = fields.Datetime(
        string="Agent Last Reported", readonly=True,
        help="When the branch agent last reported a run, whether or not anybody had scanned. "
             "It reports every quarter of an hour while the branch PC is on.")
    agent_error = fields.Char(
        string="Last Problem", readonly=True,
        help="What went wrong on the agent's last run, in its own words; empty when it went well.")
    agent_problem_since = fields.Datetime(readonly=True)
    agent_version = fields.Char(
        string="Agent Version", readonly=True,
        help="The release the branch agent runs. Agents of 2026-11-19 and later update themselves "
             "from this server; an older one has to be installed again once at the branch.")
    terminal_ip = fields.Char(
        string="Terminal Address", readonly=True,
        help="The address on the branch's network where the agent last reached the terminal. "
             "When the router gives the terminal a new one, the agent finds it there by its serial.")
    agent_note = fields.Char(
        string="Agent Note", readonly=True,
        help="Something the agent noticed that is not a failure, such as the terminal answering "
             "at another address than the one in its config.")
    log_records = fields.Integer(
        string="Records on the Terminal", readonly=True,
        help="How many attendance records the terminal is holding, as of the agent's last run.")
    log_capacity = fields.Integer(string="Terminal Capacity", readonly=True)
    log_used = fields.Float(string="Memory Used (%)", compute='_compute_log_used')
    log_cleared_on = fields.Datetime(
        string="Log Last Cleared", readonly=True,
        help="When the agent last emptied the terminal's log, after this server had confirmed it "
             "held every record of it.")
    health = fields.Selection(
        [('ok', "Working"), ('device', "Terminal not answering"),
         ('agent', "Branch PC not reporting"), ('unknown', "Agent not updated yet")],
        string="Status", compute='_compute_health')
    health_alerted = fields.Boolean(readonly=True, copy=False)
    punch_count = fields.Integer(compute='_compute_punch_count', string="Punches")
    enrolment_ids = fields.One2many(
        'retail.device.enrolment', 'device_id', string="Enrolled Staff",
        help="Who each number on this terminal belongs to. The pairing is per terminal: the same "
             "number on another terminal is a different enrolment and very often another person.",
    )

    note = fields.Text()

    # models.Constraint, not the _sql_constraints list that Odoo used up to 18: the old form is
    # ignored without a word in 19, so the index is simply never created and every duplicate is
    # accepted. Caught here only because a test asserted the duplicate was refused.
    _serial_number_uniq = models.Constraint(
        'unique (serial_number)',
        "Another terminal is already registered with this serial number.",
    )

    @api.depends('department_id')
    def _compute_work_location_id(self):
        locations = self.env['hr.work.location'].with_context(active_test=False)
        for device in self:
            match = locations.search([('name', '=', device.department_id.name)], limit=1) \
                if device.department_id else locations.browse()
            device.work_location_id = match

    @api.model
    def _link_state_at(self, last_seen, now):
        """The state for a last-seen time, given the clock. `now` is a parameter so the two cut-off
        hours can be tested exactly instead of racing the wall clock."""
        if not last_seen:
            return 'silent'
        age = now - last_seen
        if age <= timedelta(hours=LINK_FRESH_HOURS):
            return 'fresh'
        if age <= timedelta(hours=LINK_STALE_HOURS):
            return 'stale'
        return 'silent'

    @api.depends('last_seen')
    def _compute_link_state(self):
        now = fields.Datetime.now()
        for device in self:
            device.link_state = self._link_state_at(device.last_seen, now)

    @api.depends('agent_seen', 'agent_error')
    def _compute_health(self):
        now = fields.Datetime.now()
        for device in self:
            device.health = device._health_at(now)

    def _health_at(self, now):
        self.ensure_one()
        if not self.agent_seen:
            return 'unknown'
        if now - self.agent_seen > timedelta(minutes=AGENT_FRESH_MINUTES):
            return 'agent'
        return 'device' if self.agent_error else 'ok'

    def _problem_since(self, now):
        """When the current problem started, for the alert's half hour and its message."""
        self.ensure_one()
        health = self._health_at(now)
        if health == 'agent':
            return self.agent_seen
        if health == 'device':
            return self.agent_problem_since or self.agent_seen
        return False

    @api.depends('log_records', 'log_capacity')
    def _compute_log_used(self):
        for device in self:
            device.log_used = (100.0 * device.log_records / device.log_capacity
                               if device.log_capacity else 0.0)

    def _stalest(self):
        """The terminal that speaks for a group of them: the one furthest into silence.

        A branch light has to show a fault in any of its terminals. Taking the freshest would let
        a working door hide a dead one, and the people who use the dead one would have no
        punches and no warning. A terminal that never reported sorts before any that did.
        """
        return min(self, key=lambda device: device.last_seen or datetime.min)

    def _compute_punch_count(self):
        # read_group rather than a loop of searches: ten devices is nothing, but this model is read
        # on every list view and the punch table is the one that grows without limit.
        counts = dict(self.env['retail.attendance.punch']._read_group(
            [('device_id', 'in', self.ids)], ['device_id'], ['__count'],
        ))
        for device in self:
            device.punch_count = counts.get(device, 0)

    @api.constrains('serial_number')
    def _check_serial_number_not_blank(self):
        # required=True still admits a string of spaces, and a blank serial would match every
        # device that has not been given one yet.
        for device in self:
            if not (device.serial_number or '').strip():
                raise ValidationError(_("The serial number cannot be blank."))

    def _secret_env_var(self, prefix):
        """Name of the environment variable holding one of this terminal's secrets.

        Derived from the serial rather than from the database id so the value is stable across a
        rebuild, and readable by whoever edits .env without having to look anything up. Serials are
        upper-cased and anything outside [A-Z0-9] becomes an underscore, because an environment
        variable name has to survive the shell.
        """
        self.ensure_one()
        serial = _SERIAL_UNSAFE.sub('_', (self.serial_number or '').strip().upper())
        return f'{prefix}{serial}' if serial else ''

    def _resolve_secret(self, prefix):
        """The configured secret, or '' when the server has not been given one.

        The lstrip of U+FEFF is not decoration. These values get pasted into .env from files
        produced on Windows, which prefixes them with a byte-order mark; str.strip does not
        remove it, and the result is a secret that is invisibly one character longer than the one
        anybody can see. It cost a debugging session here already.
        """
        self.ensure_one()
        variable = self._secret_env_var(prefix)
        if not variable:
            return ''
        return (os.environ.get(variable) or '').strip().lstrip('﻿').strip()

    def _verify_secret(self, prefix, candidate):
        """Does `candidate` match the secret held under `prefix` for this terminal?

        Two refusals matter more than the match itself:

        * A terminal with nothing configured refuses everything. Returning True for a blank
          candidate against a blank expectation would turn every unconfigured terminal into an
          open door, which is exactly the shape of failure this project keeps finding: correct
          looking, silent, and wrong.
        * compare_digest rather than ==, so a wrong secret takes the same time to reject however
          much of its prefix was right.
        """
        self.ensure_one()
        expected = self._resolve_secret(prefix)
        if not expected:
            return False
        # Compared as bytes, not as str. compare_digest refuses str arguments that are not pure
        # ASCII and raises TypeError -- so a single non-ASCII byte in the header turned a routine
        # rejection into a 500, which is both a worse answer and a way to make the endpoint throw
        # on demand. Bytes have no such restriction and the comparison stays constant-time.
        return hmac.compare_digest(
            expected.encode('utf-8'),
            (candidate or '').strip().encode('utf-8'),
        )

    def _comm_key_env_var(self):
        return self._secret_env_var(_COMM_KEY_ENV_PREFIX)

    def _resolve_comm_key(self):
        return self._resolve_secret(_COMM_KEY_ENV_PREFIX)

    def _agent_key_env_var(self):
        return self._secret_env_var(_AGENT_KEY_ENV_PREFIX)

    def _resolve_agent_key(self):
        return self._resolve_secret(_AGENT_KEY_ENV_PREFIX)

    @api.depends('serial_number')
    def _compute_comm_key_env_var(self):
        for device in self:
            device.comm_key_env_var = device._comm_key_env_var() or False

    @api.depends('serial_number')
    def _compute_comm_key(self):
        # The environment is only read at process start, so this does not depend on anything Odoo
        # can invalidate. serial_number is the real dependency: correct a serial and the key this
        # terminal looks for changes with it.
        for device in self:
            device.comm_key = device._resolve_comm_key() or False

    @api.depends('serial_number')
    def _compute_comm_key_state(self):
        for device in self:
            device.comm_key_state = 'configured' if device._resolve_comm_key() else 'missing'

    @api.depends('serial_number')
    def _compute_agent_key_env_var(self):
        for device in self:
            device.agent_key_env_var = device._agent_key_env_var() or False

    @api.depends('serial_number')
    def _compute_agent_key(self):
        for device in self:
            device.agent_key = device._resolve_agent_key() or False

    @api.depends('serial_number')
    def _compute_agent_key_state(self):
        for device in self:
            device.agent_key_state = 'configured' if device._resolve_agent_key() else 'missing'

    def _search_secret_state(self, prefix, operator, value):
        """Shared body for the two state searches.

        Neither value is stored, so without a search method Odoo cannot filter on them at all. The
        device table holds one row per terminal, so reading all of them costs less than the query
        planner would.
        """
        if operator not in ('=', '!=') or value not in ('configured', 'missing'):
            raise ValidationError(_("Key status can only be searched for equality."))
        wanted = value if operator == '=' else ('missing' if value == 'configured' else 'configured')
        devices = self.with_context(active_test=False).search([])
        matching = devices.filtered(
            lambda d: ('configured' if d._resolve_secret(prefix) else 'missing') == wanted
        )
        return [('id', 'in', matching.ids)]

    def _search_comm_key_state(self, operator, value):
        """Makes "which branches is IT still owing us a key for?" an actual query."""
        return self._search_secret_state(_COMM_KEY_ENV_PREFIX, operator, value)

    def _search_agent_key_state(self, operator, value):
        return self._search_secret_state(_AGENT_KEY_ENV_PREFIX, operator, value)

    def _check_comm_key(self, candidate):
        """Does `candidate` match this terminal's configured comm key?

        Quoted at the terminal by the collection agent. See _verify_secret for why an unconfigured
        terminal refuses everything rather than accepting everything.
        """
        return self._verify_secret(_COMM_KEY_ENV_PREFIX, candidate)

    def _check_agent_key(self, candidate):
        """Does `candidate` match the key issued to this terminal's collection agent?

        This is the one that guards Odoo. Deliberately not the comm key: whoever can read a
        terminal must not thereby be able to write into the attendance record.
        """
        return self._verify_secret(_AGENT_KEY_ENV_PREFIX, candidate)

    def _update_last_seen(self, ip_address=None):
        """Stamp the terminal as alive. Called whenever it delivers punches.

        The address is written alongside the time because the time alone cannot answer the
        question people actually ask of this field. Any successful delivery stamps it, including
        one made by hand from the server while testing -- so a branch whose agent is still failing
        can read a fresh "last seen" and conclude it is fine. That happened twice before the
        address was recorded, and both times the reading was reasonable: the field said something
        had authenticated, and nothing said it was not the branch.

        sudo because the caller may be the unauthenticated push endpoint later on: the device
        proves itself with its serial, not with an Odoo login, so it has no rights of its own.
        """
        if self:
            values = {'last_seen': fields.Datetime.now(), 'silence_reported': False}
            if ip_address:
                values['ip_address'] = ip_address
            self.sudo().write(values)

    # ------------------------------------------------------------------ the agent's own report

    def _record_agent_status(self, payload, ip_address=None):
        """Store how the branch agent's run went (see the agent's report_status)."""
        self.ensure_one()
        now = fields.Datetime.now()
        ok = payload.get('ok') is True
        error = payload.get('error')
        values = {
            'agent_seen': now,
            'agent_error': False if ok else (str(error or "") or "unknown problem")[:300],
            'agent_problem_since': False if ok else (self.agent_problem_since or now),
        }
        for key, field in (('records', 'log_records'), ('capacity', 'log_capacity')):
            value = payload.get(key)
            if isinstance(value, int) and not isinstance(value, bool) and value >= 0:
                values[field] = value
        if payload.get('cleared') is True:
            values['log_cleared_on'] = now
        if ip_address:
            values['ip_address'] = ip_address
        # Agents of and later also say which release they are, where they reached the terminal and
        # anything worth knowing that is not a failure. Older ones send none of it, and what they
        # last said stays.
        for key, field in (('agent_version', 'agent_version'), ('terminal_ip', 'terminal_ip')):
            value = payload.get(key)
            if isinstance(value, str) and value.strip():
                values[field] = value.strip()[:64]
        if 'agent_version' in payload:
            note = payload.get('note')
            values['agent_note'] = note.strip()[:300] if isinstance(note, str) and note.strip() else False
        # A clean run means the terminal was read and everything on it is here: a delivery, even
        # with nobody scanning. The today board, the judged day and the alerts read last_seen as
        # "delivered"; stamped by punches alone, a quiet hour left a working branch's people
        # "waiting for the terminal" all morning.
        if ok:
            values.update(last_seen=now, silence_reported=False)
        self.sudo().write(values)

    def _verify_terminal_log(self, payload):
        """Whether the punches stored for this terminal are exactly the terminal's log.

        The agent sends the log as a count and a hash of its (number, UTC second) pairs between its
        first and last record; the same is worked out here from the punches stored for this
        terminal over those seconds. Only a match lets the agent clear the terminal, so a punch
        that never arrived, or one deleted here since, keeps the log on the terminal.
        """
        self.ensure_one()
        count = int(payload['count'])
        digest = str(payload['digest'])
        first = fields.Datetime.to_datetime(str(payload['first']))
        last = fields.Datetime.to_datetime(str(payload['last']))
        if count <= 0 or not (first and last):
            return {'match': False, 'server_count': 0}
        # Archived scans are still on the terminal, and a scan corrected here is there at the time
        # the terminal recorded: both are counted as the terminal holds them.
        stored = self.env['retail.attendance.punch'].sudo().with_context(
            active_test=False).search_read(
            [('device_id', '=', self.id),
             '|', '&', ('terminal_time', '=', False),
                       '&', ('punch_time', '>=', first), ('punch_time', '<=', last),
                  '&', ('terminal_time', '>=', first), ('terminal_time', '<=', last)],
            ['device_user_id', 'punch_time', 'terminal_time'])
        keys = sorted({"%s|%s" % (row['device_user_id'].strip(),
                                  (row['terminal_time'] or row['punch_time']).strftime(
                                      '%Y-%m-%d %H:%M:%S'))
                       for row in stored})
        ours = hashlib.sha256("\n".join(keys).encode('utf-8')).hexdigest()
        return {'match': len(keys) == count and hmac.compare_digest(ours, digest),
                'server_count': len(keys)}

    # ------------------------------------------------------------------ cut off, told within the half hour

    @api.model
    def _alert_hours(self):
        raw = self.env['ir.config_parameter'].sudo().get_param(ALERT_HOURS_PARAM) or ""
        try:
            start, end = (int(part) for part in raw.split('-'))
            if 0 <= start < end <= 24:
                return start, end
        except ValueError:
            pass
        return DEFAULT_ALERT_HOURS

    @api.model
    def _cron_report_terminal_health(self):
        """Tell HR and the branch about a terminal cut off for half an hour in working hours, once,
        and again when it is back. Only terminals whose agent reports (agent_seen set) take part:
        the older agents are covered by the silence report above."""
        now = fields.Datetime.now()
        Daily = self.env['ar.daily.attendance']
        hour = Daily._local(now, Daily._local_timezone()).hour
        start, end = self._alert_hours()
        in_hours = start <= hour < end
        devices = self.sudo().search([('agent_seen', '!=', False)])
        down, back = self.browse(), self.browse()
        for device in devices:
            since = device._problem_since(now)
            if since and not device.health_alerted and in_hours \
                    and now - since >= timedelta(minutes=HEALTH_ALERT_MINUTES):
                down |= device
            elif not since and device.health_alerted:
                back |= device
        if down:
            self._notify_health(down, now)
            down.write({'health_alerted': True})
        if back:
            self._notify_health(back, now, back=True)
            back.write({'health_alerted': False})
        return len(down), len(back)

    def _health_line(self, env, now):
        self.ensure_one()
        when = self.env['ar.daily.attendance']._local(
            self._problem_since(now), self.env['ar.daily.attendance']._local_timezone())
        if self._health_at(now) == 'agent':
            return env._("%(terminal)s: the branch PC has not reported since %(time)s",
                         terminal=self.name, time=when.strftime('%H:%M'))
        return env._("%(terminal)s: the terminal is not answering since %(time)s (%(problem)s)",
                     terminal=self.name, time=when.strftime('%H:%M'), problem=self.agent_error)

    @api.model
    def _notify_health(self, devices, now, back=False):
        """A chat message to the overseers, in the reader's language."""
        Board = self.env['retail.task.board']
        for user in self._silence_overseers():
            try:
                env = self.with_context(lang=user.lang or 'ar_001').env
                if back:
                    title = env._("Retail Chain · fingerprint terminal back")
                    lines = [env._("%(terminal)s is reporting again", terminal=device.name)
                             for device in devices]
                    closing = env._("The scans made meanwhile have arrived.")
                else:
                    title = env._("Retail Chain · fingerprint terminal cut off")
                    lines = [device._health_line(env, now) for device in devices]
                    closing = env._("The agent keeps retrying every quarter of an hour. If it "
                                    "stays off, check that the terminal and the branch PC are on "
                                    "and their network cable is in.")
                body = Markup('<p>%s</p><ul>%s</ul><p>%s</p>') % (
                    title, Markup('').join(Markup('<li>%s</li>') % line for line in lines),
                    closing)
                Board._retail_chat(user, body, push={
                    'title': title, 'body': "\n".join(lines),
                    'badge': Board._retail_badge_for(user),
                })
            except Exception:  # noqa: BLE001 -- one reader's failure must not silence the rest
                _logger.exception("retail: terminal health message failed for user %s", user.id)

    # ------------------------------------------------------------------ a terminal that went quiet

    @api.model
    def _silent_hours(self):
        try:
            hours = float(self.env['ir.config_parameter'].sudo().get_param(
                SILENT_HOURS_PARAM, DEFAULT_SILENT_HOURS))
        except (TypeError, ValueError):
            hours = DEFAULT_SILENT_HOURS
        return hours if hours > 0 else DEFAULT_SILENT_HOURS

    @api.model
    def _silent_domain(self, hours=None):
        """Terminals past the threshold. One definition for the hourly report and My
        Tasks, so the two never disagree about which terminal is off. A terminal that
        has never delivered is not in it: see _cron_report_silent_terminals."""
        hours = hours or self._silent_hours()
        return [('last_seen', '!=', False),
                ('last_seen', '<', fields.Datetime.now() - timedelta(hours=hours))]

    @api.model
    def _silence_overseers(self):
        """Everybody who follows the terminals up: the device administrators, HR and the
        operations manager. They call the branch, which has no login."""
        users = self.env['res.users']
        for xmlid in ('ar_attendance.group_device_administrator', 'hr.group_hr_user',
                      'ar_hr.group_operations_manager'):
            group = self.env.ref(xmlid, raise_if_not_found=False)
            if group:
                users |= group.sudo().all_user_ids
        # admin and __system__ belong to almost every group by construction, so counting them
        # would make this look delivered when nobody real was told.
        return users.filtered(lambda user: user.id > 2 and user.active and not user.share)

    def _last_heard(self):
        """The last delivery on the company's wall clock, with the date: twelve hours of silence
        is often yesterday."""
        self.ensure_one()
        Daily = self.env['ar.daily.attendance']
        return Daily._local(self.last_seen, Daily._local_timezone()).strftime('%Y-%m-%d %H:%M')

    def _silence_reason(self, env):
        """Why the terminal is silent, in words somebody can act on, or '' when unknown.

        The agent reports every quarter hour whether or not anybody scanned, so its own silence
        means the PC is off, asleep or offline; an agent that reports but cannot reach the
        terminal says so, with its error."""
        self.ensure_one()
        health = self._health_at(fields.Datetime.now())
        if health == 'agent':
            return env._("the branch PC is off, asleep or has no internet: nothing has come from "
                         "it since %(time)s", time=self._local_time(self.agent_seen))
        if health == 'device':
            return env._("the branch PC is on but cannot reach the terminal (%(error)s): check "
                         "its power and network cable", error=self.agent_error or '?')
        return ''

    def _silence_line(self, env, line):
        reason = self._silence_reason(env)
        return "%s: %s" % (line, reason) if reason else line

    def _local_time(self, when):
        Daily = self.env['ar.daily.attendance']
        return Daily._local(when, Daily._local_timezone()).strftime('%Y-%m-%d %H:%M') if when else '?'

    @api.model
    def _cron_report_silent_terminals(self):
        """Tell the branch and the people who follow it up about terminals that stopped delivering.

        Once per outage: the flag set here is cleared by the next delivery, so a terminal that
        stays down is reported once and not every hour, and one that comes back and fails again is
        reported again.

        A terminal that has never delivered is left out. Branches that have not opened yet have
        registered terminals with no deliveries, and reporting them every day as broken would
        teach everybody to ignore the message before it ever meant anything.
        """
        hours = self._silent_hours()
        silent = self.sudo().search(self._silent_domain(hours)
                                    + [('silence_reported', '=', False)])
        if not silent:
            return 0
        self._notify_silent(silent, hours)
        silent.write({'silence_reported': True})
        _logger.info("retail: %d terminal(s) silent for over %s hours reported",
                     len(silent), hours)
        return len(silent)

    @api.model
    def _notify_silent(self, devices, hours):
        """A chat message and a phone notification, each in the overseer's own
        language."""
        Board = self.env['retail.task.board']
        overseers = self._silence_overseers()
        if not overseers:
            _logger.warning("retail: %d silent terminal(s) and nobody to tell", len(devices))
            return False

        told = False
        for user in overseers:
            try:
                env = self.with_context(lang=user.lang or 'ar_001').env
                lines = [device._silence_line(env, "%s (%s) — %s" % (
                    device.name, device.department_id.name, device._last_heard()))
                    for device in devices]
                body = Markup('<p>%s</p><ul>%s</ul>') % (
                    env._("%(count)s terminal(s) have delivered no punches for over %(hours)s "
                          "hours. Scans made on them since wait on the terminal and arrive once "
                          "the branch agent can reach it and this server again.",
                          count=len(devices), hours=hours),
                    Markup('').join(Markup('<li>%s</li>') % line for line in lines))
                Board._retail_chat(user, body, push={
                    'title': env._("A fingerprint terminal has stopped reporting"),
                    'body': "\n".join(lines),
                    'action': 'ar_attendance.action_silent_terminals',
                    'badge': Board._retail_badge_for(user),
                })
                told = True
            except Exception:  # noqa: BLE001
                _logger.exception("retail: silent-terminal alert failed for user %s", user.id)
        return told

    def action_view_punches(self):
        self.ensure_one()
        return {
            'type': 'ir.actions.act_window',
            'name': _("Punches"),
            'res_model': 'retail.attendance.punch',
            'view_mode': 'list,form',
            'domain': [('device_id', '=', self.id)],
            'context': {'default_device_id': self.id},
        }
