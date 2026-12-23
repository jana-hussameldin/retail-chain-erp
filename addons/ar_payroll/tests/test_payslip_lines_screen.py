"""The payslip computation details screen: one figure per line, read in
the structure's order, gross and net in bold and a negative figure in red."""
from lxml import etree

from odoo.tests import TransactionCase, tagged


@tagged('post_install', '-at_install')
class TestPayslipLinesScreen(TransactionCase):

    def _list(self):
        view = self.env.ref('payroll.hr_payslip_line_view_tree')
        arch = self.env['hr.payslip.line'].get_view(view.id, 'list')['arch']
        root = etree.fromstring(arch)
        return root, {f.get('name'): f for f in root.iter('field')}

    def test_the_columns_that_repeat_the_total_are_hidden(self):
        _root, fields = self._list()
        for name in ('sequence', 'quantity', 'rate', 'amount'):
            self.assertEqual(fields[name].get('optional'), 'hide', name)
        self.assertNotIn('optional', fields['total'].attrib)
        self.assertNotIn('column_invisible', fields['total'].attrib)

    def test_lines_read_in_order_gross_and_net_bold_and_negatives_red(self):
        root, _fields = self._list()
        self.assertEqual(root.get('default_order'), 'slip_id, sequence')
        self.assertIn('GROSS', root.get('decoration-bf'))
        self.assertIn('NET', root.get('decoration-bf'))
        self.assertEqual(root.get('decoration-danger'), 'total < 0')
