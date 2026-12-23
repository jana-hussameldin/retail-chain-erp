"""Half a day of annual leave."""
from datetime import date

from odoo.tests import tagged

from .common import RetailLeaveCase


@tagged('post_install', '-at_install')
class TestHalfDayAnnual(RetailLeaveCase):

    def setUp(self):
        super().setUp()
        self.employee = self._employee("Half Day Person")
        self.employee.sudo().write({'hire_date': date(2020, 1, 1)})
        self.annual = self.env.ref('ar_leave.leave_type_annual')

    def _half_day(self, day, period='am'):
        return self.env['hr.leave'].with_context(leave_skip_state_check=True).create({
            'employee_id': self.employee.id,
            'holiday_status_id': self.annual.id,
            'request_date_from': day,
            'request_date_to': day,
            # Odoo 19 says half a day with the two ends of the request: the same half twice.
            'request_date_from_period': period,
            'request_date_to_period': period,
        })

    def test_annual_leave_is_requested_by_half_days(self):
        self.assertEqual(self.annual.request_unit, 'half_day')

    def test_half_a_day_takes_half_a_day_from_the_balance(self):
        day = date(2026, 11, 17)
        before = self.employee._retail_annual_balance_on(day)

        leave = self._half_day(day, 'am')

        self.assertEqual(leave.number_of_days, 0.5)
        self.assertEqual(self.employee._retail_annual_balance_on(day), before - 0.5)

    def test_an_afternoon_is_half_a_day_too(self):
        # The calendars here hold the day as one stretch: the afternoon read as nothing.
        self.assertEqual(self._half_day(date(2026, 11, 17), 'pm').number_of_days, 0.5)

    def test_a_day_and_a_half(self):
        leave = self.env['hr.leave'].with_context(leave_skip_state_check=True).create({
            'employee_id': self.employee.id, 'holiday_status_id': self.annual.id,
            'request_date_from': date(2026, 11, 17), 'request_date_to': date(2026, 11, 18),
            'request_date_from_period': 'pm', 'request_date_to_period': 'pm',
        })
        self.assertEqual(leave.number_of_days, 1.5)

    def test_a_type_hr_set_to_something_else_is_left_alone(self):
        self.annual.sudo().request_unit = 'hour'
        self.env['hr.leave.type']._retail_annual_half_days()
        self.assertEqual(self.annual.request_unit, 'hour')

    def test_the_other_types_still_ask_for_whole_days(self):
        self.assertEqual(self.env.ref('ar_leave.leave_type_sick').request_unit, 'day')

    def test_a_whole_day_request_ends_where_a_whole_day_ends(self):
        """The final settlement shares a leave out over its hours: an end hour taken from an
        afternoon the calendar does not have cost 0.33 of a day."""
        days = {'request_date_from': date(2026, 9, 7), 'request_date_to': date(2026, 9, 17)}
        Leave = self.env['hr.leave'].with_context(leave_skip_state_check=True)
        annual = Leave.create(dict(days, employee_id=self.employee.id,
                                   holiday_status_id=self.annual.id))
        sick = Leave.create(dict(request_date_from=date(2026, 10, 5),
                                 request_date_to=date(2026, 10, 15),
                                 employee_id=self.employee.id,
                                 holiday_status_id=self.env.ref('ar_leave.leave_type_sick').id))
        self.assertEqual(annual.date_from.time(), sick.date_from.time())
        self.assertEqual(annual.date_to.time(), sick.date_to.time())

    def test_a_morning_ends_halfway_through_the_day(self):
        morning = self._half_day(date(2026, 11, 17), 'am')
        afternoon = self._half_day(date(2026, 11, 18), 'pm')
        self.assertEqual(morning.date_to.time(), afternoon.date_from.time())
        self.assertLess(morning.date_from.time(), morning.date_to.time())
