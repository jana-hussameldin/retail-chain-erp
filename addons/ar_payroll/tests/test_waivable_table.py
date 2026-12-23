"""Deductions that may go: every deducted late or early day of the month with
when the person came and left against the shift, and HR waiving -- a row, or the rows ticked --
those on which the whole shift was still worked. Never by itself: «المسح يفضل بإيد HR»."""
from unittest.mock import patch

from odoo.exceptions import UserError
from odoo.tests import tagged

from odoo.addons.ar_attendance.tests.test_month_close_hub import MonthCloseHubCase


@tagged('post_install', '-at_install')
class TestWaivableTable(MonthCloseHubCase):

    def _month(self):
        """A warning, two deducted days on which the whole shift was worked, and a deducted day
        cut short: 09:40 to 16:30 against 09:00 to 17:00."""
        _short, stayed = self._late_then_stayed()
        self._worked('2026-08-05', '06:40:00', '14:50:00')
        self._worked('2026-08-06', '06:40:00', '13:30:00')
        return stayed, self._day('2026-08-05'), self._day('2026-08-06')

    def test_the_whole_shift_is_found_by_search(self):
        stayed, again, cut = self._month()
        self.assertEqual(cut.state, 'deduction')
        self.assertFalse(cut.full_shift_worked)

        found = self.Day.search([('full_shift_worked', '=', True),
                                 ('employee_id', '=', stayed.employee_id.id)])
        self.assertEqual(found, stayed | again)
        self.assertIn(cut, self.Day.search([('full_shift_worked', '=', False),
                                            ('employee_id', '=', stayed.employee_id.id)]))
        self.assertFalse(self.Day.search([('full_day_present', '=', True),
                                          ('employee_id', '=', stayed.employee_id.id)]),
                         "8:05 present is not nine hours")

    def test_a_row_says_when_and_how_much(self):
        stayed, _again, cut = self._month()
        self.assertTrue(stayed.shift_window)
        self.assertTrue(stayed.check_in_clock and stayed.check_out_clock)
        self.assertEqual(stayed.shift_cover, "Whole shift")
        self.assertEqual(cut.shift_cover, "70 min short")
        self.assertTrue(stayed.ladder_step, "how the deduction was reached")

    def test_hr_waives_the_ticked_rows_and_the_gm_hears_once(self):
        stayed, again, cut = self._month()
        with patch.object(type(self.env['res.users']), '_retail_tell_general_manager') as told:
            result = (stayed | again | cut).with_user(self.hr).action_retail_waive_full_shift_many()

        (stayed | again | cut).invalidate_recordset()
        self.assertTrue(stayed.retail_waived and again.retail_waived)
        self.assertFalse(cut.retail_waived, "a day cut short is left for its own row")
        self.assertIn('8:05', stayed.retail_waiver_id.reason)
        self.assertEqual(told.call_count, 1, "one message for the batch")
        self.assertIn('1', result['params']['message'], "the row left is named")

    def test_nothing_full_ticked_is_refused(self):
        _stayed, _again, cut = self._month()
        with self.assertRaises(UserError):
            cut.with_user(self.hr).action_retail_waive_full_shift_many()

    def test_a_team_leader_cannot_waive_the_rows(self):
        stayed, again, _cut = self._month()
        manager = self._user_in('ar_hr.group_team_leader', 'waivable.bm')
        with self.assertRaises(UserError):
            (stayed | again).with_user(manager).sudo(False).action_retail_waive_full_shift_many()

    def test_the_screen_is_on_the_menu_with_its_buttons(self):
        action = self.env.ref('ar_payroll.action_attendance_day_waivable')
        arch = self.Day.get_views([(action.view_id.id, 'list')])['views']['list']['arch']
        self.assertIn('action_retail_waive_full_shift_many', arch)
        self.assertIn('check_in_clock', arch)
        self.assertTrue(self.env.ref('ar_payroll.menu_attendance_day_waivable').active)


@tagged('post_install', '-at_install')
class TestUnrosteredDays(MonthCloseHubCase):
    """Days with no shift: nine hours waits for HR to confirm a full day, a
    row or the rows ticked; less has cost the time short, which HR may waive."""

    def _unrostered(self):
        self.env['retail.branch.policy'].search([('department_id', '=', self.branch.id)]).write(
            {'shift_policy': 'roster', 'fixed_shift_type_id': False})
        self._worked('2026-08-06', '05:00:00', '14:10:00')   # 9:10
        self._worked('2026-08-08', '05:00:00', '12:00:00')   # 7:00
        return self._day('2026-08-06'), self._day('2026-08-08')

    def test_hr_confirms_the_ticked_full_days(self):
        full, short = self._unrostered()
        self.assertEqual((full.shift_source, short.shift_source), ('unset', 'unset'))
        self.assertTrue(full.full_day_confirmable)
        self.assertFalse(short.full_day_confirmable)
        short_state = short.state

        (full | short).with_user(self.hr).action_confirm_full_day_many()

        full.invalidate_recordset()
        self.assertEqual(full.state, 'ok')
        self.assertEqual(full.full_day_confirmed_by, self.hr)
        self.assertEqual(short.state, short_state, "short of nine is not a full day")
        self.assertFalse(short.full_day_confirmed_by)

    def test_the_screen_is_on_the_menu(self):
        action = self.env.ref('ar_payroll.action_attendance_day_unrostered')
        arch = self.Day.get_views([(action.view_id.id, 'list')])['views']['list']['arch']
        self.assertIn('action_confirm_full_day_many', arch)
        self.assertIn('nine_hour_cover', arch)
