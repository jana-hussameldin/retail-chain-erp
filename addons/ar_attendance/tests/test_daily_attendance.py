"""Tests for ar.daily.attendance -- the first scan in and the latest scan out, per person per day.

Each test asserts the VALUE, not that the code ran: the timestamps written, the count, which day
a row landed on, and what the existing pipeline did alongside it. A test that only proved
_record_punches raised nothing would pass just as happily with the field left empty.
"""
import json
from datetime import date, datetime
from unittest.mock import patch

from odoo.tests import HttpCase, tagged

from odoo.addons.ar_attendance.tests.common import RetailAttendanceCase

# Cairo is UTC+3 in August (Egypt brought summer time back in 2023), so 06:05 UTC is 09:05 local.
# Every stored value below is UTC, and the local reading is spelled out where it matters.
D = '2026-08-24'


class TestDailyAttendance(RetailAttendanceCase):

    def setUp(self):
        super().setUp()
        self.branch = self._department("Daily Branch")
        self.device = self._device(department=self.branch, name="Daily Terminal")
        self.employee = self._employee("Daily Employee", department_id=self.branch.id)
        self._enrol(self.device, '11', self.employee)
        self.Daily = self.env['ar.daily.attendance']

    def _scan(self, when, device_user_id='11'):
        return self._punch(self.device, device_user_id, when=when)

    def _day(self, when=date(2026, 8, 24), employee=None):
        return self.Daily.search([
            ('employee_id', '=', (employee or self.employee).id),
            ('date', '=', when),
        ])

    # ------------------------------------------------------------------ the four stated rules

    def test_the_first_scan_of_the_day_opens_the_row_and_leaves_check_out_empty(self):
        self._scan(f'{D} 06:05:00')

        row = self._day()
        self.assertEqual(len(row), 1, "one scan should produce exactly one day row")
        self.assertEqual(row.check_in, datetime(2026, 8, 24, 6, 5, 0))
        self.assertFalse(
            row.check_out,
            "a single scan means arrived-and-not-seen-leaving, which is not the same fact as "
            "leaving at the instant of arrival")
        self.assertEqual(row.punch_count, 1)
        self.assertEqual(row.employee_id, self.employee)
        self.assertEqual(row.department_id, self.branch)

    def test_the_second_scan_becomes_check_out_and_check_in_does_not_move(self):
        self._scan(f'{D} 06:05:00')
        self._scan(f'{D} 14:10:00')

        row = self._day()
        self.assertEqual(len(row), 1, "the second scan must land on the same row, not a new one")
        self.assertEqual(row.check_in, datetime(2026, 8, 24, 6, 5, 0),
                         "check_in is still the first scan of the day")
        self.assertEqual(row.check_out, datetime(2026, 8, 24, 14, 10, 0))
        self.assertEqual(row.punch_count, 2)

    def test_each_later_scan_replaces_check_out_rather_than_accumulating(self):
        """Five scans, and the answer is the fifth -- not a list, not the second, not the third."""
        self._scan(f'{D} 06:05:00')

        for index, (stamp, expected) in enumerate([
            ('08:00:00', datetime(2026, 8, 24, 8, 0, 0)),
            ('10:30:00', datetime(2026, 8, 24, 10, 30, 0)),
            ('12:45:00', datetime(2026, 8, 24, 12, 45, 0)),
            ('14:10:00', datetime(2026, 8, 24, 14, 10, 0)),
        ], start=2):
            self._scan(f'{D} {stamp}')
            row = self._day()
            self.assertEqual(row.check_out, expected,
                             f"scan {index} should have replaced the previous check_out")
            self.assertEqual(row.punch_count, index,
                             f"punch_count should be {index} after {index} scans")

        row = self._day()
        self.assertEqual(len(row), 1)
        self.assertEqual(row.check_in, datetime(2026, 8, 24, 6, 5, 0),
                         "five scans later, check_in is still the first one")
        self.assertEqual(row.check_out, datetime(2026, 8, 24, 14, 10, 0))
        self.assertEqual(row.punch_count, 5)

    def test_a_new_day_opens_its_own_row_and_leaves_yesterday_alone(self):
        self._scan(f'{D} 06:05:00')
        self._scan(f'{D} 14:10:00')
        self._scan('2026-08-25 06:20:00')

        yesterday = self._day(date(2026, 8, 24))
        today = self._day(date(2026, 8, 25))

        self.assertEqual(len(yesterday), 1)
        self.assertEqual(len(today), 1)
        self.assertNotEqual(yesterday, today, "the two days must be separate records")

        self.assertEqual(yesterday.check_in, datetime(2026, 8, 24, 6, 5, 0))
        self.assertEqual(yesterday.check_out, datetime(2026, 8, 24, 14, 10, 0))
        self.assertEqual(yesterday.punch_count, 2, "yesterday must not have been touched")

        self.assertEqual(today.check_in, datetime(2026, 8, 25, 6, 20, 0))
        self.assertFalse(today.check_out)
        self.assertEqual(today.punch_count, 1)

    # ------------------------------------------------------------------ the day boundary

    def test_the_day_is_the_local_one_not_the_utc_one(self):
        """22:30 UTC is 01:30 the next morning in Cairo, and that is the day it belongs to.

        Getting this wrong would be invisible on a nine-to-five and wrong on every evening shift
        the branches run -- 16:00-01:00 and 17:00-02:00 both cross midnight local.
        """
        self._scan('2026-08-24 22:30:00')

        self.assertFalse(self._day(date(2026, 8, 24)),
                         "22:30 UTC is not the 24th in Cairo")
        row = self._day(date(2026, 8, 25))
        self.assertEqual(len(row), 1)
        self.assertEqual(row.check_in, datetime(2026, 8, 24, 22, 30, 0),
                         "the stored value stays UTC; only the day it is filed under is local")

    # ------------------------------------------------------------------ what it refuses to record

    def test_a_quarantined_scan_is_not_folded_into_a_day(self):
        """A terminal with a flat clock battery reports 2001. Counting that would invent a
        working day twenty-five years ago for a real person."""
        self.env['retail.attendance.punch'].create({
            'device_id': self.device.id,
            'device_user_id': '11',
            'punch_time': '2001-05-05 06:00:00',
            'employee_id': self.employee.id,
            'state': 'error',
            'error_message': "clock battery",
        })
        self.assertFalse(self.Daily.search([('employee_id', '=', self.employee.id)]),
                         "a quarantined scan must not produce a day")

    def test_a_scan_nobody_can_name_yet_produces_no_row(self):
        # Scoped to this test's own branch, not to the date. Asking "is any row filed under ?"
        # passed while the table was empty and failed the moment the backfill put 1665 real days in
        # it -- a test reading production rather than its own fixture, which is the mistake this
        # repository has made before and written down.
        scan = self._scan(f'{D} 06:05:00', device_user_id='99')     # not enrolled
        self.assertEqual(scan.state, 'unmatched')
        self.assertFalse(
            self.Daily.search([('department_id', '=', self.branch.id)]),
            "there is no employee to file this under yet")

    def test_naming_the_employee_later_brings_the_day_in_by_itself(self):
        """The 2243 unmatched punches in production are exactly this case: the row must appear
        when HR links the badge, without anybody running anything."""
        latecomer = self._employee("Late Named", department_id=self.branch.id)
        self._scan(f'{D} 06:05:00', device_user_id='99')
        self._scan(f'{D} 14:10:00', device_user_id='99')
        self.assertFalse(self._day(employee=latecomer))

        self._enrol(self.device, '99', latecomer)

        row = self._day(employee=latecomer)
        self.assertEqual(len(row), 1, "linking the badge should have produced the day")
        self.assertEqual(row.check_in, datetime(2026, 8, 24, 6, 5, 0))
        self.assertEqual(row.check_out, datetime(2026, 8, 24, 14, 10, 0))
        self.assertEqual(row.punch_count, 2)

    # ------------------------------------------------------------------ arriving out of order

    def test_a_scan_that_arrives_late_but_happened_early_becomes_check_in(self):
        """What the spool does after a branch loses its line: 5056 scans landed in one batch the
        first time this ran, in whatever order the terminal held them.

        Had check_in been "the first scan to ARRIVE", this day would read 14:10 in and 06:05 out.
        """
        self._scan(f'{D} 14:10:00')
        row = self._day()
        self.assertEqual(row.check_in, datetime(2026, 8, 24, 14, 10, 0))

        self._scan(f'{D} 06:05:00')                      # sent late, happened earlier

        row = self._day()
        self.assertEqual(row.check_in, datetime(2026, 8, 24, 6, 5, 0),
                         "the earliest scan of the day is check_in, whenever it turned up")
        self.assertEqual(row.check_out, datetime(2026, 8, 24, 14, 10, 0))
        self.assertEqual(row.punch_count, 2)

    def test_recording_the_same_batch_twice_does_not_double_the_count(self):
        """create and _resolve_employee both call the fold, and a badge can be re-linked.
        A counter would drift; a recount cannot."""
        punches = self._scan(f'{D} 06:05:00') | self._scan(f'{D} 14:10:00')

        self.Daily._record_punches(punches)
        self.Daily._record_punches(punches)

        row = self._day()
        self.assertEqual(row.punch_count, 2, "punch_count is a recount, not an increment")
        self.assertEqual(row.check_in, datetime(2026, 8, 24, 6, 5, 0))
        self.assertEqual(row.check_out, datetime(2026, 8, 24, 14, 10, 0))

    def test_two_employees_on_the_same_day_do_not_share_a_row(self):
        other = self._employee("Second Person", department_id=self.branch.id)
        self._enrol(self.device, '12', other)

        self._scan(f'{D} 06:05:00', device_user_id='11')
        self._scan(f'{D} 07:00:00', device_user_id='12')

        mine = self._day()
        theirs = self._day(employee=other)
        self.assertEqual(mine.check_in, datetime(2026, 8, 24, 6, 5, 0))
        self.assertEqual(theirs.check_in, datetime(2026, 8, 24, 7, 0, 0))
        self.assertEqual(mine.punch_count, 1)
        self.assertEqual(theirs.punch_count, 1)

    # ------------------------------------------------------------------ against the shift

    def _rostered(self, day, hour_from, hour_to, family='morning'):
        shift = self.env['retail.shift.type'].create({
            'name': 'Daily %s-%s' % (hour_from, hour_to),
            'code': 'DAILY_%s_%s_%s' % (self.employee.id, int(hour_from), int(hour_to)),
            'shift_family': family, 'hour_from': hour_from, 'hour_to': hour_to,
            'effective_date': '2024-01-01'})
        Policy = self.env['retail.branch.policy']
        if not Policy.search([('department_id', '=', self.branch.id)]):
            Policy.create({'department_id': self.branch.id, 'shift_policy': 'roster'})
        self.env['retail.shift.roster'].create({
            'employee_id': self.employee.id, 'date': day, 'shift_type_id': shift.id})
        return shift

    def test_a_scan_repeated_within_seconds_is_one_scan(self):
        self._scan(f'{D} 06:05:00')
        self._scan(f'{D} 06:05:20')

        row = self._day()
        self.assertEqual(row.punch_count, 1, "a finger read twice is one arrival")
        self.assertEqual(row.check_in, datetime(2026, 8, 24, 6, 5, 0))
        self.assertFalse(row.check_out, "the repeat must not read as a departure")

    def test_a_second_scan_in_the_arrival_zone_is_not_a_check_out(self):
        self._rostered(date(2026, 8, 24), 9.0, 17.0)
        self._scan(f'{D} 06:05:00')                      # 09:05 local
        self._scan(f'{D} 07:30:00')                      # 10:30 local, still the first half

        row = self._day()
        self.assertEqual(row.check_in, datetime(2026, 8, 24, 6, 5, 0))
        self.assertFalse(row.check_out, "the check-out waits until they scan out")

        self._scan(f'{D} 14:02:00')                      # 17:02 local
        self.assertEqual(self._day().check_out, datetime(2026, 8, 24, 14, 2, 0))

    def test_a_lone_scan_at_the_end_of_the_shift_is_a_check_out(self):
        self._rostered(date(2026, 8, 24), 9.0, 17.0)
        self._scan(f'{D} 14:05:00')                      # 17:05 local

        row = self._day()
        self.assertFalse(row.check_in, "nobody saw them arrive")
        self.assertEqual(row.check_out, datetime(2026, 8, 24, 14, 5, 0))

    def test_the_night_shift_closes_on_the_day_it_started(self):
        self._rostered(date(2026, 8, 24), 17.0, 2.0, family='night')
        self._scan(f'{D} 14:00:00')                      # 17:00 local on the 24th
        self._scan('2026-08-24 23:00:00')                # 02:00 local on the 25th

        row = self._day()
        self.assertEqual(row.check_in, datetime(2026, 8, 24, 14, 0, 0))
        self.assertEqual(row.check_out, datetime(2026, 8, 24, 23, 0, 0))
        self.assertFalse(self._day(date(2026, 8, 25)),
                         "the 02:00 scan closes the shift; it does not open a day of its own")

    # ------------------------------------------------------------------ it changes nothing else

    def test_the_pairing_engine_still_produces_the_attendance_it_did_before(self):
        """The new model is meant to sit beside the pipeline, not in it. This asserts the pipeline
        still reaches the same answer with the model installed and recording."""
        self._scan(f'{D} 06:05:00')
        self._scan(f'{D} 14:10:00')

        self.env['retail.attendance.punch']._cron_build_attendances(
            employee_ids=self.employee.ids)

        attendance = self.env['hr.attendance'].search([('employee_id', '=', self.employee.id)])
        self.assertEqual(len(attendance), 1, "pairing should still have produced one attendance")
        self.assertEqual(attendance.check_in, datetime(2026, 8, 24, 6, 5, 0))
        self.assertEqual(attendance.check_out, datetime(2026, 8, 24, 14, 10, 0))

        row = self._day()
        self.assertEqual(row.check_in, attendance.check_in)
        self.assertEqual(row.check_out, attendance.check_out)
        self.assertEqual(
            self.env['retail.attendance.punch'].search_count([
                ('employee_id', '=', self.employee.id), ('state', '=', 'processed')]), 2,
            "the scans should have gone through the existing pipeline unchanged")



@tagged('post_install', '-at_install')
class TestDailyAttendanceAccess(RetailAttendanceCase):
    """post_install on purpose. This exercises record rules, and other modules contribute rules to
    the same model -- branch companies among them. at_install runs against a registry that is only
    half built, so a rule belonging to a module loaded later names a field that does not exist yet,
    and the failure reads as a missing field rather than as a test running too early."""

    def test_the_row_is_not_writable_through_the_orm_by_hr(self):
        """The value is a reading. There is no create or write access for anybody, so a row that
        looks measured always is."""
        branch = self._department("Access Branch")
        device = self._device(department=branch, name="Access Terminal")
        employee = self._employee("Access Employee", department_id=branch.id)
        self._enrol(device, '21', employee)
        self._punch(device, '21', when=f'{D} 06:05:00')

        officer = self._user_in('hr.group_hr_user', 'daily.reader')
        row = self.env['ar.daily.attendance'].search([('employee_id', '=', employee.id)])
        self.assertTrue(row, "the scan should have produced a day")

        with self.assertRaises(Exception):
            row.with_user(officer).write({'check_out': f'{D} 20:00:00'})

    def test_a_day_scanned_at_another_branch_is_filed_under_their_own(self):
        """Enrolled on every branch's terminal: a whole day scanned at
        another branch is still their own branch's day."""
        home, away = self._department("Daily Home"), self._department("Daily Away")
        device = self._device(department=away, name="Daily Away Terminal")
        employee = self._employee("Daily Visitor", department_id=home.id)
        self._enrol(device, '31', employee)
        self._punch(device, '31', when=f'{D} 06:05:00')
        self._punch(device, '31', when=f'{D} 14:10:00')
        self.env.flush_all()

        row = self.env['ar.daily.attendance'].search([('employee_id', '=', employee.id)])
        self.assertEqual(row.department_id, home)


@tagged('post_install', '-at_install')
class TestDailyAttendanceEndToEnd(HttpCase):
    """One scan, posted at the real endpoint the branch agents post to, has to come out of BOTH
    pipelines: hr.attendance from pairing, and a day row here. Neither may cost the other."""

    AGENT_KEY = 'test-agent-key-not-a-real-one'

    def setUp(self):
        super().setUp()
        self.branch = self.env['hr.department'].create({'name': "E2E Branch"})
        self.device = self.env['retail.biometric.device'].create({
            'name': "E2E Terminal",
            'serial_number': 'E2EDAILY0001',
            'department_id': self.branch.id,
        })
        self.employee = self.env['hr.employee'].create({
            'name': "E2E Employee",
            'private_phone': '01012345678',
            'identification_id': '29801029900101',
            'barcode': 'TBE2E01X',
            'department_id': self.branch.id,
        })
        self.env['retail.device.enrolment'].create({
            'device_id': self.device.id,
            'device_user_id': '5',
            'employee_id': self.employee.id,
        })
        self.env.cr.flush()

    def test_a_scan_posted_at_the_agent_endpoint_reaches_both_pipelines(self):
        body = {
            'serial': 'E2EDAILY0001',
            'punches': [
                {'device_user_id': '5', 'timestamp': '2026-08-24 06:05:00',
                 'punch_type': 'unknown'},
                {'device_user_id': '5', 'timestamp': '2026-08-24 14:10:00',
                 'punch_type': 'unknown'},
            ],
        }
        with patch.dict('os.environ', {self.device._agent_key_env_var(): self.AGENT_KEY}):
            response = self.url_open(
                '/retail/attendance/agent/v1/punches',
                data=json.dumps(body),
                headers={'Content-Type': 'application/json',
                         'X-Retail-Agent-Key': self.AGENT_KEY},
                timeout=30,
            )
        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual(response.json().get('accepted'), 2, response.text)

        self.env.invalidate_all()

        # 1. The raw evidence, which both pipelines read.
        punches = self.env['retail.attendance.punch'].search(
            [('device_id', '=', self.device.id)])
        self.assertEqual(len(punches), 2)
        self.assertEqual(set(punches.mapped('employee_id.id')), {self.employee.id})

        # 2. The new model, filled at reception with no cron and no wait.
        row = self.env['ar.daily.attendance'].search([
            ('employee_id', '=', self.employee.id), ('date', '=', date(2026, 8, 24))])
        self.assertEqual(len(row), 1)
        self.assertEqual(row.check_in, datetime(2026, 8, 24, 6, 5, 0))
        self.assertEqual(row.check_out, datetime(2026, 8, 24, 14, 10, 0))
        self.assertEqual(row.punch_count, 2)

        # 3. The existing pipeline, unchanged, still producing its own answer from the same scans.
        self.env['retail.attendance.punch']._cron_build_attendances(
            employee_ids=self.employee.ids)
        attendance = self.env['hr.attendance'].search([('employee_id', '=', self.employee.id)])
        self.assertEqual(len(attendance), 1)
        self.assertEqual(attendance.check_in, datetime(2026, 8, 24, 6, 5, 0))
        self.assertEqual(attendance.check_out, datetime(2026, 8, 24, 14, 10, 0))

        # 4. And they agree, having never spoken to each other.
        self.assertEqual(row.check_in, attendance.check_in)
        self.assertEqual(row.check_out, attendance.check_out)
