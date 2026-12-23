"""whoever sees every branch opens the system with every branch ticked."""
from odoo.tests import HttpCase, new_test_user, tagged


@tagged('post_install', '-at_install')
class TestEveryBranchTicked(HttpCase):

    def setUp(self):
        super().setUp()
        self.second = self.env['res.company'].create({'name': "Ticked Branch Co"})

    def _open(self, user, cids=None):
        self.authenticate(user.login, user.login)
        if cids:
            self.opener.cookies.set('cids', cids)
        response = self.url_open('/odoo', allow_redirects=False)
        return response.cookies.get('cids')

    def test_hr_opens_with_every_company_ticked(self):
        hr = new_test_user(self.env, login='rc_ticked_hr', groups='base.group_user,hr.group_hr_user')
        hr.company_ids |= self.second
        ticked = self._open(hr)
        self.assertTrue(ticked)
        self.assertEqual(int(ticked.split('-')[0]), hr.company_id.id, "own company first")
        self.assertIn(str(self.second.id), ticked.split('-'))

    def test_a_choice_of_several_is_kept(self):
        hr = new_test_user(self.env, login='rc_ticked_keep', groups='base.group_user,hr.group_hr_user')
        hr.company_ids |= self.second
        chosen = '%s-%s' % (hr.company_id.id, self.second.id)
        self.assertIsNone(self._open(hr, cids=chosen), "nothing rewritten")

    def test_a_branch_role_is_left_alone(self):
        plain = new_test_user(self.env, login='rc_ticked_plain', groups='base.group_user')
        plain.company_ids |= self.second
        self.assertIsNone(self._open(plain))

    def test_one_branch_picked_in_the_switcher_is_kept(self):
        """The switcher reloads the web client; the widening is once per login."""
        hr = new_test_user(self.env, login='rc_ticked_one', groups='base.group_user,hr.group_hr_user')
        hr.company_ids |= self.second
        self.assertTrue(self._open(hr), "widened on the first load")
        self.opener.cookies.set('cids', str(self.second.id))
        response = self.url_open('/odoo', allow_redirects=False)
        self.assertIsNone(response.cookies.get('cids'), "the single branch picked stays")
