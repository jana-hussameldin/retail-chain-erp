from odoo import _, api, fields, models
from odoo.exceptions import UserError, ValidationError


class RetailOvertimeException(models.Model):
    """Permission for a branch manager to be paid overtime, for a named period and a named reason.

    Branch managers are salaried for the branch, not for the hours, so they earn no overtime at
    all. HR named exactly one exception -- a branch stocktake -- and attached exactly one
    condition to it: the Operations Manager, personally, has to agree.

    WHY THIS IS A RECORD AND NOT A TICK BOX ON THE EMPLOYEE
    ------------------------------------------------------
    A tick box has no dates, so it would either be forgotten in the on position and quietly pay a
    manager overtime every month afterwards, or be turned off after payroll had already run and
    leave the payslip unexplainable. This carries its own window, its own reason and the name of
    the person who agreed, so a figure in a payslip can be traced to a decision somebody made on a
    date.

    THE SECOND LEVEL OF APPROVAL IS THE POINT
    -----------------------------------------
    A branch manager cannot be the person who approves their own, so this record is approved by the
    Operations Manager group and nobody else -- not HR, not the CEO, not a system administrator.
    That is the rule as HR gave it, and softening it here to keep the screen convenient would remove
    the only thing the record is for.
    """
    _name = 'retail.overtime.exception'
    _description = 'Manager Overtime Exception'
    _order = 'date_from desc, id desc'
    _inherit = ['mail.thread', 'retail.guarded.state', 'retail.dated.branch.mixin']
    # The decision is the Operations Manager's alone, so only the buttons below write it: HR may
    # create and edit the record, and could otherwise create or write it straight to approved.
    _retail_guarded_fields = ('state', 'decided_by', 'decided_on')
    _retail_branch_date = 'date_from'

    name = fields.Char(compute='_compute_name', store=True)
    # restrict, not cascade: a decision the operations manager signed, behind money paid, does
    # not disappear because somebody deleted the employee rather than archiving them.
    employee_id = fields.Many2one(
        'hr.employee', required=True, ondelete='restrict', index=True, tracking=True,
        help="The branch manager this exception covers.")
    department_id = fields.Many2one(
        'hr.department', compute='_compute_retail_dated_branch', store=True, index=True,
        readonly=True, string='Branch',
        help="The branch the employee belonged to on this record's own date, not the one they"
             " are in today: a transfer leaves the past where it happened.")

    date_from = fields.Date(required=True, tracking=True)
    date_to = fields.Date(required=True, tracking=True)

    reason_type = fields.Selection(
        [('inventory', 'Branch stocktake'), ('other', 'Other exceptional circumstance')],
        required=True, default='inventory', tracking=True)
    reason = fields.Text(
        required=True, tracking=True,
        help="What happened, in enough detail that somebody reading the payslip in six months "
             "understands why a manager was paid overtime.")

    state = fields.Selection(
        [('draft', 'Awaiting the General Manager'),
         ('approved', 'Approved'),
         ('refused', 'Refused')],
        default='draft', required=True, tracking=True, index=True)

    requested_by = fields.Many2one(
        'res.users', default=lambda self: self.env.user, readonly=True)
    decided_by = fields.Many2one('res.users', readonly=True, tracking=True)
    decided_on = fields.Datetime(readonly=True)

    covered_hours = fields.Float(
        compute='_compute_covered_hours',
        help="Overtime hours already calculated inside this window for this employee.")

    @api.depends('employee_id', 'date_from', 'date_to')
    def _compute_name(self):
        for record in self:
            record.name = "%s (%s - %s)" % (
                record.employee_id.name or '', record.date_from or '', record.date_to or '')

    def _compute_covered_hours(self):
        for record in self:
            hours = 0.0
            if record.employee_id and record.date_from and record.date_to:
                attendances = self.env['hr.attendance'].sudo().search([
                    ('employee_id', '=', record.employee_id.id),
                    ('retail_shift_day', '>=', record.date_from),
                    ('retail_shift_day', '<=', record.date_to),
                ])
                hours = sum(attendances.mapped('retail_overtime_hours'))
            record.covered_hours = hours

    @api.constrains('date_from', 'date_to')
    def _check_dates(self):
        for record in self:
            if record.date_to < record.date_from:
                raise ValidationError(_("The end of the period cannot be before its start."))

    @api.constrains('employee_id', 'date_from', 'date_to', 'state')
    def _check_no_overlap(self):
        # Two live exceptions over the same day would make "is this day covered" depend on which
        # was found first, and would let one be refused while the other still pays.
        for record in self.filtered(lambda r: r.state != 'refused'):
            clash = self.search([
                ('id', '!=', record.id),
                ('employee_id', '=', record.employee_id.id),
                ('state', '!=', 'refused'),
                ('date_from', '<=', record.date_to),
                ('date_to', '>=', record.date_from),
            ], limit=1)
            if clash:
                raise ValidationError(_(
                    "%(employee)s already has an exception covering part of that period "
                    "(%(start)s to %(end)s). Extend that one rather than adding a second.",
                    employee=record.employee_id.name,
                    start=clash.date_from, end=clash.date_to))

    # What the General Manager agreed to. Once decided, moving the window or the person would
    # keep the approval while changing what it pays for, so a change goes back through Reopen.
    _retail_decided_terms = ('employee_id', 'date_from', 'date_to', 'reason_type', 'reason')

    def write(self, vals):
        if not self.env.su:
            touched = [name for name in self._retail_decided_terms if name in vals]
            if touched and any(record.state != 'draft' for record in self):
                raise UserError(_(
                    "This exception has already been decided. Ask the General Manager to "
                    "reopen it before changing who or which days it covers."))
        return super().write(vals)

    # ------------------------------------------------------------------ the decision

    def _check_operations_manager(self):
        if self.env.su:
            return
        # Overtime is the General Manager's to approve, a manager's exception included; watch-only
        # accounts read every exception but decide none.
        if not self.env['hr.attendance']._retail_overtime_decides():
            raise UserError(_(
                "Only the General Manager can decide a manager overtime exception, as he "
                "approves all overtime."))

    def _check_not_own(self):
        """Nobody decides an exception that pays themselves."""
        if self.env.su:
            return
        own = self.filtered(lambda record: record.employee_id.sudo().user_id == self.env.user)
        if own:
            raise UserError(_(
                "This exception is for your own overtime, so somebody else has to decide it."))

    def _check_window_open(self):
        """Refuse a decision whose overtime lies in a closed month. The
        recalculation that follows a decision leaves a closed month alone, so the decision would
        stand on the record while the hours it governs never followed it -- and before that, the
        recalculation went ahead and re-priced hours that had gone to payroll."""
        attendances = self._window_attendances()
        if attendances:
            attendances._retail_overtime_check_open()

    def action_approve(self):
        self._check_operations_manager()
        self._check_not_own()
        self._check_window_open()
        for record in self:
            if record.state == 'approved':
                continue
            record.sudo().write({
                'state': 'approved',
                'decided_by': self.env.uid,
                'decided_on': fields.Datetime.now(),
            })
        # Overtime already calculated inside the window was refused for want of this permission.
        # Approving it without re-running would grant a right that changes nothing.
        self._recalculate_window()
        return True

    def action_refuse(self):
        self._check_operations_manager()
        self._check_not_own()
        self._check_window_open()
        for record in self:
            record.sudo().write({
                'state': 'refused',
                'decided_by': self.env.uid,
                'decided_on': fields.Datetime.now(),
            })
        self._recalculate_window()
        return True

    def action_reset_to_draft(self):
        self._check_operations_manager()
        self._check_window_open()
        self.sudo().write({'state': 'draft', 'decided_by': False, 'decided_on': False})
        self._recalculate_window()
        return True

    def _recalculate_window(self):
        """Re-evaluate the overtime this exception governs.

        Closing the loop from the model rather than from a button, the same way the roster repairs
        parked punches: the exception is written from this form, from an import and from the API,
        and a recalculation that only runs on one of those paths mostly does not run.
        """
        for record in self:
            record._window_attendances()._retail_calculate_overtime(force=True)

    def _window_attendances(self):
        """The attendance whose overtime these exceptions govern, as a decision recalculates it.

        force reaches approved and refused figures, but never one a confirmed payslip has already
        paid: that money has left, and the record must keep saying what was paid."""
        Attendance = self.env['hr.attendance'].sudo()
        window = Attendance.browse()
        for record in self:
            if not (record.employee_id and record.date_from and record.date_to):
                continue
            window |= Attendance.search([
                ('employee_id', '=', record.employee_id.id),
                ('retail_shift_day', '>=', record.date_from),
                ('retail_shift_day', '<=', record.date_to),
            ])
        return window - window._retail_overtime_restamp_excluded()

    @api.model
    def _covering(self, employee, day):
        """The approved exception that covers `day` for `employee`, if any."""
        if not (employee and day):
            return self.browse()
        return self.search([
            ('employee_id', '=', employee.id),
            ('state', '=', 'approved'),
            ('date_from', '<=', day),
            ('date_to', '>=', day),
        ], limit=1)

    def action_view_overtime(self):
        self.ensure_one()
        return {
            'type': 'ir.actions.act_window',
            'name': _('Overtime in this period'),
            'res_model': 'hr.attendance',
            'view_mode': 'list,form',
            'domain': [
                ('employee_id', '=', self.employee_id.id),
                ('retail_shift_day', '>=', self.date_from),
                ('retail_shift_day', '<=', self.date_to),
            ],
        }
