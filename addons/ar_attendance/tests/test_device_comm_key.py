from unittest.mock import patch

from odoo.exceptions import AccessError
from odoo.tests import tagged

from odoo.addons.ar_attendance.tests.common import RetailAttendanceCase


@tagged('post_install', '-at_install')
class TestDeviceCommKey(RetailAttendanceCase):
    """The comm key never enters this database, so every assertion here is about the boundary
    between the server environment and the record -- including the case where the environment has
    nothing to give.

    Every serial and every key below is invented. Real ones belong in .env on the server and
    nowhere else: a test fixture is committed, and a committed secret is a published secret.
    """

    def _with_key(self, device, value):
        """Run with this terminal's key present in the environment, and only this one."""
        return patch.dict('os.environ', {device._comm_key_env_var(): value})

    def test_the_variable_name_is_derived_from_the_serial(self):
        device = self._device(serial_number='ZKT0000000001')

        self.assertEqual(device.comm_key_env_var, 'RETAIL_COMM_KEY_ZKT0000000001')

    def test_a_punctuated_serial_still_yields_a_usable_variable_name(self):
        """Whatever IT reads off a label has to survive becoming a shell variable."""
        device = self._device(serial_number='zkt-0000/000002')

        self.assertEqual(device.comm_key_env_var, 'RETAIL_COMM_KEY_ZKT_0000_000002')

    def test_an_unconfigured_terminal_reports_itself_as_awaiting_a_key(self):
        device = self._device(serial_number='NOKEY0001')

        self.assertEqual(device.comm_key_state, 'missing')
        self.assertFalse(device.comm_key)

    def test_a_configured_terminal_reads_its_key_from_the_environment(self):
        device = self._device(serial_number='HASKEY0001')

        with self._with_key(device, '000001'):
            device.invalidate_recordset(['comm_key', 'comm_key_state'])
            self.assertEqual(device.comm_key, '000001')
            self.assertEqual(device.comm_key_state, 'configured')

    def test_the_key_is_never_written_to_the_database(self):
        """The point of the whole arrangement: a database dump carries no way into the devices."""
        device = self._device(serial_number='NOTSTORED1')

        with self._with_key(device, 'topsecret'):
            device.invalidate_recordset(['comm_key'])
            self.assertEqual(device.comm_key, 'topsecret')

        self.env.cr.execute(
            "select column_name from information_schema.columns "
            "where table_name = 'retail_biometric_device'"
        )
        columns = {row[0] for row in self.env.cr.fetchall()}
        self.assertNotIn('comm_key', columns)

    def test_a_matching_key_is_accepted(self):
        device = self._device(serial_number='MATCH00001')

        with self._with_key(device, '000002'):
            self.assertTrue(device._check_comm_key('000002'))

    def test_surrounding_whitespace_does_not_defeat_the_match(self):
        """A key copied out of a spreadsheet arrives with a space on it."""
        device = self._device(serial_number='MATCH00002')

        with self._with_key(device, '000003'):
            self.assertTrue(device._check_comm_key('  000003 '))

    def test_a_wrong_key_is_refused(self):
        device = self._device(serial_number='MATCH00003')

        with self._with_key(device, '000004'):
            self.assertFalse(device._check_comm_key('000005'))

    def test_an_unconfigured_terminal_refuses_every_key(self):
        """The failure this method exists to prevent.

        Four of the terminals arrived without a comm key. If a blank expectation matched a blank
        candidate, each of those would authenticate anything that reached it -- an open door that
        looks exactly like a correctly configured one from every screen in the system.
        """
        device = self._device(serial_number='OPENDOOR01')

        self.assertFalse(device._check_comm_key(''))
        self.assertFalse(device._check_comm_key(None))
        self.assertFalse(device._check_comm_key('   '))
        self.assertFalse(device._check_comm_key('000001'))

    def test_a_non_ascii_key_is_refused_rather_than_raising(self):
        """hmac.compare_digest refuses non-ASCII str arguments with a TypeError. Comparing as str
        turned a routine rejection into a 500 the caller could trigger at will."""
        device = self._device(serial_number='NONASCII01')

        with self._with_key(device, '000001'):
            self.assertFalse(device._check_comm_key('مفتاح'))
            self.assertFalse(device._check_comm_key('﻿000001'))

    def test_a_byte_order_mark_on_the_stored_key_is_ignored(self):
        """Keys get pasted into .env from files written on Windows, which prefixes a BOM. It is
        invisible, str.strip does not remove it, and the key is then silently wrong for ever."""
        device = self._device(serial_number='BOMKEY0001')

        with self._with_key(device, '﻿000001'):
            device.invalidate_recordset(['comm_key', 'comm_key_state'])
            self.assertEqual(device.comm_key_state, 'configured')
            self.assertTrue(device._check_comm_key('000001'))

    def test_the_outstanding_terminals_can_be_listed(self):
        """"Who is IT still owing us a key for?" has to be answerable without reading any key."""
        configured = self._device(serial_number='SEARCH0001')
        outstanding = self._device(serial_number='SEARCH0002')

        with self._with_key(configured, '000001'):
            found = self.env['retail.biometric.device'].search([
                ('id', 'in', (configured + outstanding).ids),
                ('comm_key_state', '=', 'missing'),
            ])

        self.assertEqual(found, outstanding)

    def test_an_hr_officer_cannot_read_the_key(self):
        """Wiring up terminals is an IT job. Reading attendance is an HR one. The key belongs to
        the first and must not travel with the second."""
        device = self._device(serial_number='GATED00001')
        officer = self._user_in('hr.group_hr_user', 'comm.key.officer')

        with self._with_key(device, '000001'):
            as_officer = device.with_user(officer)
            # The registry itself stays readable -- it is the secret that is gated, not the row.
            self.assertTrue(as_officer.serial_number)
            with self.assertRaises(AccessError):
                as_officer.comm_key

    def test_a_device_administrator_can_read_the_key(self):
        device = self._device(serial_number='GATED00002')
        admin = self._user_in(
            'ar_attendance.group_device_administrator', 'comm.key.itadmin'
        )

        with self._with_key(device, '000001'):
            as_admin = device.with_user(admin)
            as_admin.invalidate_recordset(['comm_key'])
            self.assertEqual(as_admin.comm_key, '000001')
