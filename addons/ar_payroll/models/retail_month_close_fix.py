from odoo import _, api, fields, models
from odoo.exceptions import UserError

# Who reads the money on these rows: the roles that open the screen and already read it on the
# entries themselves.
FIX_MONEY_READERS = 'hr.group_hr_user,ar_hr.group_operations_manager,ar_hr.group_ceo'


class RetailAttendanceMonthCloseFixDomains(models.Model):
    _inherit = 'retail.attendance.month.close'

    # What holds this month's payslips, as the payroll run reads it (_retail_not_ready): any
    # entry up to the month's last day still waiting, not only those dated inside it -- one left
    # over from an earlier month holds the payslips just the same.

    def _retail_fix_charge_domain(self):
        self.ensure_one()
        return [('state', '=', 'to_approve'), ('date', '<=', self.date_to)] \
            + self._retail_close_scope()

    def _retail_fix_violation_domain(self):
        self.ensure_one()
        return [('date', '<=', self.date_to),
                '|', ('state', '=', 'to_approve'), ('gm_state', '=', 'pending')] \
            + self._retail_close_scope()


class RetailMonthCloseFixPayroll(models.TransientModel):
    """Deductions, advances and violations on the settle screen: amber. The month closes over
    them, but the branch's payslips are not made while one waits."""
    _inherit = 'retail.month.close.fix'

    charge_line_ids = fields.One2many('retail.month.close.fix.charge', 'wizard_id',
                                      string="Deductions and advances")
    charge_reason = fields.Char(string="Reason for refusing deductions and advances")
    charge_select_all = fields.Boolean(string="Select all deductions and advances", default=True)
    charge_count = fields.Integer(compute='_compute_payroll_counts')
    violation_line_ids = fields.One2many('retail.month.close.fix.violation', 'wizard_id',
                                         string="Violations")
    violation_reason = fields.Char(string="Reason for refusing violations")
    violation_select_all = fields.Boolean(string="Select all violations", default=True)
    violation_count = fields.Integer(compute='_compute_payroll_counts')

    @api.depends('close_id')
    def _compute_payroll_counts(self):
        Charge = self.env['retail.salary.charge'].sudo()
        Violation = self.env['retail.violation'].sudo()
        for wizard in self:
            close = wizard.close_id.sudo()
            wizard.charge_count = Charge.search_count(
                close._retail_fix_charge_domain()) if close else 0
            wizard.violation_count = Violation.search_count(
                close._retail_fix_violation_domain()) if close else 0

    @api.model
    def _retail_fix_kinds(self):
        return super()._retail_fix_kinds() + ['charge', 'violation']

    @api.model
    def _retail_fix_rows(self, close):
        rows = super()._retail_fix_rows(close)
        charges = self.env['retail.salary.charge'].sudo().search(
            close._retail_fix_charge_domain(), order='date, id')
        violations = self.env['retail.violation'].sudo().search(
            close._retail_fix_violation_domain(), order='date, id')
        rows['charge'] = [{'charge_id': charge.id} for charge in charges]
        rows['violation'] = [{'violation_id': violation.id} for violation in violations]
        return rows

    @api.onchange('charge_select_all')
    def _onchange_charge_select_all(self):
        self._retail_fix_select_all('charge')

    @api.onchange('violation_select_all')
    def _onchange_violation_select_all(self):
        self._retail_fix_select_all('violation')


class RetailMonthCloseFixCharge(models.TransientModel):
    """A deduction or an advance waiting for a signature. The row approves the step the person
    looking holds -- HR's, the General Manager's or the operations manager's -- through the entry's
    own approve button for that step; the others stay with whoever holds them."""
    _name = 'retail.month.close.fix.charge'
    _inherit = 'retail.month.close.fix.line'
    _description = 'Deduction or Advance Holding the Payslips'
    _fix_kind = 'charge'
    _fix_reminder_action = 'ar_payroll.action_salary_charge_to_approve'

    STEP_METHODS = {'approved_hr_by': 'action_approve_hr',
                    'approved_gm_by': 'action_approve_gm',
                    'approved_operations_by': 'action_approve_operations'}

    charge_id = fields.Many2one('retail.salary.charge', required=True, ondelete='cascade')
    charge_type = fields.Selection(related='charge_id.charge_type', string="Type")
    amount = fields.Float(compute='_compute_amount', string="Amount", digits=(16, 2),
                          groups=FIX_MONEY_READERS)

    @api.depends('charge_id')
    def _compute_selected(self):
        super()._compute_selected()

    @api.depends('charge_id')
    def _compute_amount(self):
        for line in self:
            line.amount = line.charge_id.sudo().amount

    def _fix_waiting_steps(self):
        """[(group, signature field)] the entry still lacks."""
        self.ensure_one()
        charge = self.charge_id.sudo()
        return [(group, by) for group, by in charge._required_steps() if not charge[by]]

    def _fix_step_labels(self):
        return {'approved_hr_by': _("With HR"),
                'approved_gm_by': _("With the General Manager"),
                'approved_operations_by': _("With the Operations Manager")}

    def _fix_my_step(self):
        """The signature this row would give: one the entry lacks and the user holds."""
        self.ensure_one()
        charge = self.charge_id
        for group, by in self._fix_waiting_steps():
            if not charge._retail_holds(group):
                continue
            # HR does not sign what it recorded itself (_approve_step).
            if by == 'approved_hr_by' and charge.sudo().recorded_by == self.env.user:
                continue
            return by
        return False

    @api.depends_context('uid')
    @api.depends('charge_id')
    def _compute_fix_line(self):
        labels = self._fix_step_labels()
        for line in self:
            charge = line.charge_id
            own = charge._retail_is_own()
            step = False if own else line._fix_my_step()
            note = False
            if own:
                note = _("Your own entry: somebody else decides it.")
            elif not step:
                note = _("Not yours to decide.")
            line.update({
                'employee_id': charge.sudo().employee_id,
                'day': charge.sudo().date,
                'holder': " · ".join(labels[by] for _group, by in line._fix_waiting_steps()),
                'decide': 'approve' if step else False,
                'may_refuse': not own and charge._retail_may_decide(),
                'note': note,
            })

    def _fix_approve(self):
        self.ensure_one()
        step = self._fix_my_step()
        if not step:
            raise UserError(_("This entry does not wait for your signature."))
        getattr(self.charge_id, self.STEP_METHODS[step])()

    def _fix_refuse(self, reason):
        self.ensure_one()
        charge = self.charge_id
        charge.write({'refusal_reason': reason})
        charge.action_refuse()

    def _fix_recipients(self):
        self.ensure_one()
        Users = self.env['res.users']
        people = Users
        for group, _by in self._fix_waiting_steps():
            if group == 'ar_hr.group_ceo':
                people |= Users._retail_general_managers()
            else:
                people |= self.env['retail.task.board']._retail_hr_officers()
        return people

    def _fix_reminder(self, count, period):
        return _("%(who)s reminds you: %(count)s deduction(s) or advance(s) up to %(period)s "
                 "wait for your signature. The month's payslips are not made until each is "
                 "decided.", who=self.env.user.name, count=count, period=period)


class RetailMonthCloseFixViolation(models.TransientModel):
    """A violation waiting for HR, or held for approval. Approved or refused through the violation's own buttons."""
    _name = 'retail.month.close.fix.violation'
    _inherit = 'retail.month.close.fix.line'
    _description = 'Violation Holding the Payslips'
    _fix_kind = 'violation'
    _fix_reminder_action = 'ar_payroll.action_violation'

    violation_id = fields.Many2one('retail.violation', string="Violation record", required=True,
                                   ondelete='cascade')
    violation_type = fields.Selection(related='violation_id.violation_type')
    penalty_summary = fields.Char(related='violation_id.penalty_summary', string="Penalty")

    @api.depends('violation_id')
    def _compute_selected(self):
        super()._compute_selected()

    @api.depends_context('uid')
    @api.depends('violation_id')
    def _compute_fix_line(self):
        Violation = self.env['retail.violation']
        approvers = dict(Violation._fields['gm_approver']._description_selection(self.env))
        states = dict(Violation._fields['state']._description_selection(self.env))
        is_hr = Violation._is_hr()
        for line in self:
            violation = line.violation_id.sudo()
            if violation.gm_state == 'pending':
                level = violation.gm_approver or violation._retail_gm_level()
                mine = line.violation_id._retail_gm_user_approves(level)
                holder = _("With the %(approver)s", approver=approvers.get(level, ''))
            else:
                mine = is_hr
                holder = states.get(violation.state)
            line.update({
                'employee_id': violation.employee_id,
                'day': violation.date,
                'holder': holder,
                'decide': 'approve' if mine else False,
                'may_refuse': mine,
                'note': False if mine else _("Not yours to decide."),
            })

    def _fix_approve(self):
        self.ensure_one()
        violation = self.violation_id
        if violation.sudo().gm_state == 'pending':
            violation.action_retail_gm_approve()
        else:
            violation.action_approve()

    def _fix_refuse(self, reason):
        self.ensure_one()
        violation = self.violation_id
        if violation.sudo().gm_state == 'pending':
            violation._retail_gm_refuse(reason)
            return
        violation.write({'refusal_reason': reason})
        violation.action_refuse()

    def _fix_recipients(self):
        self.ensure_one()
        violation = self.violation_id.sudo()
        if violation.gm_state == 'pending':
            return violation._retail_gm_approver_users(
                violation.gm_approver or violation._retail_gm_level())
        return self.env['retail.task.board']._retail_hr_officers()

    def _fix_reminder(self, count, period):
        return _("%(who)s reminds you: %(count)s violation(s) up to %(period)s wait for your "
                 "decision. The month's payslips are not made until each is decided.",
                 who=self.env.user.name, count=count, period=period)
