"""HR's change to a leave balance: an opening balance or a correction, kept as
an adjustment of its own rather than a number typed over the computed one."""
from datetime import date
from unittest.mock import patch

from odoo.exceptions import AccessError, ValidationError
from odoo.tests import new_test_user, tagged

from .common import RetailLeaveCase

ON = date(2026, 9, 1)


@tagged('post_install', '-at_install')
class TestLeaveAdjustment(RetailLeaveCase):

    def setUp(self):
        super().setUp()
        self.employee = self._employee("Adjusted Person", hire_date=date(2020, 3, 10),
                                       birthday=date(1990, 1, 1))
        self.hr = new_test_user(self.env, login='rc_leave_adjust_hr',
                                groups='base.group_user,hr.group_hr_user')
        self.Adjustment = self.env['retail.leave.adjustment'].with_user(self.hr)

    def _adjust(self, **values):
        return self.Adjustment.create({'employee_id': self.employee.id, 'date': ON,
                                       'reason': "Paper file", **values})

    def _annual(self):
        return self.employee._retail_annual_balance_on(ON)

    def test_setting_the_balance_records_the_difference(self):
        self.assertEqual(self._annual(), 21.0)
        adjustment = self._adjust(method='set', target=12.5)

        self.assertEqual(adjustment.days, -8.5)
        self.assertEqual((adjustment.balance_before, adjustment.balance_after), (21.0, 12.5))
        self.assertEqual(self._annual(), 12.5)
        self.assertEqual(self.employee.retail_annual_adjusted, -8.5)
        self.assertEqual(self.employee.retail_annual_balance, 12.5)

    def test_leave_taken_afterwards_still_moves_the_balance(self):
        self._adjust(method='set', target=5.0)
        leave = self.env['hr.leave'].with_context(leave_skip_state_check=True).create({
            'employee_id': self.employee.id,
            'holiday_status_id': self.env.ref('ar_leave.leave_type_annual').id,
            'request_date_from': date(2026, 9, 6), 'request_date_to': date(2026, 9, 7)})
        self.assertEqual(self._annual(), 5.0 - leave.number_of_days)

    def test_the_balance_set_is_what_a_request_is_checked_against(self):
        self._adjust(method='set', target=1.0)
        with self.assertRaises(ValidationError):
            self.env['hr.leave'].with_context(leave_skip_state_check=True).create({
                'employee_id': self.employee.id,
                'holiday_status_id': self.env.ref('ar_leave.leave_type_annual').id,
                'request_date_from': date(2026, 9, 6), 'request_date_to': date(2026, 9, 9)})

    def test_days_are_added_or_removed(self):
        self._adjust(method='add', days=3.0)
        self._adjust(method='add', days=-1.0)
        self.assertEqual(self._annual(), 23.0)

    def test_an_import_of_two_lines_starts_each_from_the_one_before(self):
        first, second = self.Adjustment.create([
            {'employee_id': self.employee.id, 'date': ON, 'reason': "a", 'method': 'set',
             'target': 10.0},
            {'employee_id': self.employee.id, 'date': ON, 'reason': "b", 'method': 'add',
             'days': 2.0}])
        self.assertEqual((first.balance_after, second.balance_before), (10.0, 10.0))
        self.assertEqual(self._annual(), 12.0)

    def test_an_adjustment_belongs_to_its_leave_year(self):
        self._adjust(method='add', days=4.0)
        self.assertEqual(self.employee._retail_annual_balance_on(date(2026, 3, 1)), 21.0)

    def test_a_balance_does_not_go_below_zero(self):
        with self.assertRaises(ValidationError):
            self._adjust(method='add', days=-22.0)

    def test_nothing_to_adjust_is_refused(self):
        with self.assertRaises(ValidationError):
            self._adjust(method='set', target=21.0)

    def test_no_hire_date_no_leave_year(self):
        self.employee.sudo().hire_date = False
        with self.assertRaises(ValidationError):
            self._adjust(method='set', target=5.0)

    def test_an_adjustment_is_neither_edited_nor_deleted(self):
        adjustment = self._adjust(method='add', days=2.0)
        with self.assertRaises(AccessError):
            adjustment.write({'days': 5.0})
        with self.assertRaises(AccessError):
            adjustment.unlink()

    def test_a_team_leader_cannot_adjust(self):
        leader = new_test_user(self.env, login='rc_leave_adjust_leader',
                               groups='base.group_user,ar_hr.group_team_leader')
        with self.assertRaises(AccessError):
            self.env['retail.leave.adjustment'].with_user(leader).create({
                'employee_id': self.employee.id, 'date': ON, 'reason': "x", 'method': 'add',
                'days': 1.0})

    def test_the_official_holiday_balance_is_adjusted_too(self):
        earned = patch.object(type(self.env['hr.employee']), '_retail_holiday_earned',
                              lambda employee, year: 2.0)
        earned.start()
        self.addCleanup(earned.stop)

        adjustment = self._adjust(balance_type='holiday', method='set', target=5.0)

        self.assertEqual(adjustment.days, 3.0)
        self.assertEqual(self.employee._retail_holiday_available(2026), 5.0)
        self.assertEqual(self.employee.retail_holiday_adjusted, 3.0)
        self.assertEqual(self.employee.retail_holiday_balance, 5.0)
        self.assertEqual(self.employee._retail_holiday_available(2025), 2.0)
