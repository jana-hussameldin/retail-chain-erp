from odoo.exceptions import UserError
from odoo.tests import new_test_user, tagged

from odoo.addons.ar_hr.tests.common import RetailHrCase


@tagged('post_install', '-at_install')
class TestDeparture(RetailHrCase):
    """Several people leave at once, each with their own reason, and nobody leaves without one."""

    def setUp(self):
        super().setUp()
        self.hr = new_test_user(self.env, login='rc_departure_hr',
                                groups='base.group_user,hr.group_hr_user')
        self.salary = self.env.ref('ar_hr.departure_reason_salary')
        self.distance = self.env.ref('ar_hr.departure_reason_distance')

    def test_each_person_leaves_with_their_own_reason(self):
        first = self._create_employee(name="Leaves For Salary")
        second = self._create_employee(name="Leaves For Distance")
        departure = self.env['retail.departure'].with_user(self.hr).create({'line_ids': [
            (0, 0, {'employee_id': first.id, 'reason_id': self.salary.id}),
            (0, 0, {'employee_id': second.id, 'reason_id': self.distance.id,
                    'note': "Moved to Alexandria"}),
        ]})

        departure.action_confirm()

        self.assertFalse(first.active)
        self.assertFalse(second.active)
        self.assertEqual(first.departure_reason_id, self.salary)
        self.assertEqual(second.departure_reason_id, self.distance)
        self.assertIn("Alexandria", second.departure_description)

    def test_nobody_is_archived_without_a_reason(self):
        employee = self._create_employee(name="Archived Bare")

        with self.assertRaises(UserError):
            employee.with_user(self.hr).write({'active': False})
        self.assertTrue(employee.active)

    # ---------------------------------------------------------------- a button, not a menu

    def test_departures_opens_from_the_selected_employees(self):
        first = self._create_employee(name="Selected One")
        second = self._create_employee(name="Selected Two")

        action = (first | second).with_user(self.hr).action_retail_departures()

        self.assertEqual(action['res_model'], 'retail.departure')
        self.assertEqual(action['target'], 'new')
        lines = action['context']['default_line_ids']
        self.assertEqual({line[2]['employee_id'] for line in lines}, {first.id, second.id})

    def test_only_hr_opens_departures(self):
        employee = self._create_employee(name="Not By A Clerk")
        clerk = new_test_user(self.env, login='rc_departure_clerk', groups='base.group_user')

        with self.assertRaises(UserError):
            employee.with_user(clerk).action_retail_departures()

    def test_departures_has_no_menu_of_its_own(self):
        """Owner's merge #4: the screen opens from the employee form and list."""
        self.assertFalse(self.env.ref('ar_hr.menu_retail_departure',
                                      raise_if_not_found=False))
        Employee = self.env['hr.employee'].with_user(self.hr)
        form = Employee.get_view(self.env.ref('hr.view_employee_form').id, 'form')['arch']
        listing = Employee.get_view(self.env.ref('hr.view_employee_tree').id, 'list')['arch']
        self.assertIn('action_retail_departures', form)
        self.assertIn('action_retail_departures', listing)
