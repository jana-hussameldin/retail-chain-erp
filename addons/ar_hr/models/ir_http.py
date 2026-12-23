"""Developer mode is off for everybody.

Odoo turns it on for whoever adds ?debug=1 to the address, with no check on who is asking: it
exposes the technical menus, every field's name and model, and the raw data behind every screen.
The session's debug is cleared on every request instead, so the parameter does nothing.

Maintenance that needs the technical screens is done from the server (odoo shell), not by turning
this back on from a browser.
"""
from odoo import models
from odoo.http import request


class IrHttp(models.AbstractModel):
    _inherit = 'ir.http'

    @classmethod
    def _handle_debug(cls):
        super()._handle_debug()
        if request.session.debug:
            request.session.debug = ''
