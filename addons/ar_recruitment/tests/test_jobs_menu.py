"""Senior management reaches the jobs site from the Website app, without any
website right, and the people who edit the site keep the app as it was."""
from odoo.tests import TransactionCase, new_test_user, tagged


@tagged('post_install', '-at_install')
class TestJobsMenu(TransactionCase):

    def _visible(self, user):
        return self.env['ir.ui.menu'].with_user(user)._visible_menu_ids()

    def _first_action_under_website(self, user):
        """What the Website app opens for `user`: its first visible entry that has an action."""
        visible = self._visible(user)
        root = self.env.ref('website.menu_website_configuration')

        def first(menu):
            for child in menu.child_id.sorted('sequence'):
                if child.id not in visible:
                    continue
                if child.action:
                    return child.action
                found = first(child)
                if found:
                    return found
            return None
        return first(root)

    def test_senior_management_opens_the_jobs_page(self):
        ceo = new_test_user(self.env, login='rc_jobs_menu_ceo', groups='base.group_user,ar_hr.group_ceo')
        self.assertFalse(ceo.has_group('website.group_website_restricted_editor'))
        visible = self._visible(ceo)
        self.assertIn(self.env.ref('ar_recruitment.menu_website_jobs_page').id, visible)
        self.assertNotIn(self.env.ref('website.menu_site').id, visible,
                         "the editor's preview is a blank screen to somebody who cannot edit")
        action = self._first_action_under_website(ceo)
        self.assertEqual((action._name, action.url, action.target), ('ir.actions.act_url', '/jobs', 'new'))

    def test_watch_only_management_too(self):
        watch = self.env.ref('retail_dashboard.group_watch_only', raise_if_not_found=False)
        if not watch:
            self.skipTest("retail_dashboard is not installed")
        viewer = new_test_user(self.env, login='rc_jobs_menu_watch',
                               groups='base.group_user,retail_dashboard.group_watch_only')
        self.assertEqual(self._first_action_under_website(viewer).url, '/jobs')

    def test_whoever_edits_the_site_keeps_the_app_as_it_was(self):
        editor = new_test_user(self.env, login='rc_jobs_menu_editor',
                               groups='base.group_user,ar_hr.group_ceo,website.group_website_designer')
        self.assertIn(self.env.ref('website.menu_site').id, self._visible(editor))
        self.assertNotEqual(self._first_action_under_website(editor)._name, 'ir.actions.act_url')

    def test_no_website_right_is_given(self):
        ceo = new_test_user(self.env, login='rc_jobs_menu_rights', groups='base.group_user,ar_hr.group_ceo')
        for xmlid in ('website.group_website_restricted_editor', 'website.group_website_designer'):
            self.assertFalse(ceo.has_group(xmlid), xmlid)
