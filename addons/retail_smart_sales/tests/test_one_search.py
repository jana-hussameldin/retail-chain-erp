"""Ctrl+K is the HR search, the people and the screens: an item or an invoice is searched for on the
Smart Sales screen's own box, never in it, whoever searches."""
from odoo.tests import new_test_user, tagged

# The module, not its classes: a test class imported here would be found and run twice.
from . import test_sales_pages


@tagged('post_install', '-at_install')
class TestOneSearchSales(test_sales_pages.G3Case):

    _more = classmethod(test_sales_pages.TestH7Marketing._more.__func__)

    def test_the_hr_search_never_finds_a_sale(self):
        self.env['hr.employee'].create({'name': "شيبسي Seller"})
        hr = new_test_user(self.env, login='gss_one_search_hr', groups=(
            'base.group_user,hr.group_hr_manager,ar_hr.group_team_leader,'
            'ar_hr.group_operations_manager,ar_hr.group_finance_manager'))
        for user in (self.env.user, hr):
            for term in ("شيبسي", "4100"):
                groups = self.env['retail.search'].with_user(user).search_everything(term)
                self.assertEqual({g['key'] for g in groups} - {'employees'}, set(), (user.login, term))
        groups = self.env['retail.search'].with_user(hr).search_everything("شيبسي")
        self.assertIn("شيبسي Seller", [r['title'] for g in groups for r in g['rows']])
        # The Smart Sales box finds the item still.
        found = self.env['retail.smart.sales'].search_items("شيبسي", {'period': 'month'})
        self.assertTrue([r for g in found['groups'] for r in g['rows'] if r['name'] == "شيبسي"])
