"""The month close as the place the month is settled from.

.
Every figure and every step of the close opens exactly the records it counts, in the quick list,
and a deducted day says how long was spent against the shift. The waiver of a full shift is
ar_payroll's (test_full_shift_waiver).

August 2026 in Cairo is UTC+3: a scan stored at 06:40 UTC is 09:40 on the wall.
"""
from datetime import date, datetime

from lxml import etree

from odoo.exceptions import UserError
from odoo.tests import tagged

from .common import RetailAttendanceCase


class MonthCloseHubCase(RetailAttendanceCase):
    """A branch on a fixed 09:00 to 17:00 shift with no permission balance, so the first late
    day is a warning and the second a deduction. ar_payroll's waiver tests build on it."""

    def setUp(self):
        super().setUp()
        root = self.env.ref('ar_hr.branches_department')
        self.branch = self._department("Hub Branch", parent_id=root.id)
        self.device = self._device(department=self.branch, serial_number='HUB0001')
        self.employee = self._employee(name="Hub Employee", badge=False)
        self.employee.department_id = self.branch
        self._enrol(self.device, 'H1', self.employee)
        self.shift = self.env['retail.shift.type'].create({
            'name': 'Hub 09-17', 'code': 'HUB_%s' % self.employee.id,
            'shift_family': 'fixed', 'hour_from': 9.0, 'hour_to': 17.0,
            'effective_date': '2024-01-01',
        })
        self.env['retail.branch.policy'].search(
            [('department_id', '=', self.branch.id)]).unlink()
        # No permission balance: the first late day is a warning, the second a deduction.
        self.env['retail.branch.policy'].create({
            'department_id': self.branch.id, 'shift_policy': 'fixed',
            'fixed_shift_type_id': self.shift.id, 'rest_dayofweek': '4',
            'permission_balance_minutes': 0,
        })
        self.Punch = self.env['retail.attendance.punch']
        self.Day = self.env['retail.attendance.day']
        self.Close = self.env['retail.attendance.month.close']
        self.hr = self._user_in('hr.group_hr_user', 'hub.hr')

    def _worked(self, day, in_utc, out_utc):
        self._punch(self.device, 'H1', when='%s %s' % (day, in_utc))
        self._punch(self.device, 'H1', when='%s %s' % (day, out_utc))
        self.Punch._cron_build_attendances(employee_ids=self.employee.ids)
        self.Day._cron_build_days(employee_ids=self.employee.ids,
                                  date_from=date(2026, 8, 1), date_to=date(2026, 8, 10))

    def _day(self, day):
        return self.Day.search([('employee_id', '=', self.employee.id), ('date', '=', day)])

    def _late_then_stayed(self):
        """A late day that cost a warning, then a late day on which the whole shift was still
        worked: 09:40 to 17:45 against 09:00 to 17:00."""
        self._worked('2026-08-03', '06:30:00', '14:00:00')
        self._worked('2026-08-04', '06:40:00', '14:45:00')
        return self._day('2026-08-03'), self._day('2026-08-04')

    def _close(self):
        return self.Close.create({'date_from': date(2026, 7, 21), 'date_to': date(2026, 8, 20),
                                  'department_id': self.branch.id})



@tagged('post_install', '-at_install')
class TestMonthCloseHub(MonthCloseHubCase):

    # ------------------------------------------------------------ the time against the shift

    def test_a_deducted_day_says_how_long_was_spent_against_the_shift(self):
        short, stayed = self._late_then_stayed()
        self.assertEqual(stayed.state, 'deduction')
        self.assertAlmostEqual(stayed.shift_presence_hours, 7 + 20 / 60, places=4)
        self.assertIn('8:05', stayed.shift_time_summary)
        self.assertIn('8:00', stayed.shift_time_summary)
        self.assertIn('7:20', stayed.shift_time_summary)
        self.assertTrue(stayed.full_shift_worked)
        self.assertEqual(short.state, 'warning')
        self.assertFalse(short.full_shift_worked, "7:30 of an 8-hour shift is not a full shift")

    def test_an_absent_day_says_nothing_was_spent(self):
        self.env['retail.shift.roster'].create({
            'employee_id': self.employee.id, 'date': '2026-08-05',
            'shift_type_id': self.shift.id})
        self.Day._cron_build_days(employee_ids=self.employee.ids)
        absent = self._day('2026-08-05')
        self.assertEqual(absent.state, 'absent')
        self.assertIn('0:00', absent.shift_time_summary)
        self.assertFalse(absent.full_shift_worked)

    # ------------------------------------------------------------ confirmation by hand

    def test_a_forgotten_punch_is_not_sent_to_the_gm_twice(self):
        """The existing confirmation by hand let HR queue the same scans twice; the second could
        only fail, in the General Manager's hands, once the first was confirmed."""
        punch = self._punch(self.device, 'H1', when=datetime(2026, 8, 6, 6, 0, 0))
        punch.write({'employee_id': self.employee.id, 'state': 'review'})
        Wizard = self.env['retail.manual.attendance.wizard'].with_user(self.hr)
        values = {'note': "Terminal lost the check-out.",
                  'check_in': datetime(2026, 8, 6, 6, 0, 0),
                  'check_out': datetime(2026, 8, 6, 14, 0, 0),
                  'punch_ids': [(6, 0, punch.ids)], 'employee_id': self.employee.id}
        Wizard.with_context(active_ids=punch.ids).create(values).action_confirm()
        with self.assertRaises(UserError):
            Wizard.with_context(active_ids=punch.ids).create(values).action_confirm()

    # ------------------------------------------------------------ every figure opens its rows

    def test_days_deducted_opens_the_deducted_days_only(self):
        short, stayed = self._late_then_stayed()
        close = self._close()
        self.assertEqual(close.deduction_days_total, stayed.deduction_days)

        action = close.action_view_deducted_days()

        self.assertEqual(self.Day.search(action['domain']), stayed)
        everything = self.Day.search(close.action_view_days()['domain'])
        self.assertIn(short, everything)

    def test_every_step_opens_its_records_in_the_quick_list(self):
        self._late_then_stayed()
        stray = self._punch(self.device, 'NOBODY', when=datetime(2026, 8, 7, 6, 0, 0))
        close = self._close()
        self.assertEqual(close.unmatched_punch_count, 1)
        self.assertEqual(dict(close._retail_close_checks())["Punches with no employee"], 1)

        actions = {
            'retail.attendance.day': close.action_view_days(),
            'retail.attendance.punch': close.action_view_unmatched_punches(),
            'hr.attendance': close.action_view_pending_overtime(),
        }
        self.assertEqual(self.Punch.search(actions['retail.attendance.punch']['domain']),
                         stray)
        for model, action in actions.items():
            with self.subTest(model=model):
                self.assertEqual(action['res_model'], model)
                view_id = action['views'][0][0]
                arch = self.env[model].get_views([(view_id, 'list')])['views']['list']['arch']
                self.assertEqual(etree.fromstring(arch).get('js_class'), 'retail_quick_list')

    def test_a_step_its_reader_cannot_open_says_so_instead_of_failing(self):
        close = self._close()
        finance = self._user_in('ar_hr.group_finance_manager', 'hub.finance')
        action = close.with_user(finance).action_view_unmatched_punches()
        self.assertEqual(action['type'], 'ir.actions.client')

    def test_the_close_form_renders_with_every_step(self):
        arch = etree.fromstring(self.Close.get_views([(False, 'form')])['views']['form']['arch'])
        names = {button.get('name') for button in arch.iter('button')}
        for method in ('action_view_deducted_days', 'action_view_unmatched_punches',
                       'action_view_missing_punch_days', 'action_view_pending_overtime'):
            self.assertIn(method, names)
