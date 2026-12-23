"""The punch screen at a glance: the time on the reader's clock, its day in
words, and the person's other scans that day."""
from datetime import datetime

from odoo.tests import tagged

from odoo.addons.ar_attendance.tests.common import RetailAttendanceCase


@tagged('post_install', '-at_install')
class TestPunchDisplay(RetailAttendanceCase):

    def test_the_punch_shows_its_time_and_the_days_other_scans(self):
        employee = self._employee("Display Employee")
        device = self._device()
        self._enrol(device, '501', employee)
        # 06:04 and 15:40 UTC on 13 October 2026 are 09:04 and 18:40 in Cairo; a scan just past
        # Cairo midnight (20:30 UTC the day before is 23:30 here) is another day.
        morning = self._punch(device, '501', datetime(2026, 10, 13, 6, 4))
        evening = self._punch(device, '501', datetime(2026, 10, 13, 15, 40))
        self._punch(device, '501', datetime(2026, 10, 12, 20, 30))
        evening.invalidate_recordset()
        self.assertEqual(evening.employee_id, employee)

        cairo = evening.with_context(tz='Africa/Cairo', lang='en_US')
        self.assertEqual(cairo.retail_clock, "6:40 م")
        self.assertIn("13", cairo.retail_day_words)
        self.assertIn("Tuesday", cairo.retail_day_words)
        self.assertEqual(cairo.retail_day_punch_ids, morning | evening)
