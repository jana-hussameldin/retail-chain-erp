"""The absences still waiting, one financial month at a time.

This month on its card, «في انتظارك» whoever it waits on; last month on a card of its own, first,
while that month is still open and something in it waits -- never added into this month's figure.
"""
from datetime import date
from unittest import SkipTest

from freezegun import freeze_time

from odoo.tests import tagged

from odoo.addons.ar_attendance.tests.common import RetailAttendanceCase

# Ten years ahead: staging runs these on a copy of production, whose own absences and closes fill
# this year's months and were counted with the test's own.
TODAY = '2036-10-24 09:00:00'          # 12:00 in Cairo, in the month 21 October to 20 November


@tagged('post_install', '-at_install')
class TestAbsenceMonthCards(RetailAttendanceCase):

    def setUp(self):
        super().setUp()
        if 'retail.absence.review' not in self.env:
            raise SkipTest("Time Off (ar_leave) is not installed")
        self.Dashboard = self.env['retail.dashboard']
        location = self.env['hr.work.location'].create(
            {'name': "Absence Card Branch", 'address_id': self.env.company.partner_id.id})
        self.branch = self._department("Absence Card Branch", work_location_id=location.id,
                                       parent_id=self.env.ref('ar_hr.branches_department').id)
        self.employee = self._employee("Absence Card Person", department_id=self.branch.id,
                                       badge=False)
        self.filters = {'branch_ids': [self.branch.id]}
        self.Review = self.env['retail.absence.review'].sudo()

    def _absent(self, day, state='submitted'):
        record = self.env['retail.attendance.day'].sudo().create(
            {'employee_id': self.employee.id, 'date': day, 'state': 'absent',
             'deduction_days': 1.5})
        self.Review._retail_sync(employee_ids=self.employee.ids)
        review = self.Review.search([('day_id', '=', record.id)])
        if state != 'submitted':
            review.write({'classification': 'unexcused', 'state': state})
        return review

    def _cards(self, period='month'):
        with freeze_time(TODAY):
            overview = self.Dashboard.fetch_overview(dict(self.filters, period=period))
        return {card['key']: card for card in overview['cards']}

    def test_this_month_counts_what_waits_on_anybody(self):
        self._absent(date(2036, 10, 22))
        self._absent(date(2036, 10, 23))
        self._absent(date(2036, 10, 20))                     # last month's

        card = self._cards()['absence_to_classify']

        self.assertEqual(card['value'], 2, "this month only")
        self.assertEqual(card['unit_label'], "waiting for you")
        self.assertIn('2036', card['range'])
        self.assertIn("28", card["sub"], "24 October to 20 November, both counted")

    def test_last_month_waits_on_a_card_of_its_own_first(self):
        self._absent(date(2036, 10, 20))
        self._absent(date(2036, 9, 21))
        self._absent(date(2036, 10, 22))

        cards = self._cards()
        keys = [key for key in cards if key.startswith('absence_')]

        self.assertEqual(keys, ['absence_last_month', 'absence_to_classify'])
        self.assertEqual(cards['absence_last_month']['value'], 2)
        self.assertEqual(cards['absence_to_classify']['value'], 1)
        domain = cards['absence_last_month']['domain']
        self.assertIn(('date', '>=', date(2036, 9, 21)), domain)
        self.assertIn(('date', '<=', date(2036, 10, 20)), domain)

    def test_last_month_leaves_once_nothing_waits(self):
        review = self._absent(date(2036, 10, 20))
        review.write({'classification': 'unexcused', 'state': 'approved',
                      'outcome': 'unexcused'})

        self.assertNotIn('absence_last_month', self._cards())

    def test_last_month_leaves_once_it_is_closed(self):
        self._absent(date(2036, 10, 20))
        self.env['retail.attendance.month.close'].sudo().create(
            {'date_from': date(2036, 9, 21), 'date_to': date(2036, 10, 20)}).sudo().write(
            {'state': 'closed'})

        self.assertNotIn('absence_last_month', self._cards())

    def test_the_previous_month_chosen_above_is_the_one_card(self):
        self._absent(date(2036, 10, 20))

        cards = self._cards('previous_month')

        self.assertNotIn('absence_last_month', cards)
        self.assertEqual(cards['absence_to_classify']['value'], 1)
