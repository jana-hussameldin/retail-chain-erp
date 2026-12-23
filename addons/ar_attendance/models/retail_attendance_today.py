import time
from zoneinfo import ZoneInfo

import odoo.modules.module
from odoo import _, api, fields, models

# The advisory lock one refresh of today's rows holds; any fixed number no other code uses.
REFRESH_LOCK = 7_420_011


class RetailAttendanceToday(models.Model):
    """Today's attendance, one row per employee: what each dashboard card opens.

    The cards count people -- in, late, absent, due later, on leave, unknown -- and used to open
    either an employee list or the raw scans, so the number on the card never matched the rows
    behind it (one person scanning three times is one person and three rows). A built attendance
    day cannot stand in for it either: it only exists once a shift is over and paired.

    So the board's own answer is written down here, one row per active employee for the day, and a
    card opens exactly the rows its number counted. Rebuilt from the scans and the schedule every
    time the dashboard asks; nothing here is edited by hand.
    """
    _name = 'retail.attendance.today'
    _description = "Today's Attendance"
    _order = 'department_id, employee_id'
    _rec_name = 'employee_id'
    # Written down while the dashboard opens, for whoever opens it (ar_view_only).
    _ar_rebuilt_on_read = True

    date = fields.Date(required=True, index=True, readonly=True)
    employee_id = fields.Many2one('hr.employee', required=True, readonly=True, index=True,
                                  ondelete='cascade')
    department_id = fields.Many2one('hr.department', readonly=True, index=True)
    shift_type_id = fields.Many2one('retail.shift.type', string="Shift", readonly=True)
    expected_start = fields.Datetime(readonly=True)
    expected_end = fields.Datetime(readonly=True)
    first_scan = fields.Datetime(readonly=True)
    last_scan = fields.Datetime(readonly=True)
    scan_count = fields.Integer(string="Scans", readonly=True)
    late_minutes = fields.Integer(readonly=True)
    status = fields.Selection([
        ('mission', "On an official errand"),
        ('present', "Present"),
        ('late', "Late"),
        ('absent', "Absent"),
        ('pending', "Waiting for the terminal"),
        ('later', "Not started yet"),
        ('leave', "On leave"),
        ('unknown', "Unknown"),
    ], readonly=True, help="The one word for the row. A late arrival is also counted present.")
    is_present = fields.Boolean(readonly=True, index=True)
    is_late = fields.Boolean(readonly=True, index=True)
    is_absent = fields.Boolean(readonly=True, index=True)
    is_pending = fields.Boolean(readonly=True, index=True)
    is_later = fields.Boolean(readonly=True, index=True)
    is_leave = fields.Boolean(readonly=True, index=True)
    is_unknown = fields.Boolean(readonly=True, index=True)
    is_mission = fields.Boolean(readonly=True, index=True)

    _one_row_per_employee_and_day = models.Constraint(
        'unique (employee_id, date)', "One row per employee and day.")

    @api.autovacuum
    def _gc_past_days(self):
        # Only today is ever read. Past rows piled up at one per employee per day, about 70,000
        # a year of rows nothing looks at, each one rewritten into every index on the table.
        self.sudo().search([('date', '<', fields.Date.subtract(
            self._retail_today(), days=2))]).unlink()

    @api.model
    def _retail_today(self):
        # Cairo's day, the one the figures are built for: the viewer's own timezone, or UTC for
        # somebody with none, wrote today's figures over yesterday's rows after midnight.
        return self.env['retail.attendance.day']._retail_local_today()

    # When each database's rows were last rebuilt, per worker process. Rebuilding reads every
    # employee's scans and schedule -- about three seconds -- and the dashboard asked for it on
    # every open. Rows at most this old are served as they are; the quarter-hourly alerts job always
    # rebuilds.
    REFRESH_EVERY_SECONDS = 90
    _retail_refreshed_at = {}

    @api.model
    def _retail_refresh(self, force=False, report=False):
        """Write today's answer for every active employee, and drop rows of people no longer
        active. Returns today's date, or with `report` (today, whether the rows were rebuilt)."""
        today = self._retail_today()
        key = (self.env.cr.dbname, today)
        last = self._retail_refreshed_at.get(key)
        # Never in tests: they read the figures straight after creating the scans behind them.
        testing = bool(odoo.modules.module.current_test)
        if not force and last and not testing \
                and time.monotonic() - last < self.REFRESH_EVERY_SECONDS:
            return (today, False) if report else today
        # One refresher at a time across the workers: the others serve the rows as they stand rather
        # than queue on the same row locks. Released at commit.
        self.env.cr.execute("SELECT pg_try_advisory_xact_lock(%s)", [REFRESH_LOCK])
        # A forced refresh is the alerts job, which judges "not arrived" on these rows: it is told
        # it read a refresh old ones, even in tests.
        if not self.env.cr.fetchone()[0] and (force or not testing):
            return (today, False) if report else today
        details = self.env['hr.employee']._retail_today_details()
        Rows = self.sudo()
        existing = {row.employee_id.id: row for row in Rows.search([('date', '=', today)])}
        employees = self.env['hr.employee'].sudo().browse(list(details))
        to_create = []
        for employee in employees:
            fact = details[employee.id]
            buckets = fact['buckets']
            status = next(key for key in ('mission', 'absent', 'late', 'present', 'pending',
                                          'later', 'leave', 'unknown') if key in buckets)
            values = {
                'department_id': employee.department_id.id,
                'shift_type_id': fact['shift'].id or False,
                'expected_start': fact['start'] and fact['start'].astimezone(
                    ZoneInfo('UTC')).replace(tzinfo=None),
                'expected_end': fact['end'] and fact['end'].astimezone(
                    ZoneInfo('UTC')).replace(tzinfo=None),
                'first_scan': fact['first_scan'],
                'last_scan': fact['last_scan'],
                'scan_count': fact['scan_count'],
                'late_minutes': fact['late_minutes'],
                'status': status,
                **{'is_%s' % key: key in buckets
                   for key in ('present', 'late', 'absent', 'pending', 'later', 'leave',
                               'unknown', 'mission')},
            }
            row = existing.pop(employee.id, None)
            if row:
                # Only what moved: a write per employee per refresh rewrote every row and index
                # every ninety seconds whether a scan had come or not.
                changed = {name: value for name, value in values.items()
                           if self._retail_stored(row, name) != value}
                if changed:
                    row.write(changed)
            else:
                to_create.append(dict(values, employee_id=employee.id, date=today))
        if to_create:
            Rows.create(to_create)
        for row in existing.values():
            row.unlink()
        type(self)._retail_refreshed_at[key] = time.monotonic()
        return (today, True) if report else today

    @api.model
    def action_open_today(self):
        """Today's rows, fresh, by what each person's day is: the "Today's attendance" button.
        It opened the scanned-in days list, which with the month bar on showed the whole month
        and never anybody who had not come."""
        today = self._retail_refresh()
        return {
            'type': 'ir.actions.act_window',
            'name': _("Today's attendance"),
            'res_model': self._name,
            'views': [[False, 'list']],
            'domain': [('date', '=', fields.Date.to_string(today))],
            'context': {'search_default_by_status': 1},
        }

    @api.model
    def _retail_stored(self, row, name):
        value = row[name]
        return value.id or False if self._fields[name].type == 'many2one' else value

    CARDS = (
        # (key, condition on the row, tone)
        ('present_today', [('is_present', '=', True)], 'neutral'),
        # "Late" is two different mornings: somebody who came after the start, and somebody whose
        # shift is running with no scan yet. One card for both read as though everybody late had
        # arrived.
        ('late_today', [('is_late', '=', True), ('is_present', '=', True)], 'warning'),
        ('not_in_today', [('is_late', '=', True), ('is_present', '=', False)], 'alert'),
        ('absent_today', [('is_absent', '=', True)], 'alert'),
        # Neither late nor absent until their terminal delivers.
        ('pending_today', [('is_pending', '=', True)], 'neutral'),
        ('later_today', [('is_later', '=', True)], 'neutral'),
        ('leave_today', [('is_leave', '=', True)], 'neutral'),
        ('mission_today', [('is_mission', '=', True)], 'neutral'),
        ('unknown_today', [('is_unknown', '=', True)], 'neutral'),
    )

    @api.model
    def _retail_cards(self, scope=None):
        """The "today" cards both dashboards show, each with the domain it counted: the card
        opens exactly that domain, so its number is the number of rows behind it by construction.
        `scope` is a domain on hr.employee (the chosen branches); the viewer's own access narrows
        it further.

        Owner's report: "لوحة التحكم مبيجيبليش البصمات الغير معرفة" -- the dashboard
        never showed the terminal scans an unknown code sent, only the seven employee-status cards
        above. That figure already existed, correctly, in the standalone analytics app; it simply
        had no card here. Added once, in this shared method, so both apps show it rather than
        drifting into two separate counts of the same scans.
        """
        today = self._retail_refresh()
        visible = self.env['hr.employee'].search(list(scope or [])).ids
        labels = {
            'present_today': _("In today"),
            'late_today': _("Arrived late today"),
            'not_in_today': _("Not in yet"),
            'absent_today': _("Absent today"),
            'pending_today': _("Waiting for the terminal today"),
            'later_today': _("Not started yet"),
            'leave_today': _("On leave today"),
            'mission_today': _("On an official errand today"),
            'unknown_today': _("Unknown today"),
        }
        hints = {
            'present_today': _("Scanned at least once today, on time or late."),
            'late_today': _("Scanned in after the shift's start and its grace period."),
            'not_in_today': _("The shift began more than the grace period ago and is still "
                              "running, with no scan yet."),
            'absent_today': _("On the schedule, no approved leave, and the shift has ended with no "
                              "scan at all, though their terminal is working."),
            'pending_today': _("No scan yet, and their terminal has not delivered since they "
                               "were due: late or absent only once it does."),
            'later_today': _("On the schedule, and the shift has not begun yet."),
            'leave_today': _("On approved leave, or rostered a rest day."),
            'mission_today': _("Recorded as out on the company's business today -- not present, "
                               "absent or unknown."),
            'unknown_today': _("No schedule entered for today, or no terminal number registered, "
                               "so they are neither present nor absent here."),
        }
        # The unknown card is the one that opens the EMPLOYEES themselves rather than today's
        # rows: the row has nothing to show for them by definition (no scan, no schedule to look
        # at), and what HR needs from that click is the way IN to register a terminal number for
        # them. Every other card opens the row so its scan and shift are one glance away.
        unknown_ids = list(self.sudo().search([
            ('date', '=', today), ('is_unknown', '=', True),
            ('employee_id', 'in', visible)]).mapped('employee_id.id'))
        cards = []
        for key, condition, tone in self.CARDS:
            if key == 'unknown_today':
                cards.append({'key': key, 'label': labels[key], 'tone': tone, 'hint': hints[key],
                              'model': 'hr.employee',
                              'domain': [('id', 'in', unknown_ids)],
                              'value': len(unknown_ids)})
                continue
            domain = [('date', '=', today), ('employee_id', 'in', visible)] + condition
            cards.append({'key': key, 'label': labels[key], 'tone': tone, 'hint': hints[key],
                          'model': self._name, 'domain': domain,
                          'value': self.search_count(domain)})

        # A raw scan the terminal sent under a code no employee is enrolled under: not one of the
        # rows above, which are all about an already-known employee's day. Left off the screen
        # rather than raising if the viewer cannot read punches at all, the same rule every other
        # card here follows (retail_dashboard's own docstring: a closed model does not take
        # the rest of the board down with it).
        Punch = self.env['retail.attendance.punch']
        if Punch.has_access('read'):
            since = self.env['hr.employee']._retail_today_local_midnight_utc()
            unmatched_domain = [('punch_time', '>=', since), ('state', '=', 'unmatched')] \
                + list(scope or [])
            cards.append({
                'key': 'unmatched_punches_today',
                'label': _("Unregistered fingerprints today"),
                'tone': 'alert',
                'hint': _("The terminal sent a code no employee is enrolled under, today."),
                'model': Punch._name, 'domain': unmatched_domain,
                'value': Punch.search_count(unmatched_domain)})
        return cards

    def action_view_scans(self):
        """The scans behind this row, as the terminal recorded them."""
        self.ensure_one()
        # From the row's first scan: one after midnight that closed last night's shift is not
        # today's (see hr.employee._retail_todays_scans).
        since = self.first_scan or self.env['hr.employee']._retail_today_local_midnight_utc()
        return {
            'type': 'ir.actions.act_window',
            'name': _("Scans today: %(name)s", name=self.employee_id.name),
            'res_model': 'retail.attendance.punch',
            'view_mode': 'list,form',
            'domain': [('employee_id', '=', self.employee_id.id), ('punch_time', '>=', since),
                       ('state', '!=', 'error')],
        }
