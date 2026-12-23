"""The month close says what its button does, refuses nothing it offered, and covers a branch's
sections as they are now."""
from datetime import date

from freezegun import freeze_time

from odoo.tests import tagged

from .common import RetailAttendanceCase


@tagged('post_install', '-at_install')
class TestMonthCloseButtons(RetailAttendanceCase):

    def setUp(self):
        super().setUp()
        root = self.env.ref('ar_hr.branches_department')
        self.branch = self._department("Close Buttons Branch", parent_id=root.id)
        self.Close = self.env['retail.attendance.month.close']

    def _close(self, **values):
        return self.Close.create({'date_from': date(2026, 8, 21), 'date_to': date(2026, 9, 20),
                                  'department_id': self.branch.id, **values})

    def test_a_section_added_later_is_in_the_open_close(self):
        close = self._close()
        section = self._department("Close Buttons Section", parent_id=self.branch.id)
        self.assertIn(section, close.department_scope_ids)

    def test_hr_is_told_it_sends_and_a_month_not_over_offers_nothing(self):
        hr = self._user_in('hr.group_hr_user', 'rc_close_buttons_hr')
        close = self._close()
        with freeze_time('2026-09-30'):
            mine = close.with_user(hr)
            mine.invalidate_recordset()
            self.assertFalse(mine.retail_user_closes, "HR sends it to the GM")
            self.assertTrue(mine.retail_month_over)
        with freeze_time('2026-09-15'):
            close.invalidate_recordset()
            self.assertFalse(close.retail_month_over)
