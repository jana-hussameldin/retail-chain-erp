"""absences "+953%" against weeks before the absence rule existed. A figure is
compared only with a period that began after its rule did, and the comparison comes back by
itself once both periods are covered."""
from datetime import date

from odoo.tests import TransactionCase, tagged


@tagged('post_install', '-at_install')
class TestNoEarlyComparison(TransactionCase):

    def test_a_period_from_before_the_rule_is_not_compared(self):
        Day = self.env['retail.attendance.day']
        self.assertFalse(Day._retail_comparable('absent', date(2026, 8, 21)))
        self.assertFalse(Day._retail_comparable('late_minutes', date(2026, 8, 21)))
        self.assertFalse(Day._retail_comparable('deduction_days', date(2026, 10, 21)),
                         "an absence cost a day and a half until 21 November 2026")
        self.assertFalse(Day._retail_comparable('attendance_deduction_days', date(2026, 11, 20)))
        self.assertTrue(Day._retail_comparable('absent', date(2026, 11, 21)))
        self.assertTrue(Day._retail_comparable('late', date(2026, 9, 21)))
        self.assertTrue(Day._retail_comparable('days', date(2025, 1, 1)),
                        "a figure no rule decides is always compared")

    def test_the_month_cards_say_so_instead_of_a_percentage(self):
        Dashboard = self.env['retail.dashboard']
        early = Dashboard._month_attendance_cards(
            date(2026, 9, 21), date(2026, 10, 20), date(2026, 8, 21), date(2026, 9, 13), [])
        later = Dashboard._month_attendance_cards(
            date(2027, 1, 21), date(2027, 2, 20), date(2026, 12, 21), date(2027, 1, 20), [])
        for card in early:
            self.assertTrue(card['no_compare'], card['key'])
            self.assertIsNone(card['delta'], card['key'])
        for card in later:
            self.assertFalse(card['no_compare'], card['key'])
