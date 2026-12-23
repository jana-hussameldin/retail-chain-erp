"""The reminder's rhythm: a morning greeting with an encouraging
word once a day from 09:30, a new approval at once and never repeated, and for the owner and the
CCO the greeting alone -- nothing else from Retail Chain.

The clock is pinned in the company's own timezone, read the way the reminder reads it.
"""
from datetime import date, datetime, time, timezone
from unittest.mock import patch

from freezegun import freeze_time
from markupsafe import Markup

from odoo.tests import TransactionCase, new_test_user, tagged

DAY = date(2026, 10, 5)


@tagged('post_install', '-at_install')
class TestReminderCadence(TransactionCase):

    def setUp(self):
        super().setUp()
        self.Board = self.env['retail.task.board']
        # Somebody something can wait on: My Tasks and its reminders are for a role, not for whoever
        # only asks. English named: a user without a language is written to in Arabic wherever Arabic is
        # installed.
        self.worker = new_test_user(self.env, login='rc_cadence_worker', lang='en_US',
                                    groups='base.group_user,ar_hr.group_team_leader')
        self.watcher = new_test_user(
            self.env, login='rc_cadence_watcher', lang='en_US',
            groups='base.group_user,ar_hr.group_ceo,retail_dashboard.group_watch_only')
        self.tasks = []
        self.sent = []

    def _task(self, key, count):
        return {'key': key, 'label': key.title(), 'count': count, 'icon': 'fa-a',
                'tone': 'warning', 'sequence': 10, 'model': 'res.partner',
                'domain': [('id', '=', 0)], 'action': None, 'context': None}

    def _run(self, day, hour, minute=0):
        """One pass of the cron at that local time; what the two test users were sent."""
        tz = self.env['ar.daily.attendance']._local_timezone()
        moment = datetime.combine(day, time(hour, minute), tzinfo=tz).astimezone(timezone.utc)
        Board = type(self.Board)
        self.sent = []
        with freeze_time(moment.replace(tzinfo=None)), \
                patch.object(Board, '_retail_tasks',
                             lambda board: [self._task(*task) for task in self.tasks]
                             if board.env.user == self.worker else []), \
\
                patch.object(Board, '_retail_chat',
                             lambda board, user, body, push=None: self.sent.append((user, body, push))):
            self.Board._cron_retail_task_reminder()
        return {user: (str(body), push) for user, body, push in self.sent
                if user in (self.worker, self.watcher)}

    # ------------------------------------------------------------------ the greeting

    def test_the_greeting_comes_once_a_day_and_changes_every_day(self):
        self.assertNotIn(self.worker, self._run(DAY, 9, 20), "not before 09:30")
        first = self._run(DAY, 9, 35)
        again = self._run(DAY, 9, 45)
        next_day = self._run(date(2026, 10, 6), 9, 35)

        self.assertIn(self.worker, first)
        self.assertIn(self.worker.name.split()[0], first[self.worker][0])
        self.assertNotIn(self.worker, again, "greeted once a day, not every ten minutes")
        self.assertNotEqual(first[self.worker][0], next_day[self.worker][0])

    def test_nothing_before_eight_or_at_night(self):
        self.tasks = [('approvals', 3)]
        self.assertFalse(self._run(DAY, 7, 50))
        self.assertFalse(self._run(DAY, 22, 30))

    # ------------------------------------------------------------------ new approvals and the half hour

    def test_a_new_approval_is_told_on_the_next_run_and_nothing_is_repeated(self):
        self.tasks = [('approvals', 3)]
        greeting = self._run(DAY, 9, 35)
        self.assertIn('Waiting for you today', greeting[self.worker][0])

        self.assertFalse(self._run(DAY, 9, 45), "nothing new")
        self.tasks = [('approvals', 4)]
        new = self._run(DAY, 9, 55)
        self.assertIn('Something new is waiting for your approval', new[self.worker][0])
        self.assertIn('Approvals (4)', new[self.worker][1]['body'])

        self.assertFalse(self._run(DAY, 10, 15))
        self.assertFalse(self._run(DAY, 11, 55), "what still waits is not repeated (owner, "
                                                  "2026-10-04)")

    def test_a_new_task_before_the_greeting_is_told_and_the_greeting_still_comes(self):
        self.tasks = [('approvals', 1)]
        early = self._run(DAY, 8, 15)
        self.assertIn('Something new is waiting for your approval', early[self.worker][0])
        later = self._run(DAY, 9, 35)
        self.assertIn(self.worker, later, "the morning greeting is still sent at 09:30")

    def test_a_task_raised_at_night_waits_for_the_morning(self):
        self.tasks = [('approvals', 1)]
        self._run(DAY, 21, 0)
        self.tasks = [('approvals', 2)]
        self.assertFalse(self._run(DAY, 23, 0))

    # ------------------------------------------------------------------ watch only

    def test_the_watch_only_get_the_greeting_and_nothing_else(self):
        self.assertNotIn(self.watcher, self._run(DAY, 9, 0))
        sent = self._run(DAY, 9, 35)

        body, push = sent[self.watcher]
        # The whole body, not a word it must not contain: the encouraging line is picked from
        # eleven by the day and the user id, and one of the eleven says "market" itself -- so a
        # sentinel word passed or failed on whichever line that run happened to land on.
        env = self.env(context={'lang': self.watcher.lang})
        when = datetime.combine(DAY, time(9, 35))
        # Markup, as the reminder composes it: several of the lines carry an apostrophe, and
        # plain formatting would compare against an unescaped copy of them.
        board = self.env.ref('retail_dashboard.action_retail_dashboard')
        expected = Markup('<p>%s</p><p>%s</p><p><a href="/odoo/action-%s">%s</a></p>') % (
            self.Board._retail_greeting(self.watcher, env, when),
            self.Board._retail_follow_line(self.watcher, env, when),
            board.id, 'Open the board',
        )
        self.assertEqual(body, expected,
                         "the greeting and a word to follow the day, and nothing else")
        # They have no tasks: nothing in it reads as one.
        for word in ('task', 'waiting', 'approval', 'counting on you'):
            self.assertNotIn(word, str(body).lower())
        self.assertEqual(push['title'], 'Good morning from Retail Chain ☀️')
        for hour in (10, 12, 15, 20):
            self.assertNotIn(self.watcher, self._run(DAY, hour, 5), "once a day, nothing more")

    def test_my_tasks_is_for_whoever_something_waits_on(self):
        """never the owner or the CCO, even holding a role, and never
        somebody who only asks for a permission, a leave or an errand."""
        menu = self.env.ref('retail_dashboard.menu_branch_home')
        Menu = self.env['ir.ui.menu']

        asker = new_test_user(self.env, login='rc_cadence_asker', groups='base.group_user')
        self.assertNotIn(menu.id, Menu.with_user(self.watcher)._visible_menu_ids())
        self.assertNotIn(menu.id, Menu.with_user(asker)._visible_menu_ids())
        self.assertEqual(self.env['retail.task.board'].with_user(asker).fetch_tasks(), [])
        self.watcher.group_ids |= self.env.ref('ar_hr.group_team_leader')
        self.assertNotIn(menu.id, Menu.with_user(self.watcher)._visible_menu_ids())
        self.assertEqual(self.env['retail.task.board'].with_user(self.watcher).fetch_tasks(), [])
        asker.group_ids |= self.env.ref('hr.group_hr_user')
        self.assertIn(menu.id, Menu.with_user(asker)._visible_menu_ids())

    def test_the_owner_and_the_cco_are_found_by_name_once_and_never_removed(self):
        Employee = self.env['hr.employee']
        owner = new_test_user(self.env, login='rc_cadence_owner', groups='base.group_user')
        Employee.create({'name': "مالك  المتابعة", 'user_id': owner.id})
        twin_a = Employee.create({'name': "توأم تجريبي"})
        twin_b = Employee.create({'name': "توام تجريبى"})
        twin_a.user_id = new_test_user(self.env, login='rc_cadence_twin_a', groups='base.group_user')
        twin_b.user_id = new_test_user(self.env, login='rc_cadence_twin_b', groups='base.group_user')
        group = self.env.ref('retail_dashboard.group_watch_only')

        with patch.object(type(self.Board), 'WATCH_ONLY_NAMES', ("مالك المتابعه", "توأم تجريبي")):
            self.Board._retail_assign_watch_only()
            self.assertIn(group, owner.group_ids)
            self.assertEqual(owner.action_id.id,
                             self.env.ref('retail_dashboard.action_retail_dashboard').id)
            self.assertNotIn(group, (twin_a.user_id | twin_b.user_id).group_ids,
                             "two people under one name are not guessed between")
            owner.group_ids -= group
            self.Board._retail_assign_watch_only()
        self.assertNotIn(group, owner.group_ids, "taking somebody out is not undone")
