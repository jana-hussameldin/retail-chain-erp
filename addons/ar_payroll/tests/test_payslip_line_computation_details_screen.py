"""The standalone "Payslip Computation Details" screen (hr.payslip's own Action menu), cleaned up
at the owner's report: it showed rows grouped under "Python Code" (amount_select's
own selection label -- every one of our 16 rules sets it the same way, by design, so grouping by
it puts literally everything in one meaningless bucket) and "Nothing" (register_id's, which none
of our rules ever carry). Neither concept exists in this project's payroll, so both are removed
rather than relabelled -- category_id, which IS real and Arabic, is left exactly as OCA built it.
"""
from lxml import etree

from odoo.tests import TransactionCase, tagged


@tagged('post_install', '-at_install')
class TestPayslipLineComputationDetailsScreen(TransactionCase):

    def _list_arch(self):
        view = self.env['hr.payslip.line'].get_view(view_type='list')
        return etree.fromstring(view['arch'])

    def _search_arch(self):
        view = self.env['hr.payslip.line'].get_view(view_type='search')
        return etree.fromstring(view['arch'])

    def test_the_raw_code_column_is_hidden_on_the_list(self):
        field = self._list_arch().find(".//field[@name='code']")
        self.assertEqual(field.get('column_invisible'), '1')

    def test_the_category_column_is_still_shown(self):
        """category_id is real and Arabic (البدلات/خصومات/...); only the jargon fields go."""
        field = self._list_arch().find(".//field[@name='category_id']")
        self.assertIsNone(field.get('column_invisible'))

    def test_amount_type_can_no_longer_be_grouped_by(self):
        search = self._search_arch()
        self.assertIsNone(search.find(".//filter[@name='amount_select']"))

    def test_the_amount_type_field_is_gone_from_the_search_bar(self):
        search = self._search_arch()
        self.assertIsNone(search.find(".//field[@name='amount_select']"))

    def test_contribution_register_can_no_longer_be_grouped_by(self):
        search = self._search_arch()
        self.assertIsNone(search.find(".//filter[@name='register_id']"))

    def test_salary_rule_category_can_still_be_grouped_by(self):
        search = self._search_arch()
        self.assertIsNotNone(search.find(".//filter[@name='category_id']"))
