"""A deducted late day whose presence covered the whole shift is waived with HR's existing waiver
.

Not a second route: the button opens retail.deduction.waive.wizard with the reason filled in,
and the waiver applies at once with the General Manager told.
"""
from unittest.mock import patch

from odoo.exceptions import UserError
from odoo.tests import tagged

from odoo.addons.ar_attendance.tests.test_month_close_hub import MonthCloseHubCase


@tagged('post_install', '-at_install')
class TestFullShiftWaiver(MonthCloseHubCase):

    def test_the_full_shift_is_waived_at_once_with_the_reason_filled_in(self):
        _short, stayed = self._late_then_stayed()
        self.assertTrue(stayed.full_shift_worked)

        action = stayed.with_user(self.hr).action_retail_waive_full_shift()
        self.assertEqual(action['res_model'], 'retail.deduction.waive.wizard')
        wizard = self.env[action['res_model']].with_user(self.hr).with_context(
            action['context']).create({})
        self.assertIn('8:05', wizard.reason, "the reason says how long was spent")
        # The window shows the day -- who, when, what was deducted -- and the time present against
        # the shift's length, a full shift reading as the whole bar.
        self.assertEqual(wizard.employee_id, stayed.employee_id)
        self.assertEqual(wizard.deduction_days, stayed.deduction_days)
        self.assertEqual(wizard.shift_covered, 100.0)
        self.assertTrue(wizard.full_shift_worked)
        with patch.object(type(self.env['res.users']), '_retail_tell_general_manager') as told:
            wizard.action_waive()

        stayed.invalidate_recordset()
        waiver = stayed.retail_waiver_id
        self.assertEqual((waiver.state, waiver.waived_by), ('confirmed', self.hr))
        self.assertTrue(stayed.retail_waived)
        self.assertEqual(told.call_count, 1, "the General Manager is told, not asked")
        self.assertEqual(stayed.state, 'deduction', "the rule's own verdict stays on the day")

    def test_a_day_short_of_the_shift_is_not_offered_it(self):
        short, _stayed = self._late_then_stayed()
        self.assertFalse(short.full_shift_worked)
        with self.assertRaises(UserError):
            short.with_user(self.hr).action_retail_waive_full_shift()

    def test_a_team_leader_cannot_waive(self):
        _short, stayed = self._late_then_stayed()
        manager = self._user_in('ar_hr.group_team_leader', 'hub.waiver.bm')
        with self.assertRaises(UserError):
            stayed.with_user(manager).sudo(False).action_retail_waive_full_shift()

    def test_the_day_form_offers_the_button(self):
        arch = self.Day.get_views([(False, 'form')])['views']['form']['arch']
        self.assertIn('action_retail_waive_full_shift', arch)

    def test_the_list_says_why_in_words(self):
        arch = self.Day.get_views([(False, 'list')])['views']['list']['arch']
        self.assertIn('Full shift worked', arch)
        self.assertNotIn('string="Waive"', arch)
