"""The month header and the two arrows the owner asked for on top of the punches,
lateness-and-deductions and forgotten-punch screens, plus the counts each one opens."""
from datetime import date

from odoo.tests import tagged

from .common import RetailAttendanceCase


@tagged('post_install', '-at_install')
class TestAttendanceCycleBoard(RetailAttendanceCase):

    def setUp(self):
        super().setUp()
        self.Board = self.env['retail.attendance.cycle.board']
        self.branch = self._department(name="Board Branch")
        self.other_branch = self._department(name="Other Board Branch")

    def test_defaults_to_the_current_financial_month_for_the_whole_company(self):
        board = self.Board.create({})
        expected_from, expected_to = self.env.company._retail_financial_month()
        self.assertEqual(board.date_from, expected_from)
        self.assertEqual(board.date_to, expected_to)
        self.assertFalse(board.department_id)

    def test_open_current_is_idempotent(self):
        first = self.Board._retail_open_current()
        second = self.Board._retail_open_current()
        self.assertEqual(first['res_id'], second['res_id'])
        board = self.Board.browse(first['res_id'])
        # This month's company-wide board only: a copy of production has other months' too.
        self.assertEqual(self.Board.search_count([('department_id', '=', False),
                                                  ('date_from', '=', board.date_from)]), 1)

    def test_previous_and_next_cycle_move_by_one_financial_month(self):
        board = self.Board.create({'date_from': date(2026, 9, 21), 'date_to': date(2026, 10, 20)})

        previous = board.action_retail_previous_cycle()
        neighbour = self.Board.browse(previous['res_id'])
        self.assertEqual(neighbour.date_from, date(2026, 8, 21))
        self.assertEqual(neighbour.date_to, date(2026, 9, 20))

        forward = neighbour.action_retail_next_cycle()
        self.assertEqual(forward['res_id'], board.id,
                         "moving forward from the previous month must land back on the same board")

    def test_next_cycle_keeps_the_same_branch_and_does_not_duplicate_it(self):
        board = self.Board.create({
            'date_from': date(2026, 9, 21), 'date_to': date(2026, 10, 20),
            'department_id': self.branch.id})

        result = board.action_retail_next_cycle()
        neighbour = self.Board.browse(result['res_id'])
        self.assertEqual(neighbour.department_id, self.branch)

        # Asking again must find the one just made, not create a second board for the same
        # month and branch.
        again = board.action_retail_next_cycle()
        self.assertEqual(again['res_id'], neighbour.id)

    def test_counts_are_scoped_to_the_board_own_branch(self):
        device_a = self._device(department=self.branch, serial_number='BOARDA0001')
        device_b = self._device(department=self.other_branch, serial_number='BOARDB0001')
        employee_a = self._employee(name="Branch A Subject", badge=False)
        employee_a.department_id = self.branch
        employee_b = self._employee(name="Branch B Subject", badge=False)
        employee_b.department_id = self.other_branch
        self._enrol(device_a, 'A1', employee_a)
        self._enrol(device_b, 'B1', employee_b)

        self._punch(device_a, 'A1', when='2026-09-05 06:00:00')
        self._punch(device_b, 'B1', when='2026-09-05 06:00:00')
        self.env['retail.attendance.day'].create({
            'employee_id': employee_a.id, 'date': date(2026, 9, 5), 'state': 'warning'})
        self.env['retail.attendance.day'].create({
            'employee_id': employee_b.id, 'date': date(2026, 9, 5), 'state': 'warning'})

        board = self.Board.create({
            'date_from': date(2026, 8, 21), 'date_to': date(2026, 9, 20),
            'department_id': self.branch.id})

        self.assertEqual(board.punch_count, 1)
        self.assertEqual(board.exception_count, 1)
        opened = board.action_view_exceptions()
        self.assertIn(('department_id', 'in', board.department_scope_ids.ids), opened['domain'])

    def test_a_board_with_no_branch_counts_the_whole_company(self):
        # This runs against the pulled production copy locally, which genuinely has punches
        # in every past month, so the count itself cannot be pinned to an exact number -- only
        # that the one just made is among what a company-wide board opens.
        device = self._device(department=self.branch, serial_number='BOARDC0001')
        employee = self._employee(name="Whole Company Subject", badge=False)
        employee.department_id = self.branch
        self._enrol(device, 'C1', employee)
        punch = self._punch(device, 'C1', when='2026-09-05 06:00:00')

        board = self.Board.create({'date_from': date(2026, 8, 21), 'date_to': date(2026, 9, 20)})

        self.assertGreaterEqual(board.punch_count, 1)
        opened = board.action_view_punches()
        self.assertIn(punch, self.env['retail.attendance.punch'].search(opened['domain']))

    def test_the_lateness_and_deductions_rows_are_embedded_on_the_board_itself(self):
        """Owner's rule: the header and the two arrows belong on the same screen as
        the deductions themselves, not one click away -- so the board carries the actual rows,
        not only their count."""
        day = self.env['retail.attendance.day'].create({
            'employee_id': self._employee(name="Embedded Subject", badge=False).id,
            'date': date(2026, 9, 5), 'state': 'warning'})

        board = self.Board.create({'date_from': date(2026, 8, 21), 'date_to': date(2026, 9, 20)})

        self.assertIn(day, board.exception_day_ids)
        self.assertEqual(len(board.exception_day_ids), board.exception_count)

    def test_an_employee_narrows_the_board_and_moving_month_keeps_them(self):
        """Owner: pick one person and the board is their month, with the period and
        the person in the title."""
        mine = self._employee(name="Board Person", badge=False)
        theirs = self._employee(name="Board Other", badge=False)
        Day = self.env['retail.attendance.day']
        own_day = Day.create({'employee_id': mine.id, 'date': date(2026, 9, 25),
                              'state': 'deduction', 'late_minutes': 40, 'late_arrival': True,
                              'deduction_days': 0.25})
        other_day = Day.create({'employee_id': theirs.id, 'date': date(2026, 9, 25),
                                'state': 'warning'})

        board = self.Board.create({'date_from': date(2026, 9, 21), 'date_to': date(2026, 10, 20),
                                   'employee_id': mine.id})

        self.assertIn(own_day, board.exception_day_ids)
        self.assertNotIn(other_day, board.exception_day_ids)
        self.assertEqual(board.late_minutes_total, 40)
        self.assertEqual(board.deduction_days_total, 0.25)
        self.assertIn("Board Person", board.scope_label)
        self.assertTrue(board.heading)

        previous = self.Board.browse(board.action_retail_previous_cycle()['res_id'])
        self.assertEqual(previous.employee_id, mine)
        self.assertEqual(previous.date_from, date(2026, 8, 21))
