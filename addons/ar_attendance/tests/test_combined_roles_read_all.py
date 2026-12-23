from odoo.tests import new_test_user, tagged

from .common import RetailAttendanceCase


@tagged('post_install', '-at_install')
class TestCombinedRolesReadAll(RetailAttendanceCase):
    """A reader who is also a branch manager keeps reading everything.

    Odoo ORs only the rules of a user's own groups, so the branch manager rule alone decided
    what such a user saw, and the administrator read 0 of 50,887 punches on production.
    """

    def test_readers_who_also_manage_a_branch_see_every_punch_and_daily_row(self):
        department = self._department()
        device = self._device(department=department)
        employee = self._employee(department_id=department.id)
        self._enrol(device, '501', employee)
        punch = self._punch(device, '501')
        day = self.env['ar.daily.attendance'].create({
            'employee_id': employee.id, 'date': '2026-09-01', 'department_id': department.id})
        for role in ('hr.group_hr_user', 'ar_hr.group_operations_manager', 'ar_hr.group_ceo'):
            with self.subTest(role=role):
                user = new_test_user(
                    self.env, login=f'rc_reader_dm_{role}',
                    groups=f'{role},ar_hr.group_team_leader,ar_hr.group_team_leader')
                self.assertIn(punch, self.env['retail.attendance.punch'].with_user(user).search([]))
                self.assertIn(day, self.env['ar.daily.attendance'].with_user(user).search([]))
