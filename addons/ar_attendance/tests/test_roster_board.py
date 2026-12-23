"""The week as a grid: each person's seven days as the roster says them --
a shift, a rest day, a gap. Nobody outside HR and operations opens it.

is a Saturday, where the Retail Chain week starts.
"""
from datetime import date

from odoo.tests import tagged

from .common import RetailAttendanceCase


@tagged('post_install', '-at_install')
class TestRosterBoard(RetailAttendanceCase):

    def setUp(self):
        super().setUp()
        root = self.env.ref('ar_hr.branches_department')
        self.branch = self._department("Grid Branch", parent_id=root.id)
        self.hr_user = self._user_in('hr.group_hr_user', 'rc_grid_hr')
        self.alice = self._employee("Grid Alice", department_id=self.branch.id)
        self.early = self.env['retail.shift.type'].create({
            'name': 'Grid 06-15', 'code': 'GRID_EARLY_%s' % self.alice.id,
            'shift_family': 'morning', 'hour_from': 6.0, 'hour_to': 15.0,
            'effective_date': '2024-01-01'})
        Roster = self.env['retail.shift.roster']
        Roster._write_days(self.alice, [(date(2026, 1, 3), self.early, False),
                                        (date(2026, 1, 4), self.early, True)])

    def _board(self, user, department=None):
        return self.env['retail.roster.board'].with_user(user).retail_roster_board(
            (department or self.branch).id, '2026-01-05')

    def test_each_day_reads_as_the_roster_says_it(self):
        board = self._board(self.hr_user)
        self.assertEqual(board['week_start'], '2026-01-03', "snapped back to the Saturday")
        row = next(row for row in board['rows'] if row['id'] == self.alice.id)
        states = [cell['state'] for cell in row['cells']]
        self.assertEqual(states, ['shift', 'rest'] + ['missing'] * 5)
        self.assertEqual(row['cells'][0]['family'], 'morning')
        self.assertEqual(row['missing'], 5)
        self.assertTrue(board['can_edit'])

    # ------------------------------------------------------------ a branch on a fixed shift

    def test_a_team_leader_reads_no_branch_here(self):
        leader = self._employee("Grid Leader", department_id=self.branch.id)
        leader.user_id = self._user_in('ar_hr.group_team_leader', 'rc_grid_tl')
        self.branch.manager_id = leader
        board = self._board(leader.user_id)
        self.assertFalse(board['branches'])
        self.assertFalse(board['rows'])
