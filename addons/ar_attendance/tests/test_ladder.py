from datetime import date

from lxml import etree

from odoo.tests import tagged
from odoo.tools.safe_eval import safe_eval

from odoo.addons.ar_attendance.tests.common import RetailAttendanceCase


@tagged('post_install', '-at_install')
class TestLadder(RetailAttendanceCase):
    """The tabs of "Attendance and Deductions" each hold their own days, and every late day says
    where it sits on the ladder.

    August 2026 in Cairo is UTC+3: 06:30 UTC is 09:30 on the wall, half an hour late for a 09:00
    shift. Four late days spend the 240-minute balance an hour at a time, the fifth is the
    warning, the sixth a quarter day and the seventh, over an hour late, half a day."""

    def setUp(self):
        super().setUp()
        self.branch = self._department(name="Ladder Branch")
        self.device = self._device(department=self.branch, serial_number='LADDER0001')
        self.employee = self._employee(name="Ladder Subject", badge=False)
        self.employee.department_id = self.branch
        self._enrol(self.device, 'L1', self.employee)
        shift = self.env['retail.shift.type'].create({
            'name': 'Ladder 09-17', 'code': 'LADDER_%s' % self.employee.id,
            'shift_family': 'fixed', 'hour_from': 9.0, 'hour_to': 17.0,
            'effective_date': '2024-01-01',
        })
        self.env['retail.branch.policy'].search(
            [('department_id', '=', self.branch.id)]).unlink()
        self.env['retail.branch.policy'].create({
            'department_id': self.branch.id, 'shift_policy': 'fixed',
            'fixed_shift_type_id': shift.id, 'rest_dayofweek': '4',
        })
        self.Day = self.env['retail.attendance.day']
        late = {'2026-08-01': '06:30:00', '2026-08-02': '06:30:00', '2026-08-03': '06:30:00',
                '2026-08-04': '06:30:00', '2026-08-05': '06:30:00', '2026-08-06': '06:30:00',
                '2026-08-08': '07:10:00'}
        for day, arrival in late.items():
            self._punch(self.device, 'L1', when='%s %s' % (day, arrival))
            self._punch(self.device, 'L1', when='%s 14:00:00' % day)
        # One scan only: a forgotten punch.
        self._punch(self.device, 'L1', when='2026-08-09 06:00:00')
        self.env['retail.attendance.punch']._cron_build_attendances(
            employee_ids=self.employee.ids)
        self.Day._cron_build_days(employee_ids=self.employee.ids)

    def _day(self, day):
        return self.Day.search([('employee_id', '=', self.employee.id), ('date', '=', day)])

    def _tab(self, name):
        """The days a quick-bar tab lists: the search view's own filter, read from the arch."""
        arch = self.Day.get_views([(self.env.ref('ar_attendance.view_attendance_day_search').id,
                                    'search')])['views']['search']['arch']
        node = etree.fromstring(arch).xpath("//filter[@name='%s']" % name)[0]
        return self.Day.search(safe_eval(node.get('domain'))
                               + [('employee_id', '=', self.employee.id)])

    def test_each_tab_holds_its_own_days(self):
        forgotten = self._day('2026-08-09')
        self.assertTrue(forgotten.missing_punch)
        self.assertIn(forgotten.state, ('warning', 'deduction'))

        late = self._tab('exceptions')
        self.assertNotIn(forgotten, late, "a forgotten punch is not a late day")
        self.assertEqual(len(late), 7)
        self.assertEqual(self._tab('missing'), forgotten)
        self.assertEqual(self._tab('permission'), late.filtered('permission_used'))

    def test_every_late_day_says_where_it_is_on_the_ladder(self):
        first = self._day('2026-08-01')
        self.assertEqual(first.state, 'permission')
        self.assertEqual(first.ladder_step,
                         "Permission: 60 min from the balance, 180 of 240 min left")
        self.assertEqual(self._day('2026-08-04').ladder_step,
                         "Permission: 60 min from the balance, 0 of 240 min left")
        self.assertEqual(self._day('2026-08-05').ladder_step,
                         "Balance used up (0 min left): warning, violation no. 1")
        self.assertEqual(self._day('2026-08-06').ladder_step,
                         "Violation no. 2: a quarter day deducted (under an hour)")
        self.assertEqual(self._day('2026-08-08').ladder_step,
                         "Violation no. 3: half a day deducted (an hour or more)")
        self.assertEqual(self._day('2026-08-09').ladder_step, "Forgotten punch no. 1: warning")

    def test_the_day_form_shows_the_month_in_order(self):
        day = self._day('2026-08-06')
        self.assertEqual(day.month_ladder_ids.mapped('date'), [
            date(2026, 8, 1), date(2026, 8, 2), date(2026, 8, 3), date(2026, 8, 4),
            date(2026, 8, 5), date(2026, 8, 6), date(2026, 8, 8), date(2026, 8, 9)])

    def test_the_month_summary_carries_the_ladder_totals(self):
        lines = {line['key']: line['value'] for line in self.employee.retail_month_summary(
            '2026-07-21', '2026-08-20')}
        self.assertEqual(lines['late_days'], 7)
        self.assertEqual(lines['forgotten'], 1)
        self.assertEqual(lines['absent'], 0)
        self.assertEqual(lines['warnings'], 2)
        self.assertEqual(lines['permission_left'], 0)
        self.assertEqual(lines['deducted'], "0.75")

    def test_the_cycle_board_counts_the_month_and_lists_only_late_days(self):
        board = self.env['retail.attendance.cycle.board'].create({
            'date_from': date(2026, 7, 21), 'date_to': date(2026, 8, 20),
            'employee_id': self.employee.id})
        self.assertNotIn(self._day('2026-08-09'), board.exception_day_ids)
        self.assertEqual(board.late_day_total, 7)
        self.assertEqual(board.forgotten_total, 1)
        self.assertEqual(board.absent_total, 0)
        self.assertEqual(board.warning_total, 2)
        self.assertEqual(board.deduction_days_total, 0.75)
