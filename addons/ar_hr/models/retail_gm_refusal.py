"""The General Manager's refusal, said once for everything he approves.

Payslips, the monthly close, an attendance day HR confirmed by hand, a deduction HR waived: each
waited for him, and when he refuses he may write a note. The note and the refusal reach whoever
sent it, in their chat, at once. The dialog is one so the refusal reads the same everywhere; each
model says what refusing does to it in _retail_gm_refuse(note). Whoever else approves -- the
operations manager, and HR for its own work -- opens the same dialog through
_open_for_approver, once the model's own check has let them through.
"""
import json

from markupsafe import Markup, escape

from odoo import _, api, fields, models
from odoo.exceptions import UserError


class RetailGmRefuseWizard(models.TransientModel):
    _name = 'retail.gm.refuse.wizard'
    _description = "The General Manager refuses"

    res_model = fields.Char(required=True, readonly=True)
    res_ids = fields.Char(required=True, readonly=True)
    note = fields.Text(string="Note for whoever sent it",
                       help="Optional. Sent with the refusal to the person waiting for it.")

    @api.model
    def _open_for(self, records):
        if not (self.env.su or self.env.user._retail_is_gm_approver()):
            raise UserError(_("Only the General Manager refuses this."))
        return self._open_for_approver(records)

    @api.model
    def _open_for_approver(self, records):
        """The dialog, for whoever the records' own check has just let through."""
        wizard = self.sudo().create({'res_model': records._name,
                                     'res_ids': json.dumps(records.ids)})
        return {'type': 'ir.actions.act_window', 'name': _("Refuse"),
                'res_model': self._name, 'res_id': wizard.id, 'view_mode': 'form',
                'target': 'new'}

    def action_refuse(self):
        """Each model checks who may refuse it in its own _retail_gm_refuse."""
        self.ensure_one()
        records = self.env[self.res_model].browse(json.loads(self.res_ids)).exists()
        records._retail_gm_refuse((self.note or '').strip())
        return {'type': 'ir.actions.act_window_close'}

    @api.model
    def _tell_requester(self, user, what, note):
        """The refusal, in the requester's chat, with a phone notification."""
        if not user:
            return
        text = _("%(name)s refused %(what)s.", name=self.env.user.name, what=what)
        body = Markup('<p>%s</p>') % text
        if note:
            body += Markup('<p>%s: %s</p>') % (_("His note"), escape(note))
        self.env['retail.task.board'].sudo()._retail_chat(user, body, push={
            'title': _("Retail Chain · refused"), 'body': text + (" " + note if note else "")})
