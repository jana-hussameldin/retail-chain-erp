"""A dated task is one card per financial month while last month is still open."""
from datetime import date
from unittest.mock import patch

from odoo.tests import TransactionCase, tagged

LAST = (date(2026, 10, 21), date(2026, 11, 20))


@tagged('post_install', '-at_install')
class TestTasksByMonth(TransactionCase):

    def setUp(self):
        super().setUp()
        Employee = self.env['hr.employee']
        self.marker = 'tasks-by-month-%s' % id(self)
        for day in ('2026-11-02', '2026-11-20', '2026-11-21', '2026-11-25', '2026-11-26'):
            Employee.create({'name': self.marker, 'birthday': day})
        self.board = self.env['retail.task.board']
        self.task = self.board._task('dated', "Dated", 'hr.employee',
                                     [('name', '=', self.marker)], 'fa-check', date_field='birthday')

    def _cards(self, last):
        with patch.object(type(self.board), '_retail_open_last_month', lambda self: last):
            return {card['key']: card for card in self.board._retail_by_month([self.task])}

    def test_last_month_open_gives_two_cards_that_add_up(self):
        cards = self._cards(LAST)
        self.assertEqual(cards['dated_last_month']['count'], 2)
        self.assertEqual(cards['dated']['count'], 3)
        self.assertLess(cards['dated_last_month']['sequence'], cards['dated']['sequence'])
        self.assertEqual(cards['dated_last_month']['guide'], 'dated')

    def test_each_card_opens_its_own_month(self):
        with patch.object(type(self.board), '_retail_open_last_month', lambda self: LAST), \
                patch.object(type(self.board), '_retail_tasks', lambda self: [self._task(
                    'dated', "Dated", 'hr.employee', [('name', '=', 'tasks-by-month-x')],
                    'fa-check', date_field='birthday')]):
            action = self.board.action_open_task('dated_last_month')
        self.assertIn(('birthday', '<', date(2026, 11, 21)), action['domain'])

    def test_last_month_closed_keeps_one_card(self):
        cards = self._cards(False)
        self.assertEqual(list(cards), ['dated'])
        self.assertEqual(cards['dated']['count'], 5)

    def test_each_card_opens_on_its_own_month_button(self):
        context = {'search_default_this_month': 1}
        with patch.object(type(self.board), '_retail_open_last_month', lambda self: LAST), \
                patch.object(type(self.board), '_retail_tasks', lambda self: [self._task(
                    'dated', "Dated", 'hr.employee', [('name', '=', 'tasks-by-month-x')],
                    'fa-check', date_field='birthday', context=context)]):
            last = self.board.action_open_task('dated_last_month')['context']
            this = self.board.action_open_task('dated')['context']
        self.assertEqual((last['search_default_this_month'],
                          last['search_default_this_month_previous']), (0, 1))
        self.assertEqual((this['search_default_this_month'],
                          this['search_default_this_month_previous']), (1, 0))
