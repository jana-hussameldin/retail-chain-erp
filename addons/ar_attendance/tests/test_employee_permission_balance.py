"""The employee's own card shows the monthly permission balance -- used, left, and when it
renews -- read live off the same helper the day engine charges
against, so the card and the actual gate on a lateness can never show two different numbers."""
from datetime import date, timedelta

from freezegun import freeze_time

from odoo import fields
from odoo.tests import tagged

from .common import RetailAttendanceCase


@tagged('post_install', '-at_install')
class TestEmployeePermissionBalance(RetailAttendanceCase):

    def setUp(self):
        super().setUp()
        self.branch = self._department("Balance Branch")
        self.env['retail.branch.policy'].create({'department_id': self.branch.id})
        self.employee = self._employee("Balance Subject", department_id=self.branch.id)

    def _today(self):
        """Today as the balance reads it -- not date.today, which is UTC: from ten at night on
        the 20th it is already the 21st in Cairo, the first day of the next financial month."""
        return fields.Date.context_today(self.employee)

    def _charge(self, day, minutes):
        self.env['retail.attendance.day'].create({
            'employee_id': self.employee.id, 'date': day,
            'permission_used': True, 'permission_minutes_charged': minutes})

    def test_a_fresh_month_shows_the_full_balance(self):
        self.assertEqual(self.employee.retail_permission_balance_minutes, 240)
        self.assertEqual(self.employee.retail_permission_used_minutes, 0)
        self.assertEqual(self.employee.retail_permission_left_minutes, 240)

    def test_a_charge_this_month_reduces_what_is_left(self):
        self._charge(self._today(), 60)

        self.assertEqual(self.employee.retail_permission_used_minutes, 60)
        self.assertEqual(self.employee.retail_permission_left_minutes, 180)

    def test_the_balance_never_reads_negative(self):
        self._charge(self._today(), 300)

        self.assertEqual(self.employee.retail_permission_left_minutes, 0)

    def test_the_renewal_date_is_the_day_after_the_financial_month_ends(self):
        _date_from, date_to = self.env.company._retail_financial_month(self._today())

        self.assertEqual(self.employee.retail_permission_renews_on, date_to + timedelta(days=1))

    def test_on_the_first_day_of_the_month_only_today_is_charged(self):
        """22:00 UTC on the 20th is 00:00 on the 21st in Cairo: a new month, and yesterday's charge
        belongs to the month that just closed."""
        self.env.user.tz = 'Africa/Cairo'
        with freeze_time('2026-10-20 22:00:00'):
            self.assertEqual(self._today(), date(2026, 10, 21))
            self._charge(date(2026, 10, 20), 120)
            self._charge(date(2026, 10, 21), 60)
            self.employee.invalidate_recordset()

            self.assertEqual(self.employee.retail_permission_used_minutes, 60)
            self.assertEqual(self.employee.retail_permission_left_minutes, 180)
            self.assertEqual(self.employee.retail_permission_renews_on, date(2026, 11, 21))

    def test_lateness_and_requested_permissions_have_a_balance_each(self):
        today = self._today()
        self._charge(today, 50)
        self.env['retail.attendance.day'].search(
            [('employee_id', '=', self.employee.id)]).permission_requested = True
        self.assertEqual(self.employee.retail_late_balance_left, 120)
        self.assertEqual(self.employee.retail_requested_balance_left, 70)
        self.assertEqual(self.employee.retail_permission_left_minutes, 190)

    def test_an_empty_half_draws_from_the_other(self):
        split = self.env['retail.attendance.day']._retail_split_balance
        for late, requested, expected in (
                (0, 0, (0, 0)), (30, 50, (30, 50)), (150, 0, (120, 30)), (0, 200, (80, 120)),
                (150, 60, (120, 90)), (240, 0, (120, 120)), (100, 140, (120, 120)),
                (300, 10, (120, 120))):
            with self.subTest(late=late, requested=requested):
                self.assertEqual(split(240, late, requested), expected)
