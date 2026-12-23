"""What looked unusual yesterday: a branch whose numbers fell at once, an
employee whose fingerprint pattern changed overnight, a terminal that went quiet.

Every check here is plain arithmetic against the place's or the person's own recent past, so the
same figures always give the same alerts and each one can be tested.
"""
import statistics
from collections import defaultdict
from datetime import timedelta

from odoo import api, fields, models

# A branch's scans against the same weekday of the four weeks before: Friday is not compared
# with Tuesday. Below 60% of its usual is worth a look, below 30% is something stopped.
PUNCH_WEEKS = 4
PUNCH_DROP = 0.6
PUNCH_COLLAPSE = 0.3
# Too few scans to call any fall a fall: a branch that usually sends twelve can send seven.
PUNCH_MIN_BASELINE = 20

# Absences and lateness against the branch's own daily average over the two weeks before.
SPIKE_DAYS = 14
SPIKE_MIN = 3

# A check-in moved this far from the person's usual time, when their usual time is steady and
# no change of shift explains it. Somebody who rotates between morning and evening has no
# "usual" to break, so their history must sit within SPREAD_MAX minutes of its middle.
SHIFT_MINUTES = 90
SPREAD_MAX = 45
HISTORY_DAYS = 35
HISTORY_KEEP = 20
HISTORY_MIN = 8

SILENT_HOURS = 24
SILENT_HIGH_HOURS = 72

# Fewer people than this due in a branch that day, and a spike in its absence or lateness is two
# people, not a pattern.
MIN_DUE = 5


def _gap(a, b):
    """a - b in minutes of the day, the short way round the clock: 23:50 is ten minutes before
    00:00, not 1430 after it."""
    return (a - b + 720) % 1440 - 720


def _clock(minutes):
    minutes = int(round(minutes)) % 1440
    return '%02d:%02d' % (minutes // 60, minutes % 60)


class RetailInsightAnomaly(models.Model):
    _name = 'retail.insight.anomaly'
    _description = "Unusual pattern"
    _order = 'date desc, severity desc, kind, id'
    _rec_name = 'note'

    brief_id = fields.Many2one('retail.daily.brief', ondelete='cascade', index=True)
    date = fields.Date(required=True, index=True)
    kind = fields.Selection([
        ('branch_punches', "Fingerprint scans fell"),
        ('branch_terminal', "Branch terminal not sending"),
        ('branch_absence', "Absences jumped"),
        ('branch_late', "Lateness jumped"),
        ('checkin_shift', "Check-in time moved"),
        ('terminal_silent', "Terminal silent"),
    ], required=True)
    severity = fields.Selection([('watch', "Worth a look"), ('high', "Act on it")],
                                required=True, default='watch')
    department_id = fields.Many2one('hr.department', string="Branch")
    employee_id = fields.Many2one('hr.employee')
    device_id = fields.Many2one('retail.biometric.device', string="Terminal")
    value = fields.Float(help="What happened: scans, people, minutes of the day or hours silent.")
    baseline = fields.Float(help="What is usual for the same place or person.")
    note = fields.Char(compute='_compute_note', string="What happened")

    @api.depends('kind', 'value', 'baseline', 'department_id', 'employee_id', 'device_id')
    def _compute_note(self):
        Dashboard = self.env['retail.dashboard']
        for row in self:
            branch = Dashboard._branch_label(row.department_id) if row.department_id else ''
            values = {'branch': branch, 'value': int(round(row.value)),
                      'baseline': int(round(row.baseline)),
                      'employee': row.employee_id.name or '', 'device': row.device_id.name or ''}
            if row.kind == 'branch_punches':
                row.note = self.env._(
                    "%(branch)s: %(value)s fingerprint scans, against about %(baseline)s on the "
                    "same weekday in the weeks before", **values)
            elif row.kind == 'branch_terminal':
                row.note = self.env._(
                    "%(branch)s: the terminal sent %(value)s fingerprint scans, against about "
                    "%(baseline)s on the same weekday -- it is probably not connected (internet "
                    "or power). Its people are not counted absent until it delivers.", **values)
            elif row.kind == 'branch_absence':
                row.note = self.env._(
                    "%(branch)s: %(value)s absent, against about %(baseline)s a day in the two "
                    "weeks before", **values)
            elif row.kind == 'branch_late':
                row.note = self.env._(
                    "%(branch)s: %(value)s late arrivals, against about %(baseline)s a day in the "
                    "two weeks before", **values)
            elif row.kind == 'checkin_shift':
                row.note = self.env._(
                    "%(employee)s (%(branch)s) clocked in at %(at)s, though they usually clock in "
                    "around %(usual)s", at=_clock(row.value), usual=_clock(row.baseline), **values)
            elif row.kind == 'terminal_silent':
                row.note = self.env._(
                    "The terminal %(device)s (%(branch)s) has sent nothing for %(value)s hours",
                    **values)
            else:
                row.note = False

    # ------------------------------------------------------------------ the checks

    @api.model
    def _retail_detect(self, day, context=None):
        """Everything unusual on `day`, chain-wide, as values ready to create. Read in sudo: the
        result goes to the General Manager only, who reads every branch anyway."""
        self = self.sudo()
        context = context or self._retail_context()
        found = []
        # An official holiday is nobody's usual day: fewer scans and more absences are the
        # holiday, not news.
        holiday = 'retail.public.holiday' in self.env \
            and self.env['retail.public.holiday']._retail_days_in(day, day)
        silent = self._retail_silent_terminals(context)
        if not holiday:
            drops = self._retail_punch_drops(day, context)
            # A terminal that stopped sending is one card, the cause; the absences and lateness it
            # left behind are its effect, not news about the people.
            quiet = {values['department_id'] for values in drops + silent
                     if values['kind'] in ('branch_terminal', 'terminal_silent')}
            told = {values['department_id'] for values in silent}
            found += [values for values in drops if values['kind'] != 'branch_terminal'
                      or values['department_id'] not in told]
            found += [values for values in self._retail_spikes(day, context)
                      if values['department_id'] not in quiet]
        found += self._retail_checkin_shifts(day, context)
        found += silent
        for values in found:
            values['date'] = day
        return found

    @api.model
    def _retail_context(self):
        """The branches and which branch every department belongs to, read once per run."""
        Dashboard = self.env['retail.dashboard'].sudo()
        branches = Dashboard._ordered_branches()
        branch_of = {}
        for branch in branches:
            for department in branch._retail_subtree():
                branch_of.setdefault(department.id, branch)
        tz = self.env['ar.daily.attendance']._local_timezone()
        return {'branches': branches, 'branch_of': branch_of, 'tz': tz}

    @api.model
    def _retail_branch_punches(self, day, context):
        start, end = self.env['ar.daily.attendance']._day_bounds_utc(day, context['tz'])
        counts = defaultdict(int)
        for department, count in self.env['retail.attendance.punch']._read_group(
                [('department_id', 'in', list(context['branch_of'])),
                 ('punch_time', '>=', start), ('punch_time', '<', end)],
                ['department_id'], ['__count']):
            counts[context['branch_of'][department.id].id] += count
        return counts

    @api.model
    def _retail_punch_drops(self, day, context):
        today = self._retail_branch_punches(day, context)
        weeks = [self._retail_branch_punches(day - timedelta(weeks=n), context)
                 for n in range(1, PUNCH_WEEKS + 1)]
        # A branch whose terminal has not delivered since the day ended has not lost its scans:
        # they are waiting on the terminal, or on a computer switched off for the night.
        _start, end = self.env['ar.daily.attendance']._day_bounds_utc(day, context['tz'])
        behind = set()
        for device in self.env['retail.biometric.device'].search([('active', '=', True)]):
            branch = context['branch_of'].get(device.department_id.id)
            if branch and (not device.last_seen or device.last_seen < end):
                behind.add(branch.id)
        found = []
        for branch in context['branches']:
            # A week the branch sent nothing at all is a closed day or a dead terminal, not its
            # normal; it would drag the usual down and hide the fall being looked for.
            past = [week[branch.id] for week in weeks if week.get(branch.id)]
            if len(past) < 2:
                continue
            usual = sum(past) / len(past)
            now = today.get(branch.id, 0)
            if usual < PUNCH_MIN_BASELINE or now >= usual * PUNCH_DROP:
                continue
            # Almost nothing is the terminal, not the people. A terminal merely behind is left
            # alone unless it is that short: a computer switched off at 23:00 is behind every
            # morning, and a card every morning teaches the reader to skip it.
            if now < usual * PUNCH_COLLAPSE:
                found.append({'kind': 'branch_terminal', 'department_id': branch.id,
                              'severity': 'high', 'value': now, 'baseline': round(usual, 1)})
                continue
            if branch.id in behind:
                continue
            found.append({'kind': 'branch_punches', 'department_id': branch.id,
                          'severity': 'watch', 'value': now, 'baseline': round(usual, 1)})
        return found

    @api.model
    def _retail_day_counts(self, first, last, condition, context):
        """{branch id: {date: count}} of attendance days matching `condition`."""
        result = defaultdict(lambda: defaultdict(int))
        for department, date, count in self.env['retail.attendance.day']._read_group(
                [('date', '>=', first), ('date', '<=', last),
                 ('department_id', 'in', list(context['branch_of']))]
                + self.env['retail.dashboard']._staff_days() + condition,
                ['department_id', 'date:day'], ['__count']):
            result[context['branch_of'][department.id].id][fields.Date.to_date(date)] += count
        return result

    @api.model
    def _retail_spikes(self, day, context):
        first = day - timedelta(days=SPIKE_DAYS)
        found = []
        due = self._retail_day_counts(day, day, [('state', 'not in', ('rest', 'leave'))],
                                          context)
        for kind, condition in (('branch_absence', [('state', '=', 'absent')]),
                                ('branch_late', [('late_arrival', '=', True)])):
            counts = self._retail_day_counts(first, day, condition, context)
            for branch in context['branches']:
                if due.get(branch.id, {}).get(day, 0) < MIN_DUE:
                    continue
                by_date = counts.get(branch.id, {})
                now = by_date.get(day, 0)
                usual = sum(n for date, n in by_date.items() if date != day) / SPIKE_DAYS
                if now < max(SPIKE_MIN, 2 * usual + 1):
                    continue
                found.append({'kind': kind, 'department_id': branch.id,
                              'severity': 'high' if now >= 3 * usual + 3 else 'watch',
                              'value': now, 'baseline': round(usual, 1)})
        return found

    @api.model
    def _retail_checkin_shifts(self, day, context):
        Day = self.env['retail.attendance.day']
        Daily = self.env['ar.daily.attendance']
        tz = context['tz']

        def minute(moment):
            local = Daily._local(moment, tz)
            return local.hour * 60 + local.minute

        today = Day.search([('date', '=', day), ('actual_check_in', '!=', False),
                            ('state', 'not in', ('leave', 'mission')),
                            ('department_id', 'in', list(context['branch_of']))]
                           + self.env['retail.dashboard']._staff_days())
        history = Day.search([('employee_id', 'in', today.employee_id.ids),
                              ('date', '>=', day - timedelta(days=HISTORY_DAYS)),
                              ('date', '<', day), ('actual_check_in', '!=', False)],
                             order='date desc').grouped('employee_id')
        found = []
        for row in today:
            past = history.get(row.employee_id, Day)[:HISTORY_KEEP]
            if len(past) < HISTORY_MIN:
                continue
            now = minute(row.actual_check_in)
            moved = statistics.median(_gap(now, minute(p.actual_check_in)) for p in past)
            usual = (now - moved) % 1440
            if statistics.median(abs(_gap(minute(p.actual_check_in), usual)) for p in past) \
                    > SPREAD_MAX:
                continue
            # A shift that moved on the roster moves the check-in with it: that is the roster
            # working, not a change in the person.
            # A day with its own plan that the person kept is not a change in them, however new
            # the plan: a branch that has just started its roster has no planned history yet.
            if row.expected_start \
                    and abs(_gap(now, minute(row.expected_start))) < SHIFT_MINUTES:
                continue
            planned = past.filtered('expected_start')
            roster_moved = 0
            if row.expected_start and len(planned) >= HISTORY_MIN:
                roster_moved = statistics.median(
                    _gap(minute(row.expected_start), minute(p.expected_start)) for p in planned)
            if abs(moved - roster_moved) < SHIFT_MINUTES:
                continue
            found.append({'kind': 'checkin_shift', 'employee_id': row.employee_id.id,
                          'department_id': context['branch_of'][row.department_id.id].id,
                          'severity': 'watch', 'value': now, 'baseline': usual})
        found.sort(key=lambda values: -abs(_gap(values['value'], values['baseline'])))
        return found

    @api.model
    def _retail_silent_terminals(self, context):
        """A terminal that spoke once and then stopped. One that has never spoken is already red
        on the board every day; repeating it here every morning would teach the reader to skip
        the line."""
        now = fields.Datetime.now()
        devices = self.env['retail.biometric.device'].search([
            ('active', '=', True), ('last_seen', '!=', False),
            ('last_seen', '<', now - timedelta(hours=SILENT_HOURS))])
        found = []
        for device in devices:
            hours = (now - device.last_seen).total_seconds() / 3600
            branch = context['branch_of'].get(device.department_id.id)
            found.append({'kind': 'terminal_silent', 'device_id': device.id,
                          'department_id': branch.id if branch else device.department_id.id,
                          'severity': 'high' if hours >= SILENT_HIGH_HOURS else 'watch',
                          'value': round(hours), 'baseline': SILENT_HOURS})
        return found
