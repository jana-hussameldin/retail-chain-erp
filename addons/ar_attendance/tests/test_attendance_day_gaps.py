"""Every day in «أيام الحضور», in order.

A day nothing named -- a rest day nobody scanned on, a day nobody planned -- gets an archived
row: shown on the days list, read by nothing else, and an ordinary day the moment anything names
it.
"""
from datetime import date, datetime, timedelta
from zoneinfo import ZoneInfo

from odoo.exceptions import UserError
from odoo.tests import tagged

from .common import RetailAttendanceCase


@tagged('post_install', '-at_install')
class TestAttendanceDayGaps(RetailAttendanceCase):

    def setUp(self):
        super().setUp()
        self.shift = self.env.ref('ar_attendance.shift_morning_9_6')
        self.branch = self._department(
            "Gaps Branch", parent_id=self.env.ref('ar_hr.branches_department').id)
        self.env['retail.branch.policy'].create({
            'department_id': self.branch.id, 'shift_policy': 'roster'})
        self.employee = self._employee("Gaps Worker", department_id=self.branch.id)
        self.Day = self.env['retail.attendance.day'].sudo()
        self.Roster = self.env['retail.shift.roster']
        # 2 March worked, 3 March the roster's rest, 4 March nothing at all, 5 March worked.
        for day in (date(2026, 3, 2), date(2026, 3, 5)):
            self.Roster.create({'employee_id': self.employee.id, 'date': day,
                                'shift_type_id': self.shift.id})
            self._worked(day)
        self.Roster.create({'employee_id': self.employee.id, 'date': date(2026, 3, 3),
                            'is_rest': True})

    def _worked(self, day, start=9.0, end=18.0):
        tz = self.employee._punch_activity_timezone()

        def utc(hour):
            local = datetime.combine(day, datetime.min.time()).replace(tzinfo=tz) \
                + timedelta(hours=hour)
            return local.astimezone(ZoneInfo('UTC')).replace(tzinfo=None)

        return self.env['hr.attendance'].create({
            'employee_id': self.employee.id, 'check_in': utc(start), 'check_out': utc(end),
            'retail_shift_day': day})

    def _build(self):
        self.Day._cron_build_days(employee_ids=self.employee.ids, date_from=date(2026, 3, 2),
                                  date_to=date(2026, 3, 5))

    def _listed(self):
        """The days as the days list shows them."""
        action = self.env['ir.actions.act_window']._for_xml_id('ar_attendance.action_attendance_day')
        from odoo.tools.safe_eval import safe_eval
        return self.Day.search(safe_eval(action['domain']) + [
            ('employee_id', '=', self.employee.id), ('date', '>=', date(2026, 3, 2)),
            ('date', '<=', date(2026, 3, 5))], order='date')

    def test_every_day_is_listed_in_order(self):
        self._build()
        listed = self._listed()
        self.assertEqual(listed.mapped('date'), [date(2026, 3, 2) + timedelta(days=n)
                                                 for n in range(4)])
        self.assertEqual([(d.active, d.state) for d in listed[1:3]],
                         [(False, 'rest'), (False, 'none')])
        self.assertEqual((listed[2].deduction_days, listed[2].day_summary),
                         (0.0, "No shift or scan"))

    def test_nothing_else_counts_the_days_kept_for_the_order(self):
        self._build()
        self.assertEqual(self.Day.search([('employee_id', '=', self.employee.id)]).mapped('date'),
                         [date(2026, 3, 5), date(2026, 3, 2)])
        self.assertEqual(self.Day.search_count([('employee_id', '=', self.employee.id),
                                                ('state', '=', 'none')]), 0)

    def test_a_scan_on_an_empty_day_makes_it_an_ordinary_one(self):
        self._build()
        empty = self._listed()[2]
        self._worked(date(2026, 3, 4), 9.0, 18.5)
        self._build()
        self.assertTrue(empty.exists())
        self.assertTrue(empty.active)
        self.assertNotEqual(empty.state, 'none')
        self.assertEqual(len(self._listed()), 4)

    def test_a_day_made_by_hand_takes_the_place_of_the_empty_one(self):
        self._build()
        empty = self._listed()[2]
        made = self.Day.create({'employee_id': self.employee.id, 'date': date(2026, 3, 4),
                                'state': 'ok'})
        self.assertFalse(empty.exists())
        self.assertEqual(self._listed()[2], made)

    def test_an_empty_day_is_not_confirmed_by_hand_or_unarchived(self):
        self._build()
        empty = self._listed()[2]
        for method in ('action_confirm_by_hand', 'action_confirm_full_day'):
            with self.subTest(method=method), self.assertRaises(UserError):
                getattr(empty, method)()
        with self.assertRaises(UserError):
            empty.action_unarchive()

    def test_hr_decides_an_empty_day_and_it_counts_from_then_on(self):
        """every square of the month map opens and is decided, a rest day or a
        day before the branch's terminal worked included."""
        self._build()
        empty = self._listed()[2]
        hr = self._user_in('hr.group_hr_user', 'gaps.hr')
        empty.with_user(hr).action_open_hr_decision()
        empty.with_user(hr)._retail_set_hr_decision(
            'present', "The branch terminal was not installed yet")
        self._build()
        self.assertTrue(empty.exists())
        self.assertEqual((empty.active, empty.state, empty.hr_decision),
                         (True, 'ok', 'present'))
        self.assertIn(empty, self.Day.search([('employee_id', '=', self.employee.id)]))

        rest = self._listed()[1]
        rest.with_user(hr)._retail_set_hr_decision(
            'unexcused', "The fifth rest day this month")
        self._build()
        self.assertEqual((rest.active, rest.state, rest.deduction_days), (True, 'absent', 1.5))

    def test_a_departure_takes_the_empty_days_after_it_away(self):
        self._build()
        self.employee.sudo().departure_date = date(2026, 3, 3)
        self._build()
        self.assertEqual(self._listed().filtered(lambda d: not d.active).mapped('date'),
                         [date(2026, 3, 3)])
