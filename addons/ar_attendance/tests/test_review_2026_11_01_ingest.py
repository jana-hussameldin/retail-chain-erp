"""The scan intake findings of the review of.

I2 a terminal's log sent again finds the scans whose time was corrected here
I3 a badge number enrols only on a terminal of the employee's own branch
I4 the terminal log check counts archived scans, and corrected ones at the terminal's time
"""
import hashlib
import json
from datetime import datetime

from odoo.tests import tagged

from odoo.addons.ar_attendance.controllers.main import RetailAttendanceAgent
from odoo.addons.ar_attendance.tests.common import RetailAttendanceCase


@tagged('post_install', '-at_install')
class TestTerminalLogAndCorrectedScans(RetailAttendanceCase):
    """I2 and I4: what the terminal holds is what it recorded, whatever was done here since."""

    def setUp(self):
        super().setUp()
        self.device = self._device(serial_number='REVIEW1101')
        self.Punch = self.env['retail.attendance.punch']

    def _delivered(self, number, when):
        return self._punch(self.device, number, when=when, raw_payload=json.dumps(
            {'device_user_id': number, 'timestamp': when, 'punch_type': 'unknown'}))

    def _correct_by_sql(self, punch, when):
        """How the clocks of were put right: punch_time moved in place, in SQL."""
        self.env.flush_all()
        self.env.cr.execute("UPDATE retail_attendance_punch SET punch_time = %s WHERE id = %s",
                            (when, punch.id))
        self.Punch.invalidate_model(['punch_time'])
        self.env['ir.config_parameter'].sudo().set_param(
            'ar_attendance.terminal_time_backfilled', False)
        self.Punch._retail_backfill_terminal_time()

    def _store(self, records):
        return RetailAttendanceAgent()._store(self.env, self.device, records)

    @staticmethod
    def _digest(keys):
        keys = sorted(keys)
        times = [key.split('|')[1] for key in keys]
        return {'count': len(keys), 'first': min(times), 'last': max(times),
                'digest': hashlib.sha256("\n".join(keys).encode('utf-8')).hexdigest()}

    def test_a_scan_corrected_here_is_a_duplicate_when_the_log_is_sent_again(self):
        punch = self._delivered('41', '2026-10-30 07:05:00')
        self._correct_by_sql(punch, '2026-10-30 06:05:00')

        verdict = self._store([{'device_user_id': '41', 'timestamp': '2026-10-30 07:05:00'}])

        self.assertEqual((verdict['accepted'], verdict['duplicates']), (0, 1),
                         "the terminal's original time came back as a second scan")
        self.assertEqual(self.Punch.search_count([('device_id', '=', self.device.id)]), 1)

    def test_a_punch_time_changed_on_the_record_keeps_the_terminal_s(self):
        punch = self._delivered('42', '2026-10-30 07:10:00')

        punch.punch_time = '2026-10-30 06:10:00'

        self.assertEqual(punch.terminal_time, datetime(2026, 10, 30, 7, 10))
        verdict = self._store([{'device_user_id': '42', 'timestamp': '2026-10-30 07:10:00'}])
        self.assertEqual(verdict['duplicates'], 1)

    def test_an_uncorrected_scan_keeps_no_second_time(self):
        punch = self._delivered('43', '2026-10-30 07:15:00')
        self.env['ir.config_parameter'].sudo().set_param(
            'ar_attendance.terminal_time_backfilled', False)

        self.Punch._retail_backfill_terminal_time()

        self.assertFalse(punch.terminal_time)

    def test_the_log_check_counts_archived_scans(self):
        self._delivered('51', '2026-10-25 06:00:00')
        self._delivered('52', '2026-10-25 07:00:00').active = False

        verdict = self.device._verify_terminal_log(self._digest(
            ['51|2026-10-25 06:00:00', '52|2026-10-25 07:00:00']))

        self.assertEqual(verdict['server_count'], 2, "the archived scan was left out")
        self.assertTrue(verdict['match'])

    def test_the_log_check_reads_a_corrected_scan_at_the_terminal_s_time(self):
        self._delivered('53', '2026-10-30 05:00:00')
        punch = self._delivered('54', '2026-10-30 07:20:00')
        self._correct_by_sql(punch, '2026-10-30 06:20:00')

        verdict = self.device._verify_terminal_log(self._digest(
            ['53|2026-10-30 05:00:00', '54|2026-10-30 07:20:00']))

        self.assertTrue(verdict['match'])


@tagged('post_install', '-at_install')
class TestBadgeEnrolsInTheOwnBranch(RetailAttendanceCase):
    """I3. Every terminal numbers its staff from 1: another branch's 55 is somebody else."""

    def setUp(self):
        super().setUp()
        self.giza = self._department("Giza Review")
        self.maryoutia = self._department("Maryoutia Review")
        self.giza_device = self._device(department=self.giza)
        self.maryoutia_device = self._device(department=self.maryoutia)
        self.code = self._unique_badge_prefix() + '55'
        self._punch(self.maryoutia_device, self.code, when='2026-10-25 06:00:00')

    def _enrolments(self, employee):
        return self.env['retail.device.enrolment'].search([('employee_id', '=', employee.id)])

    def test_a_badge_does_not_enrol_on_another_branch_s_terminal(self):
        section = self._department("Giza Cashiers", parent_id=self.giza.id)
        employee = self._employee("New At Giza", badge=self.code, department_id=section.id)

        self.assertFalse(self._enrolments(employee),
                         "the Giza hire took over Maryoutia's number 55")

    def test_a_badge_still_enrols_on_the_own_branch_s_terminal(self):
        section = self._department("Maryoutia Cashiers", parent_id=self.maryoutia.id)
        employee = self._employee("New At Maryoutia", badge=self.code, department_id=section.id)

        self.assertEqual(self._enrolments(employee).device_id, self.maryoutia_device)
