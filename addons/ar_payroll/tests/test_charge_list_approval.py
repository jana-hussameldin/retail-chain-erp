"""Charges are approved from the list row, and the two columns every
confirmed payslip searches on are indexed."""
from lxml import etree

from odoo.tests import TransactionCase, tagged


@tagged('post_install', '-at_install')
class TestChargeListApproval(TransactionCase):

    def test_each_signature_is_a_button_on_the_row(self):
        # The view as written: get_views would drop the buttons of groups the test user lacks.
        arch = self.env.ref('ar_payroll.view_salary_charge_list').arch
        buttons = {b.get('name'): b for b in etree.fromstring(arch).iter('button')}
        for method in ('action_approve_hr', 'action_approve_gm', 'action_approve_operations'):
            self.assertIn(method, buttons)
            self.assertIn("state != 'to_approve'", buttons[method].get('invisible'))

    def test_the_payslip_and_kind_columns_are_indexed(self):
        self.env.cr.execute("""
            SELECT indexdef FROM pg_indexes WHERE tablename = 'retail_salary_charge'""")
        definitions = " ".join(row[0] for row in self.env.cr.fetchall())
        for column in ('payslip_id', 'charge_type'):
            self.assertIn('(%s)' % column, definitions)
