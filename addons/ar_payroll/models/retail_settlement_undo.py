"""Undoing a settled end-of-service settlement, asked for with a reason.

Cancelling a settled settlement, or setting it back to draft, puts the advance it recovered back
as owed. It waited for the operations manager (owner); HR undoes one itself
, so this request is
what somebody else who may change a settlement asks, and HR approves or refuses it through
retail.gm.approval.mixin at its 'hr' level. A request of its own rather than the settlement's
approval fields: those carry the approval of the settling itself. The request shows who, which
settlement and why -- no amount.
"""
from odoo import _, api, fields, models
from odoo.exceptions import UserError

GM_FIELDS = ('gm_state', 'gm_requested_by_id', 'gm_note', 'gm_approver')


class RetailSettlementUndo(models.Model):
    _name = 'retail.settlement.undo'
    _description = "Undoing a settled end-of-service settlement"
    _inherit = ['mail.thread', 'retail.gm.approval.mixin']
    _order = 'id desc'

    settlement_id = fields.Many2one('retail.final.settlement', string="Settlement",
                                    required=True, readonly=True, ondelete='cascade', index=True)
    employee_id = fields.Many2one(related='settlement_id.employee_id', store=True,
                                  string="Employee")
    settlement_name = fields.Char(related='settlement_id.name', string="Reference")
    last_working_day = fields.Date(related='settlement_id.last_working_day')
    act = fields.Selection([('cancel', "Cancel it"), ('draft', "Set it back to draft")],
                           string="Undo", required=True, readonly=True)
    reason = fields.Text(string="Why", required=True)

    _one_pending = models.UniqueIndex(
        "(settlement_id) WHERE gm_state = 'pending'",
        "Undoing this settlement is already waiting for approval.",
    )

    def _compute_display_name(self):
        for undo in self:
            undo.display_name = "%s: %s" % (undo.settlement_id.sudo().display_name or '',
                                            undo.employee_id.sudo().name or '')

    @api.model_create_multi
    def create(self, vals_list):
        if not self.env.su and any(set(vals) & set(GM_FIELDS) for vals in vals_list):
            raise UserError(_("Whether this is approved changes only through its buttons."))
        undos = super().create(vals_list)
        for undo in undos:
            # Who may ask is whoever may press the settlement's own buttons.
            undo.settlement_id._retail_check_may_change()
            if undo.settlement_id.state != 'done':
                raise UserError(_("Only a settled settlement waits for approval to be undone."))
        return undos

    def write(self, vals):
        # The approval fields move only through the mixin's own steps (under sudo), and what the
        # approver was sent is what is decided.
        if not self.env.su:
            if set(vals) & set(GM_FIELDS):
                raise UserError(_("Whether this is approved changes only through its buttons."))
            if set(vals) & {'settlement_id', 'act', 'reason'} and any(self.mapped('gm_state')):
                raise UserError(_("This request was already sent; ask for a new one instead."))
        return super().write(vals)

    def _retail_gm_level(self):
        return 'hr'

    def _retail_gm_check_approver(self):
        super()._retail_gm_check_approver()
        self.settlement_id._retail_check_not_own()

    def _retail_gm_summary(self):
        what = _("cancelling") if self.act == 'cancel' else _("setting back to draft")
        return _("%(what)s the end-of-service settlement %(ref)s of %(name)s: %(reason)s",
                 what=what, ref=self.settlement_id.sudo().name,
                 name=self.employee_id.sudo().name, reason=self.reason)

    def _retail_gm_apply(self):
        for undo in self:
            settlement = undo.settlement_id.sudo()
            if settlement.state != 'done':
                raise UserError(_("%(ref)s is no longer settled; nothing to undo.",
                                  ref=settlement.display_name))
            if undo.act == 'cancel':
                settlement._retail_do_cancel()
            else:
                settlement._retail_do_draft()
            settlement.message_post(body=_(
                "Undone with %(who)s's approval: %(reason)s",
                who=self.env.user.name, reason=undo.reason))

    def action_send(self):
        self.ensure_one()
        if self.gm_state:
            raise UserError(_("This request was already sent."))
        self.settlement_id._retail_check_may_change()
        self._retail_gm_request(action='ar_payroll.action_retail_settlement_undo',
                                    key='ops_settlement_undo')
        return {'type': 'ir.actions.act_window_close'}
