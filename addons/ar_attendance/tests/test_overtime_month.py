"""The month's overtime, one row a person.

The days add up to the month -- what the scans gave, what was taken off and the value -- the
General Manager approves it once, and HR takes hours off any day of it, with the reason, until it
is paid.
"""
from datetime import date, datetime, timedelta
from zoneinfo import ZoneInfo

from odoo.exceptions import UserError
from odoo.tests import tagged

from .common import RetailAttendanceCase


@tagged('post_install', '-at_install')
class TestOvertimeMonth(RetailAttendanceCase):

    def setUp(self):
        super().setUp()
        self.shift = self.env.ref('ar_attendance.shift_morning_9_6')  # 09:00-18:00
        self.branch = self._department(
            "Month Overtime Branch", parent_id=self.env.ref('ar_hr.branches_department').id)
        self.env['retail.branch.policy'].create({
            'department_id': self.branch.id, 'shift_policy': 'roster'})
        self.employee = self._employee("Month Overtime Worker", department_id=self.branch.id)
        self.employee.sudo().write({'wage': 9000.0})
        self.operations = self._user_in('ar_hr.group_ceo', 'ot.month.ops')
        self.hr = self._user_in('hr.group_hr_user', 'ot.month.hr')
        self.Month = self.env['retail.overtime.month']

    def _day(self, day, out_hour, employee=None):
        """A day of the 09:00-18:00 shift worked to out_hour, its overtime calculated."""
        employee = employee or self.employee
        self.env['retail.shift.roster'].create({
            'employee_id': employee.id, 'date': day, 'shift_type_id': self.shift.id})
        tz = employee._punch_activity_timezone()

        def utc(hour):
            local = datetime.combine(day, datetime.min.time()).replace(tzinfo=tz) \
                + timedelta(hours=hour)
            return local.astimezone(ZoneInfo('UTC')).replace(tzinfo=None)

        record = self.env['hr.attendance'].create({
            'employee_id': employee.id, 'check_in': utc(9.0), 'check_out': utc(out_hour),
            'retail_shift_day': day})
        record._retail_calculate_overtime()
        self.assertEqual(record.retail_overtime_state, 'draft')
        return record

    def _months(self, user=None):
        # A view over the days: read again after they move, as every request does.
        self.Month.invalidate_model()
        Month = self.Month.with_user(user) if user else self.Month
        return Month.search([('employee_id', '=', self.employee.id)], order='date_to')

    # ------------------------------------------------------------------ adding up

    def test_the_month_adds_up_its_days_from_the_21st_to_the_20th(self):
        first = self._day(date(2026, 3, 2), 21.0)       # three hours
        second = self._day(date(2026, 3, 4), 20.0)      # two hours
        self._day(date(2026, 3, 22), 19.0)              # one hour, the month after

        march, april = self._months()
        self.assertEqual((march.date_from, march.date_to), (date(2026, 2, 21), date(2026, 3, 20)))
        self.assertEqual((april.date_from, april.date_to), (date(2026, 3, 21), date(2026, 4, 20)))
        self.assertEqual((march.day_count, march.calculated_hours, march.hours,
                          march.reduced_hours, march.state), (2, 5.0, 5.0, 0.0, 'draft'))
        self.assertAlmostEqual(march.amount, first.retail_overtime_amount
                               + second.retail_overtime_amount, places=2)
        self.assertEqual(march.attendance_ids, first | second)
        self.assertEqual(march.department_id, self.branch)

    # ------------------------------------------------------------------ once a month

    def test_the_general_manager_approves_the_month_once(self):
        days = self._day(date(2026, 3, 2), 21.0) | self._day(date(2026, 3, 4), 20.0)
        month = self._months()

        self.assertEqual(month.state, 'draft')
        month.with_user(self.operations).action_month_approve()
        self.assertEqual(set(days.mapped('retail_overtime_state')), {'approved'})
        self.assertEqual(days.retail_overtime_decided_by, self.operations)
        self.assertEqual(self._months().state, 'approved')

    def test_the_operations_manager_refuses_the_month_with_one_reason(self):
        days = self._day(date(2026, 3, 2), 21.0) | self._day(date(2026, 3, 4), 20.0)
        action = self._months().with_user(self.operations).action_month_refuse()
        wizard = self.env['retail.overtime.refusal.wizard'].with_user(self.operations) \
            .with_context(action['context']).create({'reason': "Not asked for this month"})
        self.assertEqual(wizard.attendance_ids, days)
        wizard.action_refuse()
        self.assertEqual(set(days.mapped('retail_overtime_state')), {'refused'})
        month = self._months()
        self.assertEqual((month.state, month.hours, month.reduced_hours), ('refused', 0.0, 5.0))

    # ------------------------------------------------------------------ HR takes hours off

    def test_hr_takes_a_whole_day_off_an_approved_month_with_the_reason(self):
        first = self._day(date(2026, 3, 2), 21.0)
        self._day(date(2026, 3, 4), 20.0)
        self._months().with_user(self.operations).action_month_approve()
        self.assertTrue(first.with_user(self.hr).retail_overtime_may_adjust)

        with self.assertRaises(UserError):
            first.with_user(self.hr)._retail_overtime_adjust(0.0, "  ")
        first.with_user(self.hr)._retail_overtime_adjust(0.0, "Waited for the bus")

        self.assertEqual((first.retail_overtime_hours, first.retail_overtime_amount,
                          first.retail_overtime_state), (0.0, 0.0, 'approved'))
        self.assertEqual(first.retail_overtime_adjusted_by, self.hr)
        self.assertTrue(first.retail_overtime_adjusted_on)
        self.assertEqual(first.retail_overtime_adjustment_reason, "Waited for the bus")
        month = self._months()
        self.assertEqual((month.calculated_hours, month.reduced_hours, month.hours,
                          month.has_reduction), (5.0, 3.0, 2.0, True))

    def test_hr_never_raises_the_hours_nor_changes_its_own(self):
        first = self._day(date(2026, 3, 2), 21.0)
        with self.assertRaises(UserError):
            first.with_user(self.hr)._retail_overtime_adjust(4.0, "More")
        self.employee.user_id = self.hr
        self.assertFalse(first.with_user(self.hr).retail_overtime_may_adjust)
        with self.assertRaises(UserError):
            first.with_user(self.hr)._retail_overtime_adjust(1.0, "My own")

    def test_a_recalculation_keeps_the_day_hr_took_off(self):
        first = self._day(date(2026, 3, 2), 21.0)
        first.with_user(self.hr)._retail_overtime_adjust(0.0, "Not asked for")
        first._retail_calculate_overtime()
        self.assertEqual((first.retail_overtime_state, first.retail_overtime_hours,
                          first.retail_overtime_calculated_hours), ('draft', 0.0, 3.0))
        self.assertEqual(self._months().reduced_hours, 3.0)

    # ------------------------------------------------------------------ the General Manager

    def test_the_general_manager_sets_the_month_in_one_figure_and_approves_it(self):
        """overtime is the General Manager's, straight from the calculation,
        and he lowers a month in one figure for all its days, latest first, with the reason."""
        first = self._day(date(2026, 3, 2), 21.0)       # 3 hours
        last = self._day(date(2026, 3, 4), 20.0)        # 2 hours
        month = self._months()
        self.assertEqual((month.state, month.hours), ('draft', 5.0))
        Attendance = self.env['hr.attendance'].with_user(self.operations)
        self.assertEqual(Attendance.search([('retail_overtime_waiting_me', '=', True),
                                            ('employee_id', '=', self.employee.id)]),
                         first | last, "the General Manager waits on every undecided day")

        action = month.with_user(self.operations).action_month_set_hours()
        wizard = self.env[action['res_model']].with_user(self.operations).with_context(
            action['context']).create({'hours': 2.5, 'reason': "Only the stocktake hours"})
        wizard.action_confirm()
        self.assertEqual((first.retail_overtime_hours, last.retail_overtime_hours),
                         (2.5, 0.0))
        self.assertIn("Only the stocktake hours", first.retail_overtime_adjustment_reason)
        self.assertEqual(first.retail_overtime_adjusted_by, self.operations)
        month = self._months()
        self.assertEqual((month.hours, month.reduced_hours), (2.5, 2.5))
        with self.assertRaises(UserError):
            month.with_user(self.operations)._retail_month_set_hours(9.0, "More")

        month.with_user(self.operations).action_month_approve()
        self.assertEqual(self._months().state, 'approved')

    def test_the_month_is_not_set_below_what_is_approved(self):
        """Review, 1 hour written on a month with 3 approved kept the 3 and said
        nothing."""
        approved = self._day(date(2026, 3, 2), 21.0)
        approved.with_user(self.operations).action_overtime_approve()
        waiting = self._day(date(2026, 3, 4), 20.0)
        month = self._months().with_user(self.operations)

        with self.assertRaises(UserError):
            month._retail_month_set_hours(1.0, "Too many")
        month._retail_month_set_hours(3.0, "The approved day alone")
        self.assertEqual((approved.retail_overtime_hours, waiting.retail_overtime_hours),
                         (3.0, 0.0))

    def test_hr_and_the_watch_only_account_do_not_approve_overtime(self):
        self._day(date(2026, 3, 2), 21.0)
        month = self._months()
        with self.assertRaises(UserError):
            month.with_user(self.hr).action_month_approve()
        with self.assertRaises(UserError):
            month.with_user(self.hr).action_month_set_hours()
        group = self.env.ref('retail_dashboard.group_watch_only', raise_if_not_found=False)
        if group:
            watcher = self._user_in('ar_hr.group_ceo', 'ot.month.watch')
            watcher.group_ids = [(4, group.id)]
            with self.assertRaises(UserError):
                month.with_user(watcher).action_month_approve()
