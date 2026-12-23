"""A deducted or absent day says how long was actually spent against the shift.

full_shift_worked marks a deducted late or early day whose presence still covered the whole shift.
Waiving it is not a route of its own: ar_payroll offers HR's existing deduction waiver on those days
.
"""
from zoneinfo import ZoneInfo

from odoo import _, api, fields, models
from odoo.exceptions import UserError

from .clock import format_clock


def _hours_text(hours):
    minutes = int(round((hours or 0.0) * 60))
    return "%d:%02d" % divmod(minutes, 60)


class RetailAttendanceDayWaiver(models.Model):
    _inherit = 'retail.attendance.day'

    # From the scans themselves, check-in to check-out. hr.attendance's worked hours take the
    # working schedule's break off, so a whole 09:00 to 17:00 read as seven hours against an
    # eight-hour shift and no full shift could ever be found.
    present_hours = fields.Float(
        compute='_compute_shift_time', string="Time Present",
        help="From the first check-in to the last check-out of the day, with no break taken off.")
    shift_presence_hours = fields.Float(
        compute='_compute_shift_time', string="Inside the Shift Hours",
        help="How much of the time present fell between the shift's own start and end.")
    shift_time_summary = fields.Char(
        compute='_compute_shift_time', string="Time Against the Shift",
        help="How long was spent at work on this day against how long the shift is.")
    full_shift_worked = fields.Boolean(
        compute='_compute_shift_time', string="Full Shift Worked",
        search='_search_full_shift_worked',
        help="A deducted late or early day on which the time present still reached the whole "
             "length of the shift: HR may waive its deduction.")
    # The table of deductions that may go: nine hours present on a deducted day, whatever the
    # shift's length, and the row's figures as a clock the branch reads.
    full_day_present = fields.Boolean(
        compute='_compute_shift_time', string="Nine Hours Present",
        search='_search_full_day_present',
        help="A deducted day on which the time present reached nine hours.")
    shift_window = fields.Char(compute='_compute_shift_time', string="Shift")
    check_in_clock = fields.Char(compute='_compute_shift_time', string="Came")
    check_out_clock = fields.Char(compute='_compute_shift_time', string="Left")
    shift_cover = fields.Char(
        compute='_compute_shift_time', string="Whole Shift?",
        help="Whether the time present reached the length of the shift, or by how much it fell "
             "short.")

    @api.depends('attendance_ids.check_in', 'attendance_ids.check_out', 'expected_start',
                 'expected_end',
                 'expected_hours', 'deduction_days', 'missing_punch', 'state',
                 'actual_check_in', 'actual_check_out', 'hr_decision')
    @api.depends_context('lang')
    def _compute_shift_time(self):
        tz = self.env['retail.attendance.punch']._pairing_settings()['tz']
        for day in self:
            attendances = day.sudo().attendance_ids
            present = inside = 0.0
            for attendance in attendances.filtered(lambda a: a.check_in and a.check_out):
                present += (attendance.check_out - attendance.check_in).total_seconds() / 3600.0
                if day.expected_start and day.expected_end:
                    start = max(attendance.check_in, day.expected_start)
                    end = min(attendance.check_out, day.expected_end)
                    if end > start:
                        inside += (end - start).total_seconds() / 3600.0
            day.present_hours = present
            day.shift_presence_hours = inside
            day.shift_time_summary = _(
                "%(present)s present against a %(shift)s shift, %(inside)s of it inside the "
                "shift hours.", present=_hours_text(present),
                shift=_hours_text(day.expected_hours),
                inside=_hours_text(inside)) if day.expected_hours else False
            # Not a deduction HR decided by hand: HR chose that figure knowing the day.
            deducted = bool(day.state == 'deduction' and day.deduction_days
                            and not day.missing_punch and not day.hr_decision)
            day.full_shift_worked = bool(
                deducted and day.expected_hours
                and round(present * 60) >= round(day.expected_hours * 60))
            day.full_day_present = bool(
                deducted and day.employee_id
                and round(present * 60) >= round(day.employee_id._retail_full_day_hours() * 60))
            clock = lambda moment: format_clock(day.env, moment.replace(
                tzinfo=ZoneInfo('UTC')).astimezone(tz)) if moment else False
            day.shift_window = _("%(start)s – %(end)s (%(hours)s h)",
                                 start=clock(day.expected_start), end=clock(day.expected_end),
                                 hours=_hours_text(day.expected_hours))                 if day.expected_start and day.expected_end else False
            day.check_in_clock = clock(day.actual_check_in)
            day.check_out_clock = clock(day.actual_check_out)
            short = round((day.expected_hours - present) * 60) if day.expected_hours else 0
            day.shift_cover = (_("Whole shift") if short <= 0 else
                               _("%(minutes)s min short", minutes=short))                 if day.expected_hours and present else False

    def _retail_deducted_days(self):
        """Every deducted late or early day, the ones a full shift can be found on."""
        return self.sudo().search([('state', '=', 'deduction'), ('deduction_days', '>', 0),
                                   ('missing_punch', '=', False), ('hr_decision', '=', False)])

    def _search_full_shift_worked(self, operator, value):
        return self._retail_search_by_presence('full_shift_worked', operator, value)

    def _search_full_day_present(self, operator, value):
        return self._retail_search_by_presence('full_day_present', operator, value)

    def _retail_search_by_presence(self, name, operator, value):
        # Computed from the scans each time, so searched the same way: on the deducted days only,
        # which are the only days either can be true on.
        if operator not in ('=', '!=') or not isinstance(value, bool):
            raise UserError(_("This can only be searched as set or not set."))
        ids = self._retail_deducted_days().filtered(name).ids
        return [('id', 'in' if (operator == '=') == value else 'not in', ids)]

    # A day nobody planned -- no roster, or one copied forward unapproved -- is judged by nobody and
    # waits for HR. Stored, so the rebuild keeps HR's word (_build_for_employee).
    full_day_confirmed_by = fields.Many2one(
        'res.users', string="Full Day Confirmed by", readonly=True, copy=False)
    full_day_confirmed_on = fields.Datetime(string="Full Day Confirmed on", readonly=True,
                                            copy=False)
    full_day_confirmable = fields.Boolean(
        compute='_compute_full_day_confirmable', search='_search_full_day_confirmable',
        help="A day with no approved roster on which the scans reach a full shift: HR may confirm "
             "it by hand as a full day worked.")

    def _retail_full_day_minutes(self):
        """The minutes that make a full day of a day with no shift: nine hours (eight for the
        accountants, from the job), less the grace period the day was judged with
."""
        self.ensure_one()
        full = round(self.employee_id._retail_full_day_hours() * 60)
        return full - (self.grace_minutes_applied or 0)

    @api.depends('state', 'present_hours', 'is_closed', 'full_day_confirmed_by',
                 'grace_minutes_applied', 'employee_id.job_id.retail_full_day_hours')
    def _compute_full_day_confirmable(self):
        for day in self:
            day.full_day_confirmable = bool(
                day.state == 'review' and not day.is_closed and not day.full_day_confirmed_by
                and day.present_hours
                and round(day.present_hours * 60) >= day._retail_full_day_minutes())

    def _search_full_day_confirmable(self, operator, value):
        if operator not in ('=', '!=') or not isinstance(value, bool):
            raise UserError(_("This can only be searched as set or not set."))
        candidates = self.sudo().search([('state', '=', 'review'), ('is_closed', '=', False),
                                         ('full_day_confirmed_by', '=', False)])
        ids = candidates.filtered('full_day_confirmable').ids
        return [('id', 'in' if (operator == '=') == value else 'not in', ids)]

    # HR's old choice to take a no-shift day's shortfall from the permission balance by hand. The
    # balance is now spent by itself and nothing reads these; they stay one release so a database
    # upgrading from before can still validate its stored views.
    balance_charged_by = fields.Many2one('res.users', string="Charged to the Balance by",
                                         readonly=True, copy=False)
    balance_charged_on = fields.Datetime(string="Charged to the Balance on", readonly=True,
                                         copy=False)

    # The days nobody rostered, against the full nine hours:.
    nine_hour_cover = fields.Char(
        compute='_compute_nine_hour_cover', string="Against 9 Hours",
        help="Whether the time present on a day with no shift reached the full nine hours, or by "
             "how much it fell short.")

    @api.depends('present_hours', 'shift_source', 'full_day_confirmed_by', 'state',
                 'grace_minutes_applied', 'employee_id.job_id.retail_full_day_hours')
    @api.depends_context('lang')
    def _compute_nine_hour_cover(self):
        for day in self:
            if day.full_day_confirmed_by:
                day.nine_hour_cover = _("Confirmed a full day")
                continue
            full = round(day.employee_id._retail_full_day_hours() * 60)
            short = full - round(day.present_hours * 60)
            if short <= 0:
                cover = _("Whole day")
            elif short <= (day.grace_minutes_applied or 0):
                cover = _("Whole day (%(time)s short, inside the grace period)",
                          time=_hours_text(short / 60.0))
            else:
                cover = _("%(time)s short", time=_hours_text(short / 60.0))
            day.nine_hour_cover = (cover)                 if day.present_hours else False

    def action_confirm_full_day_many(self):
        """The rows HR ticked on the days with no shift, confirmed full days in one press; the
        ones that cannot be (short of nine hours, already confirmed, a closed month) are left."""
        user = self.env.user
        if not (user.has_group('hr.group_hr_user') and user._retail_decides_hr_work()):
            raise UserError(_("Only HR confirms a day by hand."))
        days = self.filtered('full_day_confirmable')
        if not days:
            raise UserError(_("None of the chosen days can be confirmed: each needs nine hours "
                              "present, or short of them by no more than the grace period, no "
                              "shift, and a month still open."))
        days.action_confirm_full_day()
        skipped = len(self) - len(days)
        return {'type': 'ir.actions.client', 'tag': 'display_notification', 'params': {
            'type': 'success',
            'message': _("%(count)s days confirmed as full days.", count=len(days)) + (
                " " + _("%(skipped)s chosen days were left.", skipped=skipped) if skipped else ""),
            'next': {'type': 'ir.actions.client', 'tag': 'soft_reload'},
        }}

    def action_confirm_full_day(self):
        """HR's word that a day nobody planned was a full day worked: no lateness, no deduction."""
        user = self.env.user
        if not (user.has_group('hr.group_hr_user') and user._retail_decides_hr_work()):
            raise UserError(_("Only HR confirms a day by hand."))
        refused = self.filtered(lambda day: not day.full_day_confirmable)
        if refused:
            raise UserError(_(
                "%(name)s on %(day)s cannot be confirmed as a full day: only a day waiting for "
                "review, in a month still open, whose scans reach a full shift.",
                name=refused[0].employee_id.name, day=refused[0].date))
        self.sudo().write({'full_day_confirmed_by': self.env.uid,
                           'full_day_confirmed_on': fields.Datetime.now()})
        return self.action_rebuild()
