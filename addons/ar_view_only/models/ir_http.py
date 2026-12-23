from odoo import models


class IrHttp(models.AbstractModel):
    _inherit = 'ir.http'

    def session_info(self):
        """Tells the web client, which then leaves out what no view holds (static/src)."""
        info = super().session_info()
        info['ar_view_only'] = self.env['base']._ar_view_only_uid()
        return info
