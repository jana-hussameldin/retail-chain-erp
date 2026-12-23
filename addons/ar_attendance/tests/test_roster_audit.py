"""Rosters, the shift supervisor, leavers and the manager overtime exception, as the audit of
found them: each test is one way the server used to accept what it should not."""
from datetime import date, datetime, timedelta
from unittest.mock import patch

from odoo.exceptions import UserError
from odoo.tests import tagged

from .common import RetailAttendanceCase


@tagged('post_install', '-at_install')
class TestRosterAudit(RetailAttendanceCase):

    def setUp(self):
        super().setUp()
        self.branches_root = self.env.ref('ar_hr.branches_department')
        self.branch = self._department(name="Audit Branch", parent_id=self.branches_root.id)
        self.manager = self._employee(name="Audit Manager", badge=False,
                                      department_id=self.branch.id)
        self.branch.manager_id = self.manager
        self.cashier = self._employee(name="Audit Cashier", badge=False,
                                      department_id=self.branch.id)
        self.shift = self.env['retail.shift.type'].create({
            'name': 'Audit 09-17', 'code': 'AUDIT_%s' % self.branch.id,
            'shift_family': 'fixed', 'hour_from': 9.0, 'hour_to': 17.0,
            'effective_date': '2024-01-01'})
        self.Roster = self.env['retail.shift.roster']
        self.reason = self.env.ref('hr.departure_resigned')

    def _rows(self, employee, first=date(2000, 1, 1), last=date(2100, 1, 1)):
        return self.Roster.search([('employee_id', '=', employee.id),
                                   ('date', '>=', first), ('date', '<=', last)])

    def _roster(self, employee, first, last, supervisor=False):
        day, values = first, []
        while day <= last:
            values.append({'employee_id': employee.id, 'date': day,
                           'shift_type_id': self.shift.id, 'is_shift_supervisor': supervisor})
            day += timedelta(days=1)
        return self.Roster.with_context(retail_defer_pairing=True,
                                        retail_system_write=True).create(values)

    def _depart(self, employee, last_day):
        self.env['hr.departure.wizard'].with_context(
            active_ids=employee.ids, employee_termination=True).create({
            'employee_ids': [(6, 0, employee.ids)], 'departure_reason_id': self.reason.id,
            'departure_date': last_day}).action_register_departure()

    # ------------------------------------------------------------------ the supervisor (40)

    def test_a_departed_branch_manager_is_nobody_to_book_a_violation_on(self):
        self._depart(self.manager, date(2025, 1, 5))
        self.assertEqual(self.branch.manager_id, self.manager,
                         "the premise: the department keeps the leaver as its manager")

        employee, row = self.Roster._retail_shift_supervisor(
            self.branch, datetime(2025, 1, 10, 8, 0))

        self.assertFalse(employee)
        self.assertFalse(row)

    def test_a_supervisor_row_after_the_last_day_is_passed_over(self):
        day = date(2025, 1, 11)
        self.cashier.version_id.sudo().write({'contract_date_start': date(2024, 1, 1),
                                           'contract_date_end': day - timedelta(days=1)})
        self._roster(self.cashier, day, day, supervisor=True)

        employee, row = self.Roster._retail_shift_supervisor(
            self.branch, datetime(2025, 1, 11, 8, 0))

        self.assertEqual(employee, self.manager)
        self.assertFalse(row)

    def test_the_branch_manager_still_answers_while_employed(self):
        employee, _row = self.Roster._retail_shift_supervisor(
            self.branch, datetime(2025, 1, 10, 8, 0))
        self.assertEqual(employee, self.manager)

    # ------------------------------------------------------------------ the last day moved (42)

    def test_correcting_an_archived_leavers_last_day_clears_the_days_after_it(self):
        self._roster(self.cashier, date(2026, 9, 1), date(2026, 9, 20))
        self._depart(self.cashier, date(2026, 9, 15))
        self.assertFalse(self.cashier.active)
        self.assertTrue(self._rows(self.cashier, first=date(2026, 9, 11)))

        self.cashier.write({'departure_date': date(2026, 9, 10)})

        self.assertFalse(self._rows(self.cashier, first=date(2026, 9, 11)),
                         "the days between the new and the old last day stayed rostered")
        self.assertTrue(self._rows(self.cashier, last=date(2026, 9, 10)))

    def test_the_nightly_net_marks_a_recent_leaver_too(self):
        Day = self.env['retail.attendance.day']
        floor = Day._retail_live_floor()
        self._depart(self.cashier, floor + timedelta(days=1))
        Mark = self.env['retail.attendance.rejudge']
        Mark.search([]).unlink()

        Day._cron_mark_live_window()

        self.assertTrue(Mark.search([('employee_id', '=', self.cashier.id)]))

    # ------------------------------------------------------------------ the cron (30)

    def test_one_branch_failing_leaves_the_others_checked(self):
        second = self._department(name="Audit Branch Two", parent_id=self.branches_root.id)
        checked = []
        original = type(self.env['hr.department'])._retail_check_own_roster_deadline

        def check(branch, *args):
            if branch == self.branch:
                # A database error, not just a Python one: it aborts the transaction unless the
                # branch ran in a savepoint of its own.
                branch.env.cr.execute("SELECT 1/0")
            checked.append(branch.id)
            return original(branch, *args)

        Department = type(self.env['hr.department'])
        with patch.object(Department, '_retail_check_own_roster_deadline', check), \
                self.assertLogs('odoo.addons.ar_attendance.models.hr_department', 'ERROR'):
            self.env['hr.department']._retail_check_roster_deadlines()

        self.assertIn(second.id, checked)
        self.env.cr.execute("SELECT 1")    # the transaction is still usable

    # ------------------------------------------------------------------ the exception (27, 51)

    def _exception(self, **values):
        return self.env['retail.overtime.exception'].create({
            'employee_id': self.manager.id, 'date_from': date(2026, 3, 13),
            'date_to': date(2026, 3, 13), 'reason': "Stocktake", **values})

    def test_the_branch_cannot_create_an_exception_already_approved(self):
        user = self._user_in('ar_hr.group_team_leader', 'audit.branch')
        self.manager.user_id = user
        with self.assertRaises(UserError):
            self.env['retail.overtime.exception'].with_user(user).create({
                'employee_id': self.manager.id, 'date_from': date(2026, 3, 13),
                'date_to': date(2026, 3, 13), 'reason': "x", 'state': 'approved'})

    def test_hr_cannot_write_an_exception_to_approved(self):
        exception = self._exception()
        hr = self._user_in('hr.group_hr_user', 'audit.hr')
        with self.assertRaises(UserError):
            exception.with_user(hr).write({'state': 'approved'})
        self.assertEqual(exception.state, 'draft')

    def test_hr_cannot_widen_or_move_an_approved_exception(self):
        exception = self._exception()
        exception.with_user(self._user_in('ar_hr.group_ceo', 'audit.ops2')
                            ).action_approve()
        hr = self._user_in('hr.group_hr_user', 'audit.hr2')
        other = self._employee(name="Audit Other Manager", badge=False)
        for vals in ({'date_to': date(2026, 3, 31)}, {'employee_id': other.id}):
            with self.assertRaises(UserError):
                exception.with_user(hr).write(vals)
        self.assertEqual(exception.date_to, date(2026, 3, 13))
        self.assertEqual(exception.employee_id, self.manager)

    def test_a_draft_exception_is_still_edited_freely(self):
        exception = self._exception()
        hr = self._user_in('hr.group_hr_user', 'audit.hr3')
        exception.with_user(hr).write({'date_to': date(2026, 3, 14)})
        self.assertEqual(exception.date_to, date(2026, 3, 14))

    def test_the_general_manager_decides(self):
        exception = self._exception()
        ops = self._user_in('ar_hr.group_ceo', 'audit.ops')

        exception.with_user(ops).action_approve()

        self.assertEqual(exception.state, 'approved')
        self.assertEqual(exception.decided_by, ops)
        exception.with_user(ops).action_reset_to_draft()
        self.assertEqual(exception.state, 'draft')

    def test_a_watch_only_account_decides_nothing(self):
        group = self.env.ref('retail_dashboard.group_watch_only', raise_if_not_found=False)
        if not group:
            self.skipTest("retail_dashboard is not installed")
        watcher = self._user_in('ar_hr.group_ceo', 'audit.watcher')
        watcher.group_ids = [(4, group.id)]
        exception = self._exception()
        with self.assertRaises(UserError):
            exception.with_user(watcher).action_approve()

    def test_an_operations_manager_who_also_runs_a_branch_sees_every_branch(self):
        other = self._department(name="Audit Other", parent_id=self.branches_root.id)
        stranger = self._employee(name="Audit Stranger", badge=False, department_id=other.id)
        theirs = self._exception(employee_id=stranger.id)
        both = self._user_in('ar_hr.group_operations_manager', 'audit.both')
        both.group_ids = [(4, self.env.ref('ar_hr.group_team_leader').id)]
        self.manager.user_id = both

        seen = self.env['retail.overtime.exception'].with_user(both).search(
            [('id', '=', theirs.id)])

        self.assertEqual(seen, theirs)

    # ------------------------------------------------------------------ the cycle board (62)

    def test_minutes_late_on_the_board_count_late_arrivals_only(self):
        Day = self.env['retail.attendance.day']
        Day.create({'employee_id': self.cashier.id, 'date': date(2026, 9, 25),
                    'state': 'warning', 'late_minutes': 10, 'late_arrival': False})
        Day.create({'employee_id': self.cashier.id, 'date': date(2026, 9, 26),
                    'state': 'deduction', 'late_minutes': 30, 'late_arrival': True,
                    'deduction_days': 0.25})

        board = self.env['retail.attendance.cycle.board'].create({
            'date_from': date(2026, 9, 21), 'date_to': date(2026, 10, 20),
            'department_id': self.branch.id})

        self.assertEqual(board.late_minutes_total, 30)
