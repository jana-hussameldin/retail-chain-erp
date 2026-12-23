"""The product is "Retail" wherever Odoo would print its own name."""
import re

from odoo.tests import HttpCase, tagged


@tagged('post_install', '-at_install')
class TestBrand(HttpCase):

    def _title(self, html):
        return re.search(r'<title>(.*?)</title>', html, re.S).group(1).strip()

    def test_the_sign_in_page_tab(self):
        """Not "Login | نخيل ماركت - الوظائف", which the careers site's layout would make it."""
        self.assertEqual(self._title(self.url_open('/web/login').text), "Retail")

    def test_the_web_client_tab_before_an_action_names_it(self):
        self.authenticate('admin', 'admin')
        self.assertEqual(self._title(self.url_open('/odoo').text), "Retail")

    def test_the_installed_app_offline(self):
        page = self.url_open('/odoo/offline').text
        self.assertEqual(self._title(page), "Offline", "a page that names itself keeps its name")
        self.assertIn("Retail will load", page)
        self.assertNotIn("Odoo", page.split('<body', 1)[1])

    def test_the_report_tabs(self):
        for layout in ('web.report_layout', 'web.report_preview_layout'):
            html = self.env['ir.qweb']._render(layout, {})
            self.assertEqual(self._title(str(html)), "Retail", layout)

    def test_the_web_client_side_is_in_the_bundle(self):
        """The tab after an action is cleared, dialog headings and error titles are JavaScript:
        a release that leaves brand.js out still installs and passes everything above."""
        bundle = self.env['ir.qweb']._get_asset_bundle('web.assets_web', js=True, css=False)
        js = bundle.js().raw.decode()
        self.assertIn('@ar_theme/brand', js)
        self.assertIn('Your session expired.', js, "the session dialog still says Odoo")
