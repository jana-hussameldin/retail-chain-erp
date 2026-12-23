"""Every figure of an end-of-service settlement changeable by hand, with the reason.

Two kinds of item:
  * the final month's payslip lines -- the basic, overtime, deductions -- corrected on the payslip
    itself, as additions or deductions with the reason, from the settlement's form; the payslip
    and the settlement then agree, and the payroll's own files carry the correction;
  * the settlement's own figures -- the final month's net, the daily wage, the unused leave days
    -- set to another figure with the reason. The system's figure stays beside it.

The gratuity and the other additions and deductions were always typed by hand. Nothing changes on
a settlement that is no longer a draft, and nobody changes their own.
"""
from odoo import _, api, fields, models
from odoo.exceptions import UserError

# The figures the system works out that HR may set by hand. Not the advance still owed: the
# settlement records it as recovered, advance by advance, and another figure here would no
# longer match what it records; an amount given back goes in the other additions.
CORRECTABLE = [('final_payslip_net', "Final month net"),
               ('daily_rate', "Daily wage"),
               ('leave_days_unused', "Unused annual leave days")]


class RetailSettlementCorrection(models.Model):
    _name = 'retail.final.settlement.correction'
    _description = "End-of-Service Settlement Figure Set by Hand"
    _order = 'id'

    settlement_id = fields.Many2one('retail.final.settlement', required=True,
                                    ondelete='cascade', index=True)
    item = fields.Selection(CORRECTABLE, string="Item", required=True)
    system_value = fields.Float(string="System's Figure", digits=(16, 4), readonly=True)
    value = fields.Float(string="Figure Set", digits=(16, 4), required=True)
    reason = fields.Char(required=True)
    create_uid = fields.Many2one('res.users', string="Set By", readonly=True)
    create_date = fields.Datetime(string="Set On", readonly=True)

    def _check_settlement_open(self, settlements):
        for settlement in settlements:
            settlement._retail_check_may_change()
            settlement._retail_check_not_own()
            if settlement.state != 'draft':
                raise UserError(_("A figure is set by hand only while the settlement is a "
                                  "draft."))

    @api.model_create_multi
    def create(self, vals_list):
        Settlement = self.env['retail.final.settlement']
        for vals in vals_list:
            if not (vals.get('reason') or '').strip():
                raise UserError(_("Write why the figure is set by hand."))
            if (vals.get('value') or 0.0) < 0:
                raise UserError(_("A figure set by hand cannot be below zero."))
            settlement = Settlement.browse(vals.get('settlement_id'))
            self._check_settlement_open(settlement)
            # One figure an item: setting it again replaces the one before.
            settlement.sudo().correction_ids.filtered(
                lambda c: c.item == vals.get('item')).unlink()
            vals['system_value'] = settlement[vals['item'] + '_system']
        corrections = super().create(vals_list)
        for correction in corrections:
            label = dict(CORRECTABLE)[correction.item]
            correction.settlement_id.message_post(body=_(
                "%(item)s set by hand by %(who)s from %(old)s to %(new)s: %(reason)s",
                item=label, who=self.env.user.name, old='%g' % correction.system_value,
                new='%g' % correction.value, reason=correction.reason))
        return corrections

    def write(self, vals):
        raise UserError(_("Set the figure again, with its reason, rather than editing it."))

    def unlink(self):
        if not self.env.su:
            self._check_settlement_open(self.settlement_id)
        return super().unlink()


class RetailFinalSettlementCorrections(models.Model):
    _inherit = 'retail.final.settlement'

    correction_ids = fields.One2many('retail.final.settlement.correction', 'settlement_id',
                                     string="Figures Set by Hand", copy=False)
    # The system's own figure of each item, kept beside the one the settlement pays.
    final_payslip_net_system = fields.Monetary(
        string="Final Month Net (System)", compute='_compute_retail_final_month',
        store=True, currency_field='currency_id')
    daily_rate_system = fields.Float(
        string="Daily Wage (System)", digits=(16, 4), compute='_compute_retail_final_month',
        store=True)
    leave_days_unused_system = fields.Float(
        string="Unused Annual Leave Days (System)", digits=(16, 2),
        compute='_compute_retail_leave', store=True)
    # The final month's payslip lines, and its corrections, on the settlement's form.
    final_payslip_line_ids = fields.One2many(related='final_payslip_id.line_ids',
                                             string="Final Month Lines")
    final_payslip_adjustment_ids = fields.One2many(
        related='final_payslip_id.retail_adjustment_ids', readonly=False,
        string="Final Month Corrections")
    final_payslip_open = fields.Boolean(compute='_compute_final_payslip_open')

    @api.depends('final_payslip_id.state')
    def _compute_final_payslip_open(self):
        for settlement in self:
            settlement.final_payslip_open = settlement.final_payslip_id.state in ('draft',
                                                                                  'verify')

    def _retail_corrected(self, item, value):
        """The figure HR set for this item, or the system's."""
        self.ensure_one()
        correction = self.correction_ids.filtered(lambda c: c.item == item)[-1:]
        return correction.value if correction else value

    @api.depends('correction_ids.item', 'correction_ids.value')
    def _compute_retail_final_month(self):
        super()._compute_retail_final_month()
        for settlement in self:
            settlement.final_payslip_net_system = settlement.final_payslip_net
            settlement.daily_rate_system = settlement.daily_rate
            settlement.final_payslip_net = settlement._retail_corrected(
                'final_payslip_net', settlement.final_payslip_net)
            settlement.daily_rate = settlement._retail_corrected(
                'daily_rate', settlement.daily_rate)

    @api.depends('correction_ids.item', 'correction_ids.value')
    def _compute_retail_leave(self):
        super()._compute_retail_leave()
        for settlement in self:
            settlement.leave_days_unused_system = settlement.leave_days_unused
            settlement.leave_days_unused = settlement._retail_corrected(
                'leave_days_unused', settlement.leave_days_unused)
