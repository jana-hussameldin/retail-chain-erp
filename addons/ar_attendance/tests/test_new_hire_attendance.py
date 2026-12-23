"""A new employee's day entered by hand.

; recorded at once, without the General Manager. Everybody else's day
comes from the terminals.
"""
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

from lxml import etree

from odoo.exceptions import AccessError, UserError
from odoo.tests import tagged

from . import test_overtime as base
from .common import RetailAttendanceCase


@tagged('post_install', '-at_install')
class TestNewHireAttendance(RetailAttendanceCase):

    # Borrowed by name, as test_overtime_screen does: a subclass would rerun every test.
    _branch = base.TestOvertime._branch
    _policy = base.TestOvertime._policy
    _roster = base.TestOvertime._roster

    def setUp(self):
        super().setUp()
        self.branches_root = self.env.ref('ar_hr.branches_department')
        self.shift = self.env.ref('ar_attendance.shift_morning_9_6')  # 09:00-18:00
        self.branch = self._branch("New Hire Branch")
        self._policy(self.branch)
        self.hr = self._user_in('hr.group_hr_user', 'newhire.hr')
        self.today = self.env['res.company']._retail_today()
        self.day = self.today - timedelta(days=1)
        self.Attendance = self.env['hr.attendance']
        self.Wizard = self.env['retail.new.hire.attendance']
        self.tz = self.env['retail.attendance.punch']._pairing_settings()['tz']

    def _hired(self, name, days_ago):
        employee = self._employee(name, department_id=self.branch.id)
        if days_ago is not None:
            employee.sudo().hire_date = self.today - timedelta(days=days_ago)
        return employee

    def _at(self, day, hour):
        local = datetime.combine(day, datetime.min.time()).replace(tzinfo=self.tz) \
            + timedelta(hours=hour)
        return local.astimezone(ZoneInfo('UTC')).replace(tzinfo=None)

    def _enter(self, employee, day=None, came=9.0, left=18.0, user=None, **values):
        day = day or self.day
        wizard = self.Wizard.with_user(user or self.hr).create({
            'employee_id': employee.id, 'check_in': self._at(day, came),
            'check_out': self._at(day, left), 'in_training': True, **values})
        wizard.action_save()
        return self.Attendance.search([('employee_id', '=', employee.id)])

    # ------------------------------------------------------------------ the day

    def test_hr_enters_a_new_employees_day_at_once(self):
        employee = self._hired("New Hire One", 2)
        self._roster(employee, self.day)

        attendance = self._enter(employee)

        self.assertEqual(len(attendance), 1)
        self.assertTrue(attendance.retail_manually_confirmed)
        self.assertTrue(attendance.retail_new_hire_training)
        self.assertEqual(attendance.retail_manual_by, self.hr)
        self.assertEqual(attendance.retail_shift_day, self.day)
        self.assertIn("training", attendance.retail_manual_note)
        self.assertFalse(self.env['retail.manual.attendance.request'].search(
            [('employee_id', '=', employee.id)]), "recorded at once, not sent to the GM")
        day = self.env['retail.attendance.day'].search(
            [('employee_id', '=', employee.id), ('date', '=', self.day)])
        self.assertEqual(day.state, 'ok', "judged present straight away")
        self.assertEqual(day.by_hand_label, "By hand · training")

    def test_only_employees_hired_in_the_last_three_days_are_offered(self):
        new = self._hired("New Hire Offered", 3)
        today = self._hired("New Hire Today", 0)
        old = self._hired("New Hire Old", 4)
        undated = self._hired("New Hire Undated", None)
        coming = self._hired("New Hire Coming", -5)
        domain = self.Wizard.with_user(self.hr).fields_get(['employee_id'])['employee_id']['domain']
        offered = self.env['hr.employee'].with_user(self.hr).search(
            [('id', 'in', (new | today | old | undated | coming).ids)] + domain)
        self.assertEqual(offered, new | today)

    def test_somebody_hired_earlier_is_refused_whatever_the_dialog_offers(self):
        for employee in (self._hired("New Hire Old Refused", 4),
                         self._hired("New Hire Undated Refused", None)):
            with self.subTest(employee=employee.name), self.assertRaises(UserError):
                self._enter(employee)
            self.assertFalse(self.Attendance.search([('employee_id', '=', employee.id)]))

    # ------------------------------------------------------------------ what it needs

    def test_the_training_box_and_a_reason_are_needed(self):
        employee = self._hired("New Hire Rules", 1)
        with self.assertRaises(UserError):
            self._enter(employee, in_training=False)
        with self.assertRaises(UserError):
            self._enter(employee, reason="   ")
        self.assertFalse(self.Attendance.search([('employee_id', '=', employee.id)]))

    def test_not_before_the_hire_date_nor_in_the_future(self):
        employee = self._hired("New Hire Dates", 1)
        with self.assertRaises(UserError):
            self._enter(employee, day=self.today - timedelta(days=2))
        with self.assertRaises(UserError):
            self._enter(employee, day=self.today + timedelta(days=1))
        with self.assertRaises(UserError):
            self._enter(employee, came=18.0, left=9.0)
        self.assertFalse(self.Attendance.search([('employee_id', '=', employee.id)]))

    def test_not_over_attendance_already_recorded(self):
        employee = self._hired("New Hire Twice", 2)
        self._enter(employee)
        with self.assertRaises(UserError):
            self._enter(employee, came=12.0, left=20.0)
        self.assertEqual(len(self.Attendance.search([('employee_id', '=', employee.id)])), 1)

    def test_not_in_a_closed_month(self):
        employee = self._hired("New Hire Closed", 2)
        close = self.env['retail.attendance.month.close'].sudo().create({
            'date_from': self.day, 'date_to': self.day, 'department_id': self.branch.id})
        close.write({'state': 'closed'})
        with self.assertRaises(UserError):
            self._enter(employee)

    def test_hr_alone_enters_it(self):
        employee = self._hired("New Hire Not Yours", 1)
        manager = self._user_in('ar_hr.group_team_leader', 'newhire.bm')
        with self.assertRaises(AccessError):
            self._enter(employee, user=manager)
        with self.assertRaises(UserError):
            self.Attendance.with_user(manager)._retail_record_new_hire(
                employee, self._at(self.day, 9.0), self._at(self.day, 18.0), "Training", True)

    def test_the_days_list_offers_new_to_hr(self):
        """One header, holding «New» beside the attendance report: a second <header> hid the
        first, and the web client showed only one of them."""
        arch = etree.fromstring(self.env['retail.attendance.day'].with_user(self.hr).get_view(
            self.env.ref('ar_attendance.view_attendance_day_list').id)['arch'])
        headers = arch.findall('header')
        self.assertEqual(len(headers), 1)
        actions = [button.get('name') for button in headers[0].iter('button')]
        for xmlid in ('ar_attendance.action_new_hire_attendance',
                      'ar_attendance.action_attendance_report'):
            with self.subTest(button=xmlid):
                self.assertIn(str(self.env.ref(xmlid).id), actions)
