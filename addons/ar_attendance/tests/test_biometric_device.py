from psycopg2 import IntegrityError

from odoo.exceptions import ValidationError
from odoo.tests import tagged
from odoo.tools import mute_logger

from odoo.addons.ar_attendance.tests.common import RetailAttendanceCase


@tagged('post_install', '-at_install')
class TestBiometricDevice(RetailAttendanceCase):

    def test_a_device_belongs_to_a_branch(self):
        branch = self._department(name="Maryoutia")
        device = self._device(department=branch, name="Front door")

        self.assertEqual(device.department_id, branch)

    @mute_logger('odoo.sql_db')
    def test_two_devices_cannot_share_a_serial(self):
        """The serial is how a punch is traced back to a terminal, so a shared one is untraceable."""
        self._device(serial_number='DUPLICATE-1')

        with self.assertRaises(IntegrityError):
            self._device(serial_number='DUPLICATE-1')
            self.env.flush_all()

    def test_a_blank_serial_is_refused(self):
        """required=True still admits whitespace, which would match every unconfigured device."""
        with self.assertRaises(ValidationError):
            self._device(serial_number='   ')

    def test_last_seen_is_stamped_when_punches_arrive(self):
        """A branch that goes quiet is the failure this field exists to expose."""
        device = self._device()
        self.assertFalse(device.last_seen)

        self._punch(device, 'ANY-ID')

        self.assertTrue(device.last_seen)

    def test_punch_count_reflects_reality(self):
        device = self._device()
        self._punch(device, 'A', when='2026-08-01 08:00:00')
        self._punch(device, 'B', when='2026-08-01 09:00:00')
        device.invalidate_recordset()

        self.assertEqual(device.punch_count, 2)
