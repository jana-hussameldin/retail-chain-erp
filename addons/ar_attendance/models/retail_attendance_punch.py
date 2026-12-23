import json
import logging
from datetime import datetime, time
from zoneinfo import ZoneInfo

from odoo import _, api, fields, models
from odoo.exceptions import UserError, ValidationError

_logger = logging.getLogger(__name__)


class RetailAttendancePunch(models.Model):
    """One raw scan as the terminal reported it, kept exactly as received.

    Why this exists at all, rather than writing straight into hr.attendance:

    A terminal reports events, not attendance. It sends the same punch again after the branch
    internet comes back, it sends a finger that belongs to nobody in this database yet, it sends a
    check-out with no check-in because someone left through the back door. hr.attendance cannot
    represent any of that -- it wants a clean check_in/check_out pair. Writing directly into it
    would mean deciding what a malformed event means at the moment it arrives, with no way to
    revisit the decision once the original is gone.

    So the raw event is stored first and pairing happens afterwards, from data that is still here to
    be re-read. When the pairing rules change -- and they will, because HR has not given us the
    shift rules yet -- the history can be rebuilt instead of being wrong forever.
    """
    _name = 'retail.attendance.punch'
    _description = "Raw Biometric Punch"
    _order = 'punch_time desc, id desc'

    device_id = fields.Many2one(
        'retail.biometric.device',
        string="Device",
        required=True,
        ondelete='restrict',
        index=True,
        help="Which terminal reported this. Never blank: a punch whose origin is unknown cannot be "
             "trusted or traced.",
    )
    # Copied from the device at creation, deliberately not a related field. A stored related field
    # still recomputes when its source changes, so moving a terminal to another branch next year
    # would silently rewrite where last year's punches happened -- and the branch is what the record
    # rules filter on, so that rewrite would also move who is allowed to see them.
    department_id = fields.Many2one(
        'hr.department',
        string="Branch",
        index=True,
        readonly=True,
        help="The branch the terminal stood in when this punch was taken. Fixed at that moment, so "
             "relocating the terminal later does not rewrite history.",
    )

    active = fields.Boolean(
        string="In Use", default=True,
        help="Unticked to put a punch beyond the reach of the calculations without destroying it. "
             "The scan stays readable and stays attributed to whoever made it; it simply stops "
             "being an input.",
    )
    # Archiving rather than a state, and rather than a deletion. A punch is evidence, so deleting
    # one loses a fact nothing else records. But a period that has been superseded must not keep
    # feeding the engines either, or reprocessing quietly rebuilds attendance and deductions
    # somebody deliberately discarded. `active` does that without a single special case anywhere
    # else: Odoo excludes archived rows from every search by default, so the pairing cron, the daily
    # fold and the unknown-number report all stop seeing them because of what they already do, not
    # because each was taught about a new state. A new state value would have had to be added to
    # every one of those filters by hand, and the one that got missed would be the one that
    # mattered.

    # The identifier the employee is enrolled under on the terminal. Char, not a number: some
    # terminals zero-pad and some do not, and '007' and '7' must not be allowed to look equal.
    device_user_id = fields.Char(
        string="Device User ID",
        required=True,
        index=True,
        help="The employee's number on the terminal itself. Matched against the employee badge ID.",
    )
    employee_id = fields.Many2one(
        'hr.employee',
        string="Employee",
        index=True,
        ondelete='restrict',
        help="Resolved from the device user ID. Empty means nobody in this database is enrolled "
             "under that number -- the punch is kept regardless, because it is evidence.",
    )

    punch_time = fields.Datetime(
        required=True,
        index=True,
        help="When the finger was read, in UTC. This is the terminal's clock, not the server's.",
    )
    punch_type = fields.Selection(
        selection=[
            ('in', "Check In"),
            ('out', "Check Out"),
            ('unknown', "Unspecified"),
        ],
        required=True,
        default='unknown',
        index=True,
        help="First scan of the employee's day is a check-in; every later scan that day is a "
             "check-out. The terminal itself reports nothing useful here (it sends 'unknown'), so "
             "the direction is derived from the order of the day's scans, not read off the device. "
             "A scan nobody is enrolled under stays 'Unspecified', because a day cannot be ordered "
             "for a person who is not known yet.",
    )

    def _retail_assign_direction(self):
        """First scan of a person's day is a check-in, the rest are check-outs.

        Derived, because the hardware sends 'unknown' for every scan (confirmed on the wire). Done
        per (employee, local day) over ALL that day's scans, not just the ones in hand, because a
        scan that was spooled during an outage can arrive AFTER a later one and become the new
        earliest -- so the whole day has to be re-ordered, exactly like the daily check in/out
        model. A scan with no employee is left 'unknown': a day cannot be ordered for nobody.
        """
        owned = self.filtered(lambda p: p.employee_id and p.state not in ('error',))
        if not owned:
            return
        # The company timezone the whole module shares, read as the pairing reads it: a typo or a
        # trailing space in the setting falls back to Cairo rather than failing every scan.
        tz = self.env['retail.attendance.punch']._pairing_settings()['tz']

        # the set of (employee, local day) these scans touch
        touched = set()
        for punch in owned:
            local = punch.punch_time.replace(tzinfo=ZoneInfo('UTC')).astimezone(tz).date()
            touched.add((punch.employee_id.id, local))

        Punch = self.env['retail.attendance.punch'].sudo()
        for employee_id, local_day in touched:
            start = datetime.combine(local_day, time.min, tzinfo=tz).astimezone(
                ZoneInfo('UTC')).replace(tzinfo=None)
            end = datetime.combine(local_day, time.max, tzinfo=tz).astimezone(
                ZoneInfo('UTC')).replace(tzinfo=None)
            day_punches = Punch.search([
                ('employee_id', '=', employee_id),
                ('punch_time', '>=', start), ('punch_time', '<=', end),
                ('state', '!=', 'error'),
            ], order='punch_time')
            for index, punch in enumerate(day_punches):
                # A paired scan's direction was settled by its pair, which knows about shifts that
                # cross midnight. The calendar-day guess would turn a 02:00 check-out into the
                # "check-in" of the new date the moment another scan arrived that day.
                if punch.state == 'processed':
                    continue
                wanted = 'in' if index == 0 else 'out'
                if punch.punch_type != wanted:
                    punch.punch_type = wanted

    state = fields.Selection(
        selection=[
            ('new', "New"),
            ('matched', "Matched"),
            ('processed', "Processed"),
            ('unmatched', "Unknown Employee"),
            # HR said the number is nobody's to link: a test scan, the technician, a visitor. Out of
            # every unknown count, and back to unknown, or matched, the moment somebody is enrolled
            # under it.
            ('ignored', "Not an Employee"),
            ('review', "Needs Review"),
            ('error', "Error"),
        ],
        required=True,
        default='new',
        index=True,
        # No tracking=True here, though it was declared for a long time: this model does not
        # inherit mail.thread, so Odoo ignored the parameter and logged a warning on every single
        # registry load. A punch is evidence rather than a conversation -- it is never edited, and
        # where it got to is already traceable through attendance_id and the pairing warning. The
        # choice was between deleting a flag that did nothing and bolting a chatter onto 5119 rows
        # of machine output to make it true.
        help="Where this punch got to. Anything not 'Processed' is work still owed. "
             "'Needs Review' is a pairing problem -- a missing check-out, or a gap too long to be "
             "one shift. 'Error' is a fault in the punch itself, normally a terminal clock.",
    )
    error_message = fields.Text(readonly=True)
    # Quarantined by a fault of the server's own -- a setting, a bug -- not of the scan: tried again
    # by the pairing run until it goes through. A typo in the timezone setting quarantined every
    # scan of every branch, the agent counted them delivered, and nothing ever put them back. A
    # clock fault (a ValidationError) is the scan's own and stays.
    retry_intake = fields.Boolean(readonly=True, copy=False, index=True)

    # The untouched payload. Costs storage and answers every "but what did the device actually
    # send" argument that would otherwise be unanswerable.
    raw_payload = fields.Text(
        readonly=True,
        help="Exactly what the terminal sent, before any interpretation.",
    )
    # The terminal still holds the time it recorded. When the time here is corrected, a replay of
    # its log must still find this scan, and the log check must still count it, or the scan comes
    # back as a second one.
    terminal_time = fields.Datetime(
        readonly=True, index=True, copy=False,
        help="The time the terminal recorded, in UTC, when the punch time was corrected "
             "afterwards. Empty while the two are the same.",
    )
    device_local_time = fields.Char(
        compute='_compute_from_payload', string="Device Local Time",
        help="The time on the terminal's own clock when the finger was read -- the local time the "
             "employee actually saw, before it was converted to UTC for storage.",
    )
    device_status_code = fields.Char(
        compute='_compute_from_payload', string="Device Status Code",
        help="The raw status/verification code the terminal reported. Technical; kept for support.",
    )

    @api.depends('raw_payload')
    def _compute_from_payload(self):
        """Pull the two useful values out of the raw JSON so a person never has to read it.

        Everything else the terminal sends is either shown already (the number, the time) or is a
        device code nobody acts on, so only the local clock time and the status are surfaced; the
        untouched JSON stays, but behind developer mode.
        """
        import json
        for punch in self:
            local = status = False
            if punch.raw_payload:
                try:
                    data = json.loads(punch.raw_payload)
                    local = data.get('device_local_time') or False
                    status = data.get('status')
                    status = str(status) if status not in (None, False) else False
                except (ValueError, TypeError):
                    local = status = False
            punch.device_local_time = local
            punch.device_status_code = status

    # Indexed: every lookup by attendance, and Postgres's own ON DELETE SET NULL when an attendance
    # is unwound, read the whole table without it -- 50,887 rows after one year, growing.
    attendance_id = fields.Many2one(
        'hr.attendance',
        string="Attendance",
        readonly=True,
        index=True,
        ondelete='set null',
        help="The attendance record this punch ended up in, once pairing has run.",
    )
    # Pairing and judging ask for one person's scans over a few days, about ten times per day
    # judged; two single-column indexes answered it by reading every scan the busiest person ever
    # made.
    _employee_time_idx = models.Index("(employee_id, punch_time)")
    # Pairing asks for the scans still waiting -- in use, matched or parked, no attendance yet --
    # and filtered the rest out only after reading every unpaired scan ever stored: 27.9 ms at two
    # years, growing month by month, against 0.81 ms with this. "active IS TRUE" belongs in the
    # condition: without it the planner cannot use the index for the default active filter, and
    # the gain disappears.
    _open_scans_idx = models.Index(
        "(employee_id, punch_time) WHERE active IS TRUE AND state IN ('matched', 'review') "
        "AND attendance_id IS NULL")

    # What the screen calls the status. `state` is the pipeline and everything filters and reports
    # on it; this is only how it is worded. A scan that pairing turned into attendance by itself is
    # ordinary attendance. "Converted to attendance" is kept for the scans a person confirmed by
    # hand -- an act with a name on it -- so the two are not read as the same thing. Nothing about
    # matching or pairing depends on this field.
    state_display = fields.Selection(
        [('new', "New"),
         ('matched', "Matched"),
         ('paired', "Normal Attendance"),
         ('manual', "Converted to Attendance"),
         ('unmatched', "Unknown Employee"),
         ('ignored', "Not an Employee"),
         ('review', "Needs Review"),
         ('error', "Error")],
        compute='_compute_state_display', store=True, string="Status",
        help="The status as it is worded on screen. Normal attendance is a check-in and check-out "
             "that matched a known shift and became attendance by themselves. Converted to "
             "attendance is a scan somebody confirmed by hand.")

    @api.depends('employee_id', 'device_user_label', 'device_user_id', 'punch_time')
    def _compute_display_name(self):
        """Who and when, on the local clock -- what the breadcrumb and every link to a scan show,
        instead of "retail.attendance.punch,149464"."""
        tz = self.env['retail.attendance.punch']._pairing_settings()['tz']
        for punch in self:
            who = punch.employee_id.name or punch.device_user_label or punch.device_user_id or ''
            when = punch.punch_time and punch.punch_time.replace(
                tzinfo=ZoneInfo('UTC')).astimezone(tz).strftime('%Y-%m-%d %H:%M') or ''
            punch.display_name = ' - '.join(part for part in (who, when) if part)

    @api.depends('state', 'attendance_id.retail_manually_confirmed')
    def _compute_state_display(self):
        for punch in self:
            if punch.state != 'processed':
                punch.state_display = punch.state
            elif punch.attendance_id.retail_manually_confirmed:
                punch.state_display = 'manual'
            else:
                punch.state_display = 'paired'

    # Idempotency, and the reason the module can survive a branch losing its connection. A terminal
    # that reconnects replays what it buffered, so the same scan arrives more than once. The
    # database refuses the duplicate rather than the import code remembering to. models.Constraint
    # rather than the _sql_constraints list of Odoo 18 and earlier: in 19 the old form is dropped
    # silently, so the index is never built and every replayed punch is accepted as new. That
    # failure is invisible until a branch has an outage and the month's hours double.
    _punch_uniq_per_device = models.Constraint(
        'unique (device_id, device_user_id, punch_time)',
        "This punch has already been recorded for this device.",
    )

    @api.constrains('punch_time')
    def _check_punch_time_not_absurd(self):
        """A terminal with a flat backup battery reports, and it does it silently.

        Left alone those punches land in the table looking like real history and quietly drag any
        date-range report backwards. Rejecting them is wrong -- they are still evidence that
        somebody scanned -- so they are refused only when they are impossible rather than merely
        old, and the clock problem shows up as a rejected write that someone has to look at.
        """
        # A generous window on purpose: a device clock can legitimately drift by minutes, and
        # backdated imports of existing history are expected when the branches are onboarded.
        earliest = fields.Datetime.to_datetime('2020-01-01 00:00:00')
        latest = fields.Datetime.add(fields.Datetime.now(), days=1)
        for punch in self:
            # A punch already marked as an error is quarantined, not history: it is excluded from
            # pairing and from every report, and it exists so somebody can look at it. Refusing to
            # store it would destroy the only evidence that the terminal's clock is wrong -- which
            # is the opposite of what this model is for. Note the gate is the state itself and not
            # a context flag, so a bad timestamp cannot be smuggled in on a punch that still counts.
            if punch.state == 'error':
                continue
            if punch.punch_time < earliest:
                raise ValidationError(_(
                    "Punch time %(when)s is before this system existed, which usually means the "
                    "terminal's clock battery is flat. Fix the clock on device %(device)s, then "
                    "re-send.",
                    when=punch.punch_time, device=punch.device_id.display_name,
                ))
            if punch.punch_time > latest:
                raise ValidationError(_(
                    "Punch time %(when)s is in the future. Check the clock on device %(device)s.",
                    when=punch.punch_time, device=punch.device_id.display_name,
                ))

    @api.model_create_multi
    def create(self, vals_list):
        # Stamp the branch from the device now, once, rather than following the device forever.
        devices = self.env['retail.biometric.device'].browse(
            [v['device_id'] for v in vals_list if v.get('device_id')]
        )
        branch_of = {d.id: d.department_id.id for d in devices}
        for vals in vals_list:
            if not vals.get('department_id') and vals.get('device_id'):
                vals['department_id'] = branch_of.get(vals['device_id'])

        punches = super().create(vals_list)
        punches._resolve_employee()
        punches._retail_assign_direction()
        punches.device_id._update_last_seen()
        return punches

    def write(self, vals):
        # The archived punches (10,492 of them) stay out of every calculation until the owner
        # decides otherwise (house rule 2). HR may write punches, Odoo offers "Unarchive" in the
        # list's Action menu, and pairing has no date limit -- so one click would put a 2025 scan
        # straight back into this month's attendance. Only a deliberate, named restore may. The
        # context key alone was a way past this for anybody: a client sends any context it likes. A
        # restore is code the owner runs, as superuser.
        restore = self.env.su and self.env.context.get('retail_restore_archived_punches')
        if vals.get('active') and not restore \
                and self.filtered(lambda punch: not punch.active):
            raise UserError(_(
                "Archived punches stay out of attendance, pairing and pay until the owner "
                "decides to bring them back. That is the owner's explicit decision, not an "
                "action on this list."))
        # A scan that leaves review is no longer parked for any reason: cleared here rather than
        # at each of the places that release scans, so none of them can forget it.
        if vals.get('state') and vals['state'] != 'review' and 'review_reason' not in vals:
            vals = dict(vals, review_reason=False)
        if vals.get('punch_time') and 'terminal_time' not in vals:
            moved_to = fields.Datetime.to_datetime(vals['punch_time'])
            for punch in self.filtered(lambda p: p.raw_payload and not p.terminal_time
                                       and p.punch_time != moved_to):
                punch.terminal_time = punch.punch_time
        return super().write(vals)

    @api.model
    def _retail_retry_intake(self, limit=5000):
        """Store again, as a fresh scan, every scan quarantined by a fault of the server's own.
        One at a time: one that still fails stays quarantined and waits for the next run."""
        stuck = self.sudo().search([('state', '=', 'error'), ('retry_intake', '=', True)],
                                   order='punch_time', limit=limit)
        stored = 0
        for punch in stuck:
            try:
                with self.env.cr.savepoint():
                    punch.write({'state': 'new', 'error_message': False, 'retry_intake': False})
                    punch._resolve_employee()
                stored += 1
            except Exception:  # noqa: BLE001 -- it stays quarantined and is tried next run
                _logger.exception("retail attendance: scan %s still fails at intake", punch.id)
        if stuck:
            _logger.info("retail attendance: %s of %s quarantined scans stored again",
                         stored, len(stuck))
        return stored

    @api.model
    def _retail_backfill_terminal_time(self):
        """The scans corrected before terminal_time existed: their delivered time is still in raw_payload. Once, by marker."""
        marker = 'ar_attendance.terminal_time_backfilled'
        parameters = self.env['ir.config_parameter'].sudo()
        if parameters.get_param(marker):
            return
        self.flush_model(['punch_time', 'raw_payload', 'terminal_time'])
        self.env.cr.execute("""
            SELECT id, punch_time, raw_payload FROM retail_attendance_punch
             WHERE terminal_time IS NULL AND raw_payload IS NOT NULL
        """)
        moved = []
        for punch_id, punch_time, raw in self.env.cr.fetchall():
            try:
                sent = json.loads(raw).get('timestamp')
                sent = fields.Datetime.to_datetime(
                    str(sent).replace('T', ' ').replace('Z', '')) if sent else None
            except (ValueError, TypeError, AttributeError):
                continue
            if sent and sent != punch_time:
                moved.append((sent, punch_id))
        if moved:
            self.env.cr.executemany(
                "UPDATE retail_attendance_punch SET terminal_time = %s WHERE id = %s", moved)
            self.invalidate_model(['terminal_time'])
        parameters.set_param(marker, fields.Date.context_today(self).isoformat())
        return len(moved)

    def _resolve_employee(self):
        """Match a punch by the pair (device, number on that device).

        Not by hr.employee.barcode alone, which is what this used to do. Every terminal numbers
        its own staff from 1 upwards independently -- this model has always documented that, and
        there is a test asserting it -- while barcode is unique across the whole database. So
        matching on the number by itself meant user 1 at Giza and user 1 at head office resolved
        to the same person: both branches' attendance would land on one employee, and the record
        rules would then show each manager somebody else's staff. It looked correct only while
        exactly one terminal was connected.

        retail.device.enrolment holds the pair. See that model for why it keeps no history.
        """
        # A quarantined punch keeps its state: it is not "unmatched", it is "do not trust this row
        # at all", and letting matching relabel it would hide the clock fault it records. A punch is
        # a candidate when it has no owner yet, OR it is still 'unmatched' -- because an 'unmatched'
        # punch that carries an employee is carrying a STALE one: it was matched to whoever held its
        # number before, the enrolment then moved to somebody else, and this row was never
        # re-pointed. That is exactly the case the user hit -- number 29 was اسماعيل's, became محمد
        # احمد's, and the first morning punch kept the old name while reading "unknown". Requiring
        # `not employee_id` here is what let that stale owner survive a re-match. A 'matched' or
        # 'processed' punch already carries the right owner and is left alone.
        unresolved = self.filtered(
            lambda p: p.device_user_id and p.state not in ('error', 'review')
            and (not p.employee_id or p.state in ('unmatched', 'ignored'))
        )
        if not unresolved:
            return

        # One query for the batch. The search is a superset -- every device crossed with every
        # number -- but the lookup below is on the exact pair, so a combination that exists for
        # a different device cannot match here.
        devices = unresolved.mapped('device_id').ids
        codes = list({(p.device_user_id or '').strip() for p in unresolved})
        enrolments = self.env['retail.device.enrolment'].sudo().search([
            ('device_id', 'in', devices),
            ('device_user_id', 'in', codes),
        ])
        by_pair = {(e.device_id.id, e.device_user_id): e.employee_id for e in enrolments}
        ignored = self.env['retail.ignored.number']._retail_pairs(devices, codes)

        for punch in unresolved:
            employee = by_pair.get((punch.device_id.id, (punch.device_user_id or '').strip()))
            if employee:
                punch.employee_id = employee
                punch.state = 'matched'
            else:
                # Not an error state that hides the record: an unmatched punch is the normal
                # first sign that somebody is enrolled on the terminal but not here. The owner is
                # cleared as well, so "unmatched" always means "nobody" -- leaving a stale employee
                # on it is the very inconsistency this method was just taught to repair.
                punch.employee_id = False
                punch.state = 'ignored' if (punch.device_id.id, (
                    punch.device_user_id or '').strip()) in ignored else 'unmatched'
                punch.punch_type = 'unknown'

        # Now that owners are known, order each affected day into check-in / check-out.
        unresolved.filtered('employee_id')._retail_assign_direction()

    def action_resolve_employee(self):
        """Re-run matching after HR fills in the missing badge IDs."""
        self.filtered(lambda p: p.state in ('new', 'unmatched', 'ignored'))._resolve_employee()

    def action_open_link_wizard(self):
        """Attach this badge to somebody already in the database."""
        return {
            'type': 'ir.actions.act_window',
            'name': _("Link Badge to Employee"),
            'res_model': 'retail.punch.link.wizard',
            'view_mode': 'form',
            'target': 'new',
            'context': {'active_ids': self.ids, 'active_model': self._name},
        }

    def action_create_employee(self):
        """Open the ordinary new-employee form with this badge already filled in.

        The standard hr.employee form on purpose, not a cut-down one: every rule ar_hr
        enforces -- the card number, the Egyptian mobile format, the branch -- has to apply to
        somebody created this way exactly as it would to somebody typed in from scratch. This is a
        shortcut to the same form, not a way around it.
        """
        self.ensure_one()
        if self.state != 'unmatched':
            raise UserError(_("This punch already belongs to %s.", self.employee_id.display_name))
        context = {
            # The branch the terminal stands in is the best available guess and saves a step;
            # HR can change it on the form like any other field.
            'default_department_id': self.department_id.id,
            # Which terminal this number came from, carried through so hr.employee.create
            # can enrol the new employee against the right device instead of guessing --
            # the number alone is ambiguous once a second terminal exists.
            'retail_enrol_device_id': self.device_id.id,
        }
        # Every terminal numbers its people from 1, while the badge is unique company-wide: number
        # 55 here is often another branch's 55 already. Then the badge stays empty and the new
        # employee is enrolled on this terminal under its number all the same.
        taken = self.env['hr.employee'].sudo().with_context(active_test=False).search_count(
            [('barcode', '=', self.device_user_id)], limit=1)
        if taken:
            context['retail_enrol_device_user_id'] = self.device_user_id
        else:
            context['default_barcode'] = self.device_user_id
        return {
            'type': 'ir.actions.act_window',
            'name': _("New Employee"),
            'res_model': 'hr.employee',
            'view_mode': 'form',
            'target': 'current',
            'context': context,
        }
