"""HR's home: today's attendance, the next interviews and a search for any
employee on My Tasks -- for HR, and none of it for a team leader (rule 10)."""
import ast
from datetime import datetime, time, timedelta
from zoneinfo import ZoneInfo

from lxml import etree

from odoo.tests import TransactionCase, new_test_user, tagged

from odoo.addons.retail_dashboard.models.retail_home import HOME_TILES

CAIRO = ZoneInfo('Africa/Cairo')


@tagged('post_install', '-at_install')
class TestHrHome(TransactionCase):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.hr_user = new_test_user(
            cls.env, login='rc_home_hr',
            groups='base.group_user,hr.group_hr_user,hr_recruitment.group_hr_recruitment_user')
        cls.leader = new_test_user(cls.env, login='rc_home_leader',
                                    groups='base.group_user,ar_hr.group_team_leader')
        cls.branch = cls.env['hr.department'].create({
            'name': "Home Branch", 'parent_id': cls.env.ref('ar_hr.branches_department').id})
        cls.person = cls.env['hr.employee'].create({
            'name': "Homesearch Person", 'department_id': cls.branch.id,
            'identification_id': '29901010112345', 'mobile_phone': '01099887766'})
        cls.job = cls.env['hr.job'].create({'name': "Home Cashier"})

    def _home(self, user):
        return self.env['retail.task.board'].with_user(user).fetch_home()

    def _cairo(self, days, hour):
        today = self.env['retail.dashboard']._retail_today()
        moment = datetime.combine(today + timedelta(days=days), time(hour), tzinfo=CAIRO)
        return moment.astimezone(ZoneInfo('UTC')).replace(tzinfo=None)

    def test_hr_gets_today_the_interviews_and_its_own_buttons(self):
        home = self._home(self.hr_user)
        self.assertEqual([f['key'] for f in home['hr']['today']],
                         ['present', 'late', 'not_arrived', 'absent', 'pending'])
        for figure in home['hr']['today']:
            self.assertEqual(figure['action']['res_model'], 'retail.attendance.today')
            # Every person on the first screen: grouped, the list opened on folded branches.
            self.assertFalse(figure['action']['context'].get('group_by'), figure['key'])
        keys = [tile['key'] for tile in home['tiles']]
        self.assertEqual(keys[:3], ['employees', 'interviews', 'month_close'])

    def test_every_buttons_number_comes_from_a_task_that_exists(self):
        """Review, Shifts asked for a task no module makes, and never had a number."""
        guides = self.env['retail.task.board']._retail_task_guides()
        for key, _label, _icon, _action, task in HOME_TILES:
            if task:
                self.assertIn(task, guides, key)

    def test_the_figures_are_the_boards_own(self):
        figure = {f['key']: f['value'] for f in self._home(self.hr_user)['hr']['today']}
        board = self.env['retail.dashboard'].with_user(self.hr_user)._today_rate([])
        for key in ('present', 'late', 'not_arrived', 'absent', 'pending'):
            self.assertEqual(figure[key], board[key]['value'], key)

    def test_each_tile_opens_its_own_rows_through_the_lists_filter(self):
        """The tile opens today's list with its filter on: the rows on screen are its number."""
        Today = self.env['retail.attendance.today'].with_user(self.hr_user)
        search = self.env.ref('ar_attendance.view_attendance_today_search')
        for tile in self._home(self.hr_user)['hr']['today']:
            action = tile['action']
            name = next(key[len('search_default_'):] for key in action['context']
                        if key.startswith('search_default_'))
            self.assertIn(name, action['context']['retail_quick_filters'])
            node = etree.fromstring(search.arch).xpath('//filter[@name="%s"]' % name)
            self.assertTrue(node, name)
            domain = action['domain'] + ast.literal_eval(node[0].get('domain'))
            self.assertEqual(Today.search_count(domain), tile['value'], tile['key'])

    def test_today_and_tomorrow_interviews_in_cairo_time_and_nothing_later(self):
        Applicant = self.env['hr.applicant']
        tomorrow = Applicant.create({'partner_name': "Tomorrow Candidate", 'job_id': self.job.id,
                                     'retail_interview_at': self._cairo(1, 11)})
        Applicant.create({'partner_name': "Later Candidate", 'job_id': self.job.id,
                          'retail_interview_at': self._cairo(3, 11)})
        rows = self._home(self.hr_user)['hr']['interviews']
        mine = [row for row in rows if row['id'] == tomorrow.id]
        self.assertEqual(len(mine), 1)
        self.assertEqual((mine[0]['hour'], mine[0]['day'], mine[0]['job']),
                         ('11:00', "Tomorrow", "Home Cashier"))
        self.assertNotIn("Later Candidate", [row['name'] for row in rows])

    def test_hr_finds_anybody_by_name_code_national_id_or_phone(self):
        Board = self.env['retail.task.board'].with_user(self.hr_user)
        for term in ("Homesearch", self.person.employee_code, '2990101011', '01099887766'):
            found = Board.retail_home_find(term)
            self.assertIn(self.person.id, [row['id'] for row in found], term)
        self.assertEqual(Board.retail_home_find("H"), [], "one letter searches nothing")

    def test_a_team_leader_keeps_his_home_and_finds_nobody(self):
        home = self._home(self.leader)
        self.assertNotIn('hr', home)
        self.assertNotIn('employees', [tile['key'] for tile in home['tiles']])
        self.assertEqual(self.env['retail.task.board'].with_user(self.leader)
                         .retail_home_find("Homesearch"), [])
