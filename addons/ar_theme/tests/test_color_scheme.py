"""Which scheme each person gets, and what happens to somebody who has never chosen."""
from odoo.tests import TransactionCase, new_test_user, tagged


@tagged('post_install', '-at_install')
class TestColorScheme(TransactionCase):

    def setUp(self):
        super().setUp()
        self.Settings = self.env['res.users.settings']
        self.user = new_test_user(self.env, login='rc_theme_user', groups='base.group_user')
        self.colleague = new_test_user(self.env, login='rc_theme_other', groups='base.group_user')

    def _scheme_of(self, user):
        return self.Settings.with_user(user)._retail_color_scheme()

    def test_somebody_who_never_chose_gets_light(self):
        self.assertEqual(self._scheme_of(self.user), 'light')

    def test_the_choice_is_kept_for_the_person_who_made_it(self):
        self.Settings.with_user(self.user).retail_set_color_scheme('dark')

        self.assertEqual(self._scheme_of(self.user), 'dark')
        self.assertEqual(self._scheme_of(self.colleague), 'light',
                         "one person's choice reached another person's screen")

    def test_a_value_that_is_neither_falls_back_to_light(self):
        """The scheme names a stylesheet bundle. An unknown one would render no styling at all."""
        saved = self.Settings.with_user(self.user).retail_set_color_scheme('neon')

        self.assertEqual(saved, 'light')
        self.assertEqual(self._scheme_of(self.user), 'light')

    def test_the_web_client_is_rendered_in_the_scheme_the_person_chose(self):
        """ir.http.color_scheme is what picks web.assets_web_dark over web.assets_web."""
        self.assertEqual(self.env['ir.http'].with_user(self.user).color_scheme(), 'light')

        self.Settings.with_user(self.user).retail_set_color_scheme('dark')

        self.assertEqual(self.env['ir.http'].with_user(self.user).color_scheme(), 'dark')


@tagged('post_install', '-at_install')
class TestSwitchIsShipped(TransactionCase):
    """The switch is JavaScript, and a release can leave it out without any test noticing: the
    module installs, the settings work, and the person is simply never offered the choice. That is
    what "there is no dark mode on production" looked like twice, so this reads the compiled
    backend bundle, which is what the browser is actually served."""

    def _backend_js(self):
        bundle = self.env['ir.qweb']._get_asset_bundle('web.assets_web', js=True, css=False)
        return bundle.js().raw.decode()

    def test_the_top_bar_icon_and_the_menu_entry_are_both_in_the_bundle(self):
        js = self._backend_js()

        self.assertIn('ar_theme.color_scheme', js, "the top-bar icon is not registered")
        self.assertIn('ar_theme.ColorSchemeSwitch', js, "the icon has no template")
        self.assertIn('user_menuitems', js)
        self.assertIn('retail_set_color_scheme', js, "nothing calls the server to save it")

    def test_the_dark_stylesheet_is_a_separate_bundle_that_carries_our_palette(self):
        bundle = self.env['ir.qweb']._get_asset_bundle('web.assets_web_dark', js=False, css=True)
        css = bundle.css()[:1].raw.decode()

        self.assertIn('0e0e0e', css.lower(), "the dark palette is not in the dark bundle")

    def test_the_phone_side_menu_is_dark_in_the_dark(self):
        """Odoo paints it with $o-white, which is this palette's cream text colour: the app names
        were light on light."""
        bundle = self.env['ir.qweb']._get_asset_bundle('web.assets_web_dark', js=False, css=True)
        css = bundle.css()[:1].raw.decode().lower()

        self.assertRegex(css, r'o_burger_menu_app\s*\{[^}]*background-color:\s*#121212')

    def test_the_light_button_is_dark_in_the_dark(self):
        """Odoo 19's buttons read --btn-bg: an override under Bootstrap's usual --bs-btn-bg name
        compiles and does nothing, and every light button stayed cream with cream text."""
        bundle = self.env['ir.qweb']._get_asset_bundle('web.assets_web_dark', js=False, css=True)
        css = bundle.css()[:1].raw.decode().lower()

        self.assertRegex(css, r'\.btn-light\.disabled\s*\{[^}]*--btn-bg:\s*#262626')
        self.assertNotIn('--bs-btn-', css)
