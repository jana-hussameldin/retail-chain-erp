"""The leaver keeps a status, and the Former employees list shows it (HR's change list, item 9)."""
from ast import literal_eval
from datetime import date

from odoo.tests import new_test_user, tagged

from odoo.addons.ar_hr.tests.common import RetailHrCase


@tagged('post_install', '-at_install')
class TestEmployeeStatus(RetailHrCase):

    def setUp(self):
        super().setUp()
        self.hr = new_test_user(self.env, login='rc_status_hr',
                                groups='base.group_user,hr.group_hr_user')
        self.gm = new_test_user(self.env, login='rc_status_gm',
                                groups='base.group_user,ar_hr.group_ceo')
        self.plain = new_test_user(self.env, login='rc_status_plain', groups='base.group_user')
        self.menu = self.env.ref('ar_hr.menu_employee_former')

    def _employee(self, name):
        employee = self._create_employee(name=name, hire_date=date(2026, 1, 1))
        employee.version_id.contract_date_start = date(2026, 1, 1)
        return employee

    def _former(self, user):
        action = self.env.ref('ar_hr.action_employee_former')
        return self.env['hr.employee'].with_user(user).with_context(
            **literal_eval(action.context)).search(literal_eval(action.domain))

    def test_a_cleared_resignation_is_resigned_and_listed(self):
        employee = self._employee("Status Resigner")
        resignation = self.env['retail.resignation'].create({
            'employee_id': employee.id, 'submitted_on': date(2026, 9, 1),
            'last_working_day': date(2026, 9, 30), 'reason': "Moving city."})
        resignation.with_user(self.hr).action_submit()
        resignation.with_user(self.hr).action_accept()
        self.assertEqual(employee.sudo().departure_date, date(2026, 9, 30))
        self.assertEqual(employee.rc_status, 'working')
        self.assertFalse(employee.rc_status_date, "not left yet: the date is set ahead")

        resignation.with_user(self.hr).action_clear()

        self.assertFalse(employee.active)
        self.assertEqual(employee.rc_status, 'resigned')
        self.assertEqual(employee.rc_status_date, date(2026, 9, 30))
        self.assertIn(employee, self._former(self.hr))
        self.assertIn(employee, self._former(self.gm))

    def test_stopped_coming_is_absconded(self):
        employee = self._employee("Status Absconder")
        self.env['retail.departure'].with_user(self.hr).create({'line_ids': [(0, 0, {
            'employee_id': employee.id, 'departure_date': date(2026, 9, 10),
            'reason_id': self.env.ref('ar_hr.departure_reason_absconded').id})]}).action_confirm()

        self.assertEqual(employee.rc_status, 'absconded')
        self.assertEqual(employee.rc_status_reason_id,
                         self.env.ref('ar_hr.departure_reason_absconded'))
        self.assertEqual(self.env['hr.employee'].with_context(active_test=False).search_count(
            [('id', '=', employee.id), ('rc_status', '=', 'absconded')]), 1)

    def test_somebody_working_is_not_listed(self):
        employee = self._employee("Status Worker")

        self.assertEqual(employee.rc_status, 'working')
        self.assertNotIn(employee, self._former(self.hr))

    def test_only_hr_and_the_general_manager_see_the_list(self):
        Menu = self.env['ir.ui.menu']
        self.assertIn(self.menu.id, Menu.with_user(self.hr)._visible_menu_ids())
        self.assertIn(self.menu.id, Menu.with_user(self.gm)._visible_menu_ids())
        self.assertNotIn(self.menu.id, Menu.with_user(self.plain)._visible_menu_ids())
