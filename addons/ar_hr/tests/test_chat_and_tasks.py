"""Chat and tasks: Discuss is open to management, operations and HR; anybody else given the chat
reaches management and nobody else; a task given reaches its person."""
from odoo.exceptions import UserError
from odoo.tests import TransactionCase, new_test_user, tagged

from odoo.addons.mail.tools.discuss import Store


@tagged('post_install', '-at_install')
class TestChatAndTasks(TransactionCase):

    def setUp(self):
        super().setUp()
        root = self.env.ref('ar_hr.branches_department')
        Department = self.env['hr.department']
        Employee = self.env['hr.employee']
        self.branch_a = Department.create({'name': "Chat Branch A", 'parent_id': root.id})
        self.branch_b = Department.create({'name': "Chat Branch B", 'parent_id': root.id})
        self.manager_a = new_test_user(self.env, login='rc_chat_a',
                                       groups='base.group_user,ar_hr.group_chat')
        self.manager_b = new_test_user(self.env, login='rc_chat_b',
                                       groups='base.group_user,ar_hr.group_chat')
        self.branch_a.manager_id = Employee.create({'name': "Chat Manager A",
                                                    'user_id': self.manager_a.id,
                                                    'department_id': self.branch_a.id})
        self.branch_b.manager_id = Employee.create({'name': "Chat Manager B",
                                                    'user_id': self.manager_b.id,
                                                    'department_id': self.branch_b.id})
        self.gm = new_test_user(self.env, login='rc_chat_gm',
                                groups='base.group_user,ar_hr.group_ceo,ar_hr.group_chat')
        self.hr = new_test_user(self.env, login='rc_chat_hr', groups='base.group_user,hr.group_hr_user')
        self.Channel = self.env['discuss.channel']

    def _chat(self, user, other):
        return self.Channel.with_user(user)._get_or_create_chat([other.partner_id.id])

    def test_one_outside_management_reaches_management_and_nobody_else(self):
        self.assertTrue(self._chat(self.manager_a, self.gm))
        with self.assertRaises(UserError):
            self._chat(self.manager_a, self.manager_b)
        with self.assertRaises(UserError):
            self.Channel.with_user(self.manager_a)._create_group(
                [self.gm.partner_id.id, self.manager_b.partner_id.id])

    def test_one_outside_management_finds_only_management_in_the_search(self):
        Partner = self.env['res.partner'].with_user(self.manager_a)
        found = Partner._search_for_channel_invite(Store(), "rc_chat")
        self.assertIn(self.gm.partner_id.id, found['partner_ids'])
        self.assertNotIn(self.manager_b.partner_id.id, found['partner_ids'])
        found = self.env['res.partner'].with_user(self.gm)._search_for_channel_invite(
            Store(), "rc_chat")
        self.assertIn(self.manager_b.partner_id.id, found['partner_ids'])

    def test_management_reaches_anyone(self):
        self.assertTrue(self._chat(self.gm, self.manager_b))
        self.assertTrue(self._chat(self.gm, self.hr))

    def test_somebody_outside_the_chat_cannot_start_one(self):
        outsider = new_test_user(self.env, login='rc_chat_outsider', groups='base.group_user')
        with self.assertRaises(UserError):
            self._chat(outsider, self.gm)

    def test_hr_is_in_the_chat_and_reaches_anyone(self):
        # HR deals with every branch, so it is in the chat. The group comes with HR's own, and an
        # account that had HR before is given it on upgrade.
        self.assertIn(self.env.ref('ar_hr.group_chat'), self.hr.all_group_ids)
        self.assertTrue(self._chat(self.hr, self.gm))
        self.assertTrue(self._chat(self.hr, self.manager_b))
        self.hr.write({'group_ids': [(3, self.env.ref('ar_hr.group_chat').id)]})
        self.env['res.users']._retail_open_chat_to_hr()
        self.assertIn(self.env.ref('ar_hr.group_chat'), self.hr.all_group_ids)

    def test_the_operations_manager_is_appointed_once_he_has_a_login(self):
        # Nothing put Wael in his group before.
        Param = self.env['ir.config_parameter'].sudo()
        Param.set_param('ar_hr.operations_manager_assigned', '')
        # The real database already carries Wael with a login, and a staging deploy runs these
        # tests on a copy of it: he would be appointed before this test made its own Wael, and
        # the marker would already be set by the time the first assertion reads it. Detached
        # inside the test's own transaction, so nothing outside it changes.
        Users = self.env['res.users']
        key = Users._retail_name_key
        self.env['hr.employee'].sudo().search([('user_id', '!=', False)]).filtered(
            lambda e: key(e.name) == key(Users.OPERATIONS_MANAGER_NAME)).user_id = False
        employee = self.env['hr.employee'].create({'name': "وائل منير"})
        self.env['res.users']._retail_assign_operations_manager()
        self.assertFalse(Param.get_param('ar_hr.operations_manager_assigned'),
                         "no login yet, so the next upgrade tries again")
        employee.user_id = new_test_user(self.env, login='rc_ops_wael', groups='base.group_user')
        self.env['res.users']._retail_assign_operations_manager()
        self.assertIn(self.env.ref('ar_hr.group_operations_manager'),
                      employee.user_id.group_ids)
        self.assertIn(self.env.ref('ar_hr.group_chat'), employee.user_id.group_ids)
        self.assertTrue(Param.get_param('ar_hr.operations_manager_assigned'))

    def test_only_management_opens_a_channel(self):
        with self.assertRaises(UserError):
            self.Channel.with_user(self.manager_a)._create_channel("Branches", False)
        self.assertTrue(self.Channel.with_user(self.gm)._create_channel("Management", False))

    def test_the_reminder_bot_still_reaches_everybody(self):
        self.env['retail.task.board']._retail_chat(self.hr, "Good morning")

    def test_a_task_reaches_its_person_and_follows_the_chat_rule(self):
        Task = self.env['retail.assigned.task']
        task = Task.with_user(self.gm).create({'name': "Count the freezer stock",
                                               'user_id': self.manager_a.id})
        self.assertIn(self.manager_a.partner_id, task.message_partner_ids)
        board = self.env['retail.task.board'].with_user(self.manager_a)
        mine = [t for t in board._retail_tasks() if t and t['key'] == 'assigned_tasks']
        self.assertEqual(mine[0]['count'], 1)
        self.assertFalse(Task.with_user(self.manager_b).search([('id', '=', task.id)]),
                         "another branch does not see it")

        task.with_user(self.manager_a).action_done()
        self.assertEqual(task.state, 'done')

        with self.assertRaises(UserError):
            Task.with_user(self.manager_a).create({'name': "Not yours",
                                                   'user_id': self.manager_b.id})

    def test_the_person_given_a_task_cannot_rewrite_or_cancel_it(self):
        """Review, the assignee rewrote who gave it, its name, and cancelled it."""
        task = self.env['retail.assigned.task'].with_user(self.gm).create(
            {'name': "Count the freezer stock", 'user_id': self.manager_a.id,
             'assigned_by_id': self.hr.id})
        self.assertEqual(task.assigned_by_id, self.gm, "the giver sent in is ignored")
        mine = task.with_user(self.manager_a)
        for values in ({'assigned_by_id': self.manager_a.id}, {'state': 'cancelled'},
                       {'name': "Nothing to do"}):
            with self.subTest(values=values), self.assertRaises(UserError):
                mine.write(values)
        with self.assertRaises(UserError):
            mine.action_cancel()
        mine.action_done()
        self.assertEqual(task.state, 'done')

    def test_only_management_and_hr_give_tasks(self):
        """anybody else receives tasks and gives none."""
        own = new_test_user(self.env, login='rc_chat_a_staff', groups='base.group_user')
        self.env['hr.employee'].create({'name': "Chat Staff A", 'user_id': own.id,
                                        'department_id': self.branch_a.id})
        with self.assertRaises(UserError):
            self.env['retail.assigned.task'].with_user(self.manager_a).create(
                {'name': "Clean the shelves", 'user_id': own.id})
        self.assertTrue(self.env['retail.assigned.task'].with_user(self.hr).create(
            {'name': "Send the roster", 'user_id': self.manager_a.id}))

    def test_discuss_opens_to_the_chat_group_alone(self):
        self.env['ir.config_parameter'].sudo().set_param('ar_hr.chat_opened', '')
        self.env['res.users']._retail_open_chat()
        menu = self.env.ref('mail.menu_root_discuss')
        self.assertTrue(menu.active)
        self.assertEqual(menu.group_ids, self.env.ref('ar_hr.group_chat'))
        general = self.env.ref('mail.channel_all_employees')
        self.assertFalse(general.with_context(active_test=False).active)

    def test_the_gm_gets_the_gm_group_once_he_has_a_login(self):
        Users = type(self.env['res.users'])
        employee = self.env['hr.employee'].create({'name': "مدير عام تجريبي"})
        Param = self.env['ir.config_parameter'].sudo()
        Param.set_param('ar_hr.general_manager_assigned', '')
        from unittest.mock import patch
        with patch.object(Users, 'GENERAL_MANAGER_NAME', "مدير عام تجريبى"):
            self.env['res.users']._retail_assign_general_manager()
            self.assertFalse(Param.get_param('ar_hr.general_manager_assigned'),
                             "no login yet: tried again on the next upgrade")
            employee.user_id = new_test_user(self.env, login='rc_chat_new_gm',
                                             groups='base.group_user')
            self.env['res.users']._retail_assign_general_manager()
        self.assertIn(self.env.ref('ar_hr.group_ceo'), employee.user_id.group_ids)
