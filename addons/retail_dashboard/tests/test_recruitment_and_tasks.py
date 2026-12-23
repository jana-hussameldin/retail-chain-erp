"""Recruitment figures for the General Manager, and the Tasks app folded into My Tasks
."""
from odoo import Command, fields
from odoo.tests import TransactionCase, new_test_user, tagged


@tagged('post_install', '-at_install')
class TestRecruitmentFigures(TransactionCase):
    """Two in progress, one hired and one refused this period, in one branch. Whoever reads the
    applications counts and opens them; a branch and operations get no card."""

    def setUp(self):
        super().setUp()
        self.Dashboard = self.env['retail.dashboard']
        root = self.env.ref('ar_hr.branches_department')
        self.branch = self.env['hr.department'].create(
            {'name': "Recruitment Figures Branch", 'parent_id': root.id})
        Applicant = self.env['hr.applicant']
        values = {'department_id': self.branch.id, 'company_id': self.env.company.id}
        for name in ("Figures Ongoing A", "Figures Ongoing B"):
            Applicant.create(dict(values, partner_name=name))
        Applicant.create(dict(values, partner_name="Figures Hired",
                              date_closed=fields.Datetime.now()))
        reason = self.env['hr.applicant.refuse.reason'].search([], limit=1) \
            or self.env['hr.applicant.refuse.reason'].create({'name': "Figures Reason"})
        Applicant.create(dict(values, partner_name="Figures Refused")).write({
            'refuse_reason_id': reason.id, 'active': False,
            'refuse_date': fields.Datetime.now()})
        self.filters = {'period': 'month', 'branch_ids': [self.branch.id]}

    def _user(self, login, groups):
        return new_test_user(self.env, login=login, groups='base.group_user,%s' % groups)

    def _cards(self, user, **context):
        Dashboard = self.Dashboard.with_user(user).with_context(**context)
        start, end, _before, _until = Dashboard._period_bounds(self.filters)
        cards = Dashboard._recruitment_cards(start, end, Dashboard._scope_domain(self.filters))
        return {card['key']: card for card in cards}

    def test_hr_counts_and_opens_the_applications_refused_included(self):
        cards = self._cards(self._user('rc_rf_hr', 'hr.group_hr_user'))

        expected = {'cv_received': 4, 'applicants_pending': 2, 'applicants_accepted': 1,
                    'applicants_refused': 1}
        for key, value in expected.items():
            with self.subTest(card=key):
                self.assertEqual(cards[key]['value'], value)
                self.assertEqual(cards[key]['model'], 'hr.applicant')
                # Odoo archives a refused application: the card opened an empty list before.
                self.assertEqual(self.env['hr.applicant'].search_count(cards[key]['domain']),
                                 value)

    def test_the_general_manager_and_senior_management_count_and_open_them(self):
        for group in ('ar_hr.group_ceo', 'ar_hr.group_executive_viewer'):
            user = self._user('rc_rf_%s' % group.split('.')[1], group)
            cards = self._cards(user)
            with self.subTest(group=group):
                self.assertEqual(cards['cv_received']['value'], 4)
                self.assertEqual(cards['applicants_refused']['value'], 1)
                self.assertEqual(cards['cv_received']['model'], 'hr.applicant')
                self.assertEqual(self.env['hr.applicant'].with_user(user).search_count(
                    cards['applicants_refused']['domain']), 1)

    def test_the_operations_manager_counts_them_and_a_branch_does_not(self):
        """Read with the viewer's own rights. The operations manager works the applications
; a branch manager holds none of hr_recruitment's groups, so the whole
        group of cards is never built for him."""
        operations = self._user('rc_rf_operations', 'ar_hr.group_operations_manager')
        cards = self._cards(operations)
        self.assertEqual(cards['cv_received']['value'], 4)
        self.assertEqual(self.env['hr.applicant'].with_user(operations).search_count(
            cards['applicants_refused']['domain']), 1)

        branch = self._user('rc_rf_none_branch', 'ar_hr.group_team_leader')
        self.assertEqual(self._cards(branch), {})

    def test_the_company_switcher_still_narrows_what_the_general_manager_counts(self):
        other = self.env['res.company'].create({'name': "Recruitment Figures Other"})
        gm = new_test_user(self.env, login='rc_rf_gm_companies',
                           groups='base.group_user,ar_hr.group_ceo',
                           company_ids=[Command.set([self.env.company.id, other.id])])

        cards = self._cards(gm, allowed_company_ids=[other.id])

        self.assertEqual(cards['cv_received']['value'], 0)

    def test_places_to_fill_are_the_jobs_targets(self):
        job = self.env['hr.job'].create({'name': "Figures Cashier", 'no_of_recruitment': 3,
                                         'department_id': self.branch.id})
        cards = self._cards(self._user('rc_rf_gm_places', 'ar_hr.group_ceo'))

        self.assertEqual(cards['positions_to_fill']['value'], 3)
        self.assertEqual(self.env['hr.job'].search(cards['positions_to_fill']['domain']), job)


@tagged('post_install', '-at_install')
class TestTheGeneralManagersEmployeeFile(TransactionCase):

    def test_the_fingerprint_and_shift_tab_shows_to_the_gm_and_senior_management(self):
        for group in ('ar_hr.group_ceo', 'ar_hr.group_executive_viewer'):
            user = new_test_user(self.env, login='rc_file_%s' % group.split('.')[1],
                                 groups='base.group_user,%s' % group)
            arch = self.env['hr.employee'].with_user(user).get_views(
                [(False, 'form')])['views']['form']['arch']
            with self.subTest(group=group):
                self.assertIn('name="retail_attendance"', arch)
        finance = new_test_user(self.env, login='rc_file_finance',
                                groups='base.group_user,ar_hr.group_finance_manager')
        arch = self.env['hr.employee'].with_user(finance).get_views(
            [(False, 'form')])['views']['form']['arch']
        self.assertNotIn('name="retail_attendance"', arch, "no wider than asked")


@tagged('post_install', '-at_install')
class TestTasksFoldedIntoMyTasks(TransactionCase):

    def _visible(self, user):
        return self.env['ir.ui.menu'].with_user(user)._visible_menu_ids()

    def test_the_tasks_app_is_an_entry_of_my_tasks(self):
        home = self.env.ref('retail_dashboard.menu_branch_home')
        entry = self.env.ref('retail_dashboard.menu_branch_home_assigned_tasks')

        self.assertFalse(self.env.ref('ar_hr.menu_retail_assigned_task').active)
        self.assertEqual(entry.parent_id, home)
        self.assertEqual(entry.action, self.env.ref('ar_hr.action_retail_assigned_task'))

    def test_my_tasks_has_its_own_icon(self):
        home = self.env.ref('retail_dashboard.menu_branch_home')
        board = self.env.ref('retail_dashboard.menu_retail_dashboard_root')

        self.assertNotEqual(home.web_icon, board.web_icon)

    def test_the_chat_group_finds_tasks_under_my_tasks_and_nobody_else_does(self):
        entry = self.env.ref('retail_dashboard.menu_branch_home_assigned_tasks')
        home = self.env.ref('retail_dashboard.menu_branch_home')
        gm = new_test_user(self.env, login='rc_tasks_gm',
                           groups='base.group_user,ar_hr.group_ceo,ar_hr.group_chat')
        # HR is in the chat, so a role with something to do but no chat is the one that must not
        # reach it.
        leader = new_test_user(self.env, login='rc_tasks_leader',
                               groups='base.group_user,ar_hr.group_team_leader')
        leader.group_ids -= self.env.ref('ar_hr.group_chat')

        self.assertIn(entry.id, self._visible(gm))
        self.assertIn(home.id, self._visible(leader))
        self.assertNotIn(entry.id, self._visible(leader))

    def test_the_administrator_sees_tasks_and_discuss(self):
        admin = self.env.ref('base.user_admin')
        self.assertTrue(admin.has_group('ar_hr.group_chat'))
        self.assertIn(self.env.ref('retail_dashboard.menu_branch_home_assigned_tasks').id,
                      self._visible(admin))
