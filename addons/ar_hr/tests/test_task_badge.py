"""The installed app's icon shows the person's waiting tasks, on Android and on
the iPhone alike: the push carries the count and the service worker puts it on the icon."""
from odoo.tests import HttpCase, new_test_user, tagged


@tagged('post_install', '-at_install')
class TestTaskBadge(HttpCase):

    def test_the_service_worker_sets_the_tasks_count_after_odoo_does(self):
        new_test_user(self.env, login='rc_badge_user', password='rc_badge_user_pw',
                      groups='base.group_user')
        self.authenticate('rc_badge_user', 'rc_badge_user_pw')

        script = self.url_open('/web/service-worker.js').text

        self.assertIn('retail_badge', script)
        # after mail's own push handler, whose unread count it replaces
        self.assertGreater(script.index('RETAIL_BADGE_CACHE'), script.index('incrementUnread'))

    def test_a_visitor_gets_no_badge_script(self):
        script = self.url_open('/web/service-worker.js').text

        self.assertNotIn('retail_badge', script)

    def test_the_app_refreshes_the_icon_from_the_tasks(self):
        bundle = self.env['ir.qweb']._get_asset_bundle('web.assets_backend', css=False, js=True)
        js = bundle.js().raw.decode()

        self.assertIn('retail_task_badge', js)
