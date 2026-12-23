"""The attendance audit of a transfer re-judging the past, a closed month's days
deleted or changed around the lock, and a copied rest day climbing the forgotten-punch ladder.

August 2026 in Cairo is UTC+3, so a punch stored at 06:00 UTC is 09:00 on the wall.
"""
from datetime import date, datetime, timedelta
from zoneinfo import ZoneInfo

from odoo.exceptions import AccessError, UserError
from odoo.tests import tagged

from odoo.addons.ar_attendance.tests.common import RetailAttendanceCase
from odoo.addons.ar_attendance.tests.test_absence import AbsenceSetup


class _AuditCase(AbsenceSetup, RetailAttendanceCase):

    def setUp(self):
        super().setUp()
        self.Close = self.env['retail.attendance.month.close']

    def _day_on(self, day):
        return self.Day.search([('employee_id', '=', self.employee.id), ('date', '=', day)])

    def _close_august(self, department=None):
        """The financial month closed and its days stamped, as action_close leaves them. Closed
        here rather than through the button: with ar_leave installed a month does not close over
        an absence nobody classified, and the absence is what these tests are about."""
        close = self.Close.create({'date_from': '2026-07-21', 'date_to': '2026-08-20',
                                   'department_id': (department or self.branch).id})
        close.sudo().write({'state': 'closed'})
        self.Day.sudo().search(close._covered_days_domain()).write({'close_id': close.id})
        return close

    def _attendance(self, day, hour_in, hour_out):
        """An attendance stamped with its shift day, from Cairo wall-clock hours."""
        tz = self.employee._punch_activity_timezone()

        def utc(hours):
            local = datetime.combine(day, datetime.min.time()).replace(tzinfo=tz) \
                + timedelta(hours=hours)
            return local.astimezone(ZoneInfo('UTC')).replace(tzinfo=None)

        return self.env['hr.attendance'].create({
            'employee_id': self.employee.id, 'check_in': utc(hour_in),
            'check_out': utc(hour_out), 'retail_shift_day': day})


@tagged('post_install', '-at_install')
class TestPastDaysKeepTheirBranch(_AuditCase):
    """Finding 1: an employee on the branch's evening roster moved to Administration (09:00 to
    17:00, its own rest day) keeps the days before the move judged by the branch."""

    def setUp(self):
        super().setUp()
        self.evening = self.env['retail.shift.type'].create({
            'name': 'Audit Evening 16-23', 'code': 'AUDEVE_%s' % self.employee.id,
            'shift_family': 'evening', 'hour_from': 16.0, 'hour_to': 23.0,
            'effective_date': '2024-01-01'})
        self.admin = self._department(name="Audit Administration")
        self.env['retail.branch.policy'].create({
            'department_id': self.admin.id, 'shift_policy': 'fixed',
            'fixed_shift_type_id': self.shift.id, 'rest_dayofweek': '1',   # Tuesday
            'overtime_eligible': False})
        self.env['ir.config_parameter'].sudo().set_param(
            'ar_attendance.fixed_shift_absence_from', '2026-08-01')
        self.employee.sudo().write({'wage': 9000.0})
        # Wednesday the 5th on the evening shift, Friday the 7th the branch's rest day.
        self._roster(shift_type_id=self.evening.id)
        self._roster(date='2026-08-07', is_rest=True, shift_type_id=False)

    def _transfer(self):
        self.env['retail.employee.transfer'].create({
            'employee_id': self.employee.id, 'from_department_id': self.branch.id,
            'to_department_id': self.admin.id, 'date': date(2026, 8, 10),
            'reason': "Needed at head office"})._retail_apply()
        self.assertEqual(self.employee.department_id, self.admin)

    def test_the_days_before_the_move_are_judged_by_the_old_branch(self):
        self._punch(self.device, 'D1', when='2026-08-05 13:00:00')    # 16:00
        self._punch(self.device, 'D1', when='2026-08-05 20:00:00')    # 23:00
        self._transfer()
        self.Punch._cron_build_attendances(employee_ids=self.employee.ids)

        self.Day._cron_build_days(employee_ids=self.employee.ids,
                                  date_from=date(2026, 8, 3), date_to=date(2026, 8, 12))

        worked = self._day_on(date(2026, 8, 5))
        self.assertTrue(worked.attendance_ids, "paired by the branch's evening shift")
        self.assertEqual(worked.shift_type_id, self.evening)
        self.assertEqual(worked.late_minutes, 0)
        self.assertEqual(worked.deduction_days, 0.0)
        self.assertNotEqual(self._day_on(date(2026, 8, 7)).state, 'absent',
                            "the branch's rest day is no Administration working day")
        # From the move on, Administration's fixed shift is the schedule.
        self.assertEqual(self._day_on(date(2026, 8, 12)).state, 'absent')
        self.assertNotEqual(self._day_on(date(2026, 8, 11)).state, 'absent',
                            "Tuesday is Administration's rest day")

    def test_overtime_before_the_move_keeps_the_branch_entitlement(self):
        attendance = self._attendance(date(2026, 8, 5), 16.0, 25.0)   # to 01:00, two past
        self._transfer()

        attendance._retail_calculate_overtime()

        self.assertNotEqual(attendance.retail_overtime_state, 'not_eligible')
        self.assertEqual(attendance.retail_overtime_hours, 2.0)


@tagged('post_install', '-at_install')
class TestClosedDaysAreNotDeleted(_AuditCase):
    """Finding 8: an HR manager deleting an absence inside a closed month."""

    def setUp(self):
        super().setUp()
        self.hr_manager = self._user_in('hr.group_hr_manager', 'audit1026.hrm')
        self._roster()
        self._evaluate()
        self.assertEqual(self._day().deduction_days, 1.5)

    def test_a_day_of_a_closed_month_cannot_be_deleted(self):
        self._close_august()
        record = self._day()

        with self.assertRaises(AccessError):
            record.with_user(self.hr_manager).unlink()

        self.assertTrue(record.exists())
        self.assertEqual(record.deduction_days, 1.5)

    def test_nobody_deletes_a_day_by_hand(self):
        """there is no HR manager to delete days, so nobody does; the rebuild,
        which runs as the system, is what removes a day the rules no longer judge."""
        with self.assertRaises(AccessError):
            self._day().with_user(self.hr_manager).unlink()
        self.assertTrue(self._day())


@tagged('post_install', '-at_install')
class TestCopiedRestDayIsNotAForgottenPunch(_AuditCase):
    """Findings 9 and 37: a single scan on a rest day copied forward for a branch that missed its
    deadline went to HR as a forgotten punch, and counted as the month's first."""

    def test_the_first_real_forgotten_punch_is_still_a_warning(self):
        self.Roster.with_context(retail_system_write=True).create({
            'employee_id': self.employee.id, 'date': '2026-08-04', 'is_rest': True,
            'is_temporary': True})
        self._roster()                                                  # the 5th, confirmed
        self._punch(self.device, 'D1', when='2026-08-04 06:00:00')      # one scan on the rest
        self._punch(self.device, 'D1', when='2026-08-05 06:00:00')      # check-in only
        self.Punch._cron_build_attendances(employee_ids=self.employee.ids)

        self.Day._cron_build_days(employee_ids=self.employee.ids,
                                  date_from=date(2026, 8, 3), date_to=date(2026, 8, 6))

        copied = self._day_on(date(2026, 8, 4))
        self.assertEqual(copied.state, 'review')
        self.assertTrue(copied.roster_unapproved)
        real = self._day_on(date(2026, 8, 5))
        self.assertTrue(real.missing_punch)
        self.assertEqual((real.state, real.violation_sequence, real.deduction_days),
                         ('warning', 1, 0.0))


@tagged('post_install', '-at_install')
class TestErrandsAndPermissionsInAClosedMonth(_AuditCase):
    """Finding 38: recorded in a closed month, they were saved while the deduction stayed."""

    def setUp(self):
        super().setUp()
        self.hr_user = self._user_in('hr.group_hr_user', 'audit1026.hr')
        self._roster()
        self._evaluate()
        self._close_august()
        self.assertEqual(self._day().deduction_days, 1.5)

    def _told(self, record):
        return record.sudo().message_ids.filtered(lambda m: 'closed month' in (m.body or ''))

    def test_an_errand_in_a_closed_month_is_kept_and_hr_told(self):
        """kept, not refused; the closed day keeps what was paid and HR
        settles it on the next payslip."""
        mission = self.env['retail.attendance.mission'].with_user(self.hr_user).create({
            'employee_id': self.employee.id, 'date_from': self.day, 'date_to': self.day,
            'mission_type': 'full', 'destination': "Supplier", 'reason': "Collecting stock"})
        self.assertEqual(mission.state, 'recorded')
        self.assertEqual(self._day().deduction_days, 1.5, "the closed day keeps its figures")
        self.assertTrue(self._told(mission))

    def test_an_errand_moved_into_a_closed_month_tells_hr(self):
        mission = self.env['retail.attendance.mission'].with_user(self.hr_user).create({
            'employee_id': self.employee.id, 'date_from': '2026-08-25',
            'date_to': '2026-08-25', 'mission_type': 'full',
            'destination': "Supplier", 'reason': "Collecting stock"})
        self.assertFalse(self._told(mission))
        mission.with_user(self.hr_user).write({'date_from': self.day, 'date_to': self.day})
        self.assertTrue(self._told(mission))

    def test_a_permission_in_a_closed_month_is_kept_and_hr_told(self):
        permission = self.env['retail.attendance.permission'].with_user(self.hr_user).create({
            'employee_id': self.employee.id, 'date': self.day,
            'kind': 'late', 'minutes': 30, 'reason': "Traffic"})
        self.assertTrue(permission.exists())
        self.assertEqual(self._day().deduction_days, 1.5)
        self.assertTrue(self._told(permission))


@tagged('post_install', '-at_install')
class TestOvertimeInAClosedMonth(_AuditCase):
    """Finding 10: the HR button and the operations manager's exception decision recalculated
    overtime inside a closed month, and a recalculation sent 'proposed' back without a word."""

    def setUp(self):
        super().setUp()
        self.branch.parent_id = self.env.ref('ar_hr.branches_department')
        self.employee.sudo().write({'wage': 9000.0})
        self.hr_user = self._user_in('hr.group_hr_user', 'audit1026.ot.hr')
        self.operations = self._user_in('ar_hr.group_operations_manager', 'audit1026.ot.ops')
        self._roster()
        self.attendance = self._attendance(date(2026, 8, 5), 9.0, 21.0)   # four past 17:00

    def test_a_forced_recalculation_leaves_a_closed_month_alone(self):
        self.attendance._retail_calculate_overtime()
        self.assertEqual(self.attendance.retail_overtime_hours, 4.0)
        self.attendance.sudo().write({'retail_overtime_state': 'approved',
                                      'retail_overtime_hours': 3.0})
        self._close_august()

        self.attendance._retail_calculate_overtime(force=True)

        self.assertEqual(self.attendance.retail_overtime_state, 'approved')
        self.assertEqual(self.attendance.retail_overtime_hours, 3.0)

    def test_hr_recalculating_a_closed_month_is_told_why_not(self):
        self.attendance._retail_calculate_overtime()
        self._close_august()
        with self.assertRaises(UserError):
            self.attendance.with_user(self.hr_user).action_overtime_recalculate()

    def test_an_exception_decided_after_the_close_is_refused(self):
        self.branch.manager_id = self.employee
        self.employee.invalidate_recordset()
        self.attendance._retail_calculate_overtime()
        self.assertEqual(self.attendance.retail_overtime_state, 'not_eligible')
        exception = self.env['retail.overtime.exception'].create({
            'employee_id': self.employee.id, 'date_from': self.day, 'date_to': self.day,
            'reason_type': 'inventory', 'reason': "Stocktake"})
        self._close_august()

        with self.assertRaises(UserError):
            exception.with_user(self.operations).action_approve()

        self.assertEqual(exception.state, 'draft')
        self.assertEqual(self.attendance.retail_overtime_state, 'not_eligible')

    def test_a_proposed_record_sent_back_by_a_recalculation_says_so(self):
        self.attendance._retail_calculate_overtime()
        self.attendance.sudo().write({'retail_overtime_state': 'proposed',
                                      'retail_overtime_proposed_by': self.hr_user.id})

        self.attendance.with_user(self.hr_user).action_overtime_recalculate()

        self.assertEqual(self.attendance.retail_overtime_state, 'draft')
        self.assertIn("waits for the General Manager again",
                      self.attendance.message_ids[:1].with_context(lang='en_US').body)
