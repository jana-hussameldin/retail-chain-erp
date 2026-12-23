"""The Recruitment page, and who is offered which analytics page."""
from odoo import fields
from odoo.tests import TransactionCase, new_test_user, tagged


@tagged('post_install', '-at_install')
class TestRecruitmentPage(TransactionCase):

    def setUp(self):
        super().setUp()
        self.Analytics = self.env['retail.attendance.analytics']
        root = self.env.ref('ar_hr.branches_department')
        self.branch = self.env['hr.department'].create(
            {'name': "Recruitment Page Branch", 'parent_id': root.id})
        Applicant = self.env['hr.applicant']
        values = {'department_id': self.branch.id, 'company_id': self.env.company.id}
        # A stage on the ongoing one, as every real application has: the page groups by it, and
        # without one the stage names were never read and the GM's access error never showed.
        self.stage = stage = self.env['hr.recruitment.stage'].search([], limit=1)
        Applicant.create(dict(values, partner_name="Page Applicant Ongoing", stage_id=stage.id))
        Applicant.create(dict(values, partner_name="Page Applicant Hired",
                              date_closed=fields.Datetime.now()))
        self.filters = {'period': 'month', 'branch_ids': [self.branch.id]}

    def _user(self, login, groups):
        return new_test_user(self.env, login=login, groups='base.group_user,%s' % groups)

    def _page(self, user):
        payload = self.Analytics.with_user(user).get_page_data('recruitment', self.filters)
        return payload, {card['key']: card for card in payload['cards']}

    def test_the_page_is_offered_to_whoever_reads_the_applications(self):
        # The operations manager reads the applications (owner's decision), so the page is his too;
        # a branch manager still holds none of hr_recruitment's groups.
        for group, offered in (('hr.group_hr_user', True), ('ar_hr.group_ceo', True),
                               ('ar_hr.group_operations_manager', True),
                               ('ar_hr.group_executive_viewer', True),
                               ('ar_hr.group_team_leader', False)):
            user = self._user('rc_rp_%s' % group.split('.')[1], group)
            pages = self.Analytics.with_user(user).get_filter_options()['pages']
            with self.subTest(group=group):
                self.assertEqual('recruitment' in pages, offered)

    def test_the_figures_are_the_boards_and_open_the_applications_for_hr(self):
        hr = self._user('rc_rp_hr_figures', 'hr.group_hr_user')
        _payload, cards = self._page(hr)
        Dashboard = self.env['retail.dashboard'].with_user(hr)
        start, end, _a, _b = self.Analytics._period_bounds(self.filters)
        board = {card['key']: card['value'] for card in Dashboard._recruitment_cards(
            start, end, Dashboard._scope_domain(self.filters))}

        self.assertEqual(cards['received']['value'], 2)
        self.assertEqual(cards['received']['value'], board['cv_received'])
        self.assertEqual(cards['in_progress']['value'], board['applicants_pending'])
        self.assertEqual(cards['hired']['value'], board['applicants_accepted'])
        self.assertEqual(cards['received']['model'], 'hr.applicant')
        self.assertEqual(self.env['hr.applicant'].search_count(cards['received']['domain']), 2)

    def test_the_general_manager_reads_the_same_figures_with_his_own_rights(self):
        gm = self._user('rc_rp_gm', 'ar_hr.group_ceo')
        _payload, cards = self._page(gm)

        self.assertEqual(cards['received']['value'], 2)
        self.assertEqual(self.env['hr.applicant'].with_user(gm).search_count(
            cards['received']['domain']), 2)

    def test_management_reads_the_stage_breakdown_without_an_access_error(self):
        for group in ('ar_hr.group_ceo', 'ar_hr.group_executive_viewer'):
            user = self._user('rc_rp_stage_%s' % group.split('.')[1], group)
            with self.subTest(group=group):
                payload, _cards = self._page(user)
                by_stage = next(b for b in payload['blocks'] if b['key'] == 'by_stage')
                self.assertIn(self.stage.name, by_stage['labels'])

    def test_a_branch_gets_an_empty_page_rather_than_an_error(self):
        manager = self._user('rc_rp_branch', 'ar_hr.group_team_leader')
        payload, _cards = self._page(manager)
        self.assertEqual((payload['cards'], payload['blocks']), ([], []))

    def test_punches_are_not_offered_to_finance(self):
        """Finance reads no punches: the menu opened the overview instead, without a word. The
        Operations Manager reads them."""
        menu = self.env.ref('retail_attendance_analytics.menu_analytics_punches')
        Menu = self.env['ir.ui.menu']
        finance = self._user('rc_rp_punch_finance', 'ar_hr.group_finance_manager')
        self.assertNotIn(menu.id, Menu.with_user(finance)._visible_menu_ids())
        operations = self._user('rc_rp_punch_operations', 'ar_hr.group_operations_manager')
        self.assertIn(menu.id, Menu.with_user(operations)._visible_menu_ids())
        self.assertIn(menu.id, Menu.with_user(
            self._user('rc_rp_punch_hr', 'hr.group_hr_user'))._visible_menu_ids())
