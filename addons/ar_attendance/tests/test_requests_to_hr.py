"""Head-office staff whose requests go to HR ask for their own permissions and
errands, and any HR officer decides them. Before this a plain employee could do neither: recording
a permission is granting it, so his own was refused outright, and an errand was closed to him."""
from datetime import date, timedelta

from odoo.exceptions import AccessError, UserError
from odoo.tests import new_test_user, tagged

from .common import RetailAttendanceCase


@tagged('post_install', '-at_install')
class TestRequestsToHr(RetailAttendanceCase):

    def setUp(self):
        super().setUp()
        self.office = self._department(name="Requests Head Office")
        self.boss = self._employee(name="Requests Boss", department_id=self.office.id)
        self.boss_user = new_test_user(self.env, login='rc_req_boss', groups='base.group_user')
        self.boss.user_id = self.boss_user

        self.asker = self._employee(name="Requests Office Manager", department_id=self.office.id,
                                    parent_id=self.boss.id, retail_requests_to_hr=True)
        self.asker_user = new_test_user(self.env, login='rc_req_asker', groups='base.group_user')
        self.asker.user_id = self.asker_user

        self.it = self._employee(name="Requests IT", department_id=self.office.id,
                                 parent_id=self.boss.id)
        self.it_user = new_test_user(self.env, login='rc_req_it', groups='base.group_user')
        self.it.user_id = self.it_user

        self.hr_user = new_test_user(self.env, login='rc_req_hr', groups='hr.group_hr_user')
        self.day = date.today() + timedelta(days=3)

    def _tasks(self, user):
        tasks = self.env['retail.task.board'].with_user(user)._retail_tasks()
        return {task['key']: task['count'] for task in tasks if task}

    def _told(self, user, text):
        chats = self.env['discuss.channel'].sudo().search(
            [('channel_type', '=', 'chat'),
             ('channel_member_ids.partner_id', '=', user.partner_id.id)])
        return any(text in str(message.body) for message in chats.message_ids)

    # ------------------------------------------------------------------ who decides

    def test_the_flagged_person_has_no_single_decider(self):
        self.assertTrue(self.asker._retail_requests_go_to_hr())
        self.assertFalse(self.asker._retail_request_decider())

    def test_an_unflagged_head_office_person_still_goes_to_the_direct_manager(self):
        self.assertFalse(self.it._retail_requests_go_to_hr())
        self.assertEqual(self.it._retail_request_decider(), self.boss)

    # ------------------------------------------------------------------ permission

    def test_a_plain_user_asks_hr_for_a_permission_and_hr_approves_it(self):
        permission = self.env['retail.attendance.permission'].with_user(
            self.asker_user).with_context(retail_my_request=1).create({
                'employee_id': self.asker.id, 'date': self.day, 'kind': 'late',
                'reason': "Doctor"})

        self.assertEqual(permission.state, 'requested')
        self.assertFalse(permission.approved_by)
        self.assertEqual(self._tasks(self.hr_user).get('permission_requests'), 1)
        self.assertTrue(self._told(self.hr_user, self.asker.name))
        with self.assertRaises(UserError):
            permission.with_user(self.asker_user).action_approve_request()

        permission.with_user(self.hr_user).action_approve_request()

        self.assertEqual(permission.state, 'approved')
        self.assertEqual(permission.approved_by, self.hr_user)
        self.assertFalse(self._tasks(self.hr_user).get('permission_requests'))

    def test_the_new_form_is_his_own(self):
        defaults = self.env['retail.attendance.permission'].with_user(
            self.asker_user).with_context(retail_my_request=1).default_get(['employee_id'])
        self.assertEqual(defaults.get('employee_id'), self.asker.id)

    def test_an_unflagged_person_still_cannot_record_his_own_permission(self):
        with self.assertRaises(UserError):
            self.env['retail.attendance.permission'].with_user(self.it_user).create({
                'employee_id': self.it.id, 'date': self.day, 'kind': 'late'})

    def test_a_flagged_person_cannot_ask_for_somebody_else(self):
        with self.assertRaises(AccessError):
            self.env['retail.attendance.permission'].with_user(self.asker_user).create({
                'employee_id': self.it.id, 'date': self.day, 'kind': 'late'})

    # ------------------------------------------------------------------ official errand

    def test_a_plain_user_asks_hr_for_an_errand_and_hr_approves_it(self):
        mission = self.env['retail.attendance.mission'].with_user(self.asker_user).create({
            'employee_id': self.asker.id, 'date_from': self.day, 'date_to': self.day,
            'mission_type': 'full', 'destination': "Supplier", 'reason': "Quality visit"})

        self.assertEqual(mission.state, 'requested')
        self.assertFalse(self.env['retail.attendance.mission']._for_day(self.asker, self.day))
        self.assertEqual(self._tasks(self.hr_user).get('errand_requests'), 1)
        self.assertTrue(self._told(self.hr_user, self.asker.name))

        mission.with_user(self.hr_user).action_approve_request()

        self.assertEqual(mission.state, 'recorded')
        self.assertEqual(self.env['retail.attendance.mission']._for_day(self.asker, self.day),
                         mission)

    def test_hr_refuses_an_errand_request(self):
        mission = self.env['retail.attendance.mission'].with_user(self.asker_user).create({
            'employee_id': self.asker.id, 'date_from': self.day, 'date_to': self.day,
            'mission_type': 'full', 'destination': "Supplier", 'reason': "Quality visit"})
        with self.assertRaises(AccessError):
            mission.with_user(self.asker_user).action_cancel()

        mission.with_user(self.hr_user).action_cancel()

        self.assertEqual(mission.state, 'cancelled')

    def test_an_unflagged_person_cannot_record_an_errand(self):
        with self.assertRaises(UserError):
            self.env['retail.attendance.mission'].with_user(self.it_user).create({
                'employee_id': self.it.id, 'date_from': self.day, 'date_to': self.day,
                'mission_type': 'full', 'destination': "Anywhere", 'reason': "No"})
