"""Holding a payslip's payment, notes for the payroll sheet, and the General Manager's approval
with a note.

A held payslip is computed and approved like any other -- the month's figures do not depend on
whether the employee has handed in their hiring papers -- and only its payment waits, with the
reason written down, until HR releases it.
"""
import json

from markupsafe import Markup, escape

from odoo import _, api, fields, models
from odoo.exceptions import UserError


class HrPayslipHold(models.Model):
    _inherit = 'hr.payslip'

    retail_payment_hold = fields.Boolean(
        string="Hold the Payment", tracking=True, copy=False,
        help="Computed and approved as usual, but not paid until HR releases it -- for instance "
             "until the employee hands in their hiring papers.")
    retail_hold_reason = fields.Char(
        string="Why It Is Held", tracking=True, copy=False)
    retail_sheet_note = fields.Char(
        string="Note", tracking=True, copy=False,
        help="Printed in the Notes column of the payroll sheet.")
    retail_gm_approval_note = fields.Char(
        string="GM's Note on Approval", copy=False, readonly=True,
        help="What the General Manager wrote when he approved it. The payslip was approved.")

    @api.constrains('retail_payment_hold', 'retail_hold_reason')
    def _check_retail_hold_reason(self):
        for payslip in self:
            if payslip.retail_payment_hold \
                    and not (payslip.retail_hold_reason or '').strip():
                raise UserError(_("Say why the payment of %(payslip)s is held.",
                                  payslip=payslip.display_name))

    def _retail_payment_label(self):
        """What the payroll sheet's payment column says for this payslip."""
        self.ensure_one()
        if self.retail_payment_hold:
            return _("Held: %(reason)s", reason=self.retail_hold_reason)
        version = self.contract_id.sudo()
        method = version.retail_payment_method
        if not method:
            return ''
        return dict(version._fields['retail_payment_method']._description_selection(
            self.env))[method]

    def action_retail_gm_approve_with_note(self):
        self._retail_check_gm()
        waiting = self.filtered(lambda p: p.retail_gm_state == 'pending')
        if not waiting:
            raise UserError(_("None of these payslips is waiting for your approval."))
        wizard = self.env['retail.payslip.gm.approve.wizard'].sudo().create(
            {'payslip_ids': json.dumps(waiting.ids)})
        return {'type': 'ir.actions.act_window', 'name': _("Approve with a note"),
                'res_model': wizard._name, 'res_id': wizard.id, 'view_mode': 'form',
                'target': 'new'}


class HrPayslipRunGmApproveNote(models.Model):
    _inherit = 'hr.payslip.run'

    def action_retail_gm_approve_with_note(self):
        self.ensure_one()
        return self.slip_ids.action_retail_gm_approve_with_note()


class RetailPayslipGmApproveWizard(models.TransientModel):
    _name = 'retail.payslip.gm.approve.wizard'
    _description = "The General Manager approves payslips with a note"

    payslip_ids = fields.Char(required=True, readonly=True)
    note = fields.Text(string="Note for HR",
                       help="Sent to whoever sent the payslips. They are approved and paid as "
                            "usual; the note does not hold anything back.")

    def action_approve(self):
        self.ensure_one()
        payslips = self.env['hr.payslip'].browse(json.loads(self.payslip_ids)).exists()
        payslips._retail_check_gm()
        note = (self.note or '').strip()
        senders = {p: p.retail_gm_requested_by_id for p in payslips}
        payslips.action_retail_gm_approve()
        if not note:
            return {'type': 'ir.actions.act_window_close'}
        approved = payslips.filtered(lambda p: p.retail_gm_state == 'approved')
        approved.sudo().write({'retail_gm_approval_note': note})
        for payslip in approved:
            payslip.sudo().message_post(body=_(
                "Approved by the General Manager, %(name)s, with a note: %(note)s",
                name=self.env.user.name, note=note))
        Board = self.env['retail.task.board'].sudo()
        for sender in set(senders[p] for p in approved if senders[p]):
            mine = approved.filtered(lambda p, s=sender: senders[p] == s)
            text = _("%(name)s approved %(count)s payslip(s) with a note.",
                     name=self.env.user.name, count=len(mine))
            body = Markup('<p>%s</p><p>%s: %s</p>') % (text, _("His note"), escape(note))
            Board._retail_chat(sender, body, push={
                'title': _("Retail Chain · approved with a note"), 'body': text + " " + note})
        return {'type': 'ir.actions.act_window_close'}
