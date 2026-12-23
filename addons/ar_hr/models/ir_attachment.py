from datetime import timedelta

from odoo import api, fields, models

# A file made for a dialog is downloaded at once; a day leaves room for a slow connection.
GENERATED_FILES_KEPT = timedelta(days=1)


class IrAttachment(models.Model):
    _inherit = 'ir.attachment'

    @api.autovacuum
    def _gc_retail_dialog_files(self):
        """The files a dialog makes to be downloaded -- the salary sheet, the insurance and tax
        files, the bank list, every report -- are attached to that dialog, and Odoo removes the
        dialog within the hour but never its files: each one stayed on the server for good, with
        the national IDs and pay inside it. A day after they were
        made they go. Only files of dialogs (transient models), which nothing keeps."""
        transient = [name for name, model in self.env.registry.items() if model._transient]
        self.sudo().search([
            ('res_model', 'in', transient),
            ('create_date', '<', fields.Datetime.now() - GENERATED_FILES_KEPT),
        ]).unlink()
