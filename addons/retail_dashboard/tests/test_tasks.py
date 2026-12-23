"""What waits on the person looking, the home screen and the morning reminder
."""
from unittest.mock import patch

from odoo.tests import TransactionCase, new_test_user, tagged


@tagged('post_install', '-at_install')
class TestTasks(TransactionCase):

    def setUp(self):
        super().setUp()
        self.Board = self.env['retail.task.board']
        self.hr_user = new_test_user(self.env, login='rc_tasks_hr', groups='hr.group_hr_user')
        self.fake = [
            {'key': 'b', 'label': "Second", 'count': 2, 'icon': 'fa-a', 'tone': 'warning',
             'sequence': 20, 'model': 'res.partner', 'domain': [('id', '=', 0)],
             'action': None, 'context': None},
            {'key': 'a', 'label': "First", 'count': 3, 'icon': 'fa-b', 'tone': 'danger',
             'sequence': 10, 'model': 'res.partner', 'domain': [('id', '=', 0)],
             'action': None, 'context': None},
            {'key': 'empty', 'label': "Nothing", 'count': 0, 'icon': 'fa-c', 'tone': 'neutral',
             'sequence': 1, 'model': 'res.partner', 'domain': [], 'action': None, 'context': None},
        ]

    def _patched(self):
        return patch.object(type(self.Board), '_retail_tasks', lambda board: list(self.fake))

    def test_only_what_has_something_in_it_most_urgent_first(self):
        with self._patched():
            tasks = self.Board.fetch_tasks()
        self.assertEqual([task['key'] for task in tasks], ['a', 'b'])

    def test_opening_a_task_lists_exactly_the_rows_it_counted(self):
        with self._patched():
            action = self.Board.action_open_task('b')
        self.assertEqual(action['res_model'], 'res.partner')
        self.assertEqual(action['domain'], [('id', '=', 0)])
        self.assertEqual(action['name'], "Second")

    def test_the_real_tasks_run_for_hr_without_error(self):
        tasks = self.Board.with_user(self.hr_user).fetch_tasks()
        for task in tasks:
            self.assertGreater(task['count'], 0)

    def test_the_morning_reminder_is_a_chat_message_from_odoobot(self):
        bot = self.env.ref('base.partner_root')
        with self._patched():
            sent = self.Board._cron_retail_task_reminder(force=True)
        self.assertGreaterEqual(sent, 1)
        # The HR officer's own chat: the watch-only get the market instead of a task list.
        chat = self.env['discuss.channel'].search([
            ('channel_type', '=', 'chat'),
            ('channel_member_ids.partner_id', '=', self.hr_user.partner_id.id),
            ('channel_member_ids.partner_id', '=', bot.id)])
        message = self.env['mail.message'].search(
            [('author_id', '=', bot.id), ('model', '=', 'discuss.channel'),
             ('res_id', 'in', chat.ids)], order='id desc', limit=1)
        self.assertIn("First", message.body)

    def test_everybody_opens_on_their_tasks(self):
        home_action = self.env.ref('retail_dashboard.action_branch_home')
        leader = new_test_user(self.env, login='rc_tasks_leader_home',
                                groups='base.group_user,ar_hr.group_team_leader')
        self.hr_user.action_id = False
        self.Board._retail_set_branch_home()
        self.assertEqual(leader.action_id.id, home_action.id)
        self.assertEqual(self.hr_user.action_id.id, home_action.id)
        chosen = self.env.ref('base.action_res_users')
        self.hr_user.write({'action_id': chosen.id})
        self.Board._retail_set_branch_home()
        self.assertEqual(self.hr_user.action_id.id, chosen.id, "a home somebody chose is left alone")
        home = self.Board.with_user(self.hr_user).fetch_home()
        self.assertEqual(home['title'], "My Tasks")
        self.assertTrue(home['tiles'], "HR has buttons to press")

    def test_todays_attendance_opens_today_only_by_status(self):
        """It opened the scanned-in days with the month bar on: the whole month, and nobody who
        had not come."""
        leader = new_test_user(self.env, login='rc_tasks_leader_home_today',
                                groups='base.group_user,ar_hr.group_team_leader')
        tiles = {tile['key']: tile for tile in self.Board.with_user(leader).fetch_home()['tiles']}
        self.assertEqual(tiles['today']['xmlid'], 'ar_attendance.action_attendance_today')
        # Run as the button runs it: a server action with no groups demands write access on its
        # model, and a team leader only reads this board -- it opened on an access error.
        action = self.env.ref(tiles['today']['xmlid']).with_user(leader).run()
        today = self.env['retail.attendance.today']._retail_today()
        self.assertEqual(action['domain'], [('date', '=', str(today))])
        self.assertEqual(action['context'], {'search_default_by_status': 1})

    def test_the_phone_notification_has_a_title_one_line_per_task_and_opens_the_tasks(self):
        """the HTML turned into text ran the list onto one line, printed the
        counts as *3* and the button's words, and a tap opened Discuss."""
        captured = []
        with self._patched(), patch.object(
                type(self.Board), '_retail_chat',
                lambda board, user, body, push=None: captured.append(push)):
            self.Board._cron_retail_task_reminder(force=True)
        # This cron also pushes the morning greeting, which carries no badge. Taking the
        # first push found the greeting on a database with other users in it; the task
        # notification is the one with a count behind it.
        push = next(p for p in captured if p and p.get('badge'))

        self.assertIn('5', push['title'])
        self.assertEqual(push['body'].splitlines(), ["• First: 3", "• Second: 2"])
        self.assertNotIn('*', push['body'])
        self.assertTrue(push['action'].startswith('retail_dashboard.'))
        self.assertEqual(push['badge'], 5)

    def test_odoo_builds_the_push_from_it(self):
        user = new_test_user(self.env, login='rc_tasks_push', groups='base.group_user')
        push = {'title': "Retail Chain · 5 waiting", 'body': "• First: 3",
                'action': 'retail_dashboard.action_branch_home', 'badge': 5}
        Channel = self.env['discuss.channel'].with_context(retail_push=push)
        chat = Channel._get_or_create_chat([user.partner_id.id], pin=False)
        message = chat.message_post(body="<p>x</p>", message_type='comment',
                                    subtype_xmlid='mail.mt_comment')

        payload = chat._notify_by_web_push_prepare_payload(message)

        self.assertEqual(payload['title'], push['title'])
        self.assertEqual(payload['options']['body'], "• First: 3")
        self.assertEqual(payload['options']['data']['model'],
                         'action-retail_dashboard.action_branch_home')
        self.assertEqual(payload['options']['data']['retail_badge'], 5)
