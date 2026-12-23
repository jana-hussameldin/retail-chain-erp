from datetime import timedelta

from odoo import _, api, fields, models
from odoo.exceptions import UserError, ValidationError

from .day_memo import day_memo


class RetailAttendanceMission(models.Model):
    """An official errand: HR saying an employee is out on the company's
    business, not at their post, and that the day (or half of it) must not be judged as if they
    were.

    WHY THIS TAKES EFFECT IMMEDIATELY, WITH NO APPROVAL ROUTE
    -----------------------------------------------------------
    Recorded by owner's request the same way a permission is (see
    retail.attendance.permission): HR enters it once the decision to send somebody out
    is made, so there is nobody left to ask.

    WHY A FULL DAY AND A HALF DAY ARE DIFFERENT SHAPES, NOT ONE FIELD WITH A FRACTION
    -----------------------------------------------------------------------------------
    A full day needs nothing from the attendance engine at all: no scan is expected, so nothing
    about the day's evidence matters. A half day is the opposite -- it still needs one real scan,
    and which half is out on the errand decides which END of the day that scan has to satisfy and
    which one is excused. Folding that into one "how much of the day" number would still need a
    second field to say which half, so it is kept as the one choice the form actually asks.
    """
    _name = 'retail.attendance.mission'
    _description = 'Official Errand'
    _inherit = ['mail.thread', 'retail.dated.branch.mixin']
    _order = 'date_from desc, id desc'
    _retail_branch_date = 'date_from'

    employee_id = fields.Many2one(
        'hr.employee', string="Employee", required=True, index=True, tracking=True,
        ondelete='cascade')
    date_from = fields.Date(
        string="From", required=True, index=True, tracking=True,
        default=fields.Date.context_today)
    date_to = fields.Date(
        string="To", required=True, tracking=True,
        default=fields.Date.context_today)
    mission_type = fields.Selection(
        [('full', "Full day"), ('half', "Half day")],
        string="Extent", required=True, default='full', tracking=True,
        help="A full day needs no scan at all. A half day still expects one, on the end of the "
             "day the employee was actually at their post.")
    half_period = fields.Selection(
        [('first_half', "First half -- out, then back to work"),
         ('second_half', "Second half -- at work, then out")],
        string="Which Half", tracking=True,
        help="First half: the check-in when they return is not judged for lateness, and the "
             "check-out at the end of the day is still expected. Second half: the check-in in the "
             "morning is judged normally, and the check-out is not expected.")
    destination = fields.Char(string="Destination", required=True, tracking=True)
    reason = fields.Text(string="Reason", required=True, tracking=True)

    department_id = fields.Many2one(
        'hr.department', compute='_compute_retail_dated_branch', store=True, index=True,
        readonly=True, string='Department',
        help="The branch the employee belonged to on this record's own date, not the one they"
             " are in today: a transfer leaves the past where it happened.")
    recorded_by = fields.Many2one(
        'res.users', string="Recorded By", readonly=True, copy=False,
        default=lambda self: self.env.uid)
    # Cancelled rather than deleted: the errand was recorded and acted on -- the days were judged by
    # it -- so undoing it keeps who recorded it, who cancelled it and when, in the chatter. Nobody
    # but HR's manager could delete one, so an errand entered by mistake could not be taken back by
    # HR. 'requested': somebody whose requests go to HR asks for his own errand, and it covers
    # nothing until an HR officer approves it -- everything the engine reads asks for 'recorded'.
    state = fields.Selection(
        [('requested', "Requested"), ('recorded', "Recorded"), ('cancelled', "Cancelled")],
        string="Status", default='recorded', required=True, readonly=True, tracking=True,
        index=True)
    # The errand an HR decision on the day recorded: the decision makes the day an errand by itself,
    # so the day's automatic judgment -- kept beside the decision -- reads past this one (_for_day),
    # and only taking the decision back cancels it.
    hr_decision_day_id = fields.Many2one(
        'retail.attendance.day', string="Recorded by the HR Decision on", readonly=True,
        copy=False, index='btree_not_null', ondelete='set null')

    _dates_ordered = models.Constraint(
        'CHECK (date_from <= date_to)',
        "The end of the errand cannot come before its start.",
    )

    @api.constrains('mission_type', 'half_period', 'date_from', 'date_to')
    def _check_half_day_shape(self):
        for mission in self:
            if mission.mission_type == 'half':
                if mission.date_from != mission.date_to:
                    raise ValidationError(_(
                        "A half-day errand covers one day. Enter a full-day errand for each of "
                        "the other days, or a separate half-day errand for this one."))
                if not mission.half_period:
                    raise ValidationError(_(
                        "Say which half of the day the errand covers."))
            elif mission.half_period:
                raise ValidationError(_(
                    "A full-day errand does not have a half to choose."))

    @api.constrains('employee_id', 'date_from', 'date_to', 'state')
    def _check_no_overlap(self):
        for mission in self.filtered(lambda m: m.state == 'recorded'):
            overlapping = self.search([
                ('id', '!=', mission.id),
                ('state', '=', 'recorded'),
                ('employee_id', '=', mission.employee_id.id),
                ('date_from', '<=', mission.date_to),
                ('date_to', '>=', mission.date_from),
            ])
            if overlapping:
                raise ValidationError(_(
                    "%(employee)s already has an errand recorded that covers part of this "
                    "period (%(other)s).", employee=mission.employee_id.name,
                    other=overlapping[0].display_name))

    @api.depends('employee_id', 'date_from', 'date_to', 'destination')
    def _compute_display_name(self):
        for mission in self:
            period = (str(mission.date_from) if mission.date_from == mission.date_to
                     else "%s - %s" % (mission.date_from or '', mission.date_to or ''))
            mission.display_name = "%s - %s - %s" % (
                mission.employee_id.name or '', period, mission.destination or '')

    def _retail_rebuild_days(self):
        """A mission changes how the days it covers must be judged, and so the days after them
        in the month, whose balance and ladder follow from them."""
        # The HR decision on a day records or cancels its errand and judges the month itself
        # once it is done (retail_attendance_day_decision.py).
        if self.env.context.get('retail_rejudge_later'):
            return
        Day = self.env['retail.attendance.day']
        for mission in self:
            if mission.employee_id and mission.date_from and mission.date_to:
                Day._retail_rejudge_from(mission.employee_id, mission.date_from,
                                             mission.date_to)

    def _retail_closed_days(self):
        """{mission: [days of a closed month it covers]} for the recorded errands."""
        Close = self.env['retail.attendance.month.close']
        found = {}
        for mission in self.filtered(lambda m: m.state == 'recorded'):
            if mission.employee_id and mission.date_from and mission.date_to:
                locked = Close._retail_locked_days(mission.employee_id, [
                    mission.date_from + timedelta(days=offset)
                    for offset in range((mission.date_to - mission.date_from).days + 1)])
                if locked:
                    found[mission] = set(locked)
        return found

    def _retail_tell_closed_month(self, before=None):
        """An errand recorded, moved or cancelled over a closed month is kept, and HR is told to
        settle those days on the next payslip. The rebuild leaves the closed
        days alone, so without the word the absence it lifts stayed on the payslip unsaid
. A requested errand covers nothing yet, so it says nothing."""
        Close = self.env['retail.attendance.month.close']
        found = self._retail_closed_days()
        for mission, days in (before or {}).items():
            found.setdefault(mission, set()).update(days)
        for mission, days in found.items():
            if mission.exists():
                Close._retail_tell_hr_closed_change(
                    mission, mission.employee_id, days, _("An official errand"))

    @api.model
    def default_get(self, fields_list):
        values = super().default_get(fields_list)
        # The employee's own "My Permissions and Errands" screen: what he asks for is his own.
        if (self.env.context.get('retail_my_request') and 'employee_id' in fields_list
                and not values.get('employee_id')):
            values['employee_id'] = self.env.user.employee_id.id
        return values

    def _retail_is_hr(self):
        return self.env.su or self.env.user.has_group('hr.group_hr_user')

    @api.model_create_multi
    def create(self, vals_list):
        for values in vals_list:
            if self._retail_is_hr():
                break
            # HR records an errand, which takes the absence off its days at once. Anybody else may
            # only ask for his own, and only when HR decides his requests.
            employee = self.env['hr.employee'].browse(values.get('employee_id')).sudo()
            if employee.user_id != self.env.user or not employee._retail_requests_go_to_hr():
                raise UserError(_(
                    "An official errand is recorded by HR. You can ask for one yourself only if "
                    "HR decides your requests."))
            values['state'] = 'requested'
        missions = super().create(vals_list)
        missions._retail_tell_closed_month()
        missions.filtered(lambda m: m.state == 'recorded')._retail_rebuild_days()
        requested = missions.filtered(lambda m: m.state == 'requested')
        Board = self.env['retail.task.board']
        for mission in requested:
            body = _("%(employee)s asks HR for an official errand: %(errand)s.",
                     employee=mission.employee_id.name, errand=mission.display_name)
            Board._retail_tell_hr(_("Retail Chain · a request for HR"), body,
                                      'errand_requests')
        return missions

    def write(self, vals):
        if not self.env.su:
            # The status moves only by the buttons, which check who presses them: an
            # errand asked for, or one HR had cancelled, is not written straight to recorded.
            if 'state' in vals:
                raise UserError(_("An errand is approved or cancelled with its buttons."))
            if not self._retail_is_hr():
                own = all(m.state == 'requested' and m.employee_id.user_id == self.env.user
                          for m in self)
                if not own or 'employee_id' in vals:
                    raise UserError(_("An official errand is changed by HR."))
        judged = set(vals) & {'employee_id', 'date_from', 'date_to', 'mission_type',
                              'half_period', 'state'}
        # The days it covered and the days it covers now: cancelling or moving an errand out of a
        # closed month changes that month as much as recording one in it.
        before = self._retail_closed_days() if judged else {}
        result = super().write(vals)
        if judged:
            self._retail_tell_closed_month(before)
            self._retail_rebuild_days()
        return result

    def unlink(self):
        for mission, days in self._retail_closed_days().items():
            self.env['retail.attendance.month.close']._retail_tell_hr_closed_change(
                mission, mission.employee_id, days, _("A deleted official errand"))
        Day = self.env['retail.attendance.day']
        pending = [(m.employee_id, m.date_from, m.date_to) for m in self]
        result = super().unlink()
        for employee, date_from, date_to in pending:
            Day._retail_rejudge_from(employee, date_from, date_to)
        return result

    def action_cancel(self):
        """HR taking back an errand recorded by mistake, and its days judged again without it. On
        a request still waiting, this is HR refusing it."""
        self.check_access('write')
        decided = self.filtered(lambda m: m.hr_decision_day_id.hr_decision == 'mission')
        if decided:
            raise UserError(_(
                "The errand %(errand)s was recorded by HR's decision on the attendance day. Take "
                "it back from the day itself, with «Back to the automatic calculation».",
                errand=decided[0].display_name))
        if not self._retail_is_hr():
            raise UserError(_("An official errand is approved, refused or cancelled by HR."))
        self.filtered(lambda m: m.state in ('requested', 'recorded')).sudo().write(
            {'state': 'cancelled'})
        return True

    def action_approve_request(self):
        """An HR officer approving an errand somebody asked HR for: from now on it covers its
        days, exactly as if HR had recorded it."""
        if not (self.env.su or self.env.user.has_group('hr.group_hr_user')):
            raise UserError(_("A requested errand is approved by HR."))
        self.filtered(lambda m: m.state == 'requested').sudo().write({'state': 'recorded'})
        return True

    # ------------------------------------------------------------------ what the engine asks

    @api.model
    def _for_day(self, employee, day):
        """The errand covering this employee on this day, if any.

        Not one an HR decision recorded: that decision makes the day an errand on its own, and
        the automatic judgment kept beside it must say what the day would be without it."""
        memo = day_memo(self.env)
        if memo is not None:
            key = ('mission', employee.id)
            if key not in memo:
                memo[key] = self.sudo().search([
                    ('employee_id', '=', employee.id), ('state', '=', 'recorded'),
                    ('hr_decision_day_id', '=', False)])
            return next((mission for mission in memo[key]
                         if mission.date_from <= day <= mission.date_to), self.sudo().browse())
        return self.sudo().search([
            ('employee_id', '=', employee.id), ('state', '=', 'recorded'),
            ('hr_decision_day_id', '=', False),
            ('date_from', '<=', day), ('date_to', '>=', day),
        ], limit=1)

    @api.model
    def _retail_days_covered(self, employee_ids, date_from, date_to):
        """{employee: {days}} for every day an errand covers, so a full-day errand with no scan
        and no roster entry is still put in front of the day-building engine to be judged."""
        domain = [('state', '=', 'recorded')]
        if employee_ids is not None:
            domain.append(('employee_id', 'in', list(employee_ids)))
        if date_from:
            domain.append(('date_to', '>=', date_from))
        if date_to:
            domain.append(('date_from', '<=', date_to))
        result = {}
        for mission in self.sudo().search(domain):
            day = mission.date_from
            while day <= mission.date_to:
                result.setdefault(mission.employee_id, set()).add(day)
                day = fields.Date.add(day, days=1)
        return result
