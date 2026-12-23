"""The day as the screens show it: its calendar colour, the month's summary beside it, and
the step of the lateness ladder it stood on. Split from retail_attendance_day.py."""
from zoneinfo import ZoneInfo

from odoo import _, api, fields, models

from .retail_attendance_day import LATE_ARRIVAL_DOMAIN


def _hours_minutes_text(minutes):
    return '%d:%02d' % divmod(int(round(minutes or 0)), 60)


class RetailAttendanceDayCalendar(models.Model):
    _inherit = 'retail.attendance.day'

    CALENDAR_COLORS = {'ok': 10, 'permission': 4, 'mission': 4, 'leave': 4, 'warning': 3,
                       'review': 2, 'awaiting_device': 2, 'deduction': 1, 'absent': 1, 'rest': 0}

    @api.depends('state')
    def _compute_calendar_color(self):
        for day in self:
            day.calendar_color = self.CALENDAR_COLORS.get(day.state, 0)


class RetailAttendanceDaySummary(models.Model):
    """What happened on the day, in one sentence.

    The list read as columns of zeros and empty times on exactly the days that needed explaining:
    a forgotten punch has no attendance record, so no check-in or check-out to show. This says it
    in words -- when the person came, when they left, how late, and, for a forgotten punch, which
    one was forgotten: the scan that exists is read against the shift, an arrival in its first half
    and a departure in its second, the same zones the daily check-in list uses."""
    _inherit = 'retail.attendance.day'

    day_summary = fields.Char(compute='_compute_day_summary', string="What happened")
    missing_side = fields.Selection(
        [('check_in', "Forgot to scan in"), ('check_out', "Forgot to scan out")],
        compute='_compute_day_summary', string="Forgotten punch")

    @api.depends_context('lang')
    def _compute_day_summary(self):
        tz = self.env['ar.daily.attendance']._local_timezone()

        def clock(moment):
            return moment.replace(tzinfo=ZoneInfo('UTC')).astimezone(tz).strftime('%H:%M') \
                if moment else ''

        states = dict(self._fields['state']._description_selection(self.env))
        for day in self:
            day.missing_side = False
            # A day HR decided is told by its scans, whatever it was decided as: an absence HR
            # recorded may well have a scan on it.
            if day.state == 'absent' and not day.hr_decision and day.stopped_scanning:
                # No shift on it: "a rostered day" was not true.
                day.day_summary = _("Absent: no shift and no scan, two days or more in a row")
                continue
            if day.state == 'absent' and not day.hr_decision:
                day.day_summary = _("Absent: no scan at all on a rostered day")
                continue
            if day.missing_punch and day.actual_check_in and day.actual_check_out:
                day.day_summary = _(
                    "A forgotten punch completed by HR: in at %(start)s, out at %(end)s",
                    start=clock(day.actual_check_in), end=clock(day.actual_check_out))
                continue
            if day.missing_punch:
                scan = day.unpaired_scan_time or day.actual_check_in or day.actual_check_out
                side = 'check_out'
                if scan and day.expected_start and day.expected_end:
                    middle = day.expected_start + (day.expected_end - day.expected_start) / 2
                    side = 'check_out' if scan < middle else 'check_in'
                day.missing_side = side
                if not scan and day.hr_decision:
                    day.day_summary = _("A forgotten punch, decided by HR")
                elif not scan:
                    day.day_summary = _("One scan only; its time is not on file")
                elif side == 'check_out':
                    day.day_summary = _("Scanned in at %(time)s and never scanned out",
                                        time=clock(scan))
                else:
                    day.day_summary = _("Scanned out at %(time)s and never scanned in",
                                        time=clock(scan))
                continue
            if day.actual_check_in:
                parts = [_("In at %(time)s", time=clock(day.actual_check_in))]
                if day.late_minutes:
                    parts.append(_("%(minutes)s min late", minutes=day.late_minutes))
                if day.actual_check_out:
                    parts.append(_("out at %(time)s", time=clock(day.actual_check_out)))
                if day.early_leave_minutes:
                    parts.append(_("left %(minutes)s min early", minutes=day.early_leave_minutes))
                if day.permission_used:
                    parts.append(_("permission %(minutes)s min",
                                   minutes=day.permission_minutes_charged))
                day.day_summary = ", ".join(parts)
                continue
            day.day_summary = states.get(day.state, '')


class RetailAttendanceDayLadder(models.Model):
    """Where the day sits on the ladder: the balance it spent and what is left
    of it, then the warning, then the quarter or half day and why -- in one column, on every
    screen that shows lateness, so nobody has to add the rows up to know why this one cost money.

    Read off what the engine stored; the rules themselves are not touched here."""
    _inherit = 'retail.attendance.day'

    ladder_step = fields.Char(
        compute='_compute_ladder_step', string="Ladder",
        help="The rung this day reached: permission minutes taken from the monthly balance and "
             "what is left, the warning, or the deduction and its size.")
    month_ladder_ids = fields.Many2many(
        'retail.attendance.day', compute='_compute_month_ladder_ids',
        string="This month's ladder",
        help="The same employee's late, forgotten-punch and absent days in this financial month, "
             "in order: the ones before this day are what decided it.")

    @api.depends_context('lang')
    @api.depends('state', 'missing_punch', 'permission_minutes_charged',
                 'permission_balance_left', 'permission_balance_applied', 'permissions_allowed',
                 'violation_sequence', 'deduction_step', 'deduction_days', 'roster_unapproved',
                 'shift_source', 'excess_minutes', 'hr_decision', 'stopped_scanning')
    def _compute_ladder_step(self):
        for day in self:
            day.ladder_step = day._retail_ladder_step()

    def _retail_ladder_step(self):
        self.ensure_one()
        # Read before the rest: with nothing deducted, an absence here read "excused by HR".
        if self.roster_unapproved and self.state in ('absent', 'deduction'):
            return _("Held, nothing deducted: the roster was copied from last week and HR have "
                     "not confirmed it")
        if self.state == 'absent' and self._retail_absence_excused():
            return _("Absent with permission: %(days)s day(s) deducted", days=self.deduction_days)
        if self.state == 'absent' and self.stopped_scanning and not self.hr_decision:
            # Its one day is the stopped-scanning rule's, not an excuse HR gave.
            return _("Absent, stopped scanning: %(days)s day deducted", days=self.deduction_days)
        if self.state == 'absent':
            return _("Absent without permission: %(days)s day(s) deducted",
                     days=self.deduction_days)
        if self.missing_punch:
            if self.state == 'warning':
                return _("Forgotten punch no. %(n)s: warning", n=self.violation_sequence)
            if self.state == 'deduction':
                return _("Forgotten punch no. %(n)s: %(amount)s day deducted",
                         n=self.violation_sequence, amount=self._retail_step_amount())
            return False
        if self.state == 'permission':
            if not self.permission_balance_applied:
                return _("Permission: %(left)s of %(total)s left this month",
                         left=self.permission_balance_left, total=self.permissions_allowed)
            return _("Permission: %(charged)s min from the balance, %(left)s of %(total)s min left",
                     charged=self.permission_minutes_charged, left=self.permission_balance_left,
                     total=self.permission_balance_applied)
        if self.state == 'warning':
            return _("Balance used up (%(left)s min left): warning, violation no. %(n)s",
                     left=self.permission_balance_left, n=self.violation_sequence)
        if self.state == 'deduction':
            if self.deduction_step == 'actual':
                return _("Violation no. %(n)s: %(days)s day for the time lost",
                         n=self.violation_sequence, days=self.deduction_days)
            return _("Violation no. %(n)s: %(amount)s day deducted (%(size)s)",
                     n=self.violation_sequence, amount=self._retail_step_amount(),
                     size=self._retail_step_size())
        return False

    def _retail_step_amount(self):
        return _("half a") if self.deduction_step == 'half' else _("a quarter")

    def _retail_step_size(self):
        """Why the step is the size it is: the hour that separated a quarter from a half, or, from
        the regulation's date, nothing at all -- every lateness past the balance is a quarter."""
        if self.deduction_step == 'half':
            return _("an hour or more")
        if self.policy_id and self.date and self.policy_id._retail_quarter_day_only(self.date):
            return _("whatever its length")
        return _("under an hour")

    @api.depends('employee_id', 'date')
    def _compute_month_ladder_ids(self):
        for day in self:
            if not (day.employee_id and day.date):
                day.month_ladder_ids = False
                continue
            start, end = self.env.company._retail_financial_month(day.date)
            day.month_ladder_ids = self.search(
                [('employee_id', '=', day.employee_id.id),
                 ('date', '>=', start), ('date', '<=', end),
                 '|', '|', ('missing_punch', '=', True), ('state', '=', 'absent'),
                 ('state', 'in', ('permission', 'warning', 'deduction'))],
                order='date')

    @api.model
    def _retail_backfill_late_arrival(self):
        """Fill late_arrival on the days judged before it existed, once.

        The judgment sets it on every day it writes, but only the previous and current months are
        judged again on their own. Read back from what the day stored: a late arrival past the
        grace raised the day to the ladder and put the late minutes into the counted minutes. A
        first-half errand removed them from the counted minutes, which is what tells the two apart.
        """
        marker = 'ar_attendance.late_arrival_backfilled'
        parameters = self.env['ir.config_parameter'].sudo()
        if parameters.get_param(marker):
            return
        self.env.cr.execute("""
            UPDATE retail_attendance_day
               SET late_arrival = TRUE
             WHERE late_arrival IS NOT TRUE
               AND missing_punch IS NOT TRUE
               AND state IN ('permission', 'warning', 'deduction')
               AND late_minutes > COALESCE(grace_minutes_applied, 0)
               AND excess_minutes >= late_minutes
        """)
        self.invalidate_model(['late_arrival'])
        parameters.set_param(marker, fields.Date.context_today(self).isoformat())

    @api.model
    def _retail_ladder_totals(self, days):
        """The month in the numbers the ladder runs on, for the month summary and the cycle
        board: days absent, late days, forgotten punches, warnings, days deducted, and the
        permission minutes spent and left."""
        # Late days are the late arrivals, as every other screen counts them (LATE_ARRIVAL_DOMAIN):
        # the ladder also holds early departures and minutes inside the grace, so counting it
        # said "2 late days" beside "20 minutes late" for the same month.
        late = days.filtered_domain(LATE_ARRIVAL_DOMAIN)
        charged = sum(days.mapped('permission_minutes_charged'))
        balance = max(days.mapped('permission_balance_applied') or [0])
        return {
            'absent': len(days.filtered(lambda d: d.state == 'absent')),
            'late_days': len(late),
            'forgotten': len(days.filtered('missing_punch')),
            'warnings': len(days.filtered(lambda d: d.state == 'warning')),
            # What the days finally cost, a waived deduction off.
            'deduction_days': round(sum(days.mapped('final_deduction_days')), 2),
            'permission_charged': charged,
            'permission_left': max(balance - charged, 0) if balance else None,
        }


class RetailAttendanceDayByHand(models.Model):
    """Whether the day's attendance was entered by hand, on the day itself."""
    _inherit = 'retail.attendance.day'

    by_hand_label = fields.Char(
        compute='_compute_by_hand_label', string="By hand",
        help="The day's attendance was entered by hand rather than paired from scans: for a new "
             "employee in training, or confirmed by HR.")

    @api.depends('attendance_ids.retail_manually_confirmed',
                 'attendance_ids.retail_new_hire_training')
    def _compute_by_hand_label(self):
        for day in self:
            attendances = day.sudo().attendance_ids
            if any(attendances.mapped('retail_new_hire_training')):
                day.by_hand_label = _("By hand · training")
            elif any(attendances.mapped('retail_manually_confirmed')):
                day.by_hand_label = _("By hand")
            else:
                day.by_hand_label = False
