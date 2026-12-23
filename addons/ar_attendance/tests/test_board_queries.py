"""The boards ask the database once for everybody, not once per card.

Measured on a month of a ten-branch chain: the employee cards made 487 queries for 80 people --
today's scan resolved each scanner's roster and policy alone, and the permission balance searched
each person's month alone -- and the attendance day list 183 for 80 rows. Both now cost the same
whether the screen holds five people or fifteen.
"""
from datetime import datetime, time, timedelta
from zoneinfo import ZoneInfo

from odoo.tests import tagged

from odoo.addons.ar_attendance.tests.common import RetailAttendanceCase

CAIRO = ZoneInfo('Africa/Cairo')
UTC = ZoneInfo('UTC')
# A little room for what does not scale with the rows (a rule, a cache warming): what this guards
# against is a query or two per row, which at fifteen rows is far more than this.
SLACK = 6


@tagged('post_install', '-at_install')
class TestBoardQueries(RetailAttendanceCase):

    def setUp(self):
        super().setUp()
        self.branch = self._department(name="Board Branch")
        self.device = self._device(department=self.branch, serial_number='BOARD00001')
        self.shift = self.env['retail.shift.type'].create({
            'name': 'Board 09-17', 'code': 'BOARDTEST', 'shift_family': 'fixed',
            'hour_from': 9.0, 'hour_to': 17.0, 'effective_date': '2024-01-01'})
        self.env['retail.branch.policy'].search(
            [('department_id', '=', self.branch.id)]).unlink()
        self.env['retail.branch.policy'].create({
            'department_id': self.branch.id, 'shift_policy': 'fixed',
            'fixed_shift_type_id': self.shift.id, 'rest_dayofweek': '4'})
        self.people = self.env['hr.employee']
        morning = datetime.combine(datetime.now(CAIRO).date(), time(0, 30), tzinfo=CAIRO)
        for n in range(15):
            person = self._employee(name="Board Person %s" % n, badge=False,
                                    department_id=self.branch.id)
            self._enrol(self.device, 'B%s' % n, person)
            self._punch(self.device, 'B%s' % n,
                        when=(morning + timedelta(minutes=n)).astimezone(UTC).replace(tzinfo=None))
            self.people |= person

    def _queries(self, records, fields):
        records.invalidate_recordset()
        before = self.env.cr.sql_log_count
        records.read(fields)
        return self.env.cr.sql_log_count - before

    def _assert_flat(self, small, large, fields):
        self._queries(small, fields)   # warm what is read once whatever the size
        few = self._queries(small, fields)
        many = self._queries(large, fields)
        self.assertLessEqual(many - few, SLACK,
                             "%s: %s queries for %s rows, %s for %s" % (
                                 fields, few, len(small), many, len(large)))

    def test_todays_scan_on_the_cards_does_not_cost_a_query_per_person(self):
        self._assert_flat(self.people[:5], self.people,
                          ['punch_activity_today', 'punch_activity_label'])

    def test_the_permission_balance_on_the_cards_does_not_cost_a_query_per_person(self):
        self._assert_flat(self.people[:5], self.people,
                          ['retail_permission_left_minutes'])

    def test_the_errand_on_the_day_list_does_not_cost_a_query_per_row(self):
        Day = self.env['retail.attendance.day']
        today = datetime.now(CAIRO).date()
        days = Day.create([{'employee_id': person.id, 'date': today, 'state': 'ok'}
                           for person in self.people])
        self._assert_flat(days[:5], days, ['mission_id'])
