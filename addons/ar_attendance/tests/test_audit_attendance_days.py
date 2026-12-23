"""Day judging, the month close and the routes into a closed month."""
from datetime import date, datetime

from freezegun import freeze_time

from odoo.exceptions import AccessError, UserError
from odoo.tests import tagged

from odoo.addons.ar_attendance.tests.common import RetailAttendanceCase
from odoo.addons.ar_attendance.tests.test_absence import AbsenceSetup


@tagged('post_install', '-at_install')
class TestStoredDaysJudgedAgain(AbsenceSetup, RetailAttendanceCase):
    """An absence whose reason is withdrawn stops being charged."""

    def test_a_roster_set_to_rest_takes_the_absence_away(self):
        row = self._roster()
        self._evaluate()
        self.assertEqual(self._day().state, 'absent')

        row.write({'is_rest': True, 'shift_type_id': False})

        record = self._day()
        self.assertEqual(record.state, 'rest')
        self.assertEqual(record.deduction_days, 0.0)

    def test_a_deleted_roster_row_takes_the_absence_away(self):
        row = self._roster()
        self._evaluate()
        self.assertEqual(self._day().deduction_days, 1.5)

        row.unlink()
        self._evaluate()

        record = self._day()
        self.assertEqual(record.state, 'review')
        self.assertEqual(record.deduction_days, 0.0)

    def test_a_fixed_day_from_before_the_rule_is_no_absence(self):
        self.policy.write({'shift_policy': 'fixed', 'fixed_shift_type_id': self.shift.id})
        Param = self.env['ir.config_parameter'].sudo()
        Param.set_param('ar_attendance.fixed_shift_absence_from', '2026-08-01')
        self._evaluate()
        self.assertEqual(self._day().state, 'absent')

        Param.set_param('ar_attendance.fixed_shift_absence_from', '2026-08-10')
        self._evaluate()

        self.assertEqual(self._day().deduction_days, 0.0)
        self.assertNotEqual(self._day().state, 'absent')


@tagged('post_install', '-at_install')
class TestPublicHolidayOnTheFixedShift(AbsenceSetup, RetailAttendanceCase):

    def setUp(self):
        super().setUp()
        self.policy.write({'shift_policy': 'fixed', 'fixed_shift_type_id': self.shift.id})
        self.env['ir.config_parameter'].sudo().set_param(
            'ar_attendance.fixed_shift_absence_from', '2026-08-01')

    def test_an_official_holiday_is_not_an_absence(self):
        # 03:00 to 03:00 the next day UTC is the whole Cairo day, the way the calendar stores it.
        self.env['resource.calendar.leaves'].create({
            'name': "Holiday", 'date_from': datetime(2026, 8, 4, 21, 0),
            'date_to': datetime(2026, 8, 5, 20, 59)})

        self._evaluate()

        record = self._day()
        self.assertEqual(record.state, 'rest')
        self.assertEqual(record.deduction_days, 0.0)

    def test_one_persons_time_off_is_not_a_holiday(self):
        self.env['resource.calendar.leaves'].create({
            'name': "Somebody else's day", 'resource_id': self._employee(
                name="Holiday Other", badge=False).resource_id.id,
            'date_from': datetime(2026, 8, 4, 21, 0), 'date_to': datetime(2026, 8, 5, 20, 59)})

        self._evaluate()

        self.assertEqual(self._day().state, 'absent')

    def test_a_branch_rostering_somebody_on_a_holiday_means_it(self):
        self.policy.write({'shift_policy': 'roster'})
        self._roster()
        self.env['resource.calendar.leaves'].create({
            'name': "Holiday", 'date_from': datetime(2026, 8, 4, 21, 0),
            'date_to': datetime(2026, 8, 5, 20, 59)})

        self._evaluate()

        self.assertEqual(self._day().state, 'absent')


@tagged('post_install', '-at_install')
class TestUnconfirmedRosterSpendsNothing(RetailAttendanceCase):
    """A day judged on a roster the branch never confirmed neither spends the permission balance
    nor climbs the ladder for the confirmed days after it."""

    def setUp(self):
        super().setUp()
        self.employee = self._employee(name="Unconfirmed Roster", badge=False)
        self.Day = self.env['retail.attendance.day']

    def _stored(self, day, **values):
        return self.Day.create({'employee_id': self.employee.id, 'date': day, **values})

    def test_the_balance_and_the_ladder_skip_unconfirmed_days(self):
        self._stored(date(2026, 9, 1), permission_used=True, permission_minutes_charged=60,
                     state='permission', roster_unapproved=True)
        self._stored(date(2026, 9, 2), state='warning', roster_unapproved=True)
        self._stored(date(2026, 9, 3), state='warning', missing_punch=True,
                     roster_unapproved=True)
        later = date(2026, 9, 10)

        self.assertEqual(self.Day._permission_minutes_used_in_month(self.employee, later), 0)
        self.assertEqual(self.Day._violations_before(self.employee, None, later), 0)
        values = self.Day._apply_missing_punch(self.employee, None, later, {})
        self.assertEqual((values['state'], values['violation_sequence']), ('warning', 1))

    def test_confirmed_days_still_count(self):
        self._stored(date(2026, 9, 1), permission_used=True, permission_minutes_charged=60,
                     state='permission')
        self._stored(date(2026, 9, 2), state='warning')

        later = date(2026, 9, 10)
        self.assertEqual(self.Day._permission_minutes_used_in_month(self.employee, later), 60)
        self.assertEqual(self.Day._violations_before(self.employee, None, later), 1)


@tagged('post_install', '-at_install')
class TestPermissionCardOnTheTwentieth(RetailAttendanceCase):

    def test_the_card_counts_the_month_up_to_and_including_today(self):
        employee = self._employee(name="Card On The 20th", badge=False)
        Day = self.env['retail.attendance.day']
        for day, minutes in ((date(2026, 9, 25), 120), (date(2026, 10, 20), 60)):
            Day.create({'employee_id': employee.id, 'date': day, 'state': 'permission',
                        'permission_used': True, 'permission_minutes_charged': minutes})

        with freeze_time('2026-10-20 10:00:00'):
            employee.invalidate_recordset()
            self.assertEqual(employee.retail_permission_used_minutes, 180)
            self.assertEqual(employee.retail_permission_renews_on, date(2026, 10, 21))


class _CloseCase(RetailAttendanceCase):

    def setUp(self):
        super().setUp()
        self.branch = self._department(name="Audit Close Branch")
        self.Close = self.env['retail.attendance.month.close']
        self.gm = self._user_in('ar_hr.group_ceo', 'audit.close.gm')
        self.hr_manager = self._user_in('hr.group_hr_manager', 'audit.close.hrm')
        self.owner = None
        if self.env.ref('retail_dashboard.group_watch_only', raise_if_not_found=False):
            self.owner = self._user_in('ar_hr.group_ceo', 'audit.close.owner')
            self.owner.group_ids |= self.env.ref('retail_dashboard.group_watch_only')

    def _close(self, department=None, date_from='2026-07-21', date_to='2026-08-20'):
        return self.Close.create({'date_from': date_from, 'date_to': date_to,
                                  'department_id': (department or self.branch).id})


@tagged('post_install', '-at_install')
class TestMonthCloseAuthority(_CloseCase):

    def test_the_context_key_does_not_close_the_month(self):
        close = self._close()
        close.with_user(self.hr_manager).with_context(retail_gm_approving=True).action_close()
        self.assertEqual(close.state, 'to_approve', "it still waits for the General Manager")

        forged = close.with_user(self.hr_manager).with_context(retail_gm_approving=True)
        with self.assertRaises(UserError):
            forged.action_retail_gm_approve()
        self.assertEqual(close.state, 'to_approve')

    def test_the_state_is_not_written_directly(self):
        close = self._close()
        with self.assertRaises(UserError):
            close.with_user(self.hr_manager).write({'state': 'closed'})
        with self.assertRaises(UserError):
            self.Close.with_user(self.hr_manager).create({
                'date_from': '2026-05-21', 'date_to': '2026-06-20',
                'department_id': self.branch.id, 'state': 'closed'})
        self.assertEqual(close.state, 'open')

    def _closed(self):
        close = self._close()
        close.with_user(self.gm).action_close()
        self.assertEqual(close.state, 'closed')
        return close

    def test_the_period_of_a_closed_month_does_not_move(self):
        close = self._closed()
        other = self._department(name="Audit Close Other Branch")
        for vals in ({'date_to': '2026-09-20'}, {'date_from': '2026-08-01'},
                     {'department_id': other.id}):
            with self.assertRaises(UserError):
                close.with_user(self.hr_manager).write(vals)
        self.assertEqual((str(close.date_from), str(close.date_to), close.department_id),
                         ('2026-07-21', '2026-08-20', self.branch))
        close.with_user(self.hr_manager).write({'note': "Read and agreed."})

    def test_a_close_waiting_for_the_gm_keeps_its_period(self):
        close = self._close()
        close.with_user(self.hr_manager).action_close()
        self.assertEqual(close.state, 'to_approve')
        with self.assertRaises(UserError):
            close.with_user(self.hr_manager).write({'date_to': '2026-09-20'})

    def test_a_closed_month_is_not_deleted(self):
        close = self._closed()
        with self.assertRaises(UserError):
            close.with_user(self.hr_manager).unlink()
        self.assertTrue(close.exists())
        self.assertEqual(close.state, 'closed')

    def test_an_open_close_still_moves_and_deletes(self):
        close = self._close()
        close.with_user(self.hr_manager).write({'date_to': '2026-08-19'})
        self.assertEqual(str(close.date_to), '2026-08-19')
        close.with_user(self.hr_manager).unlink()
        self.assertFalse(close.exists())

    def test_the_watch_only_owner_neither_closes_nor_reopens(self):
        if not self.owner:
            self.skipTest("retail_dashboard is not installed")
        close = self._close()
        close.with_user(self.hr_manager).action_close()
        for call in (close.with_user(self.owner).action_retail_gm_approve,
                     close.with_user(self.owner).action_close):
            with self.assertRaises(UserError):
                call()
        self.assertEqual(close.state, 'to_approve')

        close.with_user(self.gm).action_retail_gm_approve()
        self.assertEqual(close.state, 'closed')
        self.assertEqual(close.closed_by, self.gm)
        with self.assertRaises(UserError):
            close.with_user(self.owner).action_reopen()
        self.assertEqual(close.state, 'closed')


@tagged('post_install', '-at_install')
class TestClosedMonthFollowsTheEmployee(_CloseCase):
    """A branch close holds the days of whoever was in the branch when it closed."""

    def setUp(self):
        super().setUp()
        self.other = self._department(name="Audit Other Branch")
        self.Day = self.env['retail.attendance.day']

    def _transfer(self, employee, branch):
        """Moved from September, the way HR records a transfer."""
        self.env['retail.employee.transfer.wizard'].create({
            'employee_id': employee.id, 'to_department_id': branch.id,
            'date': date(2026, 9, 1), 'reason': "Moved"}).action_confirm()

    def test_moving_out_keeps_the_old_month_closed(self):
        employee = self._employee(name="Moved Out", badge=False, department_id=self.branch.id)
        self.Day.create({'employee_id': employee.id, 'date': date(2026, 8, 1), 'state': 'ok'})
        close = self._close()
        close.with_user(self.gm).action_close()

        self._transfer(employee, self.other)

        self.assertTrue(self.Close._is_locked(employee, date(2026, 8, 10)))

    def test_moving_in_leaves_the_old_branch_month_open(self):
        employee = self._employee(name="Moved In", badge=False, department_id=self.other.id)
        self.Day.create({'employee_id': employee.id, 'date': date(2026, 8, 1), 'state': 'ok'})
        self._close().with_user(self.gm).action_close()

        self._transfer(employee, self.branch)

        self.assertFalse(self.Close._is_locked(employee, date(2026, 8, 10)))


@tagged('post_install', '-at_install')
class TestNothingNewEntersAClosedMonth(_CloseCase):

    def setUp(self):
        super().setUp()
        self.device = self._device(self.branch)
        self.employee = self._employee("Closed Month Employee", department_id=self.branch.id)
        self._enrol(self.device, '91', self.employee)
        self.hr_user = self._user_in('hr.group_hr_user', 'audit.closed.hr')
        self.Punch = self.env['retail.attendance.punch']
        self.shift = self.env['retail.shift.type'].create({
            'name': 'Audit Closed 09-17', 'code': 'AUDCLOSED_%s' % self.employee.id,
            'shift_family': 'fixed', 'hour_from': 9.0, 'hour_to': 17.0,
            'effective_date': '2024-01-01'})

    def _reviewed_punch(self, hour=6):
        punch = self._punch(self.device, '91', when=datetime(2026, 8, 10, hour, 5, 0))
        punch.write({'employee_id': self.employee.id, 'state': 'review',
                     'error_message': "No check-out was recorded after this scan."})
        return punch

    def test_confirming_by_hand_in_a_closed_month_is_refused(self):
        punch = self._reviewed_punch()
        self._close().with_user(self.gm).action_close()

        wizard = self.env['retail.manual.attendance.wizard'].with_user(
            self.hr_user).with_context(active_ids=punch.ids).create({
                'note': "Terminal lost the check-out.",
                'check_in': datetime(2026, 8, 10, 6, 5), 'check_out': datetime(2026, 8, 10, 15),
                'punch_ids': [(6, 0, punch.ids)], 'employee_id': self.employee.id,
                # A day typed into the dialog does not steer the check: it reads the scans.
                'shift_day': date(2026, 9, 1)})
        with self.assertRaises(UserError):
            wizard.action_confirm()
        self.assertFalse(self.env['retail.manual.attendance.request'].search(
            [('punch_ids', 'in', punch.ids)]))

    def test_a_request_waiting_when_the_month_closed_is_not_applied(self):
        """HR's own confirmation applies at once; a request still waiting --
        from before, or from somebody who does not decide HR's work -- meets the close."""
        punch = self._reviewed_punch()
        request = self.env['retail.manual.attendance.request'].sudo().create({
            'employee_id': self.employee.id, 'punch_ids': [(6, 0, punch.ids)],
            'check_in': datetime(2026, 8, 10, 6, 5), 'check_out': datetime(2026, 8, 10, 15),
            'note': "Terminal lost the check-out.", 'requested_by_id': self.hr_user.id})
        self._close().with_user(self.gm).action_close()

        with self.assertRaises(UserError):
            request.with_user(self.hr_user).action_confirm()
        self.assertFalse(punch.attendance_id)

    def test_a_late_roster_does_not_pair_scans_into_a_closed_month(self):
        first = self._reviewed_punch(6)
        second = self._reviewed_punch(14)
        self._close().with_user(self.gm).action_close()

        self.env['retail.shift.roster'].create({
            'employee_id': self.employee.id, 'date': '2026-08-10',
            'shift_type_id': self.shift.id})

        self.assertFalse((first | second).attendance_id)
        self.assertFalse(self.env['hr.attendance'].search(
            [('employee_id', '=', self.employee.id)]))


@tagged('post_install', '-at_install')
class TestManualRequestGuards(_CloseCase):

    def setUp(self):
        super().setUp()
        device = self._device(self.branch)
        self.employee = self._employee("Request Guard Employee", department_id=self.branch.id)
        self._enrol(device, '92', self.employee)
        self.punch = self._punch(device, '92', when=datetime(2026, 9, 25, 6, 5))
        self.punch.write({'employee_id': self.employee.id, 'state': 'review'})
        self.request = self.env['retail.manual.attendance.request'].create({
            'employee_id': self.employee.id, 'punch_ids': [(6, 0, self.punch.ids)],
            'shift_day': date(2026, 9, 25), 'check_in': datetime(2026, 9, 25, 6, 5),
            'check_out': datetime(2026, 9, 25, 15), 'note': "Lost scan."})

    def test_the_gm_cannot_confirm_by_editing_the_request(self):
        with self.assertRaises(UserError):
            self.request.with_user(self.gm).write({'state': 'confirmed'})
        self.assertEqual(self.request.state, 'pending')

    def test_the_watch_only_owner_does_not_confirm(self):
        if not self.owner:
            self.skipTest("retail_dashboard is not installed")
        with self.assertRaises(UserError):
            self.request.with_user(self.owner).action_confirm()
        self.assertEqual(self.request.state, 'pending')


@tagged('post_install', '-at_install')
class TestWizardsReadNothingOfAnotherBranch(RetailAttendanceCase):

    def setUp(self):
        super().setUp()
        self.mine = self._department(name="Wizard Own Branch")
        self.theirs = self._department(name="Wizard Other Branch")
        device = self._device(self.theirs)
        self.stranger = self._employee("Wizard Stranger", department_id=self.theirs.id)
        self._enrol(device, '93', self.stranger)
        self.punch = self._punch(device, '93', when=datetime(2026, 9, 25, 6, 5))
        self.punch.write({'employee_id': self.stranger.id, 'state': 'review'})
        self.manager = self._user_in('ar_hr.group_team_leader', 'audit.wizard.mgr')
        self.mine.manager_id = self._employee(
            "Wizard Own Manager", department_id=self.mine.id, user_id=self.manager.id)

    def test_the_manual_wizard_gives_a_branch_no_scan_times(self):
        Wizard = self.env['retail.manual.attendance.wizard'].with_user(
            self.manager).with_context(active_ids=self.punch.ids)
        with self.assertRaises(UserError):
            Wizard.default_get(['employee_id', 'check_in', 'check_out', 'shift_day'])

    def test_hr_still_gets_the_scans_filled_in(self):
        hr = self._user_in('hr.group_hr_user', 'audit.wizard.hr')
        values = self.env['retail.manual.attendance.wizard'].with_user(hr).with_context(
            active_ids=self.punch.ids).default_get(['employee_id', 'check_in', 'shift_day'])
        self.assertEqual(values['employee_id'], self.stranger.id)
        self.assertEqual(values['check_in'], self.punch.punch_time)

    def test_the_overtime_adjust_wizard_reads_as_the_user(self):
        attendance = self.env['hr.attendance'].create({
            'employee_id': self.stranger.id, 'check_in': datetime(2026, 9, 25, 6, 0),
            'check_out': datetime(2026, 9, 25, 17, 0)})
        with self.assertRaises(AccessError):
            wizard = self.env['retail.overtime.adjust.wizard'].with_user(
                self.manager).create({'attendance_id': attendance.id, 'hours': 1.0,
                                      'reason': "Probe"})
            wizard.calculated_hours
