"""Resignations and turnover on the follow-up board: the figures counted a
second way, from known people with known dates, never by asking the code and agreeing with it."""
from datetime import date

from freezegun import freeze_time

from odoo.tests import HttpCase, TransactionCase, tagged


@tagged('post_install', '-at_install')
class TestTurnover(TransactionCase):

    def setUp(self):
        super().setUp()
        self.Dashboard = self.env['retail.dashboard']
        location = self.env['hr.work.location'].create(
            {'name': "Turnover Site", 'address_id': self.env.company.partner_id.id})
        self.branch = self.env['hr.department'].create({
            'name': "Turnover Branch", 'parent_id': self.env.ref('ar_hr.branches_department').id,
            'work_location_id': location.id})
        self.salary = self.env.ref('ar_hr.departure_reason_salary')
        self.distance = self.env.ref('ar_hr.departure_reason_distance')
        for n in range(10):
            self._person("Stays %s" % n, date(2025, 1, 1))
        # sits in the financial month 21 Sep to 20 Oct; the year is 21 Oct 2025 onward.
        self._person("Left this month", date(2026, 9, 1), date(2026, 9, 25), self.salary)
        self._person("Left in August", date(2025, 1, 1), date(2026, 8, 10), self.salary)
        self._person("Left in June", date(2026, 5, 1), date(2026, 6, 15), self.distance)
        self._person("Left long ago", date(2023, 1, 1), date(2024, 12, 1), self.distance)
        self._person("Archived, no date", date(2025, 1, 1), None, self.distance)

    def _person(self, name, hired, left=None, reason=None):
        employee = self.env['hr.employee'].create(
            {'name': name, 'department_id': self.branch.id, 'hire_date': hired})
        if left or reason:
            employee.write({'departure_date': left, 'departure_reason_id': reason.id,
                            'active': False})
        return employee

    def _turnover(self):
        filters = {'branch_ids': [self.branch.id], 'period': 'month'}
        return self.Dashboard._retail_overview(filters)['turnover']

    @freeze_time('2026-10-01')
    def test_the_cards(self):
        cards = {card['key']: card for card in self._turnover()['cards']}
        self.assertEqual(cards['headcount_now']['value'], 10)
        self.assertEqual(cards['left_period']['value'], 1)
        # 1 out of the average of 11 (20 Sep) and 10 (20 Oct)
        self.assertEqual(cards['turnover_period']['value'], round(100 / 10.5, 1))
        self.assertEqual(cards['left_early']['value'], 2)
        self.assertEqual(len(self.env['hr.employee'].search(cards['left_period']['domain'])), 1)
        # archived with a reason but no last day: not a leaver in any month, and named as such
        undated = self._turnover()['undated']
        self.assertEqual(undated['count'], 1)
        self.assertEqual(self.env['hr.employee'].search_count(undated['domain']), 1)

    @freeze_time('2026-10-01')
    def test_month_by_month_and_why(self):
        turnover = self._turnover()
        self.assertEqual(len(turnover['months']), 12)
        self.assertEqual(turnover['months'][-1]['left'], 1)
        self.assertEqual(turnover['months'][-3]['left'], 1)        # 21 Jul to 20 Aug
        self.assertEqual(turnover['year_left'], 3)
        reasons = [(row['label'], row['count'], row['share']) for row in turnover['reasons']]
        self.assertEqual(reasons, [(self.salary.name, 2, 66.7), (self.distance.name, 1, 33.3)])
        tenure = {row['label']: row['count'] for row in turnover['tenure']}
        self.assertEqual(sum(tenure.values()), 3)
        self.assertEqual(turnover['tenure'][0]['count'], 2)        # under three months
        self.assertIn(self.salary.name, turnover['insight'])

    def test_somebody_who_came_back_still_left_the_month_they_left(self):
        leaver = self._person("Came back", date(2025, 1, 1), date(2026, 8, 12), self.distance)
        request = self.env['retail.employee.return'].create(
            {'employee_id': leaver.id, 'return_date': date(2026, 9, 21)})
        with freeze_time('2026-10-01'):
            before = self._turnover()
            request.action_hr_approve()
            self.assertTrue(leaver.active)
            self.env.invalidate_all()
            after = self._turnover()

        self.assertEqual(after['year_left'], before['year_left'])
        reasons = [{row['label']: row['count'] for row in board['reasons']}
                   for board in (before, after)]
        self.assertEqual(reasons[0], reasons[1])
        self.assertEqual(after['months'][-3]['left'], 2)
        self.assertIn(leaver, self.env['hr.employee'].search(after['months'][-3]['domain']))
        counts = [{card['key']: card['value'] for card in board['cards']}['headcount_now']
                  for board in (before, after)]
        self.assertEqual(counts, [10, 11], "back on staff, and once")

    @freeze_time('2026-10-01')
    def test_every_list_opens_on_the_archived_people_it_counts(self):
        turnover = self._turnover()
        Employee = self.env['hr.employee']
        self.assertEqual(Employee.search_count(turnover['reasons'][0]['domain']), 2)
        self.assertEqual(Employee.search_count(turnover['tenure'][0]['domain']), 2)
        branch_row = next(row for row in turnover['branches'] if row['left'])
        self.assertEqual(Employee.search_count(branch_row['domain']), 3)


@tagged('post_install', '-at_install')
class TestTurnoverInTheBrowser(HttpCase):
    """The tab opens and draws, in a real browser: the web client starting at all is what a
    script error takes away, and only a browser sees it."""

    def test_the_turnover_tab_renders(self):
        action = self.env.ref('retail_dashboard.action_retail_dashboard')
        self.browser_js('/odoo/action-%s' % action.id, """
            const started = Date.now();
            (function check() {
                const tab = [...document.querySelectorAll('.rc_rail_item')]
                    .find((button) => button.querySelector('.fa-sign-out'));
                if (tab && !tab.dataset.clicked) { tab.dataset.clicked = '1'; tab.click(); }
                if (document.querySelector('.rc_turnover .rc_months, .rc_main .rc_empty')) {
                    console.log('test successful');
                } else if (Date.now() - started > 30000) {
                    console.error('the turnover tab never rendered');
                } else {
                    setTimeout(check, 200);
                }
            })();
        """, login='admin')


@tagged('post_install', '-at_install')
class TestTurnoverReaders(TransactionCase):

    def test_hr_the_ceo_and_operations_read_it_others_keep_the_rest_of_the_board(self):
        from odoo.tests import new_test_user
        Dashboard = self.env['retail.dashboard']
        for group, sees in (('hr.group_hr_user', True), ('ar_hr.group_ceo', True),
                            ('ar_hr.group_operations_manager', True),
                            ('ar_hr.group_finance_manager', False),
                            ('ar_hr.group_team_leader', False)):
            with self.subTest(group=group):
                user = new_test_user(self.env, login='rc_turn_%s' % group.split('.')[1],
                                     groups='base.group_user,%s' % group)
                overview = Dashboard.with_user(user)._retail_overview({'period': 'month'})
                self.assertEqual(bool(overview['turnover']), sees)
