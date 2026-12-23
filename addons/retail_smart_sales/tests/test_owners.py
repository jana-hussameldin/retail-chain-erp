"""The owners and senior management open every page with its cost, like the administrator; the
Operations Manager does not open Smart Sales at all."""
from odoo.exceptions import AccessError
from odoo.tests import tagged
from odoo.tests.common import new_test_user

from ..models.core.model import PAGES
from .common import SalesMirrorCase


@tagged('post_install', '-at_install')
class TestOwners(SalesMirrorCase):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.gm = new_test_user(cls.env, login='gss_gm', groups='base.group_user,ar_hr.group_ceo')
        cls.cco = new_test_user(cls.env, login='gss_cco', groups='base.group_user,ar_hr.group_executive_viewer')
        cls.operations = new_test_user(cls.env, login='gss_operations',
                                       groups='base.group_user,ar_hr.group_operations_manager')

    def test_the_owners_open_every_page_with_its_cost(self):
        admin = self.env['retail.smart.sales'].get_page('own', {'period': 'month'})
        for user in (self.gm, self.cco):
            Sales = self.env['retail.smart.sales'].with_user(user)
            # Every page but the decisions, which are the administrator's (test_merges).
            self.assertEqual(Sales.get_options()['pages'], [p for p in PAGES if p != 'decisions'])
            self.assertEqual(Sales.get_page('own', {'period': 'month'})['kpis'], admin['kpis'])
            Sales.get_page('profit', {'period': 'month'})
            self.env['retail.sales.review'].with_user(user).search([])
            menus = self.env['ir.ui.menu'].with_user(user).load_web_menus(False)
            xmlids = {m.get('xmlid') for m in menus.values() if isinstance(m, dict)}
            self.assertIn('retail_smart_sales.menu_smart_sales_profit', xmlids)
            self.assertNotIn('retail_smart_sales.menu_smart_sales_settings', xmlids)

    def test_the_operations_manager_is_refused(self):
        Sales = self.env['retail.smart.sales'].with_user(self.operations)
        with self.assertRaises(AccessError):
            Sales.get_options()
        with self.assertRaises(AccessError):
            Sales.get_page('owner', {'period': 'month'})
        menus = self.env['ir.ui.menu'].with_user(self.operations).load_web_menus(False)
        self.assertNotIn('retail_smart_sales.menu_smart_sales_root',
                         {m.get('xmlid') for m in menus.values() if isinstance(m, dict)})
