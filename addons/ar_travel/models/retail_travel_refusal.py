from odoo import fields, models


class RetailTravelRefusal(models.TransientModel):
    """The refusal of a travel request, with its reason.

    A dialog rather than the field on the form: whoever decides may only read the request -- the
    General Manager above an approver's trip -- and the reason could not be
    saved there, so the GM could approve such a trip but never refuse it.
    """
    _name = 'retail.travel.refusal'
    _description = 'Refuse a Travel Request'

    # Named: the default relation name is longer than Postgres allows.
    request_ids = fields.Many2many('retail.travel.allowance.request',
                                   'retail_travel_refusal_request_rel',
                                   'refusal_id', 'request_id', required=True)
    reason = fields.Text(required=True)

    def action_refuse(self):
        self.ensure_one()
        self.request_ids.action_refuse(reason=self.reason)
        return {'type': 'ir.actions.act_window_close'}
