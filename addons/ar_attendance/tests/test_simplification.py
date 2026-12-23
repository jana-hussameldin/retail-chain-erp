"""The attendance app made smaller: the operations manager reaches the overtime
he approves, the one-entry dropdowns are gone, the dead Exceptions menus are gone with the manual
attendances a filter on Daily Check In / Out, one definition of a branch late with its roster, the
month board steps aside for the arrows on the lists, and a team leader sees none of HR's
screens."""
from datetime import date, datetime, timedelta

from freezegun import freeze_time

from odoo.tests import tagged
from odoo.tools.safe_eval import safe_eval

from .common import RetailAttendanceCase


@tagged('post_install', '-at_install')
class TestSimplification(RetailAttendanceCase):

    def setUp(self):
        super().setUp()
        location = self.env['hr.work.location'].create({
            'name': "Simple Branch Site", 'address_id': self.env.company.partner_id.id})
        self.branch = self.env['hr.department'].create({
            'name': "Simple Branch", 'parent_id': self.env.ref('ar_hr.branches_department').id,
            'work_location_id': location.id})
        self.employee = self._employee(name="Simple Subject", badge=False)
        self.employee.department_id = self.branch
        self.leader_user = self._user_in('ar_hr.group_team_leader', 'simple.leader')

    def _visible(self, user):
        return self.env['ir.ui.menu'].with_user(user)._visible_menu_ids()

    def _ref(self, xmlid):
        return self.env.ref(xmlid, raise_if_not_found=False)

    # ------------------------------------------------------------------ menus

    def test_the_operations_manager_reaches_the_overtime_he_approves(self):
        ops = self._user_in('ar_hr.group_operations_manager', 'simple.ops')
        self.assertIn(self._ref('ar_attendance.menu_overtime_approvals').id, self._visible(ops))

    def test_the_single_entry_dropdowns_are_flat_on_the_top_bar(self):
        root = self._ref('ar_attendance.menu_device_attendance_root')
        self.assertFalse(self._ref('ar_attendance.menu_punches_group'))
        self.assertFalse(self._ref('ar_attendance.menu_requests_group'))
        self.assertEqual(self._ref('ar_attendance.menu_attendance_punches').parent_id, root)
        self.assertEqual(self._ref('ar_attendance.menu_requests_permissions').parent_id, root)

    def test_the_exceptions_menus_in_odoos_attendance_app_are_gone(self):
        for xmlid in ('ar_attendance.menu_attendance_exceptions_app',
                      'ar_attendance.menu_attendance_manual_here',
                      'ar_attendance.menu_attendance_permission_here',
                      'ar_attendance.action_manual_attendance'):
            with self.subTest(xmlid=xmlid):
                self.assertFalse(self._ref(xmlid))

    def test_the_month_board_is_off_the_menu_and_its_action_stays(self):
        self.assertFalse(self._ref('ar_attendance.menu_attendance_cycle_board').active)
        self.assertTrue(self._ref('ar_attendance.action_attendance_cycle_board_current'))

    # ------------------------------------------------------------------ manual attendances

    def test_a_day_entered_by_hand_is_a_filter_on_daily_check_in_out(self):
        Daily = self.env['ar.daily.attendance'].sudo()
        by_hand = Daily.create({'employee_id': self.employee.id, 'date': date(2026, 9, 8)})
        scanned = Daily.create({'employee_id': self.employee.id, 'date': date(2026, 9, 9)})
        self.env['hr.attendance'].sudo().create({
            'employee_id': self.employee.id,
            'check_in': datetime(2026, 9, 8, 6, 0), 'check_out': datetime(2026, 9, 8, 14, 0),
            'retail_manually_confirmed': True})

        self.assertTrue(by_hand.has_manual_attendance)
        self.assertFalse(scanned.has_manual_attendance)
        found = Daily.search([('has_manual_attendance', '=', True),
                              ('employee_id', '=', self.employee.id)])
        self.assertEqual(found, by_hand)
        self.assertEqual(Daily.search([('has_manual_attendance', '!=', True),
                                       ('employee_id', '=', self.employee.id)]), scanned)
        action = self._ref('ar_attendance.action_daily_attendance')
        self.assertIn('manual', safe_eval(action.context)['retail_quick_filters'])

    # ------------------------------------------------------------------ the late roster

    def _rostered(self, week_start):
        """The whole week for everybody in the branch: one day entered is not a roster entered."""
        shift = self.env['retail.shift.type'].search([], limit=1)
        self.env['retail.shift.roster'].with_context(retail_system_write=True).create([
            {'employee_id': self.employee.id, 'date': week_start + timedelta(days=days),
             'shift_type_id': shift.id}
            for days in range(7)])

    def _late(self):
        return self.env['hr.department']._retail_late_roster_branches()

    def test_a_started_week_with_no_roster_is_late(self):
        with freeze_time('2036-08-31 07:00:00'):            # Sunday: the week began yesterday
            self.assertIn(self.branch, self._late())

    def test_next_week_with_no_roster_is_late_once_its_deadline_has_passed(self):
        self._rostered(date(2036, 8, 30))
        with freeze_time('2036-09-04 07:00:00'):            # Thursday: the deadline is tonight
            self.assertNotIn(self.branch, self._late())
        with freeze_time('2036-09-05 07:00:00'):            # Friday: the deadline has passed
            self.assertIn(self.branch, self._late())
        self._rostered(date(2036, 9, 6))
        with freeze_time('2036-09-05 07:00:00'):
            self.assertNotIn(self.branch, self._late())

    def test_the_tasks_read_the_same_late_branches(self):
        hr = self._user_in('hr.group_hr_user', 'simple.hr')
        with freeze_time('2036-08-31 07:00:00'):
            tasks = self.env['retail.task.board'].with_user(hr)._retail_tasks()
            late = self._late()
        task = next(task for task in tasks if task and task['key'] == 'roster_late')
        self.assertEqual(task['domain'], [('id', 'in', late.ids)])

    # ------------------------------------------------------------------ a team leader

    def test_a_team_leader_has_none_of_hrs_screens(self):
        visible = self._visible(self.leader_user)
        for xmlid in ('ar_attendance.menu_attendance_punches',
                      'ar_attendance.menu_daily_attendance',
                      'ar_attendance.menu_attendance_days'):
            with self.subTest(menu=xmlid):
                self.assertNotIn(self._ref(xmlid).id, visible)
