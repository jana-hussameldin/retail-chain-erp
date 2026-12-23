"""HR adds and changes shift types, and deletes none."""
from odoo import fields
from odoo.exceptions import AccessError, UserError
from odoo.tests import new_test_user, tagged

from .common import RetailAttendanceCase


@tagged('post_install', '-at_install')
class TestHrKeepsShiftTypes(RetailAttendanceCase):

    def test_an_hr_officer_adds_and_changes_a_shift_type_but_cannot_delete_one(self):
        # hr.group_hr_manager holds nobody but the administrator, so a table kept under it is a
        # table only he could ever change: a new branch's shift waited on him.
        officer = new_test_user(self.env, login='rc_hr_shift_types', groups='hr.group_hr_user')
        Shift = self.env['retail.shift.type'].with_user(officer)
        shift = Shift.create({'name': 'HR shift', 'code': 'HR_KEEPS_%s' % officer.id,
                              'shift_family': 'morning', 'hour_from': 7.0, 'hour_to': 16.0,
                              'effective_date': '2024-01-01'})
        shift.write({'hour_to': 15.0})
        self.assertEqual(shift.hour_to, 15.0)
        with self.assertRaises(AccessError):
            shift.unlink()
        # The way out is the archive, which keeps the days already judged against it.
        shift.write({'active': False})
        self.assertFalse(shift.active)


@tagged('post_install', '-at_install')
class TestShiftHoursOnceUsed(RetailAttendanceCase):
    """a shift already used keeps its hours; new hours are a new shift. Three
    shifts edited in place to fit one person's day each had moved 882 rostered days of 30 people."""

    def setUp(self):
        super().setUp()
        self.officer = new_test_user(self.env, login='rc_hr_shift_lock', groups='hr.group_hr_user')
        self.Shift = self.env['retail.shift.type'].with_user(self.officer)
        self.shift = self.Shift.create({
            'name': 'Morning 08:00-17:00', 'code': 'LOCK_%s' % self.officer.id,
            'shift_family': 'morning', 'hour_from': 8.0, 'hour_to': 17.0,
            'effective_date': '2024-01-01'})
        self.employee = self._employee("Lock Subject")

    def _roster_on(self, shift, date='2026-08-05'):
        return self.env['retail.shift.roster'].create({
            'employee_id': self.employee.id, 'date': date, 'shift_type_id': shift.id})

    def test_hours_of_a_rostered_shift_cannot_be_changed(self):
        self._roster_on(self.shift)
        for vals in ({'hour_from': 11.0}, {'hour_to': 20.0}, {'effective_date': '2026-11-17'},
                     {'code': 'SOMETHING_ELSE'}):
            with self.assertRaises(UserError):
                self.shift.write(vals)
        self.assertEqual((self.shift.hour_from, self.shift.hour_to), (8.0, 17.0))

    def test_a_shift_nobody_uses_yet_can_still_be_corrected(self):
        self.shift.write({'hour_from': 7.0, 'hour_to': 16.0})
        self.assertEqual((self.shift.hour_from, self.shift.hour_to), (7.0, 16.0))

    def test_saving_a_used_shift_with_its_hours_unchanged_passes(self):
        self._roster_on(self.shift)
        self.shift.write({'hour_from': 8.0, 'hour_to': 17.0, 'name': 'Morning 8 to 5'})
        self.assertEqual(self.shift.name, 'Morning 8 to 5')

    def test_a_used_shift_can_be_noted_and_archived(self):
        self._roster_on(self.shift)
        self.shift.write({'note': 'Main branch'})
        self.shift.write({'active': False})
        self.assertFalse(self.shift.active)

    def test_new_hours_are_a_new_shift_and_the_old_days_keep_theirs(self):
        old_day = self._roster_on(self.shift, '2026-08-05')
        new = self.Shift.create({
            'name': 'Split 11:00-20:00', 'code': 'LOCK_NEW_%s' % self.officer.id,
            'shift_family': 'split', 'hour_from': 11.0, 'hour_to': 20.0,
            'effective_date': '2026-11-17'})
        self._roster_on(new, '2026-08-06')
        self.assertEqual(old_day.shift_type_id.hour_from, 8.0)

    def test_a_fixed_shift_changes_hours_by_a_new_version(self):
        self.env['retail.branch.policy'].create({
            'department_id': self._department("Lock Branch").id, 'shift_policy': 'fixed',
            'fixed_shift_type_id': self.shift.id, 'rest_dayofweek': '4'})
        with self.assertRaises(UserError):
            self.shift.write({'hour_to': 16.0})
        version = self.Shift.create({
            'name': 'Morning 08:00-16:00', 'code': self.shift.code, 'shift_family': 'morning',
            'hour_from': 8.0, 'hour_to': 16.0, 'effective_date': '2026-11-20'})
        Type = self.env['retail.shift.type']
        self.assertEqual(Type._in_force(self.shift.code, fields.Date.to_date('2026-11-19')),
                         self.shift)
        self.assertEqual(Type._in_force(self.shift.code, fields.Date.to_date('2026-11-20')),
                         version)
