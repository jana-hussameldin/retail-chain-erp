"""The branches late with their roster, and the button that asks HR for it.

The week begins on Saturday 10 October 2026; its deadline is 24 hours earlier. The branch here
has this week's whole roster and nothing for next week, so it is late only once the deadline has
passed. The moments are built in the roster's own
timezone, so the test does not depend on what the machine's tz database says about Cairo's
summer time.
"""
from datetime import date, datetime, time, timedelta, timezone
from unittest.mock import patch

from freezegun import freeze_time

from odoo.exceptions import AccessError, UserError
from odoo.tests import new_test_user, tagged

from odoo.addons.ar_attendance.tests.common import RetailAttendanceCase

WEEK = date(2026, 10, 10)


@tagged('post_install', '-at_install')
class TestRosterNotice(RetailAttendanceCase):

    def setUp(self):
        super().setUp()
        self.Dashboard = self.env['retail.dashboard']
        location = self.env['hr.work.location'].create(
            {'name': "Notice Branch", 'address_id': self.env.company.partner_id.id})
        self.branch = self._department("Notice Branch", work_location_id=location.id,
                                       parent_id=self.env.ref('ar_hr.branches_department').id)
        self.branch.manager_id = self._employee("Notice Manager", department_id=self.branch.id)
        # English named: a user without a language is written to in Arabic wherever Arabic is installed.
        self.officer = new_test_user(self.env, login='rc_notice_officer', lang='en_US',
                                     groups='base.group_user,hr.group_hr_user')
        # The one officer told, whoever else the database holds.
        self.patch(type(self.env['retail.task.board']), '_retail_hr_deciders',
                   lambda board, about=None: self.officer)
        self.leader = new_test_user(self.env, login='rc_notice_leader',
                                    groups='base.group_user,ar_hr.group_team_leader')
        worker = self._employee("Notice Worker", department_id=self.branch.id)
        # Every day of this week for both of them: one day entered is not a roster entered.
        self.env['retail.shift.roster'].create([
            {'employee_id': person.id, 'date': WEEK - timedelta(days=days), 'is_rest': True}
            for person in (worker, self.branch.manager_id) for days in range(1, 8)])
        self.operations = new_test_user(
            self.env, login='rc_notice_ops',
            groups='base.group_user,ar_hr.group_operations_manager')

    def _before_the_week(self, hours, minutes=0):
        tz = self.env['hr.department']._retail_roster_timezone()
        moment = datetime.combine(WEEK, time.min, tzinfo=tz) - timedelta(hours=hours,
                                                                         minutes=minutes)
        return freeze_time(moment.astimezone(timezone.utc).replace(tzinfo=None))

    def _row(self, user=None):
        rows = (self.Dashboard.with_user(user) if user else self.Dashboard)._late_rosters()
        return next((row for row in rows if row['id'] == self.branch.id), None)

    def _press(self, user):
        return self.Dashboard.with_user(user).action_retail_notify_roster(self.branch.id)

    def _messages(self, author):
        return self.env['mail.message'].search([
            ('model', '=', 'discuss.channel'), ('author_id', '=', author.partner_id.id),
            ('body', 'ilike', self.branch.name)])

    # ------------------------------------------------------------------ the list

    def test_listed_once_the_deadline_has_passed_not_before(self):
        with self._before_the_week(25):
            self.assertIsNone(self._row(), "an hour before the deadline is not late yet")
        with self._before_the_week(23):
            row = self._row()
        self.assertEqual(row['week'], '2026-10-10')
        self.assertTrue(row['locked'])

    def test_past_the_deadline_it_says_hr_enters_it(self):
        with self._before_the_week(10):
            row = self._row()
        self.assertTrue(row['locked'])

    def test_a_week_that_began_without_a_roster_is_listed_too(self):
        self.env['retail.shift.roster'].search(
            [('department_id', '=', self.branch.id)]).unlink()
        with self._before_the_week(100):
            row = self._row()
        self.assertEqual(row['week'], '2026-10-03')
        self.assertTrue(row['locked'])

    # ------------------------------------------------------------------ who may press

    def test_senior_management_reminds_from_the_board_with_no_task(self):
        """the owner and the CCO ask HR; My Tasks stays empty."""
        viewer = new_test_user(self.env, login='rc_notice_viewer',
                               groups='base.group_user,retail_dashboard.group_watch_only')
        with self._before_the_week(23):
            self.assertTrue(self._row(viewer))
            self._press(viewer)
            tasks = self.env['retail.task.board'].with_user(viewer)._retail_tasks()
        self.assertEqual(len(self._messages(viewer)), 1)
        self.assertFalse([t for t in tasks if t and t['key'] == 'roster_late'])

    def test_management_operations_and_hr_see_it_and_hr_who_enters_it_does_not_press(self):
        ceo = new_test_user(self.env, login='rc_notice_ceo', groups='base.group_user,ar_hr.group_ceo')
        with self._before_the_week(23):
            for user in (self.officer, ceo, self.operations):
                with self.subTest(user=user.login):
                    self.assertTrue(self._row(user))
            self.assertTrue(self._row(ceo)['asks'])
            self.assertFalse(self._row(self.officer)['asks'])
            self.assertIsNone(self.Dashboard.with_user(self.leader)._late_rosters())
            for user in (self.leader, self.officer):
                with self.subTest(user=user.login), self.assertRaises(AccessError):
                    self._press(user)

    # ------------------------------------------------------------------ what it sends

    def test_hr_gets_it_from_the_person_who_pressed_with_a_push(self):
        ICP = self.env['ir.config_parameter'].sudo()
        ICP.set_param('mail.web_push_vapid_private_key', 'test-private')
        ICP.set_param('mail.web_push_vapid_public_key', 'test-public')
        self.env['mail.push.device'].sudo().create({
            'partner_id': self.officer.partner_id.id,
            'endpoint': 'https://push.invalid/rc-roster-notice', 'keys': '{}'})
        pushed = []
        Channel = type(self.env['discuss.channel'])
        with self._before_the_week(23), patch.object(
                Channel, '_web_push_send_notification',
                lambda channel, devices, private_key, public_key, payload_by_lang=None,
                payload=None: pushed.append(payload)):
            rows = self._press(self.operations)

        message = self._messages(self.operations)
        self.assertEqual(len(message), 1)
        self.assertEqual(message.author_id, self.operations.partner_id)
        self.assertIn(self.officer.partner_id,
                      self.env['discuss.channel'].browse(message.res_id).channel_member_ids.partner_id)
        self.assertIn('deadline has passed', message.body)
        self.assertEqual(len(pushed), 1)
        self.assertIn(self.branch.name, pushed[0]['title'])
        self.assertIn('deadline has passed', pushed[0]['options']['body'])

        notice = self.env['retail.roster.notice'].search(
            [('department_id', '=', self.branch.id)])
        self.assertEqual((notice.user_id, notice.week_start, notice.recipient_ids),
                         (self.operations, WEEK, self.officer))
        row = next(row for row in rows if row['id'] == self.branch.id)
        self.assertIn(self.operations.name, row['last']['line'])
        self.assertEqual(self.env['retail.roster.notice'].search_count(row['last']['domain']), 1)

    def test_not_again_for_the_same_week_within_the_hour(self):
        with self._before_the_week(23):
            self._press(self.operations)
            self.assertFalse(self._row(self.operations)['can_notify'])
        with self._before_the_week(22, 30):
            with self.assertRaises(UserError):
                self._press(self.operations)
        with self._before_the_week(21, 59):
            self._press(self.operations)
        self.assertEqual(len(self._messages(self.operations)), 2)

    def test_two_presses_at_once_queue_on_the_branch_before_the_hour_check(self):
        """Review, two people pressing in the same second both passed the hour check
        before either saved its notice, and the branch got the message twice. The press now
        writes the branch row first, so the second waits for the first and is retried after it
        (a concurrent update under repeatable read), and then finds its notice."""
        Cursor = type(self.env.cr)
        original = Cursor.execute
        queries = []

        def execute(cr, query, params=None, log_exceptions=True):
            queries.append(str(getattr(query, 'code', query)))
            return original(cr, query, params, log_exceptions)

        with self._before_the_week(23), patch.object(Cursor, 'execute', execute):
            self._press(self.operations)

        lock = next((index for index, query in enumerate(queries)
                     if query.lstrip().upper().startswith('UPDATE "HR_DEPARTMENT"')
                     or query.lstrip().upper().startswith('UPDATE HR_DEPARTMENT')), None)
        check = next(index for index, query in enumerate(queries)
                     if 'retail_roster_notice' in query and 'SELECT' in query.upper())
        self.assertIsNotNone(lock, "the branch row is not taken before the hour check")
        self.assertLess(lock, check)

    def test_with_no_hr_login_it_says_so(self):
        self.officer = self.env['res.users']
        with self._before_the_week(23), self.assertRaises(UserError):
            self._press(self.operations)
        self.assertFalse(self.env['retail.roster.notice'].search(
            [('department_id', '=', self.branch.id)]))

    def test_clicking_a_late_branch_lists_the_people_without_a_week(self):
        """the count opens the people behind it."""
        with self._before_the_week(23):
            action = self.branch.with_user(self.operations).action_retail_roster_missing_people()
        people = self.env['hr.employee'].search(action['domain'])
        self.assertEqual(set(people.mapped('name')), {"Notice Worker", "Notice Manager"})
        self.assertEqual(action['res_model'], 'hr.employee')

    def test_the_people_list_is_for_those_who_chase_the_branches(self):
        with self._before_the_week(23):
            with self.assertRaises(AccessError):
                self.branch.with_user(self.leader).action_retail_roster_missing_people()
            self.assertEqual(self.branch.with_user(self.leader).retail_roster_missing_count, 0)
            self.assertEqual(
                self.branch.with_user(self.operations).retail_roster_missing_count, 2)

    def test_the_people_list_says_who_is_still_with_us(self):
        worker = self.env['hr.employee'].search([('name', '=', "Notice Worker")])
        self.assertEqual(worker.retail_employment_status, 'working')
        worker.departure_date = date(2099, 1, 1)
        worker.invalidate_recordset(['retail_employment_status'])
        self.assertEqual(worker.retail_employment_status, 'leaving')
        worker.departure_date = date(2020, 1, 1)
        worker.invalidate_recordset(['retail_employment_status'])
        self.assertEqual(worker.retail_employment_status, 'left')
