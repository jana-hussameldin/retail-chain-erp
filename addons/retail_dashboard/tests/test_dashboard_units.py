"""The redesigned dashboard: every card says its unit and its section, the month's
attendance shows in days and minutes, and the branch chips carry the branch's own name."""
from odoo.tests import TransactionCase, tagged


@tagged('post_install', '-at_install')
class TestDashboardUnits(TransactionCase):

    def setUp(self):
        super().setUp()
        self.Dashboard = self.env['retail.dashboard']

    def test_every_card_has_a_section_and_an_icon(self):
        overview = self.Dashboard.fetch_overview({'period': 'month'})
        for card in overview['cards']:
            with self.subTest(card=card['key']):
                self.assertIn(card['group'],
                              ('people', 'today', 'commitment', 'month', 'follow_up'))
                self.assertTrue(card['icon'])

    def test_money_days_and_minutes_are_labelled(self):
        overview = self.Dashboard.fetch_overview({'period': 'month'})
        cards = {card['key']: card for card in overview['cards']}
        self.assertEqual(cards['deductions']['unit'], 'money')
        self.assertTrue(cards['deductions']['unit_label'])
        self.assertEqual(cards['attendance_deduction_days']['unit'], 'days')
        self.assertEqual(cards['late_minutes']['unit'], 'minutes')
        self.assertTrue(cards['late_minutes']['unit_label'])

    def test_branch_chips_use_the_branch_name_without_its_parent(self):
        for chip in self.Dashboard.fetch_branches():
            with self.subTest(chip=chip['name']):
                self.assertNotIn(' / ', chip['name'])
                self.assertIn('employees', chip)

    def test_every_month_is_the_financial_month_and_the_week_starts_on_saturday(self):
        from datetime import timedelta
        company = self.env.company
        today = self.Dashboard._retail_today()
        start, end, _p1, _p2 = self.Dashboard._period_bounds({'period': 'month'})
        self.assertEqual((start, end), company._retail_financial_month(today))
        start, end, _p1, _p2 = self.Dashboard._period_bounds({'period': 'previous_month'})
        this_start = company._retail_financial_month(today)[0]
        self.assertEqual((start, end),
                         company._retail_financial_month(this_start - timedelta(days=1)))
        start, _end, _p1, _p2 = self.Dashboard._period_bounds({'period': 'week'})
        self.assertEqual(start.weekday(), 5, "Saturday")
        self.assertLessEqual(start, today)

    def test_today_is_cairo_s_day_for_a_user_with_no_timezone(self):
        """At 00:30 in Cairo it is still yesterday in UTC, and a user with no timezone of his own
        was shown yesterday's figures as today's."""
        from datetime import date

        from freezegun import freeze_time
        self.env.user.tz = False
        with freeze_time('2026-10-10 21:30:00'):   # 00:30 on the 11th in Cairo
            start, end, _p1, _p2 = self.Dashboard._period_bounds({'period': 'today'})
        self.assertEqual((start, end), (date(2026, 10, 11), date(2026, 10, 11)))

    def test_head_office_comes_first_and_punches_are_counted_as_punches(self):
        chips = self.Dashboard.fetch_branches()
        head_office = self.env.ref('hr.dep_administration', raise_if_not_found=False)
        if head_office and chips:
            self.assertEqual(chips[0]['id'], head_office.id)
        cards = {card['key']: card for card in self.Dashboard.fetch_overview({})['cards']}
        if 'unmatched_punches_today' in cards:
            self.assertEqual(cards['unmatched_punches_today']['unit'], 'punches')

    def test_unknown_today_gives_way_to_employees_with_no_fingerprint(self):
        cards = {card['key']: card for card in self.Dashboard.fetch_overview({})['cards']}
        self.assertNotIn('unknown_today', cards)
        card = cards['no_fingerprint']
        self.assertEqual(card['group'], 'follow_up')
        enrolled = self.env['retail.device.enrolment'].search([]).employee_id
        self.assertFalse(self.env['hr.employee'].search(card['domain']) & enrolled)

    def test_nobody_marked_not_expected_at_a_terminal_is_asked_for_a_number(self):
        """HR's «no fingerprint expected» is the answer for somebody whose work is not at one
        door; the card kept asking for their number every day all the same."""
        Employee = self.env['hr.employee']
        values = {'private_phone': '01012345678'}
        expected = Employee.create(dict(values, name="Card Needs A Number",
                                        identification_id='29801029900101'))
        not_expected = Employee.create(dict(values, name="Card Works Off Site",
                                            identification_id='29801029900102',
                                            no_fingerprint_expected=True))
        card = {card['key']: card for card in self.Dashboard.fetch_overview({})['cards']}[
            'no_fingerprint']
        listed = Employee.search(card['domain'])
        self.assertIn(expected, listed)
        self.assertNotIn(not_expected, listed)

    def test_the_recruitment_tab_counts_applications(self):
        overview = self.Dashboard.fetch_overview({'period': 'month'})
        cards = {card['key']: card for card in overview['recruitment']}
        for key in ('cv_received', 'applicants_pending', 'applicants_accepted',
                    'applicants_refused'):
            with self.subTest(card=key):
                self.assertIn(key, cards)
                self.assertEqual(
                    self.env['hr.applicant'].with_context(active_test=False).search_count(
                        cards[key]['domain']), cards[key]['value'])
