"""Each person's welcome page follows his role, and opens from inside the system."""
from odoo.tests import HttpCase, new_test_user, tagged

from odoo.addons.retail_dashboard.controllers.welcome import LINKS

# One line only that role's page carries.
MARKS = {
    'gm': "اعتماد قسائم الرواتب قبل الصرف",
    'operations': "القرار النهائي للأجر الإضافي",
    'hr': "الحضور والبصمات المنسية والغياب",
    'staff': "أذوناتي ومأمورياتي",
    'senior': "تقرير الصباح",
    'owner': "صاحب الشركة · نخيل ماركت",
}
GROUPS = {
    'gm': 'base.group_user,ar_hr.group_ceo',
    'operations': 'base.group_user,ar_hr.group_operations_manager',
    'hr': 'base.group_user,hr.group_hr_user',
    'staff': 'base.group_user',
}

# Not one of them on the page of somebody who works from a desktop only.
NO_APP_WORDS = ("Add to Home Screen", "Install app", "تطبيق", "موبايل", "تثبّت", "ثبّت")


@tagged('post_install', '-at_install')
class TestWelcomeByRole(HttpCase):

    def _page_for(self, role):
        login = 'gh.welcome.role.%s' % role
        user = new_test_user(self.env, login=login, name="Role %s" % role, groups=GROUPS[role])
        token = 'rc-welcome-role-%s-3d8a' % role
        self.env['res.users']._retail_set_welcome_token(user.login, token)
        return self.url_open('/welcome/%s' % token).text

    def test_each_role_reads_its_own_section(self):
        for role in GROUPS:
            html = self._page_for(role)
            self.assertIn(MARKS[role], html, role)
            for other, mark in MARKS.items():
                if other != role:
                    self.assertNotIn(mark, html, "%s shows %s's guide" % (role, other))

    def test_the_owner_reads_his_company(self):
        Users = self.env['res.users'].sudo().with_context(active_test=False)
        owner = Users.search([('login', 'in', Users.OWNER_LOGINS)], limit=1)
        if owner:
            owner.active = True
        else:
            owner = new_test_user(self.env, login=Users.OWNER_LOGIN, name="كريم سامي",
                                  groups='base.group_user,ar_hr.group_ceo')
        Users._retail_set_welcome_token(owner.login, 'rc-welcome-owner-5e7c9b')
        html = self.url_open('/welcome/rc-welcome-owner-5e7c9b').text
        name = owner.employee_id.name or owner.name
        for honorific in ('مستر ', 'Mr. '):
            name = name.removeprefix(honorific)
        self.assertIn("<h1>مرحبًا مستر %s <span class=\"rc-emoji rc-crown\">" % name, html)
        self.assertIn(MARKS['owner'], html)
        self.assertIn("فروعك", html)
        for role in ('gm', 'senior', 'staff'):
            self.assertNotIn(MARKS[role], html, "the owner's page is not the %s's" % role)

    def test_a_name_that_already_says_mister_is_not_greeted_twice(self):
        user = new_test_user(self.env, login='gh.welcome.mister', name="مستر سامح تجريبي",
                             groups='base.group_user')
        self.env['res.users']._retail_set_welcome_token(user.login, 'rc-welcome-mister-2a4f')
        html = self.url_open('/welcome/rc-welcome-mister-2a4f').text
        self.assertIn("مرحبًا مستر سامح تجريبي", html)
        self.assertNotIn("مستر مستر", html)

    def test_my_page_needs_a_session(self):
        response = self.url_open('/welcome/me', allow_redirects=False)
        self.assertIn(response.status_code, (302, 303))
        self.assertIn('/web/login', response.headers.get('Location', ''))

    def test_my_page_is_the_signed_in_users(self):
        user = new_test_user(self.env, login='gh.welcome.me.hr', name="موظفة تجريبية للدليل",
                             groups=GROUPS['hr'])
        self.authenticate(user.login, user.login)
        response = self.url_open('/welcome/me', allow_redirects=False)
        self.assertEqual(response.status_code, 200)
        html = response.text
        self.assertIn("موظفة تجريبية للدليل", html)
        self.assertIn(MARKS['hr'], html)
        self.assertIn("افتح النظام", html)
        self.assertNotIn("ادخل النظام", html, "already signed in")
        self.assertNotIn('/web/login?', html)
        self.assertEqual(response.headers.get('Cache-Control'), 'no-store')

    def test_every_link_on_the_page_leads_to_an_action(self):
        for key, url in LINKS.items():
            if url.startswith('/odoo/action-'):
                self.assertTrue(self.env.ref(url[len('/odoo/action-'):], raise_if_not_found=False),
                                key)

    def test_the_user_menu_item_is_in_the_backend_bundle(self):
        paths = [asset[0] for asset in
                 self.env['ir.asset']._get_asset_paths('web.assets_backend', {})]
        self.assertIn('retail_dashboard/static/src/user_menu/my_guide.js',
                      [path.lstrip('/') for path in paths])

    def test_ensuring_tokens_fills_only_the_missing_ones(self):
        Users = self.env['res.users']
        kept = new_test_user(self.env, login='gh.welcome.kept', groups='base.group_user')
        Users._retail_set_welcome_token(kept.login, 'rc-welcome-kept-91b2d4')
        fresh = new_test_user(self.env, login='gh.welcome.fresh', groups='base.group_user')
        portal = new_test_user(self.env, login='gh.welcome.portal', groups='base.group_portal')
        urls = Users._retail_ensure_welcome_tokens()
        self.assertIn(fresh.login, urls)
        self.assertNotIn(kept.login, urls)
        self.assertNotIn(portal.login, urls)
        self.assertEqual(kept.sudo().retail_welcome_token, 'rc-welcome-kept-91b2d4')
        token = fresh.sudo().retail_welcome_token
        self.assertTrue(token and urls[fresh.login].endswith('/welcome/' + token))
        self.assertEqual(self.url_open('/welcome/' + token).status_code, 200)

    def test_hr_is_shown_no_way_to_install_the_app(self):
        """HR works from a desktop. A page that shows how to install the app
        reads as permission to, whatever was said in person -- and it does not
        mention an app or a phone at all, not even to bar them: that says they exist."""
        html = self._page_for('hr')
        for word in NO_APP_WORDS:
            self.assertNotIn(word, html, word)
        self.assertIn("افتح النظام من جهاز العمل", html)

    def test_every_other_role_still_gets_the_installation(self):
        for role in ('gm', 'operations', 'staff'):
            html = self._page_for(role)
            with self.subTest(role=role):
                self.assertIn("Add to Home Screen", html)
                self.assertIn("Install app", html)
                self.assertNotIn("افتح النظام من جهاز العمل", html)
