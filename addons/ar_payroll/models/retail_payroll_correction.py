"""Payroll corrections, «التسويات»: a salary already paid that was wrong, put right with the next one
.

HR records the correction against the payslip that was wrong: which way it goes (owed to the
employee, or owed by them when they were paid too much), the amount and the reason. Approved, it is
carried by the employee's next open payslip as one of its manual adjustments -- an addition marked
 with the month it corrects, or a deduction -- so the payslip
lines, the tax on an addition, the payroll sheet's columns and the payslip's own record of what was
changed by hand are the ones that already exist. Nothing else adds the line; the correction is
where it is decided and where it is reported from.

Somebody who left has no next payslip: their final settlement takes the correction instead.

A payslip confirmed but not paid yet is put right before it is paid: the correction is paid with it, by
the same final approval, and no later payslip carries it. Its payslip is not recomputed -- the
figure is added to what that approval pays, and the payroll sheet shows it beside the net.

A correction moves on its own from then on: waiting for the next payslip, on that payslip while it
is open, carried once it is confirmed (or settled in the final settlement). A payslip cancelled or
deleted under it lets it go back to waiting for the one made after. A correction already carried
is not cancelled: a mistake in it is put right by another correction, the other way.
"""
from odoo import _, api, fields, models
from odoo.exceptions import UserError

from .retail_payroll_records import refuse_own_pay

# What a correction is decided on: frozen once it is approved.
DECIDED_ON = ('employee_id', 'corrected_payslip_id', 'direction', 'amount', 'reason', 'date')


class RetailPayrollCorrection(models.Model):
    _name = 'retail.payroll.correction'
    _description = "Payroll Correction"
    _inherit = ['mail.thread', 'retail.dated.branch.mixin']
    _order = 'date desc, id desc'
    # Its «الفروع» side panel lists every branch (ar_hr, retail_branch_panel).
    _retail_branch_panel_fields = ('department_id',)
    _retail_branch_date = 'date'

    name = fields.Char(string="Reference", readonly=True, copy=False, default="/")
    employee_id = fields.Many2one(
        'hr.employee', string="Employee", required=True, index=True, tracking=True,
        domain=[('active', 'in', (True, False))],
        help="Somebody who has left is offered too: their final settlement takes the correction.")
    department_id = fields.Many2one(
        'hr.department', string="Branch", compute='_compute_retail_dated_branch', store=True,
        index=True, readonly=True)
    company_id = fields.Many2one(related='employee_id.company_id', store=True, readonly=True)
    currency_id = fields.Many2one(related='company_id.currency_id', readonly=True)
    date = fields.Date(string="Recorded On", required=True, default=fields.Date.context_today,
                       tracking=True, index=True)
    corrected_payslip_id = fields.Many2one(
        'hr.payslip', string="Payslip Corrected", required=True, tracking=True, index=True,
        domain="[('employee_id', '=', employee_id), ('state', '=', 'done')]",
        help="The confirmed payslip that was wrong.")
    corrected_month = fields.Date(related='corrected_payslip_id.date_to', string="Month Corrected",
                                  store=True)
    direction = fields.Selection(
        [('to_employee', "Owed to the Employee"), ('from_employee', "Owed by the Employee")],
        string="Which Way", required=True, default='to_employee', tracking=True,
        help="Owed to the employee: added to the next payslip. Owed by the employee -- paid too "
             "much -- taken off it.")
    amount = fields.Monetary(required=True, tracking=True)
    signed_amount = fields.Monetary(
        string="Effect on Pay", compute='_compute_signed_amount', store=True,
        help="Positive when it is paid to the employee, negative when it is taken back.")
    reason = fields.Text(required=True, tracking=True,
                         help="What was wrong with that payslip, as the employee would be told.")
    state = fields.Selection(
        [('draft', "Draft"), ('approved', "Approved"), ('cancel', "Cancelled")],
        default='draft', required=True, tracking=True, copy=False, index=True)
    approved_by_id = fields.Many2one('res.users', string="Approved By", readonly=True,
                                     copy=False)
    approved_on = fields.Datetime(string="Approved On", readonly=True, copy=False)
    adjustment_id = fields.Many2one(
        'retail.payslip.adjustment', string="Payslip Line", readonly=True, copy=False,
        ondelete='set null', index='btree_not_null')
    payslip_id = fields.Many2one(
        'hr.payslip', string="Carried By", related='adjustment_id.payslip_id', store=True,
        index=True)
    final_settlement_id = fields.Many2one(
        'retail.final.settlement', string="Final Settlement", readonly=True, copy=False,
        ondelete='restrict', index='btree_not_null',
        help="The final settlement of somebody who left, which took this correction.")
    paid_with_payslip_id = fields.Many2one(
        'hr.payslip', string="Paid With", readonly=True, copy=False, ondelete='restrict',
        index='btree_not_null',
        help="The payslip it corrects, when that payslip was not paid yet: the correction was "
             "paid with it, by the same final approval.")
    stage = fields.Selection(
        [('draft', "Draft"), ('with_payslip', "Paid With the Payslip It Corrects"),
         ('waiting', "Waiting for the Next Payslip"),
         ('on_payslip', "On an Open Payslip"), ('carried', "Carried"),
         ('paid', "Paid With Its Payslip"),
         ('settled', "In the Final Settlement"), ('cancel', "Cancelled")],
        string="Where It Is", compute='_compute_stage', store=True, index=True)

    @api.depends('direction', 'amount')
    def _compute_signed_amount(self):
        for correction in self:
            sign = 1 if correction.direction == 'to_employee' else -1
            correction.signed_amount = sign * (correction.amount or 0.0)

    @api.depends('state', 'adjustment_id', 'payslip_id.state', 'final_settlement_id.state',
                 'paid_with_payslip_id', 'corrected_payslip_id.state',
                 'corrected_payslip_id.retail_paid_on')
    def _compute_stage(self):
        for correction in self:
            if correction.state != 'approved':
                correction.stage = correction.state
            elif correction.final_settlement_id.state == 'done':
                correction.stage = 'settled'
            elif correction.paid_with_payslip_id:
                correction.stage = 'paid'
            elif correction._retail_rides_corrected():
                correction.stage = 'with_payslip'
            elif correction.payslip_id.state == 'done':
                correction.stage = 'carried'
            elif correction.payslip_id:
                correction.stage = 'on_payslip'
            else:
                correction.stage = 'waiting'

    @api.constrains('amount')
    def _check_amount(self):
        for correction in self:
            if correction.amount <= 0:
                raise UserError(_("A correction is a positive amount; choose which way it goes."))

    @api.constrains('employee_id', 'corrected_payslip_id')
    def _check_payslip_is_theirs(self):
        for correction in self:
            payslip = correction.corrected_payslip_id
            if payslip.employee_id != correction.employee_id or payslip.state != 'done':
                raise UserError(_("A correction is against one of the employee's own confirmed "
                                  "payslips."))

    # ------------------------------------------------------------------ what may change

    @api.model_create_multi
    def create(self, vals_list):
        if not self.env.su and any(vals.get('state', 'draft') != 'draft' for vals in vals_list):
            raise UserError(_("A correction starts as a draft and is approved with its button."))
        for vals in vals_list:
            if vals.get('name', '/') == '/':
                vals['name'] = self.env['ir.sequence'].sudo().next_by_code(
                    'retail.payroll.correction') or '/'
        corrections = super().create(vals_list)
        corrections._retail_check_not_own()
        corrections.employee_id._retail_check_no_settled_final(_("a correction"))
        return corrections

    def write(self, vals):
        if not self.env.su:
            if set(vals) & {'state', 'approved_by_id', 'approved_on', 'adjustment_id',
                            'final_settlement_id', 'paid_with_payslip_id'}:
                raise UserError(_("A correction is approved and cancelled with its buttons."))
            decided = self.filtered(lambda c: c.state != 'draft')
            if decided and set(vals) & set(DECIDED_ON):
                raise UserError(_(
                    "%(name)s is no longer a draft, so what it says cannot change. Cancel it and "
                    "record it again.", name=decided[0].display_name))
            self._retail_check_not_own()
        return super().write(vals)

    @api.ondelete(at_uninstall=False)
    def _unlink_only_drafts(self):
        if any(correction.state != 'draft' for correction in self):
            raise UserError(_("Only a draft correction is deleted; cancel the others."))

    def _retail_check_not_own(self):
        refuse_own_pay(self.env, self.employee_id, _(
            "This correction is to your own pay; another HR officer records and approves it."))

    def _retail_check_decider(self):
        if not (self.env.su or self.env.user._retail_decides_hr_work()):
            raise UserError(_("Corrections are approved and cancelled by HR."))
        self._retail_check_not_own()

    # ------------------------------------------------------------------ the buttons

    def action_approve(self):
        self._retail_check_decider()
        for correction in self:
            if correction.state != 'draft':
                raise UserError(_("%(name)s is not a draft.", name=correction.display_name))
        self.sudo().write({'state': 'approved', 'approved_by_id': self.env.uid,
                           'approved_on': fields.Datetime.now()})
        self._retail_carry()
        self._retail_touch_settlements()
        return True

    def action_cancel(self):
        self._retail_check_decider()
        for correction in self:
            if correction.stage in ('carried', 'settled', 'paid'):
                raise UserError(_(
                    "%(name)s was already paid with %(where)s. Record another correction the "
                    "other way to put it right.", name=correction.display_name,
                    where=(correction.payslip_id or correction.final_settlement_id
                           or correction.paid_with_payslip_id).display_name))
        open_lines = self.adjustment_id
        self.sudo().write({'state': 'cancel', 'adjustment_id': False})
        # The line it put on an open payslip goes with it, and the payslip is worked out again.
        open_lines.with_context(retail_correction_owns=True).sudo().unlink()
        self._retail_touch_settlements()
        return True

    def action_reset_to_draft(self):
        self._retail_check_decider()
        if any(correction.state != 'cancel' for correction in self):
            raise UserError(_("Only a cancelled correction goes back to draft."))
        self.sudo().write({'state': 'draft', 'approved_by_id': False, 'approved_on': False,
                           'final_settlement_id': False})
        return True

    # ------------------------------------------------------------------ carried by the next payslip

    def _retail_next_payslip(self):
        """The employee's first open payslip after the month this corrects, or nothing yet."""
        self.ensure_one()
        return self.env['hr.payslip'].sudo().search([
            ('employee_id', '=', self.employee_id.id), ('state', 'in', ('draft', 'verify')),
            ('credit_note', '=', False),
            ('date_from', '>', self.corrected_payslip_id.date_to),
            ('retail_gm_state', '!=', 'pending'),
        ], order='date_from', limit=1)

    def _retail_open(self):
        """Approved, and nothing has paid or taken it yet."""
        return self.filtered(lambda c: c.state == 'approved' and not c.adjustment_id
                             and not c.final_settlement_id and not c.paid_with_payslip_id)

    def _retail_rides_corrected(self):
        """Open, against a payslip confirmed and not paid yet: paid with that payslip."""
        self.ensure_one()
        payslip = self.corrected_payslip_id
        return bool(self._retail_open() and payslip.state == 'done'
                    and not payslip.retail_paid_on)

    def _retail_carry(self):
        """Every approved correction that nothing carries yet, put on the employee's next open
        payslip as one of its manual adjustments -- unless the payslip it corrects is not paid
        yet, which pays it."""
        Adjustment = self.env['retail.payslip.adjustment'].sudo().with_context(
            retail_correction_owns=True)
        for correction in self._retail_open().filtered(
                lambda c: not c._retail_rides_corrected()):
            payslip = correction._retail_next_payslip()
            if not payslip:
                continue
            values = {'payslip_id': payslip.id, 'amount': correction.amount,
                      'reason': _("%(name)s: %(reason)s", name=correction.name,
                                  reason=correction.reason),
                      'correction_id': correction.id}
            if correction.direction == 'to_employee':
                values.update(kind='addition', addition_type='settlement',
                              for_month=correction.corrected_month)
            else:
                values['kind'] = 'deduction'
            correction.sudo().adjustment_id = Adjustment.create(values)

    @api.model
    def _retail_carry_for(self, employees):
        self.sudo().search([('employee_id', 'in', employees.ids), ('state', '=', 'approved'),
                            ('adjustment_id', '=', False), ('final_settlement_id', '=', False),
                            ('paid_with_payslip_id', '=', False)])._retail_carry()

    # ------------------------------------------------------------------ somebody who left

    def _retail_carry_on_settlement(self, settlement):
        self.sudo().write({'final_settlement_id': settlement.id})

    def _retail_release_settlement(self):
        self.sudo().write({'final_settlement_id': False})
        self._retail_carry()

    def _retail_touch_settlements(self):
        """The draft final settlements of these employees read their corrections again."""
        self.env['retail.final.settlement'].sudo().search([
            ('employee_id', 'in', self.employee_id.ids), ('state', '=', 'draft')]).modified(
            ['employee_id'])


class RetailPayslipAdjustmentCorrection(models.Model):
    """The line a correction puts on a payslip is the correction's: changed or removed by hand on
    the payslip, the register would say one thing and the payslip another."""
    _inherit = 'retail.payslip.adjustment'

    correction_id = fields.Many2one(
        'retail.payroll.correction', string="Correction", readonly=True, copy=False,
        ondelete='restrict', index='btree_not_null')

    def _retail_check_correction_owns(self):
        if not self.env.context.get('retail_correction_owns') \
                and self.filtered('correction_id'):
            raise UserError(_(
                "This line comes from the correction %(name)s: change or cancel the correction "
                "instead.", name=self.filtered('correction_id')[0].correction_id.display_name))

    @api.model_create_multi
    def create(self, vals_list):
        if not self.env.context.get('retail_correction_owns') \
                and any(vals.get('correction_id') for vals in vals_list):
            raise UserError(_("A correction puts its own line on the payslip."))
        return super().create(vals_list)

    def write(self, values):
        self._retail_check_correction_owns()
        return super().write(values)

    def unlink(self):
        self._retail_check_correction_owns()
        return super().unlink()


class HrPayslipCorrection(models.Model):
    _inherit = 'hr.payslip'

    retail_correction_ids = fields.One2many(
        'retail.payroll.correction', 'payslip_id', string="Corrections Carried")
    retail_corrected_by_ids = fields.One2many(
        'retail.payroll.correction', 'corrected_payslip_id', string="Corrections Against It")

    def _retail_riding_corrections(self):
        """The corrections these payslips pay along with their own net, not paid yet."""
        return self.sudo().retail_corrected_by_ids.filtered(
            lambda c: c._retail_rides_corrected())

    def _retail_corrections_paid_with(self):
        """The corrections this payslip pays besides its net: waiting with it, or paid by its
        final approval. What the approval, the payroll sheet and the bank letter all add."""
        self.ensure_one()
        return self.sudo().retail_corrected_by_ids.filtered(
            lambda c: c.paid_with_payslip_id == self or c._retail_rides_corrected())

    def _retail_payable_amount(self):
        return round(super()._retail_payable_amount()
                     + sum(self._retail_corrections_paid_with().mapped('signed_amount')), 2)

    def _retail_stamp_paid(self, day, method, note=False):
        riding = self._retail_riding_corrections()
        result = super()._retail_stamp_paid(day, method, note)
        for correction in riding:
            correction.paid_with_payslip_id = correction.corrected_payslip_id
        riding._retail_touch_settlements()
        return result

    def _retail_unpay(self, reason):
        paid_with = self.env['retail.payroll.correction'].sudo().search(
            [('paid_with_payslip_id', 'in', self.ids)])
        result = super()._retail_unpay(reason)
        # Not paid any more: they wait with their payslip again.
        paid_with.write({'paid_with_payslip_id': False})
        paid_with._retail_touch_settlements()
        return result

    @api.model_create_multi
    def create(self, vals_list):
        payslips = super().create(vals_list)
        # A correction waiting for the employee's next payslip finds it the moment it is made.
        self.env['retail.payroll.correction']._retail_carry_for(payslips.employee_id)
        return payslips

    def unlink(self):
        # Let go before the delete, not after: the database clears the correction's two links to
        # the payslip in whatever order their constraints were created, and on an upgraded
        # database that order refuses the delete. It then waits for the payslip made in its place.
        carried = self.retail_correction_ids.sudo()
        carried.write({'adjustment_id': False})
        result = super().unlink()
        carried._retail_carry()
        return result

    def action_payslip_cancel(self):
        carried = self.retail_correction_ids
        result = super().action_payslip_cancel()
        # Let go of the cancelled payslip -- its line stays on it as history -- and wait for the
        # payslip made in its place.
        carried.sudo().write({'adjustment_id': False})
        carried._retail_carry()
        return result


class RetailFinalSettlementCorrection(models.Model):
    _inherit = 'retail.final.settlement'

    payroll_correction_ids = fields.Many2many(
        'retail.payroll.correction', 'retail_final_settlement_correction_rel',
        'settlement_id', 'correction_id', string="Corrections Taken Here", readonly=True,
        copy=False, compute='_compute_retail_corrections', store=True)
    payroll_correction_amount = fields.Monetary(
        string="Payroll Corrections", compute='_compute_retail_corrections', store=True,
        currency_field='currency_id',
        help="Corrections approved on the employee that no payslip carries: added to the "
             "settlement when owed to them, taken off when owed by them.")

    @api.depends('employee_id', 'state')
    def _compute_retail_corrections(self):
        Correction = self.env['retail.payroll.correction'].sudo()
        for settlement in self:
            if settlement.state == 'draft':
                corrections = settlement._retail_open_corrections()
            elif settlement.id:
                corrections = Correction.search([('final_settlement_id', '=', settlement.id)])
            else:
                corrections = Correction.browse()
            settlement.payroll_correction_ids = [(6, 0, corrections.ids)]
            settlement.payroll_correction_amount = round(
                sum(corrections.mapped('signed_amount')), 2)

    def _retail_open_corrections(self):
        """The approved corrections on this employee that no payslip carries and no settlement
        took. A correction already on the final month's open payslip is in its net; one riding
        with an unpaid payslip is paid with it, unless that payslip is the final month this
        settlement pays."""
        self.ensure_one()
        if not self.employee_id:
            return self.env['retail.payroll.correction']
        corrections = self.env['retail.payroll.correction'].sudo().search([
            ('employee_id', '=', self.employee_id.id), ('state', '=', 'approved'),
            ('adjustment_id', '=', False), ('final_settlement_id', '=', False),
            ('paid_with_payslip_id', '=', False)])
        return corrections.filtered(
            lambda c: not c._retail_rides_corrected()
            or c.corrected_payslip_id == self.final_payslip_id)



class RetailSalaryChargeSettlementTouch(models.Model):
    _inherit = 'retail.salary.charge'

    def write(self, values):
        result = super().write(values)
        if 'state' in values:
            # A deduction approved, refused or reopened on somebody with a draft final settlement:
            # the draft reads its deductions again.
            self.env['retail.final.settlement'].sudo().search([
                ('employee_id', 'in', self.employee_id.ids), ('state', '=', 'draft')]).modified(
                ['employee_id'])
        return result
