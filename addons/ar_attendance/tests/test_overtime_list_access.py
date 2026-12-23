"""The overtime list grouped by employee opens for whoever reads attendance."""
from odoo.tests import TransactionCase, new_test_user, tagged


@tagged('post_install', '-at_install')
class TestOvertimeListAccess(TransactionCase):

    def test_grouping_by_employee_does_not_need_the_attendance_officer_field(self):
        for login, groups in (('rc_ot_hr', 'hr.group_hr_user'),
                              ('rc_ot_bm', 'base.group_user,ar_hr.group_team_leader')):
            user = new_test_user(self.env, login=login, groups=groups)
            Attendance = self.env['hr.attendance'].with_user(user)
            employees = self.env['hr.employee'].browse()
            self.assertEqual(Attendance._read_group_employee_id(employees, []), employees,
                             "%s groups by employee without an access error" % login)

    def test_every_attendance_field_reads_for_hr_and_operations(self):
        """Attendance > Overview opened on an AccessError for both: the flag
        saying a contract start is missing read the contract start itself as the user."""
        employee = self.env['hr.employee'].create({
            'name': "Attendance Reader", 'private_phone': '01012345678',
            'identification_id': '29801029990001'})
        attendance = self.env['hr.attendance'].create({
            'employee_id': employee.id, 'check_in': '2026-09-01 08:00:00',
            'check_out': '2026-09-01 16:00:00'})
        names = [name for name, field in attendance._fields.items()
                 if field.type not in ('one2many', 'many2many', 'binary')]
        for login, groups in (('rc_att_hr', 'hr.group_hr_user'),
                              ('rc_att_ops', 'base.group_user,ar_hr.group_operations_manager')):
            user = new_test_user(self.env, login=login, groups=groups)
            row = attendance.with_user(user)
            if not row.has_access('read'):
                continue
            readable = [name for name in names
                        if row._has_field_access(row._fields[name], 'read')]
            self.assertTrue(row.read(readable), login)
            self.assertIn('expected_hours_unknown', readable)
