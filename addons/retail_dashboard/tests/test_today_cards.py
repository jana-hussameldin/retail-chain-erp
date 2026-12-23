"""Every "today" card: the number on it is exactly the rows it opens, and they are the right people.

One person for each situation, at 10:00 Cairo time on Monday (07:00 UTC):

    on time 08:00-17:00, scanned 07:55 -> in
    late in 08:00-17:00, scanned 08:45 -> in, and arrived late
    not in yet 08:00-17:00, no scan -> not in yet (the shift is running)
    night 00:00-08:00, no scan -> absent (the shift is over)
    evening 16:00-01:00, no scan -> not started yet
    rest rostered a rest day -> on leave
    nothing enrolled, nothing rostered -> unknown
"""
from freezegun import freeze_time

from odoo.tests import tagged

from odoo.addons.ar_attendance.tests.common import RetailAttendanceCase

NOW = '2026-09-21 07:00:00'
DAY = '2026-09-21'


@tagged('post_install', '-at_install')
class TestTodayCards(RetailAttendanceCase):

    def setUp(self):
        super().setUp()
        root = self.env.ref('ar_hr.branches_department')
        self.branch = self._department("Cards Branch", parent_id=root.id)
        Policy = self.env['retail.branch.policy']
        Policy.search([('department_id', '=', self.branch.id)]).unlink()
        Policy.create({'department_id': self.branch.id, 'shift_policy': 'roster'})
        self.device = self._device(department=self.branch, serial_number='CARDS0001')
        self.morning = self._shift('CARDS_MORNING', 8.0, 17.0)
        self.night = self._shift('CARDS_NIGHT', 0.0, 8.0)
        self.evening = self._shift('CARDS_EVENING', 16.0, 1.0)

        self.on_time = self._person("Cards On Time", self.morning, scan='2026-09-21 04:55:00')
        self.late_in = self._person("Cards Late In", self.morning, scan='2026-09-21 05:45:00')
        self.not_in = self._person("Cards Not In Yet", self.morning)
        self.absent = self._person("Cards Night", self.night)
        self.later = self._person("Cards Evening", self.evening)
        self.rest = self._person("Cards Rest", 'rest')
        self.nothing = self._person("Cards Nothing", None)

    def _shift(self, code, hour_from, hour_to):
        return self.env['retail.shift.type'].create({
            'name': code, 'code': '%s_%s' % (code, self.env.uid), 'hour_from': hour_from,
            'hour_to': hour_to, 'shift_family': 'morning', 'effective_date': '2024-01-01'})

    def _person(self, name, roster, scan=None):
        person = self._employee(name, department_id=self.branch.id, badge=False)
        number = 'C%s' % person.id
        self._enrol(self.device, number, person)
        if scan:
            self._punch(self.device, number, when=scan)
        if roster == 'rest':
            self.env['retail.shift.roster'].create(
                {'employee_id': person.id, 'date': DAY, 'is_rest': True})
        elif roster:
            self.env['retail.shift.roster'].create(
                {'employee_id': person.id, 'date': DAY, 'shift_type_id': roster.id})
        return person

    def _cards(self):
        with freeze_time(NOW):
            overview = self.env['retail.dashboard'].fetch_overview(
                {'period': 'today', 'branch_ids': [self.branch.id]})
            cards = {card['key']: card for card in overview['cards']}
            opened = {
                key: self.env[card['model']].search(card['domain']).employee_id
                for key, card in cards.items() if key.endswith('_today')}
        return cards, opened

    def test_each_card_counts_exactly_the_rows_it_opens(self):
        cards, opened = self._cards()

        for key, people in opened.items():
            with self.subTest(card=key):
                self.assertEqual(len(people), cards[key]['value'])

    def test_in_today(self):
        _cards, opened = self._cards()
        self.assertEqual(opened['present_today'], self.on_time | self.late_in)

    def test_arrived_late_today(self):
        _cards, opened = self._cards()
        self.assertEqual(opened['late_today'], self.late_in)

    def test_not_in_yet(self):
        """late and still not in is its own card, not folded into late."""
        cards, opened = self._cards()
        self.assertEqual(opened['not_in_today'], self.not_in)
        self.assertEqual(cards['not_in_today']['tone'], 'alert')

    def test_absent_today_only_once_the_shift_is_over(self):
        _cards, opened = self._cards()
        self.assertEqual(opened['absent_today'], self.absent)

    def test_not_started_yet(self):
        _cards, opened = self._cards()
        self.assertEqual(opened['later_today'], self.later)

    def test_on_leave_today(self):
        _cards, opened = self._cards()
        self.assertEqual(opened['leave_today'], self.rest)

    def test_unknown_today_is_left_off_the_board(self):
        # Still counted by the shared today model (the analytics app shows it); the dashboard shows
        # employees with no fingerprint number instead.
        cards, _opened = self._cards()
        self.assertNotIn('unknown_today', cards)
        today_cards = {card['key']: card for card in
                       self.env['retail.attendance.today']._retail_cards(
                           [('department_id', 'child_of', self.branch.id)])}
        self.assertIn('unknown_today', today_cards)

    def test_a_row_carries_the_scans_behind_it(self):
        self._cards()
        with freeze_time(NOW):
            row = self.env['retail.attendance.today'].search(
                [('employee_id', '=', self.late_in.id)])
            action = row.action_view_scans()

        self.assertEqual(row.scan_count, 1)
        self.assertEqual(row.late_minutes, 45)
        self.assertEqual(row.status, 'late')
        self.assertEqual(self.env[action['res_model']].search_count(action['domain']), 1)

    # ------------------------------------------------------------------ the rate

    def test_the_attendance_rate_is_present_out_of_everybody_expected_and_opens_them(self):
        """Expected so far: the two in, the night shift absent, and the one late and not in yet.
        The ring used to leave out the last, so it read 67% where every branch card read 50%."""
        self.branch.work_location_id = self.env['hr.work.location'].create(
            {'name': "Cards Location", 'address_id': self.env.company.partner_id.id})
        Today = self.env['retail.attendance.today']
        with freeze_time(NOW):
            overview = self.env['retail.dashboard'].fetch_overview(
                {'period': 'today', 'branch_ids': [self.branch.id]})
            card = next(c for c in self.env['retail.dashboard']._branch_state()
                        if c['id'] == self.branch.id)
            overall = overview['today_rate']

            self.assertEqual(overall['rate']['value'], 50)
            self.assertEqual(Today.search(overall['rate']['domain']).employee_id,
                             self.on_time | self.late_in | self.not_in | self.absent)
            self.assertEqual(card['rate'], 50)
            for key, value in (('present', 2), ('late', 1), ('not_arrived', 1), ('absent', 1)):
                with self.subTest(figure=key):
                    self.assertEqual(card[key], value)
                    self.assertEqual(Today.search_count(card['domains'][key]), value)
            self.assertEqual(Today.search_count(card['domains']['rate']), 4)
