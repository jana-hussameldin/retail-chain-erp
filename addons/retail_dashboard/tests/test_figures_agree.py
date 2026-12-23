"""Figures the review of found disagreeing with the rows behind them, and alerts that
reached somebody who only watches -- each counted a second way, from rows built here."""
from datetime import date, datetime, time, timedelta
from zoneinfo import ZoneInfo

from freezegun import freeze_time
from lxml import etree

from odoo.tests import TransactionCase, new_test_user, tagged
from odoo.tools.misc import file_path

TODAY = '2026-10-06'
# The financial month around TODAY: 21 Sep to 20 Oct.
MONTH_START = date(2026, 9, 21)


@tagged('post_install', '-at_install')
class TestFiguresAgree(TransactionCase):

    def setUp(self):
        super().setUp()
        self.Dashboard = self.env['retail.dashboard']
        self.Board = self.env['retail.task.board']
        self.Day = self.env['retail.attendance.day']
        self.root = self.env.ref('ar_hr.branches_department')

    def _branch(self, name):
        location = self.env['hr.work.location'].create(
            {'name': name, 'address_id': self.env.company.partner_id.id})
        return self.env['hr.department'].create(
            {'name': name, 'parent_id': self.root.id, 'work_location_id': location.id})

    def _employee(self, name, department, **values):
        return self.env['hr.employee'].create(
            {'name': name, 'department_id': department.id, **values})

    def _day(self, employee, day, **values):
        values.setdefault('late_arrival', values.get('late_minutes', 0) > 0)
        return self.Day.create({'employee_id': employee.id, 'date': day, **values})

    def _card(self, overview, key):
        return next(card for card in overview['cards'] if card['key'] == key)

    # ------------------------------------------------------------------ the comparison window

    @freeze_time(TODAY)
    def test_a_running_month_is_compared_with_as_many_days_before_it(self):
        start, end, prev_start, prev_end = self.Dashboard._period_bounds({'period': 'month'})
        self.assertEqual((start, end), (MONTH_START, date(2026, 10, 20)))
        # 16 days have passed (21 Sep to 6 Oct): the previous window is its first 16 days.
        self.assertEqual((prev_start, prev_end), (date(2026, 8, 22), date(2026, 9, 6)))

        # A finished window is still compared whole.
        start, end, prev_start, prev_end = self.Dashboard._period_bounds(
            {'period': 'previous_month'})
        self.assertEqual(prev_end, start - timedelta(days=1))
        self.assertEqual((end - start).days, (prev_end - prev_start).days)

    # Months on: the month before TODAY's began ahead of the absence rule, and is not compared at
    # all. February: absences are compared from 21 November 2026.
    @freeze_time('2027-02-05')
    def test_the_same_pace_shows_no_fall(self):
        branch = self._branch("Pace Branch")
        person = self._employee("Pace Person", branch)
        self._day(person, date(2027, 1, 22), state='absent')    # this month, so far
        self._day(person, date(2026, 12, 23), state='absent')    # the same days, a month before
        self._day(person, date(2027, 1, 15), state='absent')    # later than today's point then

        card = self._card(self.Dashboard._retail_overview(
            {'period': 'month', 'branch_ids': [branch.id]}), 'absent_days')
        self.assertEqual((card['value'], card['previous'], card['delta']), (1, 1, 0.0))

    # ------------------------------------------------------------------ the late insight

    @freeze_time(TODAY)
    def test_the_late_insight_adds_up_a_branch_across_its_departments(self):
        spread = self._branch("Spread Branch")
        one_room = self._branch("One Room Branch")
        for name in ("Tills", "Stores", "Butchery"):
            room = self.env['hr.department'].create({'name': name, 'parent_id': spread.id})
            person = self._employee("Late in %s" % name, room)
            for offset in range(2):
                self._day(person, MONTH_START + timedelta(days=offset), late_minutes=20)
        person = self._employee("Late in one room", one_room)
        for offset in range(5):
            self._day(person, MONTH_START + timedelta(days=offset), late_minutes=20)

        insight = self.Dashboard._retail_overview(
            {'period': 'month', 'branch_ids': (spread | one_room).ids})['insight']
        self.assertEqual((insight['department_id'], insight['count']), (spread.id, 6))
        self.assertEqual(insight['name'], self.Dashboard._branch_label(spread))

    # ------------------------------------------------------------------ senior management

    @freeze_time(TODAY)
    def test_senior_management_days_are_not_counted(self):
        branch = self._branch("Executive Branch")
        executive = self._employee("Executive Person", branch)
        executive.sudo().write({'retail_is_executive': True})
        self._day(executive, MONTH_START, state='absent')
        for offset in range(1, 7):
            self._day(executive, MONTH_START + timedelta(days=offset), late_minutes=30)

        overview = self.Dashboard._retail_overview(
            {'period': 'month', 'branch_ids': [branch.id]})
        self.assertEqual(self._card(overview, 'absent_days')['value'], 0)
        self.assertEqual(self._card(overview, 'late_minutes')['value'], 0)
        self.assertIsNone(overview['insight'])

    @freeze_time(TODAY)
    def test_whoever_left_has_no_figures_on_the_board(self):
        """"""
        branch = self._branch("Leavers Branch")
        stays = self._employee("Still Here", branch)
        left = self._employee("Gone Person", branch)
        self._day(stays, MONTH_START, state='absent')
        self._day(left, MONTH_START, state='absent')
        for offset in range(1, 4):
            self._day(left, MONTH_START + timedelta(days=offset), late_minutes=30)
        left.sudo().active = False

        overview = self.Dashboard._retail_overview(
            {'period': 'month', 'branch_ids': [branch.id]})
        self.assertEqual(self._card(overview, 'absent_days')['value'], 1, "only who still works there")
        self.assertEqual(self._card(overview, 'late_minutes')['value'], 0)

    # ------------------------------------------------------------------ recruitment

    @freeze_time(TODAY)
    def test_applications_are_filed_under_the_cairo_day(self):
        branch = self._branch("Recruiting Branch")
        cairo = ZoneInfo('Africa/Cairo')

        def at(day, hour, minute):
            local = datetime.combine(day, time(hour, minute), tzinfo=cairo)
            return local.astimezone(ZoneInfo('UTC')).replace(tzinfo=None)

        first_night = self.env['hr.applicant'].create(
            {'partner_name': "First Night", 'department_id': branch.id})
        next_month = self.env['hr.applicant'].create(
            {'partner_name': "Next Month", 'department_id': branch.id})
        # 01:30 Cairo on the 21st is the new month's, though UTC still says the 20th.
        for applicant, moment in ((first_night, at(MONTH_START, 1, 30)),
                                  (next_month, at(date(2026, 10, 21), 1, 30))):
            self.env.cr.execute("UPDATE hr_applicant SET create_date = %s WHERE id = %s",
                                (moment, applicant.id))
        self.env['hr.applicant'].invalidate_model(['create_date'])

        cards = {card['key']: card for card in self.Dashboard._recruitment_cards(
            MONTH_START, date(2026, 10, 20), [('department_id', 'in', branch.ids)])}
        received = cards['cv_received']
        self.assertEqual(received['value'], 1)
        self.assertEqual(self.env['hr.applicant'].with_context(active_test=False).search(
            received['domain']), first_night)

    # ------------------------------------------------------------------ the today ring

    def test_nobody_expected_is_no_rate_rather_than_zero(self):
        figures = self.Dashboard._today_figures([('id', '=', 0)])
        self.assertIsNone(figures['rate']['value'])

    # ------------------------------------------------------------------ who is told

    def _owner_like(self, login):
        return new_test_user(self.env, login=login, groups=(
            'base.group_user,ar_hr.group_ceo,ar_hr.group_team_leader,'
            'hr.group_hr_manager,retail_dashboard.group_watch_only'))

    def test_live_alerts_never_reach_somebody_who_only_watches(self):
        """The owner holds HR's role to read by: the alerts and the roster notices are HR's."""
        watcher = self._owner_like('rc_agree_watcher')
        officer = new_test_user(self.env, login='rc_agree_officer',
                                groups='base.group_user,hr.group_hr_user')
        told = self.Board._retail_hr_deciders()
        self.assertIn(officer, told)
        self.assertNotIn(watcher, told)

    def test_somebody_who_only_watches_is_asked_to_approve_nothing(self):
        watcher = self._owner_like('rc_agree_watcher_tasks')
        self.assertEqual(self.Board.with_user(watcher).fetch_tasks(), [])
        self.assertNotIn(watcher, self.env['res.users']._retail_general_managers())
        self.assertFalse(watcher._retail_is_gm_approver())

    # ------------------------------------------------------------------ the reminder cron

    def test_the_reminder_interval_is_set_after_its_cron_exists(self):
        """On a fresh install the cron record is created by the same file: the function that
        sets its interval must come after it, or it finds nothing and the cron stays daily."""
        path = file_path('retail_dashboard/views/retail_dashboard_views.xml')
        nodes = list(etree.parse(path).getroot().iter('record', 'function'))
        position = {(node.tag, node.get('id') or node.get('name')): index
                    for index, node in enumerate(nodes)}
        self.assertGreater(position[('function', '_retail_set_reminder_interval')],
                           position[('record', 'cron_task_reminder')])

        cron = self.env.ref('retail_dashboard.cron_task_reminder')
        cron.write({'interval_number': 1, 'interval_type': 'days'})
        self.Board._retail_set_reminder_interval()
        self.assertEqual((cron.interval_number, cron.interval_type), (10, 'minutes'))

