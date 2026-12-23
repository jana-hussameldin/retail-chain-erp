"""The welcome page a printed sign-in sheet's QR code opens."""
from odoo.exceptions import AccessError, ValidationError
from odoo.tests import HttpCase, new_test_user, tagged

TOKEN = 'rc-welcome-test-6f1c9a2e4b'


@tagged('post_install', '-at_install')
class TestWelcomePage(HttpCase):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.cco_user = new_test_user(
            cls.env, login='gh.welcome.cco@example.com', name="Welcome CCO",
            groups='base.group_user,retail_dashboard.group_watch_only')
        cls.env['hr.employee'].create({'name': "عمرو تجريبي للترحيب", 'job_title': "CCO",
                                       'user_id': cls.cco_user.id})
        cls.url = cls.env['res.users']._retail_set_welcome_token(cls.cco_user.login, TOKEN)

    def test_an_unknown_token_is_not_found(self):
        for token in ('nothing-here', TOKEN[:-1]):
            response = self.url_open('/welcome/%s' % token, allow_redirects=False)
            self.assertEqual(response.status_code, 404, token)

    def test_a_short_token_is_refused(self):
        Users = self.env['res.users']
        with self.assertRaises(ValidationError):
            Users._retail_set_welcome_token(self.cco_user.login, 'rc-short-1')
        with self.assertRaises(ValidationError):
            self.cco_user.sudo().retail_welcome_token = 'a' * 21
        self.cco_user.sudo().retail_welcome_token = TOKEN
        self.assertEqual(self.url_open('/welcome/%s' % TOKEN).status_code, 200)

    def test_the_page_greets_the_person_and_leads_to_the_sign_in(self):
        self.assertTrue(self.url.endswith('/welcome/' + TOKEN))
        response = self.url_open('/welcome/%s' % TOKEN, allow_redirects=False)
        self.assertEqual(response.status_code, 200, "a public visitor is not sent to the jobs")
        html = response.text
        self.assertIn("مرحبًا مستر عمرو تجريبي للترحيب", html)
        self.assertIn("CCO", html)
        self.assertIn('/web/login?login=gh.welcome.cco%40example.com&amp;redirect=%2Fodoo', html)
        self.assertIn('noindex', html)
        self.assertNotIn('type="password"', html)
        self.assertNotIn(TOKEN, html.replace('/welcome/' + TOKEN, ''),
                         "the token appears nowhere but in its own address")
        self.assertIn("تقرير الصباح", html, "a watch-only senior gets his own list")
        self.assertEqual(response.headers.get('Cache-Control'), 'no-store')

    def test_the_senior_page_names_what_came_after_the_sheet(self):
        # The morning brief, smart sales and the reports, and today's figures never on the page the
        # sheet's link opens unsigned.
        html = self.url_open('/welcome/%s' % TOKEN).text
        self.assertIn("أهم ما ستجده", html)
        for name in ("ملخص الصباح", "المبيعات الذكية", "التقارير"):
            self.assertIn(name, html)
        self.assertNotIn('class="rc-today', html)

    def test_a_phone_signed_in_as_somebody_else_signs_them_out_first(self):
        """The sheet's QR, scanned on a phone
        signed in as somebody else, must not lead into that somebody's account."""
        new_test_user(self.env, login='gh.welcome.other', password='gh.welcome.other',
                      groups='base.group_user')
        self.authenticate('gh.welcome.other', 'gh.welcome.other')
        html = self.url_open('/welcome/%s' % TOKEN).text
        self.assertIn('/web/session/logout?redirect=%2Fweb%2Flogin%3Flogin%3Dgh.welcome.cco%2540example.com', html)
        self.assertNotIn('href="/odoo/action-', html, "no card opens the account already signed in")

    def test_someone_who_is_not_watch_only_gets_the_short_guide(self):
        user = new_test_user(self.env, login='gh.welcome.staff@example.com',
                             groups='base.group_user')
        self.env['res.users']._retail_set_welcome_token(user.login, TOKEN + '-staff')
        html = self.url_open('/welcome/%s-staff' % TOKEN).text
        self.assertIn("في «مهامي» كل ما ينتظرك", html)
        self.assertNotIn("تقرير الصباح", html)
        self.assertNotIn("أهم ما ستجده", html)

    def test_whoever_opens_smart_sales_has_its_card(self):
        # The «i» lands everybody but the administrator here, and the page names smart sales for
        # whoever has it among his apps -- marketing included -- and nobody else.
        if not self.env.ref('retail_smart_sales.group_marketing', raise_if_not_found=False):
            self.skipTest("smart sales is not installed")
        marketing = new_test_user(self.env, login='gh.welcome.marketing@example.com',
                                  groups='base.group_user,retail_smart_sales.group_marketing')
        self.env['res.users']._retail_set_welcome_token(marketing.login, TOKEN + '-mkt')
        html = self.url_open('/welcome/%s-mkt' % TOKEN).text
        self.assertIn("من تطبيقاتك", html)
        self.assertIn("المبيعات الذكية", html)

        staff = new_test_user(self.env, login='gh.welcome.nosales@example.com',
                              groups='base.group_user')
        self.env['res.users']._retail_set_welcome_token(staff.login, TOKEN + '-nos')
        self.assertNotIn("المبيعات الذكية", self.url_open('/welcome/%s-nos' % TOKEN).text)

        # The CCO has it in his own section, not twice.
        self.assertNotIn("من تطبيقاتك", self.url_open('/welcome/%s' % TOKEN).text)

    def test_an_archived_user_has_no_page(self):
        self.cco_user.active = False
        response = self.url_open('/welcome/%s' % TOKEN, allow_redirects=False)
        self.assertEqual(response.status_code, 404)

    def test_a_plain_user_cannot_read_the_token(self):
        plain = new_test_user(self.env, login='gh.welcome.plain', groups='base.group_user')
        Users = self.env['res.users'].with_user(plain)
        self.assertNotIn('retail_welcome_token', Users.fields_get())
        with self.assertRaises(AccessError):
            Users.browse(self.cco_user.id).read(['retail_welcome_token'])


@tagged('post_install', '-at_install')
class TestWelcomeAcrossCompanies(HttpCase):
    """The job title under the name, for somebody whose employee file is not in the default
    company.

    res.users.employee_id resolves against the ACTIVE company of whoever reads it. The token route
    is auth='public', so that reader is the public user and its company is the group's -- and the
    General Manager, whose file sits under الإدارة, came out with no title at all while the row
    named his account plainly. Nothing in the page or the log said so; it simply rendered one line
    short.
    """

    TOKEN = 'rc-welcome-other-company-3a7f'

    def test_the_title_survives_an_employee_in_another_company(self):
        other = self.env['res.company'].create({'name': "شركة فرع للاختبار"})
        user = new_test_user(self.env, login='gh.welcome.company@example.com',
                             groups='base.group_user')
        user.write({'company_ids': [(4, other.id)], 'company_id': other.id})
        self.env['hr.employee'].create({
            'name': "مدير الاختبار", 'job_title': "مدير عام للاختبار",
            'user_id': user.id, 'company_id': other.id})
        self.env['res.users']._retail_set_welcome_token(user.login, self.TOKEN)

        html = self.url_open('/welcome/%s' % self.TOKEN).text

        self.assertIn("مرحبًا مستر مدير الاختبار", html,
                      "the name comes off the employee file, not the login")
        self.assertIn("مدير عام للاختبار", html,
                      "the job title is the line that went missing on production")
