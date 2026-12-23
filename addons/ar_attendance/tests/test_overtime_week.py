"""The week on the overtime screen: Saturday to Friday around the day, a row a
day, so whoever decides a rest day worked can see the seven days it was raised on."""
from odoo.tests import tagged

from . import test_overtime as base
from . import test_overtime_rest_day as rest
from .common import RetailAttendanceCase

WEEK, TUESDAY = rest.WEEK, rest.TUESDAY


@tagged('post_install', '-at_install')
class TestOvertimeWeek(RetailAttendanceCase):

    _branch = base.TestOvertime._branch
    _policy = base.TestOvertime._policy
    _roster = base.TestOvertime._roster
    _attendance = base.TestOvertime._attendance
    _branch_employee = base.TestOvertime._branch_employee
    _week = rest.TestOvertimeRestDay._week

    def setUp(self):
        super().setUp()
        self.branches_root = self.env.ref('ar_hr.branches_department')
        self.shift = self.env.ref('ar_attendance.shift_morning_9_6')

    def _built(self, employee, **kwargs):
        days = self._week(employee, **kwargs)
        self.env['retail.attendance.day']._cron_build_days(
            employee_ids=employee.ids, date_from=WEEK[0], date_to=WEEK[-1])
        return days

    def test_the_rest_day_shows_its_whole_week(self):
        employee, _dept = self._branch_employee()
        days = self._built(employee)
        week = days[TUESDAY].retail_overtime_week

        self.assertEqual([row['date'] for row in week['rows']], [str(day) for day in WEEK],
                         "Saturday to Friday, a row a day")
        self.assertTrue(week['all_worked'])
        self.assertEqual(week['total'], '56:00', "seven days of 09:00-17:00")
        this = [row for row in week['rows'] if row['this']]
        self.assertEqual([row['date'] for row in this], [str(TUESDAY)])
        self.assertEqual(this[0]['tags'][0]['kind'], 'this')
        self.assertTrue(all(row['in'] and row['out'] and row['worked'] == '8:00'
                            for row in week['rows']))

    def test_the_roster_rest_is_named(self):
        employee, _dept = self._branch_employee()
        days = self._built(employee)
        rows = {row['date']: row for row in days[TUESDAY].retail_overtime_week['rows']}

        self.assertNotEqual(rows[str(TUESDAY)]['shift'], rows[str(WEEK[0])]['shift'],
                            "the rest day reads as the rest, the others as their shift")

    def test_a_day_not_worked_reads_as_such(self):
        employee, _dept = self._branch_employee()
        days = self._built(employee, worked=[day for day in WEEK if day != WEEK[2]])
        week = days[WEEK[0]].retail_overtime_week
        row = week['rows'][2]

        self.assertFalse(week['all_worked'])
        self.assertFalse(row['in'] or row['out'] or row['worked'])
        self.assertTrue(row['tags'], "every row says what the day was")

    def test_a_record_confirmed_by_hand_is_flagged(self):
        employee, _dept = self._branch_employee()
        days = self._built(employee)
        days[WEEK[1]].retail_manually_confirmed = True
        days[TUESDAY].invalidate_recordset(['retail_overtime_week'])
        row = days[TUESDAY].retail_overtime_week['rows'][1]

        self.assertIn('hand', [tag['kind'] for tag in row['tags']])

    def test_scans_open_the_day(self):
        employee, _dept = self._branch_employee()
        days = self._built(employee)

        action = days[TUESDAY].action_overtime_week_scans(str(WEEK[1]))

        self.assertEqual(action['res_model'], 'retail.attendance.punch')
        self.assertIn(('employee_id', '=', employee.id), action['domain'])
