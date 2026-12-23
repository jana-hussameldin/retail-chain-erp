"""Every sales screen built on Odoo's own views wears Zaki's look.

The look is a class on the view's root and the rules scoped under it in smart_sales.scss. A view
that loses the class still opens and still works, so nothing but a test notices that it went back
to Odoo's plain screen.
"""
from lxml import etree

from odoo.tests import TransactionCase, tagged
from odoo.tools.misc import file_open

SCREENS = {
    'retail.sales.review': ('kanban', 'list', 'form'),
    'retail.sales.family': ('list', 'form'),
    'retail.sales.market.link': ('list', 'form'),
    'retail.sales.merge': ('list', 'form'),
    'retail.sales.store': ('list',),
    'retail.sales.brand': ('list',),
}


@tagged('post_install', '-at_install')
class TestZakiLook(TransactionCase):

    def test_every_sales_screen_carries_the_look(self):
        for model, kinds in SCREENS.items():
            views = self.env[model].get_views([(False, kind) for kind in kinds])['views']
            for kind in kinds:
                root = etree.fromstring(views[kind]['arch'])
                with self.subTest(model=model, view=kind):
                    self.assertIn('o_gss_zaki_screen', (root.get('class') or '').split())

    def test_the_note_before_approving_is_zakis(self):
        for model in ('retail.sales.family', 'retail.sales.market.link',
                      'retail.sales.merge'):
            arch = etree.fromstring(self.env[model].get_views([(False, 'form')])['views']['form']['arch'])
            with self.subTest(model=model):
                self.assertTrue(arch.xpath("//p[contains(@class, 'o_gss_zaki_note')]"))

    def test_the_screens_read_the_pages_tokens(self):
        """One palette: the screens include the same token mixin as the pages, in the backend bundle
        Odoo also recompiles for the dark theme."""
        with file_open('retail_smart_sales/static/src/scss/smart_sales.scss') as scss:
            source = scss.read()
        for selector in ('.gss {', '.o_gss_zaki_screen {'):
            block = source.split(selector, 1)[1]
            with self.subTest(selector=selector):
                self.assertIn('@include gss-tokens;', block[:200])
        bundle = self.env['ir.asset']._get_asset_paths('web.assets_backend', {})
        self.assertTrue(any(entry[0].endswith('retail_smart_sales/static/src/scss/smart_sales.scss')
                            for entry in bundle))
