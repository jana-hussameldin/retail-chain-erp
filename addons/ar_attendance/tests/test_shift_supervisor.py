"""a violation on a branch's shift goes to whoever supervised it -- the branch
manager by day, the night manager by night -- as the roster marks it, or to the branch manager
when nobody is marked. January dates: Cairo is UTC+2 with no daylight saving then."""
from datetime import date, datetime

from odoo.tests import tagged

from .common import RetailAttendanceCase


@tagged('post_install', '-at_install')
class TestShiftSupervisor(RetailAttendanceCase):

    def setUp(self):
        super().setUp()
        self.branch = self._department(
            name="Supervisor Branch", parent_id=self.env.ref('ar_hr.branches_department').id)
        self.manager = self._employee(name="Branch Manager", badge=False,
                                      department_id=self.branch.id)
        self.branch.manager_id = self.manager
        self.night = self._employee(name="Night Manager", badge=False,
                                    department_id=self.branch.id)
        self.cashier = self._employee(name="Cashier", badge=False, department_id=self.branch.id)
        Shift = self.env['retail.shift.type']
        tag = self.branch.id
        self.day_shift = Shift.create({
            'name': 'Sup day', 'code': 'SUP_DAY_%s' % tag, 'shift_family': 'morning',
            'hour_from': 8.0, 'hour_to': 17.0, 'effective_date': '2024-01-01'})
        self.night_shift = Shift.create({
            'name': 'Sup night', 'code': 'SUP_NIGHT_%s' % tag, 'shift_family': 'evening',
            'hour_from': 16.0, 'hour_to': 2.0, 'effective_date': '2024-01-01'})
        self.Roster = self.env['retail.shift.roster']
        self.day = date(2025, 1, 11)
        self.Roster._write_days(self.manager, [(self.day, self.day_shift, False)],
                                supervisors=self.manager)
        self.Roster._write_days(self.night, [(self.day, self.night_shift, False)],
                                supervisors=self.night)
        self.Roster._write_days(self.cashier, [(self.day, self.day_shift, False)],
                                supervisors=self.manager)

    def _who(self, utc):
        return self.Roster._retail_shift_supervisor(self.branch, utc)

    def test_the_day_supervisor_takes_the_day(self):
        employee, row = self._who(datetime(2025, 1, 11, 8, 0))   # 10:00 Cairo

        self.assertEqual(employee, self.manager)
        self.assertTrue(row.is_shift_supervisor)

    def test_after_midnight_the_night_manager_still_has_it(self):
        employee, _row = self._who(datetime(2025, 1, 11, 22, 30))   # 00:30 Cairo, the 12th

        self.assertEqual(employee, self.night)

    def test_at_the_handover_the_shift_that_began_last_is_in_charge(self):
        employee, _row = self._who(datetime(2025, 1, 11, 14, 30))   # 16:30 Cairo, both on

        self.assertEqual(employee, self.night)

    def test_a_cashier_in_the_same_week_is_not_a_supervisor(self):
        cashier_row = self.Roster.search(
            [('employee_id', '=', self.cashier.id), ('date', '=', self.day)])

        self.assertFalse(cashier_row.is_shift_supervisor)

    def test_nobody_marked_falls_back_to_the_branch_manager(self):
        employee, row = self._who(datetime(2025, 1, 20, 8, 0))

        self.assertEqual(employee, self.manager)
        self.assertFalse(row)
