"""The leave of somebody whose requests go to HR: no leave manager, every HR
officer has it in My Tasks at the first step, and any of them can decide it."""
from datetime import date, timedelta

from odoo.tests import new_test_user, tagged

from .common import RetailLeaveCase


@tagged('post_install', '-at_install')
class TestLeaveRequestsToHr(RetailLeaveCase):

    def setUp(self):
        super().setUp()
        self.office = self._department("Leave HR Head Office")
        self.boss = self._employee("Leave HR Boss", department_id=self.office.id)
        self.boss_user = new_test_user(self.env, login='rc_lhr_boss', groups='base.group_user')
        self.boss.user_id = self.boss_user

        self.asker = self._employee("Leave HR Quality", department_id=self.office.id,
                                    parent_id=self.boss.id, retail_requests_to_hr=True,
                                    hire_date=date.today() - timedelta(days=800))
        self.asker_user = new_test_user(self.env, login='rc_lhr_asker', groups='base.group_user')
        self.asker.user_id = self.asker_user

        self.hr_user = new_test_user(self.env, login='rc_lhr_hr', groups='hr.group_hr_user')
        self.annual = self.env.ref('ar_leave.leave_type_annual')
        # A weekday well ahead, so the request is neither in the past nor on a rest day.
        start = date.today() + timedelta(days=14)
        self.start = start + timedelta(days=(0 - start.weekday()) % 7)

    def _ask(self):
        return self.env['hr.leave'].with_user(self.asker_user).create({
            'employee_id': self.asker.id, 'holiday_status_id': self.annual.id,
            'request_date_from': self.start, 'request_date_to': self.start})

    def _tasks(self, user):
        """This test's requests on the user's leave tasks: HR's task holds every request still
        waiting, and a copy of production has real ones too."""
        tasks = self.env['retail.task.board'].with_user(user)._retail_tasks()
        mine = [('employee_id', 'in', (self.asker | self.boss).ids)]
        return {task['key']: self.env['hr.leave'].with_user(user).search_count(
            task['domain'] + mine) for task in tasks if task and task['model'] == 'hr.leave'}

    def test_the_flag_leaves_no_leave_manager(self):
        self.assertFalse(self.asker.leave_manager_id)

        self.asker.retail_requests_to_hr = False

        self.assertEqual(self.asker.leave_manager_id, self.boss_user)

    def test_a_plain_user_asks_and_an_hr_officer_approves(self):
        leave = self._ask()
        self.assertEqual(leave.state, 'confirm')

        self.assertEqual(self._tasks(self.hr_user).get('leave_hr'), 1)
        self.assertFalse(self._tasks(self.boss_user).get('leave_manager'))
        self.assertIn(self.hr_user, leave.activity_ids.user_id)
        self.assertNotIn(self.boss_user, leave.activity_ids.user_id)

        as_hr = leave.with_user(self.hr_user)
        self.assertTrue(as_hr.can_validate)
        as_hr.action_approve()

        self.assertEqual(leave.state, 'validate')
        self.assertFalse(self._tasks(self.hr_user).get('leave_hr'))

    def test_an_hr_officer_refuses_it(self):
        leave = self._ask()

        leave.with_user(self.hr_user).action_refuse()

        self.assertEqual(leave.state, 'refuse')

    def test_the_person_cannot_approve_his_own(self):
        leave = self._ask()
        self.assertFalse(leave.with_user(self.asker_user).can_validate)
