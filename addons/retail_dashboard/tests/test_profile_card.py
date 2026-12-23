"""The card the «i» in the top bar opens."""
from odoo.tests import TransactionCase, new_test_user, tagged

from odoo.addons.retail_dashboard.models.welcome_profile import PERMISSIONS, ROLE_LABELS


@tagged('post_install', '-at_install')
class TestProfileCard(TransactionCase):

    def _card(self, login, groups, title=None):
        user = new_test_user(self.env, login=login, name="مستر كريم الاختبار", groups=groups)
        if title:
            self.env['hr.employee'].create({'name': user.name, 'job_title': title,
                                            'user_id': user.id})
        return self.env['res.users'].with_user(user).retail_profile_card()

    def test_the_card_names_him_and_his_title(self):
        card = self._card('gh.card.staff', 'base.group_user', title="كاشير")
        self.assertEqual(card['name'], "كريم الاختبار", "the stored honorific is dropped")
        self.assertEqual(card['initials'], "ك")
        self.assertEqual(card['title'], "كاشير")
        self.assertEqual(card['role'], ROLE_LABELS['staff'])
        self.assertEqual(card['page_url'], '/welcome/me')

    def test_the_card_and_the_page_read_one_list(self):
        card = self._card('gh.card.hr', 'base.group_user,hr.group_hr_user')
        self.assertEqual([p['line'] for p in card['permissions']],
                         [line for _mark, line, _detail, _ok in PERMISSIONS['hr']])
        self.assertEqual(card['role'], ROLE_LABELS['hr'])

    def test_smart_sales_is_offered_to_whoever_opens_it(self):
        if not self.env.ref('retail_smart_sales.group_marketing', raise_if_not_found=False):
            self.skipTest("smart sales is not installed")
        card = self._card('gh.card.mkt', 'base.group_user,retail_smart_sales.group_marketing')
        self.assertEqual([app['name'] for app in card['apps']], ["المبيعات الذكية"])
        self.assertEqual(self._card('gh.card.none', 'base.group_user')['apps'], [])

    def test_every_role_has_a_label_and_a_list(self):
        self.assertEqual(set(PERMISSIONS), set(ROLE_LABELS))
        for role, lines in PERMISSIONS.items():
            self.assertTrue(lines, role)
            for mark, line, detail, allowed in lines:
                self.assertTrue(mark and line and detail, role)
                self.assertIsInstance(allowed, bool)
