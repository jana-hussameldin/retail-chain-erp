import logging

from datetime import UTC, datetime, time, timedelta

from markupsafe import Markup

from odoo import _, api, fields, models
from odoo.exceptions import UserError, ValidationError

_logger = logging.getLogger(__name__)


class RetailCloseHeld(UserError):
    """What stops a month closing, shown with a button opening the screen that settles it.

    Still a UserError, so every caller and test that expects one gets one. The web client picks
    the dialog by the exception's class, falling back to context['exception_class']: naming
    RedirectWarning there shows this one as a RedirectWarning -- the message, the action, the
    button and the context the action runs with, read from args in that order."""

    def __init__(self, message, action, button_text, additional_context=None):
        super().__init__(message)
        self.args = (message, action, button_text, additional_context)
        self.context = {'exception_class': 'odoo.exceptions.RedirectWarning'}

    def __str__(self):
        return str(self.args[0])


class RetailAttendanceClose(models.Model):
    """The monthly attendance close: HR finalising a month's lateness, with a name and a date.

    WHY THIS IS NOT AN APPROVAL, AND WHY THAT MATTERS
    -------------------------------------------------
    Lateness deductions briefly had a proposed -> approved workflow, on the reasoning that money
    leaving somebody's pay should carry a signature. That was wrong, and the correction is worth
    keeping because it is easy to make again.

    HR owns the attendance policy: the grace period, the two monthly permissions and their limits,
    and the escalation from warning to a quarter day to a half day. Those were agreed up front.
    Computing lateness against them is therefore the APPLICATION OF AN APPROVED POLICY, not a new
    decision -- and asking HR to approve the output of a rule HR itself set is a signature that
    adds no judgement. Worse, it created a queue: 948 days across two years, sitting unactioned,
    which is the very failure the approval was meant to prevent. A control nobody has time to
    exercise is not a control.

    So there is no state on the deduction and nothing gates it. What survives is the part that was
    genuinely missing: a record of WHO closed a month and WHEN, and a point after which the figures
    stop moving.

    OVERTIME IS THE OPPOSITE CASE, DELIBERATELY
    -------------------------------------------
    Overtime keeps its approval, because it is not the application of a settled
    rule. Whether a branch actually needed those hours is a fresh judgement every time, made by the
    General Manager. Nobody wrote a policy that decides it
    in advance.

    That asymmetry is the design, not an inconsistency: a figure derived from an agreed rule needs
    a closing date, and a figure derived from somebody's judgement needs a second signature.

    FINANCE REVIEWS, AND DOES NOT GATE
    ----------------------------------
    Finance reads this and can post a note on it, and reviews the deduction again on the payroll
    sheet later. It has no write access and no button: a review that can block is an approval by
    another name, and the payroll sheet is the stage where finance's own review belongs.
    """
    _name = 'retail.attendance.month.close'
    # Its «الفروع» side panel lists every branch (ar_hr, retail_branch_panel).
    _retail_branch_panel_fields = ('department_id',)
    _description = 'Monthly Attendance Close'
    _order = 'date_from desc, id desc'
    # The HR manager holds write on the closes for the note, and for the period while it is still
    # open (see write); the state and who closed are the buttons' alone, or a write over RPC
    # closed a month nobody approved.
    _inherit = ['mail.thread', 'retail.guarded.state']
    _retail_guarded_fields = ('state', 'closed_by', 'closed_on', 'close_requested_by_id',
                                  'gm_note')
    _rec_name = 'display_name'

    # Defaulted to the financial month (21st to 20th), the same window payroll and both dashboards
    # read -- but only a default. HR can still pick any range, and nothing here closes on its own.
    date_from = fields.Date(
        required=True, tracking=True,
        default=lambda self: self.env.company._retail_financial_month()[0])
    date_to = fields.Date(
        required=True, tracking=True,
        default=lambda self: self.env.company._retail_financial_month()[1])
    # Optional on purpose. Empty means the whole company, which is what closing a month usually
    # means; setting it scopes the close to one branch and everything under it, for the case where
    # branches finish their month at different times. One model rather than two, because "which
    # days does this cover" is the same question either way.
    department_id = fields.Many2one(
        'hr.department', string="Branch", ondelete='restrict', tracking=True,
        # The branches and Administration only: a section under a branch is never closed on its own,
        # and offering them buried the branches in a long list.
        domain=lambda self: self.env['hr.department']._retail_branches_domain(),
        help="Leave empty to close the month for the whole company. Set it to close one branch "
             "and every department under it.")
    department_scope_ids = fields.Many2many(
        'hr.department', 'retail_close_department_rel', 'close_id', 'department_id',
        compute='_compute_department_scope_ids', store=True,
        help="The branch and everything beneath it, flattened, so a day can be matched with `in` "
             "rather than a hierarchy walk at read time.")

    state = fields.Selection(
        [('open', 'Open'), ('to_approve', 'Waiting for the GM'), ('closed', 'Closed')],
        default='open', required=True, readonly=True, index=True, tracking=True)
    closed_by = fields.Many2one('res.users', readonly=True, copy=False, tracking=True)
    closed_on = fields.Datetime(readonly=True, copy=False, tracking=True)
    # HR asks, the General Manager closes.
    close_requested_by_id = fields.Many2one('res.users', string="Close requested by",
                                            readonly=True, copy=False)
    gm_note = fields.Text(string="GM's note", readonly=True, copy=False)

    note = fields.Text(
        help="Anything about this month a person reading the payroll sheet would want to know.")

    day_count = fields.Integer(compute='_compute_totals')
    deduction_days_total = fields.Float(compute='_compute_totals', string="Days Deducted")
    employee_count = fields.Integer(compute='_compute_totals')

    # A forgotten check-out and a late arrival are different events that the escalation currently
    # charges on the same ladder, and across the live history 408 of the 950 deduction days come
    # from the first. Closing a month silently turns those into settled pay, so the count is put
    # in front of whoever is about to close it. A warning and not a block: HR decides whether the
    # month is ready, and a gate here would be the approval step that was just removed, returning
    # under a different name.
    missing_punch_day_count = fields.Integer(
        compute='_compute_totals', string="Forgotten Punch Days",
        help="Days in this period where the employee scanned once and no pair could be formed. "
             "They are charged on their own escalation, but they are not lateness -- somebody "
             "may well have worked the full day and forgotten to scan out.")
    missing_punch_deduction_days = fields.Float(
        compute='_compute_totals', string="Deducted for Forgotten Punches",
        help="How much of the deduction in this period comes from forgotten punches rather than "
             "from arriving late.")
    # Composed here rather than assembled in the view out of text either side of two inline
    # fields. Fragments like "of them, carrying" reach gettext on their own, which is both
    # untranslatable in isolation and fragile in right-to-left, where a clause ending in a number
    # reorders. One sentence with placeholders is the rule already recorded against the punch
    # linking wizard.
    missing_punch_warning = fields.Char(compute='_compute_totals')

    _dates_ordered = models.Constraint(
        'CHECK (date_from <= date_to)',
        "The end of the period cannot come before its start.",
    )

    # What the buttons say depends on who is looking and on today: HR's button read "Close" and sent
    # the month to the General Manager, and a month not yet over asked "close anyway?" before
    # refusing.
    retail_user_closes = fields.Boolean(compute='_compute_retail_buttons')
    retail_month_over = fields.Boolean(compute='_compute_retail_buttons')

    @api.depends_context('uid')
    @api.depends('date_to')
    def _compute_retail_buttons(self):
        closes = self._retail_gm_closes()
        today = self.env['res.company']._retail_today()
        for record in self:
            record.retail_user_closes = closes
            record.retail_month_over = bool(record.date_to and record.date_to < today)

    @api.model
    def _retail_refresh_scopes(self, departments):
        """Open closes over a branch whose sections just changed cover the new shape: a section
        added under a branch was left out of its close, its recalculation and its checklist."""
        closes = self.sudo().search([('state', '!=', 'closed'), ('department_id', '!=', False)])
        touched = closes.filtered(lambda close: any(
            department.parent_path and department.parent_path.startswith(
                close.department_id.parent_path or '-') for department in departments))
        if touched:
            self.env.add_to_compute(self._fields['department_scope_ids'], touched)
            touched.flush_recordset(['department_scope_ids'])

    @api.depends('department_id')
    def _compute_department_scope_ids(self):
        for record in self:
            if record.department_id:
                record.department_scope_ids = record.department_id._retail_subtree()
            else:
                record.department_scope_ids = False

    @api.depends('date_from', 'date_to', 'department_id')
    def _compute_display_name(self):
        for record in self:
            scope = record.department_id.name or _("All branches")
            record.display_name = "%s - %s (%s)" % (
                record.date_from or '', record.date_to or '', scope)

    @api.depends('date_from', 'date_to', 'department_scope_ids')
    def _compute_totals(self):
        # Added up in the database: the list showed four of these per row and loaded every day of
        # the month for each, a few thousand records a row once the months piled up. What the days
        # finally cost, as each day shows it -- HR's decisions and waivers in.
        Day = self.env['retail.attendance.day'].sudo()
        for record in self:
            if not record.date_from:
                days, deducted, people, forgotten, forgotten_pay = 0, 0.0, 0, 0, 0.0
            else:
                domain = record._covered_days_domain()
                [(days, deducted, people)] = Day._read_group(domain, aggregates=[
                    '__count', 'final_deduction_days:sum', 'employee_id:count_distinct'])
                [(forgotten, forgotten_pay)] = Day._read_group(
                    domain + [('missing_punch', '=', True)],
                    aggregates=['__count', 'final_deduction_days:sum'])
            record.day_count = days
            record.deduction_days_total = deducted or 0.0
            record.employee_count = people
            record.missing_punch_day_count = forgotten
            record.missing_punch_deduction_days = forgotten_pay or 0.0
            record.missing_punch_warning = _(
                "This period contains %(days)s days where somebody scanned once and never "
                "scanned out, carrying %(pay).2f days of pay.",
                days=forgotten, pay=forgotten_pay or 0.0) if forgotten else False

    def _covered_employee_ids(self):
        """The employees this close speaks for, or None for a company-wide one.

        None rather than every id, because _cron_build_days treats None as "no employee filter"
        and a list of every employee would be the same query with a worse plan.
        """
        self.ensure_one()
        if not self.department_id:
            return None
        return self.env['hr.employee'].sudo().search(
            [('department_id', 'in', self.department_scope_ids.ids)]).ids

    def _covered_days_domain(self):
        self.ensure_one()
        domain = [('date', '>=', self.date_from), ('date', '<=', self.date_to)]
        if self.department_id:
            # `in` over a pre-computed list, never `child_of` against a possibly empty value: the
            # trap is already recorded twice in this project, where an empty hierarchy matched
            # everything instead of nothing.
            domain.append(('department_id', 'in', self.department_scope_ids.ids))
        else:
            # The company-wide close holds what no branch close has already closed. HR opens a
            # branch's close by browsing to it, so branch closes beside an «All branches» one of the
            # same month are the usual case; once one branch had closed, the company-wide close
            # could never close at all, and the people of no branch -- covered by it alone -- never
            # reached payroll.
            domain += ['|', ('is_closed', '=', False), ('close_id', '=', self.id)]
        return domain

    def _retail_branches_closed_before(self):
        """For a company-wide close: the departments held by the branch closes of the same days
        that closed before it, which it leaves alone."""
        self.ensure_one()
        Department = self.env['hr.department']
        if self.department_id or not (self.date_from and self.date_to):
            return Department
        others = self.sudo().search([
            ('id', '!=', self.id), ('department_id', '!=', False), ('state', '=', 'closed'),
            ('date_from', '<=', self.date_to), ('date_to', '>=', self.date_from)])
        if self.state == 'closed' and self.closed_on:
            others = others.filtered(lambda o: o.closed_on and o.closed_on <= self.closed_on)
        return others.department_scope_ids

    @api.constrains('date_from', 'date_to', 'department_id', 'state')
    def _check_no_overlap(self):
        """Two closes covering one day would make "is this locked" depend on which was read.

        For one branch (or two company-wide closes) that holds in every state, not only once
        closed: two drafts of the same days are two answers HR can each send
        to the General Manager, which is how a duplicate head-office close got in before. A branch
        close inside a company-wide one is refused only once both are closed. sudo: a branch rule
        can hide the other close from the user, and a check that cannot see it is no check.
        """
        Close = self.sudo()
        for record in self:
            others = Close.search([
                ('id', '!=', record.id),
                ('date_from', '<=', record.date_to),
                ('date_to', '>=', record.date_from),
            ])
            for other in others:
                if other.department_id.id == record.department_id.id:
                    raise ValidationError(_(
                        "%(other)s already covers part of this period for the same branch. Open "
                        "that one rather than preparing a second close of the same days.",
                        other=other.display_name))
                if record.state != 'closed' or other.state != 'closed':
                    continue
                if bool(record.department_id) != bool(other.department_id):
                    company, branch = (other, record) if record.department_id else (record, other)
                    # The branch closed first, and the company-wide close took only the rest:
                    # none of the branch's days is held by the company-wide close.
                    if not self.env['retail.attendance.day'].sudo().search_count([
                            ('close_id', '=', company.id),
                            ('department_id', 'in', branch.department_scope_ids.ids)], limit=1):
                        continue
                same_scope = (
                    not record.department_id or not other.department_id
                    or other.department_id in record.department_scope_ids
                    or record.department_id in other.department_scope_ids)
                if same_scope:
                    raise ValidationError(_(
                        "%(other)s already closes days inside this period. A day covered by two "
                        "closes would have two answers to whether it is final.",
                        other=other.display_name))

    # Once a close is asked for, its period is what the General Manager approves, and once closed
    # it is what the locks and payroll read. Moving it then would close a month nobody approved
    # (stretching date_to into the next one) or reopen days without the GM (shrinking it), and
    # deleting it unstamps every day it holds -- a reopen by another route.
    _RETAIL_PERIOD_FIELDS = ('date_from', 'date_to', 'department_id')

    def write(self, vals):
        if (not self.env.su and any(name in vals for name in self._RETAIL_PERIOD_FIELDS)
                and any(record.state != 'open' for record in self)):
            raise UserError(_(
                "The period and branch of a close are fixed once it has been sent to the General "
                "Manager. Ask him to refuse or reopen it first."))
        return super().write(vals)

    def unlink(self):
        if not self.env.su and any(record.state != 'open' for record in self):
            raise UserError(_(
                "A close that has been sent to the General Manager or closed is never deleted: "
                "reopening a month is his alone."))
        return super().unlink()

    # ------------------------------------------------------------------ who may close

    # And every HR officer alike prepares the close and sends it to the General Manager, who closes
    # it. The system itself (env.su) and the GM pressing it himself close at once.
    REQUESTER_GROUP = 'hr.group_hr_user'

    def _retail_gm_closes(self):
        # No context key: a client sets any context it likes, so the GM's approval reaches
        # action_close through sudo, after action_retail_gm_approve has checked who he is.
        return self.env.su or self.env.user._retail_is_gm_approver()

    def _check_closer(self):
        if self.env.user.has_group(self.REQUESTER_GROUP) or self._retail_gm_closes():
            return
        raise UserError(_(
            "Closing the monthly attendance is asked for by HR and done by the General "
            "Manager.\n\n"
            "Anyone in HR can look at the lateness this produces, and nobody has to approve it -- "
            "it is the attendance policy applied. Closing is the separate act of saying the month "
            "is finished and the figures can go to payroll."))

    def _check_one_deliberate_act(self):
        """Closing is done one month at a time, on purpose.

        Any month can be closed, old or current -- there is no restriction on the period, and a
        backlog is expected while real data is loaded month by month. What there is no route for
        is closing the backlog IN ONE GO. Each month is somebody reading its figures and deciding
        they are right, and a button that settled two years at once would make that reading
        optional, which is the only thing keeping these numbers honest now that no approval
        stands behind them.
        """
        if len(self) > 1:
            raise UserError(_(
                "Close one month at a time.\n\n"
                "You have %(count)s selected. Closing a month means somebody has read its "
                "figures and decided they are right, and doing several at once turns that "
                "reading into a formality.", count=len(self)))

    def _retail_rebuild_period(self):
        """The close's last recalculation of the days it will fix (see action_close)."""
        self.ensure_one()
        Day = self.env['retail.attendance.day'].sudo()
        employee_ids = self._covered_employee_ids()
        if employee_ids is not None:
            employee_ids = sorted(set(employee_ids) | set(Day.with_context(
                active_test=False).search(self._covered_days_domain()).employee_id.ids))
        Day._cron_build_days(
            employee_ids=employee_ids,
            date_from=self.date_from,
            date_to=self.date_to,
        )

    def _retail_waiting_after_rebuild(self):
        """What the recalculation on HR's request left for HR to decide before the General
        Manager is asked, as one sentence, or False. Nothing here; ar_leave: absences."""
        self.ensure_one()
        return False

    def _retail_check_after_rebuild(self):
        """Raise if the close's last recalculation left something the month may not close over.

        Nothing here; a module whose gate the rebuild can break overrides it (ar_leave: an
        absence the rebuild opened). Raised inside action_close, the error rolls back the
        rebuild and the close together, under the General Manager's sudo approval as well."""
        self.ensure_one()

    def action_close(self):
        """Recalculate the period one last time, then fix it. One month, deliberately."""
        self._check_closer()
        self._check_one_deliberate_act()
        today = self.env['res.company']._retail_today()
        for record in self:
            if record.state == 'closed':
                raise UserError(_("%s is already closed.", record.display_name))
            # «All branches» closes last: closed first, it took every branch's days, refused every
            # branch's overtime, and the branch closes beside it could never close.
            if not record.department_id:
                open_branches = record.sudo().search([
                    ('id', '!=', record.id), ('department_id', '!=', False),
                    ('state', '!=', 'closed'),
                    ('date_from', '<=', record.date_to), ('date_to', '>=', record.date_from)])
                if open_branches:
                    raise UserError(_(
                        "Close these branches first: %(branches)s. «All branches» closes last, "
                        "and holds only what they leave.",
                        branches=", ".join(open_branches.mapped('display_name'))))
            # Owner's rule: a month HR has not lived through yet cannot be closed. date_to is
            # inclusive, so the earliest legal close is the day after the 20th.
            if record.date_to and record.date_to >= today:
                raise UserError(_(
                    "%(name)s ends on %(end)s and today is %(today)s -- the month has not "
                    "finished yet. Closing fixes the figures for payroll, so it must wait until "
                    "the last day of the cycle has passed.",
                    name=record.display_name, end=record.date_to, today=today))
            if not self._retail_gm_closes():
                if record.state == 'to_approve':
                    raise UserError(_("%s is already waiting for the General Manager.",
                                      record.display_name))
                # The same last recalculation the General Manager's approval runs, here first:
                # absences it opened -- a roster entered late, a new employee's first days --
                # refused his approval and were rolled back with it, so HR never saw them and the
                # month could not close. Kept, and HR told, instead.
                record._retail_rebuild_period()
                waiting = record._retail_waiting_after_rebuild()
                if waiting:
                    record.sudo().message_post(body=waiting)
                    return {'type': 'ir.actions.client', 'tag': 'display_notification',
                            'params': {'message': waiting, 'type': 'warning', 'sticky': True,
                                       'next': {'type': 'ir.actions.client',
                                                'tag': 'soft_reload'}}}
                record.sudo().write({'state': 'to_approve', 'gm_note': False,
                                     'close_requested_by_id': self.env.uid})
                record.sudo().message_post(body=_(
                    "%(who)s asked the General Manager to close the month.",
                    who=self.env.user.name))
                self.env['res.users']._retail_tell_general_manager(
                    _("Retail Chain · close the month"),
                    _("%(who)s asks you to close %(name)s.", who=self.env.user.name,
                      name=record.display_name),
                    action='ar_attendance.action_attendance_month_close',
                    key='closes_to_approve')
                continue
            # Recalculated on the way in rather than trusting whatever the cron last left, so that
            # the figures being fixed are the figures the rules produce from today's data. A late
            # roster entry or a hand-confirmed attendance arriving this morning is included. Scoped
            # to the employees this close actually covers. Rebuilding the whole company for a
            # one-branch close would rewrite days that this record has no say over, and on a live
            # database it collides with the hourly cron working on the same rows. Everybody whose
            # days this close will stamp, not only today's members: somebody who moved out of the
            # branch during the month, or left and was archived, kept whatever the last hourly run
            # left on their days here, frozen without this last recalculation. Their days in other
            # branches are outside this close and stay unstamped, so rebuilding their whole period
            # here moves nothing it should not.
            record._retail_rebuild_period()
            # What the rebuild itself turned up is checked before the month is fixed: a gate passed
            # before it can be broken by it.
            record._retail_check_after_rebuild()
            # sudo for the write: the General Manager closes and reads the closes, holding no
            # write on them; who may close was checked above, and sudo keeps him as closed_by.
            record.sudo().write({
                'state': 'closed',
                'closed_by': self.env.uid,
                'closed_on': fields.Datetime.now(),
            })
            days = self.env['retail.attendance.day'].sudo().search(
                record._covered_days_domain())
            days.write({'close_id': record.id})
            forgotten = days.filtered('missing_punch')
            record.sudo().message_post(body=_(
                "Month closed by %(who)s. %(days)s attendance days, %(deduct).2f days of pay "
                "deducted, across %(people)s employees. Of that, %(fdays)s days were forgotten "
                "punches carrying %(fdeduct).2f days of pay.",
                who=self.env.user.name, days=len(days),
                deduct=sum(days.mapped('final_deduction_days')),
                people=len(set(days.mapped('employee_id').ids)),
                fdays=len(forgotten),
                fdeduct=sum(forgotten.mapped('final_deduction_days'))))
            _logger.info(
                "retail attendance: %s closed %s -- %s days, %.2f deducted",
                self.env.user.login, record.display_name, len(days),
                sum(days.mapped('final_deduction_days')))
        return True

    def action_retail_previous_cycle(self):
        return self._retail_neighbour_cycle(-1)

    def action_retail_next_cycle(self):
        return self._retail_neighbour_cycle(1)

    def _retail_neighbour_cycle(self, direction):
        """Open (or create in draft) the close record for the same scope in the neighbouring
        financial month. Owner's rule: every month stands alone and the previous
        one -- closed, reopened, or never touched -- is one click away."""
        self.ensure_one()
        from dateutil.relativedelta import relativedelta
        return self._retail_open_cycle(
            self.department_id, self.date_from + relativedelta(months=direction))

    @api.model
    def _retail_open_cycle(self, department, anchor):
        """Open the close of `department` (empty: the whole company) for the financial month
        holding `anchor`, made in draft when there is none.

        The only way a close is made from the screens: a blank «New» let HR
        start a second close of a branch and month that already had one, and every button on it
        then failed on the overlap check, since a button saves first."""
        date_from, date_to = self.env.company._retail_financial_month(anchor)
        # Moving between months is reading. HR officers, finance and the general manager read the
        # closes and may not create one, so the arrows refused them with an AccessError the first
        # time a month had no record yet. The close is found and, if need be, made in sudo: it is
        # an open close with nothing fixed in it. Who may then look at it is still the user's own
        # access, checked on the record itself.
        # Any close of this branch touching the month, not only one starting on the 21st: two
        # closes of one branch may not overlap, so creating beside a hand-picked range would fail.
        self.check_access('read')
        Close = self.sudo()
        close = Close.search([('department_id', '=', department.id),
                              ('date_from', '<=', date_to), ('date_to', '>=', date_from)],
                             order='date_from', limit=1) \
            or Close.create({'date_from': date_from, 'date_to': date_to,
                             'department_id': department.id})
        close.with_env(self.env).check_access('read')
        return {'type': 'ir.actions.act_window', 'res_model': self._name,
                'res_id': close.id, 'view_mode': 'form', 'views': [(False, 'form')],
                'target': 'current'}

    def action_retail_gm_approve(self):
        """The General Manager closes what HR asked him to."""
        if not self._retail_gm_closes():
            raise UserError(_("Only the General Manager closes the month."))
        # sudo for the write: the GM reads the closes and holds no write on them; who he is was
        # just checked, and the close itself records him (sudo keeps the user).
        waiting = self.filtered(lambda r: r.state == 'to_approve')
        return waiting.sudo().action_close()

    def action_retail_gm_refuse(self):
        return self.env['retail.gm.refuse.wizard']._open_for(
            self.filtered(lambda r: r.state == 'to_approve'))

    def _retail_gm_refuse(self, note):
        if not self._retail_gm_closes():
            raise UserError(_("Only the General Manager closes the month."))
        Wizard = self.env['retail.gm.refuse.wizard']
        for record in self.filtered(lambda r: r.state == 'to_approve'):
            record.sudo().write({'state': 'open', 'gm_note': note or False})
            record.sudo().message_post(body=_("The General Manager, %(name)s, did not close the "
                                              "month.%(note)s", name=self.env.user.name,
                                              note=(" " + note) if note else ""))
            Wizard._tell_requester(record.close_requested_by_id,
                                   _("closing %(name)s", name=record.display_name), note)

    def action_reopen(self):
        """Unfix a month. Rare, deliberate, and it leaves its own trace in the chatter. The
        General Manager's alone: HR may ask for a close, but undoing one moves figures payroll
        has already used."""
        if not self._retail_gm_closes():
            raise UserError(_("Only the General Manager reopens a closed month."))
        self._check_one_deliberate_act()
        for record in self:
            if record.state != 'closed':
                raise UserError(_("%s is not closed.", record.display_name))
            self.env['retail.attendance.day'].sudo().search(
                [('close_id', '=', record.id)]).write({'close_id': False})
            record.sudo().write({'state': 'open', 'closed_by': False, 'closed_on': False})
            record.sudo().message_post(body=_(
                "Month reopened by %(who)s. The lateness figures in it can move again.",
                who=self.env.user.name))
        return True

    # ------------------------------------------------------------------ every figure opens its rows
    # Each figure on the close and each step of the month opens exactly the records it counts, in
    # the quick list the other screens use, so the month is settled from here: a count and the list
    # behind it read the same domain, never two that drift apart.

    def _retail_step_action(self, name, model, domain, view=None, context=None):
        """The list behind one figure, or a note when the reader's role does not open that list:
        finance reads the close and not the punches, and a click must not end on an error."""
        self.ensure_one()
        if not self.env[model].has_access('read'):
            return self._retail_not_your_list()
        return {
            'type': 'ir.actions.act_window',
            'name': name,
            'res_model': model,
            'view_mode': 'list,form',
            'views': [(self.env.ref(view).id if view else False, 'list'), (False, 'form')],
            'domain': domain,
            'context': dict(context or {}, create=False),
        }

    def _retail_not_your_list(self):
        return {'type': 'ir.actions.client', 'tag': 'display_notification',
                'params': {'message': _("This list is handled by HR."), 'type': 'info',
                           'sticky': False}}

    def action_view_days(self):
        return self._retail_step_action(
            _('Attendance Days'), 'retail.attendance.day', self._covered_days_domain(),
            'ar_attendance.view_attendance_day_list',
            {'search_default_by_employee': 1, 'retail_quick_summary': 1})

    def action_view_deducted_days(self):
        """The days that carry the «Days deducted» figure and nothing else: the button used to
        open every day of the month."""
        return self._retail_step_action(
            _('Days Deducted'), 'retail.attendance.day',
            self._covered_days_domain() + [('final_deduction_days', '>', 0)],
            'ar_attendance.view_attendance_day_list',
            {'search_default_by_employee': 1, 'retail_quick_summary': 1})

    def action_view_missing_punch_days(self):
        """The days worth looking at before closing, on their own, with «Confirm by Hand»."""
        return self._retail_step_action(
            _('Forgotten Punches In This Period'), 'retail.attendance.day',
            self._covered_days_domain() + [('missing_punch', '=', True)],
            'ar_attendance.view_attendance_day_forgotten_list',
            {'search_default_by_employee': 1})

    def action_view_unmatched_punches(self):
        return self._retail_step_action(
            _('Punches with no employee'), 'retail.attendance.punch',
            self._retail_unmatched_punch_domain(),
            'ar_attendance.view_attendance_punch_list')

    def action_view_pending_overtime(self):
        return self._retail_step_action(
            _('Overtime not yet approved'), 'hr.attendance',
            self._retail_pending_overtime_domain(),
            'ar_attendance.view_attendance_overtime_list')

    @api.model
    def _is_locked(self, employee, day):
        """Is this employee's day inside a closed month?

        Read by the rebuild, which must not move a figure a closed month has already sent to
        payroll.
        """
        return day in self._retail_locked_days(employee, [day])

    @api.model
    def _retail_locked_days(self, employee, days):
        """The days among `days` that a closed month covers for this employee, in one search --
        the rebuild asks for a whole month of one person at a time."""
        days = [day for day in days if day]
        if not days:
            return set()
        closes = self.sudo().search([
            ('state', '=', 'closed'),
            ('date_from', '<=', max(days)),
            ('date_to', '>=', min(days)),
        ])
        department = employee.sudo().department_id
        locked = set()
        for close in closes:
            if close.department_id and not close._retail_covers(employee, department):
                continue
            locked.update(day for day in days if close.date_from <= day <= close.date_to)
        return locked

    @api.model
    def _retail_closed_through(self, employees, first, last):
        """The ids among `employees` whose days `first` and `last` are both held by closed
        months: _retail_locked_days for a whole payroll run, with the same rule as
        _retail_covers, in a few grouped reads instead of a search per employee.

        A branch close holds somebody only once none of their days of its period is still open
        anywhere: with a month split by a transfer into a month already closed on
        one side, the close of one branch let payroll make the payslip while the other branch's
        days could still change."""
        employees = employees.sudo()
        closes = self.sudo().search([('state', '=', 'closed'), ('date_from', '<=', last),
                                     ('date_to', '>=', first)])
        if not (employees and closes):
            return set()
        Day = self.env['retail.attendance.day'].sudo()
        stamped = {}
        for close, employee in Day._read_group(
                [('close_id', 'in', closes.ids), ('employee_id', 'in', employees.ids)],
                ['close_id', 'employee_id']):
            stamped.setdefault(close.id, set()).add(employee.id)
        covered = {employee.id: set() for employee in employees}
        for close in closes:
            ends = {day for day in (first, last) if close.date_from <= day <= close.date_to}
            if not close.department_id:
                held = set(covered)
            else:
                unstamped = {employee.id for [employee] in Day._read_group(
                    [('employee_id', 'in', employees.ids), ('close_id', '=', False),
                     ('date', '>=', close.date_from), ('date', '<=', close.date_to)],
                    ['employee_id'])}
                scope = set(close.department_scope_ids.ids)
                held = (stamped.get(close.id, set()) - unstamped) | {
                    employee.id for employee in employees
                    if employee.department_id.id in scope and employee.id not in unstamped}
            for employee_id in held:
                covered[employee_id] |= ends
        return {employee_id for employee_id, ends in covered.items() if len(ends) == 2}

    def _retail_covers(self, employee, department):
        """Whether this branch close holds `employee`'s days.

        The branch they were in when it closed, not the one they are in now: closing stamps the
        branch's days with the close, so a stamp says they were covered. Read from the current
        department only, somebody who moved out could grow new days -- an absence -- inside the
        old branch's closed month, and somebody who moved in had their old branch's open month
        frozen. With nothing stamped either way, the current department is all there is to go on.
        """
        self.ensure_one()
        Day = self.env['retail.attendance.day'].sudo()
        if Day.search_count([('employee_id', '=', employee.id), ('close_id', '=', self.id)],
                            limit=1):
            return True
        if department.id not in self.department_scope_ids.ids:
            return False
        # In the branch now, but with days in the period the close never stamped: they belonged
        # to another branch when this one closed.
        return not Day.search_count([
            ('employee_id', '=', employee.id), ('close_id', '=', False),
            ('date', '>=', self.date_from), ('date', '<=', self.date_to)], limit=1)

    @api.model
    def _retail_assert_open(self, employee, days):
        """Refuse when a closed month holds any of `days` for this employee.

        For every route that adds attendance by itself rather than through the rebuild, which
        already leaves closed days alone: an attendance created inside a closed month is never
        linked to its day, and its overtime would be paid after the figures were final.
        """
        locked = self._retail_locked_days(employee, list(days))
        if locked:
            raise UserError(_(
                "%(employee)s's day of %(day)s is in a month that has been closed, so its figures "
                "no longer move. Ask the General Manager to reopen the month first.",
                employee=employee.sudo().name, day=min(locked)))


    @api.model
    def _retail_tell_hr_closed_change(self, record, employee, days, what):
        """An errand or a permission that lands on a closed month is kept, and HR is told to
        settle it on the next payslip.
        The closed days keep the figures already paid; the record says which days they are, as a
        sick leave approved after the close does (ar_leave, _retail_tell_hr_closed_sick)."""
        days = sorted(days)
        if not days:
            return
        note = _("%(what)s for %(employee)s covers %(count)s day(s) of a closed month "
                 "(%(first)s to %(last)s). Those days keep the figures already paid: settle the "
                 "difference on the next payslip.", what=what, employee=employee.sudo().name,
                 count=len(days), first=days[0], last=days[-1])
        record.sudo().message_post(body=note)
        self.env['retail.task.board']._retail_tell_hr(
            _("Retail Chain · a closed month to settle"), note, 'closed_month_settlement')


class RetailAttendanceMonthCloseChecks(models.Model):
    """What is still waiting in the month, listed before it is closed.

    Closing turns the month's figures into pay. Anything still open in it -- a scan nobody owns,
    overtime nobody has approved, an absence nobody has classified -- is either left out of that
    pay or charged the wrong way, so the close form names each of them with its count first.
    A warning, not a lock: some months close with a known loose end, on purpose, and the person
    closing says so by pressing "Close anyway".

    Each module adds its own steps by extending _retail_close_steps."""
    _inherit = 'retail.attendance.month.close'

    pending_count = fields.Integer(compute='_compute_pending_checks', string="Still pending")
    pending_html = fields.Html(compute='_compute_pending_checks', sanitize=False)
    # One count per step of, each a button opening its records. Every module adds the fields of its
    # own steps on the same compute.
    unmatched_punch_count = fields.Integer(compute='_compute_pending_checks',
                                           string="Punches with no employee")
    pending_overtime_count = fields.Integer(compute='_compute_pending_checks',
                                            string="Overtime not yet approved")

    def _retail_step_fields(self):
        """The count fields of the steps, named by each module that adds a step: reset to zero
        on a closed month, when _retail_close_steps lists nothing."""
        return ['unmatched_punch_count', 'pending_overtime_count']

    @api.depends('state', 'date_from', 'date_to', 'department_scope_ids')
    def _compute_pending_checks(self):
        step_fields = self._retail_step_fields()
        for record in self:
            steps = [] if record.state == 'closed' or not record.date_from else \
                record._retail_close_steps()
            counts = {field: count for field, _label, count in steps}
            for field in step_fields:
                record[field] = counts.get(field, 0)
            checks = [(label, count) for _field, label, count in steps if count]
            record.pending_count = sum(count for _label, count in checks)
            record.pending_html = Markup('<ul class="mb-0">%s</ul>') % Markup('').join(
                Markup('<li>%s: <b>%s</b></li>') % (label, count) for label, count in checks
            ) if checks else False

    def _retail_close_scope(self, field='department_id'):
        """The branch filter of this close for a model reaching the department through `field`.

        The record's own department by default: every model counted here stores the branch the
        work was done in (retail.dated.branch.mixin). Through the employee it was today's
        branch, so after a transfer one branch closed over its own pending overtime and the other
        was held up by it."""
        self.ensure_one()
        if self.department_id:
            return [(field, 'in', self.department_scope_ids.ids)]
        held = self._retail_branches_closed_before()
        return [(field, 'not in', held.ids)] if held else []

    def _retail_unmatched_punch_domain(self):
        # The period's days on the branches' clock: from UTC midnight, the first three hours of
        # the 21st's scans counted in the month before.
        self.ensure_one()
        tz = self.env['hr.employee']._punch_activity_timezone()
        start, end = (datetime.combine(day, time.min, tzinfo=tz).astimezone(UTC).replace(
            tzinfo=None) for day in (self.date_from, self.date_to + timedelta(days=1)))
        return [('state', '=', 'unmatched'), ('punch_time', '>=', start),
                ('punch_time', '<', end)] + self._retail_close_scope('department_id')

    def _retail_pending_overtime_domain(self):
        self.ensure_one()
        return [('retail_overtime_state', 'in', ('draft', 'proposed')),
                ('retail_shift_day', '>=', self.date_from),
                ('retail_shift_day', '<=', self.date_to)] + self._retail_close_scope()

    def _retail_close_steps(self):
        """[(count field, label, count)] of what is still waiting in this period, in the order
        the form lists them. Each module appends its own steps."""
        self.ensure_one()
        punches = self.env['retail.attendance.punch'].sudo().search_count(
            self._retail_unmatched_punch_domain())
        overtime = self.env['hr.attendance'].sudo().search_count(
            self._retail_pending_overtime_domain())
        return [
            ('unmatched_punch_count', _("Punches with no employee"), punches),
            ('missing_punch_day_count', _("Forgotten punches"), self.missing_punch_day_count),
            ('pending_overtime_count', _("Overtime not yet approved"), overtime),
        ]

    def action_close(self):
        """Overtime is decided inside its own month, and what nobody approved
        by the close is refused by it, with that reason; the close form says so before HR presses it. Refused only once
        the month is closed: HR's request alone refused it, and a month the General Manager sent
        back kept the overtime refused."""
        before = {record.id: record.state for record in self}
        result = super().action_close()
        moved = self.filtered(lambda r: r.state == 'closed' and before[r.id] != 'closed')
        for record in moved:
            pending = self.env['hr.attendance'].sudo().search(
                record._retail_pending_overtime_domain())
            pending.write({
                'retail_overtime_state': 'refused',
                'retail_overtime_refusal_reason': _(
                    "Not approved before the month was closed."),
                'retail_overtime_decided_by': self.env.uid,
                'retail_overtime_decided_on': fields.Datetime.now(),
            })
        return result

    def _retail_close_checks(self):
        """[(label, count)] of what is still waiting in this period."""
        return [(label, count) for _field, label, count in self._retail_close_steps()]

    # ------------------------------------------------------------------ settling it from one screen

    def action_retail_fix(self):
        """«Settle the problems now»: every row still holding the month, to
        decide from one screen."""
        self.ensure_one()
        return self.env['retail.month.close.fix']._retail_fix_action(self)

    def _retail_held(self, message):
        """The error refusing the close, carrying the button that opens the settle screen --
        through a server action, which makes the screen once the button is pressed: anything made
        here is rolled back with the refused close."""
        self.ensure_one()
        return RetailCloseHeld(
            message, self.env.ref('ar_attendance.action_month_close_fix_open').id,
            _("Settle the problems now"), {'retail_fix_close_id': self.id})
