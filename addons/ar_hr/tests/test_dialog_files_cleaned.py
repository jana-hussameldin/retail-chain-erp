"""The files a dialog makes to be downloaded do not stay on the server: a salary sheet carries national IDs and pay, and it outlived its dialog for good."""
import base64
from datetime import timedelta

from odoo import fields
from odoo.tests import TransactionCase, tagged


@tagged('post_install', '-at_install')
class TestDialogFilesCleaned(TransactionCase):

    def _file(self, res_model, res_id, age):
        attachment = self.env['ir.attachment'].create({
            'name': 'sheet.xlsx', 'datas': base64.b64encode(b'national IDs and pay'),
            'res_model': res_model, 'res_id': res_id})
        self.env.cr.execute("UPDATE ir_attachment SET create_date = %s WHERE id = %s",
                            (fields.Datetime.now() - age, attachment.id))
        attachment.invalidate_recordset(['create_date'])
        return attachment

    def test_a_dialogs_file_goes_a_day_later_and_a_records_stays(self):
        dialog = self.env['retail.employee.transfer.wizard']
        partner = self.env['res.partner'].create({'name': "Kept Attachment Holder"})
        old_dialog_file = self._file(dialog._name, 1, timedelta(days=2))
        new_dialog_file = self._file(dialog._name, 2, timedelta(hours=1))
        record_file = self._file('res.partner', partner.id, timedelta(days=30))

        self.env['ir.attachment']._gc_retail_dialog_files()

        self.assertFalse(old_dialog_file.exists())
        self.assertTrue(new_dialog_file.exists())
        self.assertTrue(record_file.exists())
