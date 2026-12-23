"""A transfer opens on its own form, with its messages beside it rather than as raw tables
."""
from lxml import etree

from odoo.tests import TransactionCase, tagged


@tagged('post_install', '-at_install')
class TestTransferForm(TransactionCase):

    def test_the_form_shows_the_transfer_not_the_technical_fields(self):
        arch = etree.fromstring(self.env['retail.employee.transfer'].get_views(
            [(False, 'form')])['views']['form']['arch'])
        names = {node.get('name') for node in arch.iter('field')}
        self.assertIn('to_department_id', names)
        self.assertFalse({'message_follower_ids', 'message_ids'} & names)
        self.assertTrue(arch.findall('.//chatter') or arch.xpath("//div[hasclass('oe_chatter')]"))
