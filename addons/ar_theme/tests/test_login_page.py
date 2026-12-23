"""The sign-in page: the brand around Odoo's own form, which must keep working."""
from odoo.tests import HttpCase, tagged


@tagged('post_install', '-at_install')
class TestLoginPage(HttpCase):

    def test_the_page_wears_the_brand_and_keeps_odoos_form(self):
        page = self.url_open('/web/login')
        self.assertEqual(page.status_code, 200)
        html = page.text
        self.assertIn('class="rc-login"', html, "the stylesheet is scoped to this body class")
        for part in ('rc-login-brand', 'rc-login-card', 'أهلًا بك', 'نظام الإدارة',
                     '/ar_theme/static/img/icon-512.png', 'rc-login-glow'):
            self.assertIn(part, html)
        # Odoo's own form, moved into the card whole.
        for part in ('name="csrf_token"', 'name="login"', 'name="password"', 'oe_login_buttons'):
            self.assertIn(part, html)
        self.assertLess(html.index('rc-login-card'), html.index('oe_login_form'),
                        "the form sits inside the card")

    def test_signing_in_still_works(self):
        self.authenticate('admin', 'admin')
        self.assertEqual(self.url_open('/odoo').status_code, 200)

    def test_no_other_page_takes_the_sign_in_look(self):
        self.assertNotIn('class="rc-login"', self.url_open('/jobs').text)

    def test_the_phone_app_is_named_for_the_whole_system(self):
        """-- no "HR-" on the home screen icon."""
        manifest = self.url_open('/web/manifest.webmanifest').json()
        self.assertEqual((manifest['name'], manifest['short_name']), ("Retail", "Retail"))

    def test_the_app_icons_carry_a_version_and_are_served(self):
        """a redrawn icon stayed old in the browser for a week under the same URL."""
        icons = self.url_open('/web/manifest.webmanifest').json()['icons']
        self.assertTrue(icons)
        for icon in icons:
            self.assertIn('?v=', icon['src'], "bump ICON_VERSION when the icon files change")
            response = self.url_open(icon['src'])
            self.assertEqual(response.status_code, 200, icon['src'])
            self.assertEqual(response.headers['Content-Type'], 'image/png', icon['src'])
