from datetime import date, datetime, timedelta
from unittest.mock import patch

from freezegun import freeze_time

from odoo import fields
from odoo.tests import TransactionCase, new_test_user, tagged


@tagged('post_install', '-at_install')
class TestDashboardFigures(TransactionCase):
    """The numbers on the screen, checked against the rows they claim to count.

    Every assertion here counts the same thing a second way -- by building known records and
    saying how many there should be -- rather than by calling the aggregate twice. A test that
    asks the code what the answer is and then agrees with it passes on any bug that is consistent.
    """

    def setUp(self):
        super().setUp()
        self.Dashboard = self.env['retail.dashboard']
        self.branches_root = self.env.ref('ar_hr.branches_department')

    def _branch(self, name):
        """A branch the way the dashboard recognises one: a department with a work location."""
        location = self.env['hr.work.location'].create({
            'name': name,
            'address_id': self.env.company.partner_id.id,
        })
        return self.env['hr.department'].create({
            'name': name,
            'parent_id': self.branches_root.id,
            'work_location_id': location.id,
        })

    def _employee(self, name, department):
        return self.env['hr.employee'].create({
            'name': name,
            'department_id': department.id,
        })

    def _cross_branch_user(self, group, login):
        """A user of `group`, allowed every company that exists.

        hr.employee and hr.leave both carry a stock multi-company rule that ANDs with whatever
        this module grants, so a manager scoped to one company only would still see nothing
        beyond it no matter how broad their own group's rule is. A real Finance or Operations
        Manager account is set up with every branch allowed for exactly this reason; a test user
        has to be too, or it is testing a narrower account than the one being fixed for.
        """
        user = new_test_user(self.env, login=login, groups=group)
        user.company_ids = [(6, 0, self.env['res.company'].sudo().search([]).ids)]
        return user

    def _day(self, employee, day, late=0):
        return self.env['retail.attendance.day'].create({
            'employee_id': employee.id,
            'department_id': employee.department_id.id,
            'date': day,
            'late_minutes': late,
            # The late counts read late_arrival, which only the day judgment sets; with no grace
            # recorded on these rows, any lateness is past it.
            'late_arrival': late > 0,
        })

    # ------------------------------------------------------------------ the window

    def test_a_month_is_compared_against_the_month_before_it(self):
        """The comparison window starts a whole window before, and covers as many days as have
        passed of the current one."""
        start, end, prev_start, prev_end = self.Dashboard._period_bounds({'period': 'month'})
        today = self.Dashboard._retail_today()

        self.assertEqual(start, self.env.company._retail_financial_month()[0])
        self.assertEqual(prev_start, start - timedelta(days=(end - start).days + 1))
        self.assertEqual((min(end, today) - start).days, (prev_end - prev_start).days,
                         "the two windows being compared cover different numbers of days")

    def test_a_backwards_custom_range_is_read_the_right_way_round(self):
        """Somebody picking the end date first should get a range, not an empty screen."""
        start, end, _before, _until = self.Dashboard._period_bounds({
            'period': 'custom', 'date_from': '2026-09-30', 'date_to': '2026-09-01'})

        self.assertEqual(start, date(2026, 9, 1))
        self.assertEqual(end, date(2026, 9, 30))

    # ------------------------------------------------------------------ scoping

    def test_choosing_a_branch_counts_the_departments_under_it_too(self):
        """This is the whole reason the branch filter is not a plain equality.

        People are attached to a branch's sub-departments -- the tills, the floor, the office --
        so a filter that matched only the branch row would answer zero and read as a broken
        screen rather than as a narrow question.
        """
        branch = self._branch("Scoped Branch")
        till = self.env['hr.department'].create({'name': "Tills", 'parent_id': branch.id})

        domain = self.Dashboard._scope_domain({'branch_ids': [branch.id]})

        self.assertEqual(len(domain), 1)
        self.assertIn(till.id, domain[0][2],
                      "a sub-department of the chosen branch was left out of the filter")
        self.assertIn(branch.id, domain[0][2])

    def test_no_branch_chosen_means_no_restriction(self):
        self.assertEqual(self.Dashboard._scope_domain({}), [])
        self.assertEqual(self.Dashboard._scope_domain({'branch_ids': []}), [])

    # ------------------------------------------------------------------ the figures

    def test_a_card_with_no_previous_figure_shows_no_percentage(self):
        """Nothing to something is a first reading, not a rise of a hundred percent."""
        branch = self._branch("Fresh Branch")
        employee = self._employee("Fresh Person", branch)
        self.env['retail.salary.charge'].create({
            'employee_id': employee.id, 'charge_type': 'deduction',
            'reason_type': 'cashier_shortage', 'reason': "Short.", 'amount': 40.0,
            'date': self.env.company._retail_financial_month()[0], 'state': 'approved'})

        overview = self.Dashboard.fetch_overview({
            'period': 'month', 'branch_ids': [branch.id]})
        card = next(c for c in overview['cards'] if c['key'] == 'deductions')

        self.assertEqual(card['previous'], 0)
        self.assertIsNone(card['delta'])

    def test_the_unrostered_branches_card_opens_the_list_that_enters_the_roster(self):
        """Clicking a branch with no roster should land on entering its roster, not on the
        branch's settings form -- and still on exactly the rows counted."""
        overview = self.Dashboard.fetch_overview({'period': 'today'})
        card = next(c for c in overview['cards'] if c['key'] == 'unrostered_branches')

        self.assertEqual(card['list_view'], 'ar_attendance.view_department_unrostered_list')
        self.assertTrue(self.env.ref(card['list_view']))
        self.assertEqual(self.env['hr.department'].search_count(card['domain']), card['value'])

    def test_every_card_carries_a_tone_the_arrow_can_be_read_against(self):
        """More late arrivals is a rise and bad news; the card has to say which it is, because
        the direction of a number is not its meaning."""
        overview = self.Dashboard.fetch_overview({})

        tones = {card['key']: card['tone'] for card in overview['cards']}
        self.assertEqual(tones['late_today'], 'warning')
        self.assertEqual(tones['absent_today'], 'alert')
        self.assertEqual(tones['deductions'], 'alert')
        self.assertTrue(all(card['tone'] for card in overview['cards']))

    def test_zaki_can_say_how_every_card_is_counted(self):
        """Zaki says how a card the pointer rests on is counted, and on a card
        that waits on somebody what is to be done; he calls the reader by name."""
        overview = self.Dashboard.fetch_overview({})
        for card in overview['cards']:
            self.assertTrue(card['how'] or card['hint'] or card['sub'], card['key'])
        cards = {card['key']: card for card in overview['cards']}
        self.assertTrue(cards['absence_to_classify']['todo'])
        self.assertFalse(cards['employees']['todo'])
        self.env.user.retail_zaki_name = "Mr. Amr"
        self.assertEqual(self.Dashboard.fetch_overview({}, force=True)['reader_name'], "Mr. Amr")

    # ------------------------------------------------------------------ branch cards

    def test_a_branch_with_no_terminal_is_red_and_says_so(self):
        """It used to be grey, on the reasoning that two branches had not opened yet. The people
        who read this board asked for the opposite: a slot with no terminal is a hole in the
        attendance record, and a colour that lets it pass is how nobody notices. The card's own
        line ("No terminal registered") keeps it apart from a terminal that has stopped."""
        branch = self._branch("Unopened Branch")

        cards = self.Dashboard._branch_state()
        card = next(c for c in cards if c['id'] == branch.id)

        self.assertEqual(card['status'], 'none')
        self.assertEqual(card['devices'], 0)
        self.assertFalse(card['last_seen'])

    def test_a_branch_card_counts_the_people_below_it(self):
        branch = self._branch("Counted Branch")
        floor = self.env['hr.department'].create({'name': "Floor", 'parent_id': branch.id})
        self._employee("On the floor", floor)
        self._employee("On the branch", branch)

        cards = self.Dashboard._branch_state()
        card = next(c for c in cards if c['id'] == branch.id)

        self.assertEqual(card['employees'], 2,
                         "the branch card missed somebody sitting in a sub-department")

    # ------------------------------------------------------------------ the insight line

    def test_the_insight_says_nothing_when_the_figures_are_too_thin(self):
        """A line that fires on two late arrivals is a line people learn to ignore."""
        branch = self._branch("Quiet Branch")
        employee = self._employee("Barely Late", branch)
        self._day(employee, self.env.company._retail_financial_month()[0], late=5)

        overview = self.Dashboard.fetch_overview({
            'period': 'month', 'branch_ids': [branch.id]})

        self.assertIsNone(overview['insight'])

    def test_the_insight_names_the_worst_branch_once_there_is_enough_to_say(self):
        branch = self._branch("Loud Branch")
        employee = self._employee("Often Late", branch)
        first = self.env.company._retail_financial_month()[0]
        for offset in range(6):
            self._day(employee, first + timedelta(days=offset), late=20)

        overview = self.Dashboard.fetch_overview({
            'period': 'month', 'branch_ids': [branch.id]})

        self.assertIsNotNone(overview['insight'])
        self.assertEqual(overview['insight']['count'], 6)

    # ------------------------------------------------------------------ what counts as a branch

    def test_an_arbitrary_top_level_department_is_not_offered_as_a_branch(self):
        """A department with a work location and no parent is not automatically a branch just for
        having one -- only "الفروع"'s own children, and Administration by name (below)."""
        branch = self._branch("Chip Branch")
        location = self.env['hr.work.location'].create({
            'name': "Not A Branch Test",
            'address_id': self.env.company.partner_id.id,
        })
        stray = self.env['hr.department'].create({
            'name': "Not A Branch Test",
            'work_location_id': location.id,
        })

        chips = {chip['id'] for chip in self.Dashboard.fetch_branches()}
        cards = {card['id'] for card in self.Dashboard._branch_state()}

        self.assertIn(branch.id, chips)
        self.assertNotIn(stray.id, chips)
        self.assertEqual(chips, cards, "a chip named a branch that has no card, or the reverse")

    def test_administration_is_offered_as_a_branch_and_sorts_first(self):
        """The owner's own call: Administration is shown exactly like a branch, and
        ahead of every numbered one."""
        branch = self._branch("Sort Order Branch")
        head_office = self.env.ref('hr.dep_administration')

        chips = [chip['id'] for chip in self.Dashboard.fetch_branches()]
        cards = {card['id'] for card in self.Dashboard._branch_state()}

        self.assertIn(head_office.id, chips)
        self.assertIn(head_office.id, cards)
        self.assertEqual(chips[0], head_office.id, "Administration should be first in the list")
        self.assertLess(chips.index(head_office.id), chips.index(branch.id))

    # ------------------------------------------------------------------ drilling into a card

    def test_a_card_opens_exactly_the_rows_it_counted(self):
        """The domain handed to the browser is the one that was counted. If the two drift, the
        card says 2 and the list it opens says something else."""
        branch = self._branch("Drill Branch")
        employee = self._employee("Drilled", branch)
        first = self.env.company._retail_financial_month()[0]
        self._day(employee, first, late=10)
        self._day(employee, first + timedelta(days=1), late=10)

        overview = self.Dashboard.fetch_overview({'period': 'month', 'branch_ids': [branch.id]})

        for card in overview['cards']:
            if card['unit'] == 'money':
                continue
            with self.subTest(card=card['key']):
                rows = self.env[card['model']].search(card['domain'])
                # The minutes card adds minutes over the rows it opens, it does not count them.
                counted = sum(rows.mapped('late_minutes')) if card['unit'] == 'minutes' \
                    else len(rows)
                self.assertEqual(counted, card['value'])

    def test_the_today_cards_come_from_the_scans_and_open_todays_rows(self):
        branch = self._branch("Today Branch")
        scanned = self._employee("Today Scanned", branch)
        self._employee("Today Silent", branch)
        device = self.env['retail.biometric.device'].create({
            'name': "Today Terminal", 'serial_number': 'TODAY0001', 'department_id': branch.id})
        self.env['retail.device.enrolment'].create({
            'device_id': device.id, 'device_user_id': 'T1', 'employee_id': scanned.id})
        self.env['retail.attendance.punch'].create({
            'device_id': device.id, 'device_user_id': 'T1', 'punch_time': fields.Datetime.now()})

        overview = self.Dashboard.fetch_overview({'period': 'today', 'branch_ids': [branch.id]})
        cards = {card['key']: card for card in overview['cards']}

        self.assertEqual(cards['present_today']['value'], 1)
        # "Unknown today" left the board; the silent one has no terminal number, so he is counted
        # where that is work to do.
        self.assertNotIn('unknown_today', cards)
        self.assertIn(self.env['hr.employee'].search([('name', '=', "Today Silent")]),
                      self.env['hr.employee'].search(cards['no_fingerprint']['domain']))
        # Nobody has rostered this branch, so nobody is called absent.
        self.assertEqual(cards['absent_today']['value'], 0)
        for key in ('present_today', 'late_today', 'absent_today', 'later_today',
                    'leave_today'):
            with self.subTest(card=key):
                self.assertEqual(cards[key]['model'], 'retail.attendance.today')
        self.assertEqual(cards['no_fingerprint']['model'], 'hr.employee')
        for key in ('present_today', 'late_today', 'absent_today', 'later_today',
                    'leave_today', 'no_fingerprint'):
            with self.subTest(card=key):
                # Each card MUST count exactly the rows its own model+domain returns, so the
                # number and the list behind it cannot drift.
                self.assertEqual(
                    self.env[cards[key]['model']].search_count(cards[key]['domain']),
                    cards[key]['value'])
        row = self.env['retail.attendance.today'].search(cards['present_today']['domain'])
        self.assertEqual(row.employee_id, scanned)
        self.assertEqual(row.scan_count, 1)

    def test_every_today_card_explains_itself(self):
        overview = self.Dashboard.fetch_overview({})
        cards = {c['key']: c for c in overview['cards']}

        for key in ('present_today', 'late_today', 'absent_today', 'later_today',
                    'leave_today', 'no_fingerprint'):
            with self.subTest(card=key):
                self.assertTrue(cards[key]['hint'])

    # ------------------------------------------------------------------ terminals

    def _terminal(self, branch, serial, last_seen):
        return self.env['retail.biometric.device'].create({
            'name': "Terminal %s" % serial,
            'serial_number': serial,
            'department_id': branch.id,
            'last_seen': last_seen,
        })

    def _ago(self, delta):
        """The database's clock, which is UTC. datetime.now is the machine's, and on a developer's
        laptop in Cairo it runs three hours ahead of what the model compares against."""
        return fields.Datetime.now() - delta

    def _light(self, branch):
        return next(c for c in self.Dashboard._branch_state() if c['id'] == branch.id)

    def test_the_branch_light_follows_how_long_its_terminal_has_been_quiet(self):
        cases = {
            'fresh': timedelta(minutes=5),
            'stale': timedelta(hours=5),
            'silent': timedelta(hours=30),
        }
        for expected, quiet_for in cases.items():
            with self.subTest(expected=expected):
                branch = self._branch("Light %s" % expected)
                self._terminal(branch, 'GHDASH%s' % expected.upper(), self._ago(quiet_for))

                self.assertEqual(self._light(branch)['status'], expected)

    def test_a_terminal_that_never_reported_makes_its_branch_red(self):
        branch = self._branch("Never Reported")
        self._terminal(branch, 'GHDASHNEVER', False)

        card = self._light(branch)

        self.assertEqual(card['status'], 'silent')
        self.assertEqual(card['devices'], 1)
        self.assertFalse(card['last_seen'])

    def test_a_branch_shows_its_quietest_terminal_not_its_liveliest(self):
        """A working door must not hide a dead one: the people who use the dead one have no punches
        and nothing to warn anybody."""
        branch = self._branch("Two Doors")
        self._terminal(branch, 'GHDASHDOOR1', self._ago(timedelta(minutes=2)))
        dead = self._terminal(branch, 'GHDASHDOOR2', self._ago(timedelta(hours=40)))

        card = self._light(branch)

        self.assertEqual(card['status'], 'silent')
        self.assertEqual(card['devices'], 2)
        self.assertEqual(card['last_seen'], dead.last_seen)

    def test_an_archived_terminal_does_not_hold_its_branch_red(self):
        """Taking a terminal out of service is how somebody says it is not coming back."""
        branch = self._branch("Retired Door")
        self._terminal(branch, 'GHDASHLIVEDOOR', self._ago(timedelta(minutes=2)))
        retired = self._terminal(branch, 'GHDASHOLDDOOR', self._ago(timedelta(days=60)))
        retired.active = False

        self.assertEqual(self._light(branch)['status'], 'fresh')

    # ------------------------------------------------------------------ who is looking

    def test_a_team_leader_opens_the_dashboard_and_sees_no_branch(self):
        """He reads his team's days and neither terminals nor branches: the board opens for him
        without them, and names no branch or its manager."""
        branch = self._branch("Not His Branch")
        self._terminal(branch, 'GHDASHHIDDEN', datetime.now())
        user = new_test_user(self.env, login='rc_dash_tl',
                             groups='base.group_user,ar_hr.group_team_leader')

        overview = self.Dashboard.with_user(user).fetch_overview({'period': 'month'})

        self.assertIn('late_today', {card['key'] for card in overview['cards']})
        self.assertFalse(overview['branches'])

    def test_the_leave_cards_count_by_state_and_open_their_own_rows(self):
        branch = self._branch("Leave Card Branch")
        pending_employee = self._employee("Leave Card Pending Person", branch)
        approved_employee = self._employee("Leave Card Approved Person", branch)
        leave_type = self.env['hr.leave.type'].create(
            {'name': "Test Leave Type", 'requires_allocation': False})
        today = self.Dashboard._retail_today()
        Leave = self.env['hr.leave'].sudo().with_context(leave_skip_state_check=True)
        pending = Leave.create({
            'employee_id': pending_employee.id, 'holiday_status_id': leave_type.id,
            'request_date_from': today, 'request_date_to': today, 'state': 'confirm'})
        approved = Leave.create({
            'employee_id': approved_employee.id, 'holiday_status_id': leave_type.id,
            'request_date_from': today, 'request_date_to': today, 'state': 'validate'})

        overview = self.Dashboard.fetch_overview({'period': 'month', 'branch_ids': [branch.id]})
        cards = {card['key']: card for card in overview['leaves']}

        self.assertEqual(cards['leave_pending']['value'], 1)
        self.assertEqual(cards['leave_approved']['value'], 1)
        self.assertEqual(cards['leave_today']['value'], 1)
        for key, expected in (('leave_pending', pending), ('leave_approved', approved),
                              ('leave_today', approved)):
            with self.subTest(card=key):
                self.assertEqual(self.env['hr.leave'].search(cards[key]['domain']), expected)

    def test_finance_and_operations_managers_see_everyones_leave_not_only_their_own(self):
        """Both are explicitly allowed to open the dashboard (this module's own menu groups) but
        imply nothing beyond base.group_user, whose only hr.leave rule is "your own requests"
        (hr_holidays_security.xml). The card rendered for them regardless, reading almost always
        zero -- wrong in a way that raised no error and was never visibly broken."""
        branch = self._branch("Leave Access Branch")
        someone_else = self._employee("Someone Else On Leave", branch)
        leave_type = self.env['hr.leave.type'].create(
            {'name': "Access Test Leave Type", 'requires_allocation': False})
        today = self.Dashboard._retail_today()
        self.env['hr.leave'].sudo().with_context(leave_skip_state_check=True).create({
            'employee_id': someone_else.id, 'holiday_status_id': leave_type.id,
            'request_date_from': today, 'request_date_to': today, 'state': 'validate'})

        for group in ('ar_hr.group_finance_manager', 'ar_hr.group_operations_manager'):
            with self.subTest(group=group):
                user = self._cross_branch_user(group, 'rc_leave_access_%s' % group.split('.')[-1])
                overview = self.Dashboard.with_user(user).fetch_overview(
                    {'period': 'month', 'branch_ids': [branch.id]})
                cards = {card['key']: card for card in overview['leaves']}
                self.assertEqual(cards['leave_today']['value'], 1)

    def test_a_user_outside_every_supervising_group_gets_no_attendance_figures(self):
        """No access to attendance days means no attendance cards -- not an error, and not a zero
        that reads as a perfect month."""
        user = new_test_user(self.env, login='rc_dash_plain')

        overview = self.Dashboard.with_user(user).fetch_overview({})
        keys = {card['key'] for card in overview['cards']}

        self.assertNotIn('late_today', keys)
        self.assertNotIn('present_today', keys)
        self.assertIsNone(overview['insight'])

    def test_finance_and_operations_managers_see_real_terminal_status_not_unknown(self):
        """Same access gap as the department manager test above covers on purpose (grey rather
        than a crash), but these two roles were missing the grant altogether rather than holding
        it deliberately narrower -- so once granted, their branch cards should read a real status,
        not the same "cannot see" grey a role with no terminal access gets."""
        branch = self._branch("Finance Ops Terminal Branch")
        self._terminal(branch, 'GHDASHFINOPS', datetime.now())

        for group in ('ar_hr.group_finance_manager', 'ar_hr.group_operations_manager'):
            with self.subTest(group=group):
                user = self._cross_branch_user(
                    group, 'rc_terminal_access_%s' % group.split('.')[-1])
                overview = self.Dashboard.with_user(user).fetch_overview({'period': 'month'})
                card = next(c for c in overview['branches'] if c['id'] == branch.id)
                self.assertNotEqual(card['status'], 'unknown')

    def test_operations_manager_sees_the_deductions_card(self):
        """model_retail_salary_charge had no access row for this group at all -- the same gap
        pattern as attendance days and terminals, and for the same reason: added to the
        dashboard's own menu groups without a matching grant on what the dashboard reads."""
        user = self._cross_branch_user('ar_hr.group_operations_manager', 'rc_deductions_access_om')

        overview = self.Dashboard.with_user(user).fetch_overview({})

        self.assertIn('deductions', {card['key'] for card in overview['cards']})

    def test_finance_and_operations_managers_can_open_the_overview_at_all(self):
        """The menu both roles are explicitly allowed to open (this module's own groups) crashed
        outright for Operations Manager: hr.employee._read_group, called from the branch cards
        every fetch_overview does regardless of which cards end up shown, had no access grant for
        that group at all. Not a missing card -- an AccessError on the whole screen."""
        for group in ('ar_hr.group_finance_manager', 'ar_hr.group_operations_manager'):
            with self.subTest(group=group):
                user = self._cross_branch_user(
                    group, 'rc_overview_access_%s' % group.split('.')[-1])
                overview = self.Dashboard.with_user(user).fetch_overview({})
                self.assertTrue(overview['cards'])

    def test_finance_and_operations_managers_get_the_today_cards_too(self):
        """Both are explicitly allowed to open the dashboard (this module's own menu groups), but
        neither had read access to retail.attendance.day -- so the whole today block, and
        "Late arrivals" with it, silently disappeared for exactly the two roles the menu itself
        names as meant to see it."""
        for group in ('ar_hr.group_finance_manager', 'ar_hr.group_operations_manager'):
            with self.subTest(group=group):
                user = self._cross_branch_user(
                    group, 'rc_today_access_%s' % group.split('.')[-1])
                overview = self.Dashboard.with_user(user).fetch_overview({})
                keys = {card['key'] for card in overview['cards']}
                self.assertIn('late_today', keys)
                self.assertIn('present_today', keys)
                self.assertIn('absent_today', keys)

    def _card_for(self, branch):
        return next(c for c in self.Dashboard._branch_state() if c['id'] == branch.id)

    def test_the_last_connection_is_said_as_how_long_ago(self):
        branch = self._branch("Ago Branch")
        for delta, expected in (
                (timedelta(minutes=40), "Last connection 40 minutes ago"),
                (timedelta(hours=3, minutes=25), "Last connection 3 hours ago"),
                (timedelta(hours=1), "Last connection 1 hour ago"),
                (timedelta(days=2, hours=5), "Last connection 2 days ago"),
                (timedelta(seconds=20), "Last connection just now")):
            with self.subTest(delta=delta):
                self.env['retail.biometric.device'].search(
                    [('department_id', '=', branch.id)]).unlink()
                self._terminal(branch, "AGO%d" % delta.total_seconds(),
                               fields.Datetime.now() - delta)

                card = self._card_for(branch)

                self.assertEqual(card['link_text'], expected)

    def test_a_terminal_that_never_reported_has_no_time_to_give(self):
        branch = self._branch("Never Branch")
        self._terminal(branch, "NEVER1", False)

        self.assertFalse(self._card_for(branch)['link_text'])

    def test_the_time_ago_reads_in_arabic_with_the_right_plural(self):
        self.env['res.lang']._activate_lang('ar_001')
        self.env['ir.module.module']._load_module_terms(['retail_dashboard'], ['ar_001'])
        branch = self._branch("Arabic Ago Branch")
        self._terminal(branch, "AR1", fields.Datetime.now() - timedelta(hours=3, minutes=5))

        card = next(c for c in self.Dashboard.with_context(lang='ar_001')._branch_state()
                    if c['id'] == branch.id)

        self.assertTrue(card['link_text'].startswith("آخر اتصال منذ"), card['link_text'])
        self.assertIn("ساعات", card['link_text'])

    def test_the_menu_is_limited_to_supervising_roles(self):
        menu = self.env.ref('retail_dashboard.menu_retail_dashboard_root')

        self.assertNotIn(self.env.ref('base.group_user'), menu.group_ids)
        self.assertIn(self.env.ref('ar_hr.group_team_leader'), menu.group_ids)
        self.assertIn(self.env.ref('hr.group_hr_user'), menu.group_ids)

    def test_this_month_is_the_financial_month_not_the_calendar_month(self):
        """Before the 21st, "this month" here must name the same window a payslip defaults to --
        the 21st of the previous calendar month, not its 1st."""
        with freeze_time('2026-09-10'):
            start, end, _cmp_start, _cmp_end = self.Dashboard._period_bounds({'period': 'month'})

        self.assertEqual(start, date(2026, 8, 21))
        self.assertEqual(end, date(2026, 9, 20))

    def _overview_searches(self, user):
        """(employee searches for the people left out of the figures, department subtree searches)
        made by one board load as `user`."""
        Employee = type(self.env['hr.employee'])
        Department = type(self.env['hr.department'])
        employee_search, department_search = Employee.search, Department.search
        staff, subtrees = [], []

        def search_employees(records, domain, *args, **kwargs):
            if (('retail_is_executive', '=', True) in domain
                    and ('active', '=', False) in domain):
                staff.append(domain)
            return employee_search(records, domain, *args, **kwargs)

        def search_departments(records, domain, *args, **kwargs):
            if any(isinstance(leaf, (list, tuple)) and len(leaf) == 3 and leaf[1] == 'child_of'
                   for leaf in domain):
                subtrees.append(domain)
            return department_search(records, domain, *args, **kwargs)

        with (patch.object(Employee, 'search', search_employees),
              patch.object(Department, 'search', search_departments)):
            self.Dashboard.with_user(user).fetch_overview({}, force=True)
        return len(staff), len(subtrees)

    def test_a_board_load_reads_the_branches_and_the_leavers_once(self):
        """Review, each card searched who left and every branch searched its own
        departments, so a board load grew with every branch the chain opens."""
        hr = self._cross_branch_user('base.group_user,hr.group_hr_user', 'rc_dash_queries_hr')
        self._employee("Queries Person", self._branch("Queries Branch 1"))
        staff, before = self._overview_searches(hr)
        for number in (2, 3, 4):
            self._branch("Queries Branch %s" % number)
        _staff, after = self._overview_searches(hr)

        self.assertEqual(staff, 1)
        self.assertEqual(after, before, "one subtree search per board, not one per branch")
