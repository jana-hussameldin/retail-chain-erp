"""administrator rights are the admin login's alone, and an HR officer who had
been put in the General Manager group is HR again."""
from unittest.mock import patch

from odoo.tests import TransactionCase, tagged


@tagged('post_install', '-at_install')
class TestAdminRights(TransactionCase):

    def _user(self, login, *xmlids):
        return self.env['res.users'].create({
            'name': login, 'login': login,
            'group_ids': [(6, 0, [self.env.ref(x).id for x in xmlids])]})

    def _settle(self):
        self.env['ir.config_parameter'].sudo().set_param('ar_hr.admin_rights_settled', False)
        self.env['res.users']._retail_settle_admin_rights()

    def test_only_admin_keeps_the_settings_role_and_nobody_turns_portal(self):
        settings_only = self._user('gh.settings.only', 'base.group_system')

        self._settle()

        self.assertFalse(settings_only.has_group('base.group_system'))
        self.assertTrue(settings_only.has_group('base.group_user'))
        self.assertFalse(settings_only.share)
        self.assertTrue(self.env.ref('base.user_admin').has_group('base.group_system'))

    def test_hr_is_not_the_general_manager(self):
        # A login of its own: on a copy of production the real one already exists.
        mona = self._user('gh.hr.not.management',
                           'base.group_user', 'hr.group_hr_user', 'ar_hr.group_ceo')

        with patch.object(type(self.env['res.users']), 'HR_NOT_MANAGEMENT_LOGINS',
                          (mona.login,)):
            self._settle()

        self.assertFalse(mona.has_group('ar_hr.group_ceo'))
        self.assertTrue(mona.has_group('hr.group_hr_user'))

    def test_it_runs_once(self):
        self._settle()
        later = self._user('gh.made.admin.later', 'base.group_user', 'base.group_system')

        self.env['res.users']._retail_settle_admin_rights()

        self.assertTrue(later.has_group('base.group_system'))
