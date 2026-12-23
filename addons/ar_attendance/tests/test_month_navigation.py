"""Moving between financial months is reading.

The monthly close's arrows and the monthly board both open the neighbouring month and make its
record when it does not exist yet. Made as the user, that refused everybody who reads them and
may not create them -- HR officers, finance and the general manager -- the first time they moved
to a month nobody had opened before.
"""
from datetime import date

from odoo.exceptions import AccessError
from odoo.tests import tagged

from .common import RetailAttendanceCase


@tagged('post_install', '-at_install')
class TestMonthNavigation(RetailAttendanceCase):

    def setUp(self):
        super().setUp()
        self.branch = self._department(name="Navigation Branch")
        self.Close = self.env['retail.attendance.month.close']
        self.Board = self.env['retail.attendance.cycle.board']
        self.hr = self._user_in('hr.group_hr_user', 'nav.hr')
        self.finance = self._user_in('ar_hr.group_finance_manager', 'nav.finance')
        self.general_manager = self._user_in('ar_hr.group_ceo', 'nav.gm')

    def test_every_reader_of_the_close_moves_between_months(self):
        close = self.Close.create({'date_from': date(2026, 8, 21), 'date_to': date(2026, 9, 20),
                                   'department_id': self.branch.id})
        for role, user in (('HR officer', self.hr), ('finance', self.finance),
                           ('general manager', self.general_manager)):
            for move, month in (('action_retail_previous_cycle', date(2026, 7, 21)),
                                ('action_retail_next_cycle', date(2026, 9, 21))):
                with self.subTest(role=role, move=move):
                    action = getattr(close.with_user(user), move)()
                    neighbour = self.Close.with_user(user).browse(action['res_id'])
                    self.assertEqual(neighbour.date_from, month)
                    self.assertEqual(neighbour.state, 'open')

        self.assertEqual(self.Close.search_count([('department_id', '=', self.branch.id)]), 3,
                         "moving back and forth made a second record for the same month")

    def test_the_board_opens_for_its_readers_with_no_board_made_yet(self):
        for role, user in (('HR officer', self.hr), ('general manager', self.general_manager)):
            with self.subTest(role=role):
                self.Board.search([]).unlink()

                action = self.Board.with_user(user)._retail_open_current()
                board = self.Board.with_user(user).browse(action['res_id'])
                previous = board.action_retail_previous_cycle()

                self.assertTrue(board.heading)
                self.assertNotEqual(previous['res_id'], board.id)

    def test_somebody_who_cannot_read_boards_is_not_given_one(self):
        """Made in sudo, so the user's own right to read boards is what stands in its way."""
        branch_manager = self._user_in('ar_hr.group_team_leader', 'nav.bm')

        with self.assertRaises(AccessError):
            self.Board.with_user(branch_manager)._retail_open_current()
