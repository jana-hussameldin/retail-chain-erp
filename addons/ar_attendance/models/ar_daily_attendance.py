"""One row per employee per day: the first scan in, and the latest scan out.

WHAT THIS IS FOR, AND WHAT IT DELIBERATELY IS NOT
=================================================
This answers one question -- "when did this person first appear today, and when were they last
seen?" -- and answers it from the raw scans, with no interpretation at all. No shift, no grace
period, no duplicate window, no deduction, no pairing. It sits BESIDE the existing pipeline
(raw punch -> matching -> cleanup -> hr.attendance), reads the same evidence, and writes nowhere
near it.

That separation is the point. The pairing engine has been rewritten three times against live
data -- calendar-day boundaries, then a night-shift exception, then the scheduled shift window --
because deciding which two scans form a shift is genuinely hard and the answer keeps changing.
This model never has to make that decision, so it never has to be rewritten, and a question as
plain as "was she in on Tuesday?" gets an answer that does not depend on the current state of
that argument.

WHERE IT HOOKS IN
=================
retail.attendance.punch.create is the single point every scan passes through: the agent
endpoint calls it, the link wizard calls it, an import calls it. The hook is there rather than in
the HTTP controller for the reason this project has landed on repeatedly -- close the loop in the
model, not in the caller -- and it is repeated in _resolve_employee because a scan whose owner
is unknown on arrival has no employee to file under yet. There are 2243 such punches waiting on
names right now; when somebody links them, they flow in here too, without anybody remembering to.

WHY EVERY WRITE IS A FULL RECOMPUTE
===================================
The obvious implementation increments punch_count and overwrites check_out. This one re-reads the
day from the punch table instead, which costs a query and buys two things.

It is idempotent. create and _resolve_employee both call it, punches can be linked late,
re-linked, or replayed -- and a counter would drift on every one of those while a recount cannot.

And it survives the spool. When a branch loses its connection the agent stores scans on disk and
sends them when the line comes back, so a punch timestamped 09:00 routinely ARRIVES after one
timestamped 17:00 -- 5056 of them landed in one go the first time this ran. "check_in is the
first punch to arrive" would have written 17:00 into check_in and left 09:00 as the check_out:
a day that reads backwards, permanently, with no way to notice. check_in is therefore the
EARLIEST scan of the day and check_out the LATEST, which is the same thing on every ordinary day
and the only defensible thing on a day that arrived out of order.

The one consequence to know about: check_in can move, but only backwards, and only when an
earlier scan for that day turns up later. Nothing else changes it.
"""
import logging
from collections import defaultdict
from datetime import datetime, time, timedelta
from zoneinfo import ZoneInfo

from odoo import api, fields, models

from .retail_attendance_pairing import DEFAULT_TIMEZONE, PARAM_TIMEZONE

_logger = logging.getLogger(__name__)

# A quarantined punch is excluded, and only that one. state='error' means the terminal reported an
# impossible time -- a flat clock battery reporting 2001 -- and folding those in would invent a
# working day twenty-five years ago for somebody. Every other state is a real scan by a real
# finger: 'review' in particular only says the PAIRING engine could not make a shift out of it,
# which is exactly the judgement this model refuses to depend on.
EXCLUDED_STATES = ('error',)


class ArDailyAttendance(models.Model):
    _name = 'ar.daily.attendance'
    _inherit = ['retail.dated.branch.mixin']
    _description = "Daily Check In / Check Out"
    _order = 'date desc, employee_id'

    employee_id = fields.Many2one(
        'hr.employee', string="Employee",
        required=True, readonly=True, index=True, ondelete='cascade',
    )
    date = fields.Date(
        string="Day", required=True, readonly=True, index=True,
        help="The calendar day the scans fall on, read in the company's local timezone. "
             "Punch times are stored in UTC, so the boundary is not midnight UTC.",
    )
    # The employee's own branch on the day, as the judged day and hr.attendance are filed
    # (retail.dated.branch.mixin), not the terminal's: somebody enrolled on every branch's terminal
    # who scanned at another one is still their own branch's.
    department_id = fields.Many2one(
        'hr.department', string="Branch", readonly=True, index=True,
        compute='_compute_retail_dated_branch', store=True,
        help="The branch the employee belonged to on the day, wherever they scanned. Moving a "
             "device to another branch does not rewrite where last year's attendance happened.",
    )
    check_in = fields.Datetime(
        string="Check In", readonly=True,
        help="The earliest scan of the day. On an ordinary day this is the first punch that "
             "arrived; on a day a branch sent late after an outage it is still the earliest one.",
    )
    check_out = fields.Datetime(
        string="Check Out", readonly=True,
        help="The latest scan of the day, replaced by each later one rather than accumulating. "
             "Empty while the day holds only a single scan -- somebody who arrived and has not "
             "been seen leaving.",
    )
    punch_count = fields.Integer(
        string="Scans", readonly=True, default=0,
        help="How many scans the day holds. Kept for review: it is the difference between a "
             "quiet day and one where somebody scanned five times, which check_in and check_out "
             "alone cannot show.",
    )

    _employee_day_unique = models.Constraint(
        'unique (employee_id, date)',
        "There is already a check in/out row for this employee on this day.",
    )

    def _compute_display_name(self):
        for record in self:
            record.display_name = "%s -- %s" % (record.employee_id.name or '', record.date or '')

    # ------------------------------------------------------------------ the fold

    @api.model
    def _local_timezone(self):
        """The company's wall clock, read from the same parameter the rest of the module uses.

        The key is shared with the pairing engine on purpose -- there is one company timezone, and
        two settings that could disagree about it would be worse than a shared one. Only the
        constant is borrowed; none of the pairing behaviour is.
        """
        name = (self.env['ir.config_parameter'].sudo().get_param(PARAM_TIMEZONE)
                or DEFAULT_TIMEZONE).strip()
        try:
            return ZoneInfo(name)
        except Exception:  # noqa: BLE001 -- a typo must not stop attendance being recorded
            _logger.warning("retail: unknown timezone %r, using %s", name, DEFAULT_TIMEZONE)
            return ZoneInfo(DEFAULT_TIMEZONE)

    @api.model
    def _day_bounds_utc(self, day, tz):
        """The UTC half-open interval covering one local calendar day."""
        start_local = datetime.combine(day, time.min).replace(tzinfo=tz)
        end_local = start_local + timedelta(days=1)
        return (start_local.astimezone(ZoneInfo('UTC')).replace(tzinfo=None),
                end_local.astimezone(ZoneInfo('UTC')).replace(tzinfo=None))

    @api.model
    def _record_punches(self, punches):
        """Fold a batch of scans into their days. Safe to call twice on the same batch.

        Read against the shift, not the bare calendar:

          * scans a few seconds apart are one scan -- a finger read twice is one arrival, and
            showing it as "in 01:00, out 01:00" invented a departure that never happened;
          * a day is the SHIFT day, so the 02:00 scan closing a 17:00-02:00 shift sits on the
            row the shift started on instead of opening a row of its own the next morning;
          * each scan counts in its zone: the first half of the shift is where arrivals are
            read, the second half where departures are. A second scan still inside the arrival
            zone is not a check-out -- the check-out stays empty until the person scans out.

        With no shift known for the day (no roster, no fixed shift), nothing can say where the
        zones are, so the earliest scan is the check-in and the latest distinct one the check-out.
        """
        relevant = punches.filtered(
            lambda p: p.employee_id and p.punch_time and p.state not in EXCLUDED_STATES
        )
        if not relevant:
            return self.browse()

        tz = self._local_timezone()
        touched = defaultdict(set)
        for punch in relevant:
            touched[punch.employee_id].add(self._local(punch.punch_time, tz).date())

        written = self.sudo().browse()
        for employee, days in touched.items():
            written |= self._rebuild_employee(employee, min(days), max(days), tz)
        return written

    @api.model
    def _local(self, when, tz):
        return when.replace(tzinfo=ZoneInfo('UTC')).astimezone(tz)

    @api.model
    def _rebuild_employee(self, employee, first_day, last_day, tz):
        """Rebuild the shift days first_day - 1 .. last_day from the scans around them.

        A scan on calendar day D belongs to shift day D or D - 1, so those are the days a batch
        on D can change. Their scans lie between D - 1 and D + 1 on the calendar."""
        Punch = self.env['retail.attendance.punch'].sudo()
        employee = employee.sudo()
        rebuild_from = first_day - timedelta(days=1)
        window_start, _ = self._day_bounds_utc(rebuild_from, tz)
        _, window_end = self._day_bounds_utc(last_day + timedelta(days=1), tz)
        scans = Punch.search(
            [('employee_id', '=', employee.id),
             ('punch_time', '>=', window_start),
             ('punch_time', '<', window_end),
             ('state', 'not in', list(EXCLUDED_STATES))],
            order='punch_time asc',
        )
        settings = Punch._pairing_settings()
        policy = employee._retail_policy()
        # Each scan asks about its own day and the day before: read once for the window instead of
        # twice per scan, 4,252 queries for 1,000 scans.
        rosters = employee._retail_rosters(
            employee, rebuild_from - timedelta(days=1), last_day + timedelta(days=1))[employee.id]
        in_force = {}

        by_day = defaultdict(list)
        shifts = {}
        for group in Punch._collapse_repeat_scans(scans, settings['duplicate_window']):
            scan = group[0]
            local = self._local(scan.punch_time, tz)
            day, shift, _reason = employee._retail_shift_day_for(
                local, policy=policy, rosters=rosters, in_force=in_force)
            if rebuild_from <= day <= last_day:
                by_day[day].append(scan)
                shifts[day] = shift

        existing = self.sudo().search([
            ('employee_id', '=', employee.id),
            ('date', '>=', rebuild_from), ('date', '<=', last_day)])
        by_date = {row.date: row for row in existing}
        # A row whose scans now belong to another shift day -- the morning tail of a night shift
        # that used to open a calendar day of its own -- has nothing left to show.
        existing.filtered(lambda row: row.date not in by_day).unlink()

        written = self.sudo().browse()
        to_create = []
        for day, day_scans in by_day.items():
            check_in, check_out = self._in_and_out(employee, day, shifts.get(day), day_scans, tz,
                                                   policy=policy)
            values = {'check_in': check_in, 'check_out': check_out,
                      'punch_count': len(day_scans)}
            row = by_date.get(day)
            if row:
                row.write(values)
                written |= row
            else:
                to_create.append(dict(values, employee_id=employee.id, date=day))
        if to_create:
            written |= self.sudo().create(to_create)
        return written

    @api.model
    def _in_and_out(self, employee, day, shift, scans, tz, policy=None):
        """(check_in, check_out) for one shift day's distinct scans, oldest first.

        From the regulation's date the first scan is the check-in and the last the check-out,
        whatever came between (rc_time), with or without a shift."""
        if not shift or (policy and policy._retail_first_and_last_scan(day)):
            # A single scan leaves check_out empty rather than equal to check_in: "arrived and
            # not seen since" and "arrived and left at the same instant" are different facts.
            return scans[0].punch_time, scans[-1].punch_time if len(scans) > 1 else False
        start, end = employee._retail_shift_window(shift, day, tz)
        middle = start + (end - start) / 2
        arrivals = [s for s in scans if self._local(s.punch_time, tz) < middle]
        departures = [s for s in scans if self._local(s.punch_time, tz) >= middle]
        return (arrivals[0].punch_time if arrivals else False,
                departures[-1].punch_time if departures else False)


class RetailAttendancePunchDaily(models.Model):
    """The hook. Deliberately in this file and not in the punch or pairing modules.

    Nothing in the pairing engine is touched, called or read from here; this only asks to be told
    when a scan has landed and who it belongs to.
    """
    _inherit = 'retail.attendance.punch'

    @api.model_create_multi
    def create(self, vals_list):
        punches = super(RetailAttendancePunchDaily,
                        self.with_context(retail_punches_arriving=True)).create(vals_list)
        punches = punches.with_env(self.env)
        # super.create has already run _resolve_employee, so the ones that could be matched already
        # carry an employee. The ones that could not are picked up by the override below on the day
        # somebody links them.
        self.env['ar.daily.attendance']._record_punches(punches)
        return punches

    def _resolve_employee(self):
        super()._resolve_employee()
        # Late linking: HR fills in a name, the existing rematch hook fires, and the day appears,
        # without a second code path. A batch still being created is left to create above, which
        # records it once its scans are final: recording it here as well read every day of the batch
        # twice.
        if not self.env.context.get('retail_punches_arriving'):
            self.env['ar.daily.attendance']._record_punches(self)


class ArDailyAttendanceManual(models.Model):
    """Whether somebody entered part of this day by hand: the manual
    attendances had a screen of their own, under an Exceptions menu nobody opened, in an app
    nobody here uses. They are a filter on this list now -- the day, where people look."""
    _inherit = 'ar.daily.attendance'

    has_manual_attendance = fields.Boolean(
        string="Entered by hand", compute='_compute_has_manual_attendance',
        search='_search_has_manual_attendance',
        help="An attendance on this day was confirmed by hand rather than paired from scans.")

    def _manual_days(self, employee_ids=None):
        """{(employee id, day)} for every attendance confirmed by hand. Both the shift day and
        the calendar day of the check-in: a night shift entered by hand belongs to the day it
        started, which is the row this list shows it on either way."""
        domain = [('retail_manually_confirmed', '=', True)]
        if employee_ids is not None:
            domain.append(('employee_id', 'in', list(employee_ids)))
        tz = self._local_timezone()
        days = set()
        for attendance in self.env['hr.attendance'].sudo().search(domain):
            employee = attendance.employee_id.id
            if attendance.retail_shift_day:
                days.add((employee, attendance.retail_shift_day))
            local = attendance.check_in.replace(tzinfo=ZoneInfo('UTC')).astimezone(tz)
            days.add((employee, local.date()))
        return days

    @api.depends('employee_id', 'date')
    def _compute_has_manual_attendance(self):
        days = self._manual_days(self.employee_id.ids)
        for record in self:
            record.has_manual_attendance = (record.employee_id.id, record.date) in days

    def _search_has_manual_attendance(self, operator, value):
        # Odoo 19 hands a search method ('in', {True}) for "= True": a plain value is one value,
        # anything else iterable is a set of them.
        if operator in ('=', '!='):
            values = {bool(value)}
        elif operator in ('in', 'not in'):
            values = {bool(v) for v in value}
        else:
            raise NotImplementedError(operator)
        if operator in ('!=', 'not in'):
            values = {True, False} - values
        days = self._manual_days()
        rows = self.sudo().search([
            ('employee_id', 'in', list({employee for employee, _day in days})),
            ('date', 'in', list({day for _employee, day in days})),
        ]) if days else self.browse()
        ids = [row.id for row in rows if (row.employee_id.id, row.date) in days]
        if values == {True}:
            return [('id', 'in', ids)]
        if values == {False}:
            return [('id', 'not in', ids)]
        return [] if values else [('id', 'in', [])]
