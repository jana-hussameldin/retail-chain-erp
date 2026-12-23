"""An attendance that fails to be created for an unexpected reason sends its scans to review with
a sentence HR can read; the exception goes to the log."""
from datetime import datetime
from unittest.mock import patch

from odoo.tests import tagged

from .common import RetailAttendanceCase


@tagged('post_install', '-at_install')
class TestPairingUnexpectedFailure(RetailAttendanceCase):

    def test_the_review_reason_is_not_a_python_error(self):
        branch = self._department("Pairing Failure Branch")
        device = self._device(department=branch)
        employee = self._employee("Pairing Failure", department_id=branch.id)
        self._enrol(device, 'PF1', employee)
        entry = self._punch(device, 'PF1', when=datetime(2026, 8, 10, 6, 0))
        exit_ = self._punch(device, 'PF1', when=datetime(2026, 8, 10, 14, 0))
        Attendance = type(self.env['hr.attendance'])

        with patch.object(Attendance, 'create', side_effect=RuntimeError("boom in the ORM")), \
                self.assertLogs('odoo.addons.ar_attendance.models.retail_attendance_pairing',
                                level='ERROR'):
            created = self.env['retail.attendance.punch']._create_attendance(
                employee, entry, exit_)

        self.assertFalse(created)
        for punch in entry | exit_:
            self.assertEqual(punch.state, 'review')
            self.assertNotIn('RuntimeError', punch.error_message)
            self.assertNotIn('boom', punch.error_message)
