"""The date of birth and the sex read from an Egyptian national ID."""
from datetime import date

from odoo.tests import Form, tagged

from odoo.addons.ar_hr.models.retail_national_id import national_id_facts

from .common import RetailHrCase


@tagged('post_install', '-at_install')
class TestNationalIdFacts(RetailHrCase):

    def test_the_card_says_the_birth_date_and_the_sex(self):
        self.assertEqual(national_id_facts('29805141234515'), (date(1998, 5, 14), 'male'))
        self.assertEqual(national_id_facts('30102280100024'), (date(2001, 2, 28), 'female'))

    def test_what_is_not_a_national_id_says_nothing(self):
        for value in ('2980514123451', '19805141234515', '29813411234515', '29805149934515',
                      '39912310100011', False, ''):
            self.assertEqual(national_id_facts(value, today=date(2026, 10, 12)), (None, None),
                             value)

    def test_a_new_employee_gets_them_from_the_card(self):
        employee = self._create_employee(identification_id='29805141234515')
        self.assertEqual(employee.birthday, date(1998, 5, 14))
        self.assertEqual(employee.sex, 'male')

    def test_what_hr_entered_stays(self):
        employee = self._create_employee(identification_id='29805141234515',
                                         birthday=date(1998, 5, 15), sex='female')
        self.assertEqual(employee.birthday, date(1998, 5, 15))
        self.assertEqual(employee.sex, 'female')

    def test_a_card_typed_later_fills_what_is_empty(self):
        employee = self._create_employee(identification_id=False)
        self.assertFalse(employee.birthday)
        employee.identification_id = '30102280100024'
        self.assertEqual((employee.birthday, employee.sex), (date(2001, 2, 28), 'female'))

    def test_the_people_on_file_are_filled_on_upgrade(self):
        employee = self._create_employee(identification_id='29805141234515')
        employee.write({'birthday': False, 'sex': False})
        self.env['hr.employee']._retail_fill_all_from_national_id()
        self.assertEqual((employee.birthday, employee.sex), (date(1998, 5, 14), 'male'))

    def test_the_form_fills_them_as_the_card_is_typed(self):
        with Form(self.env['hr.employee']) as form:
            form.name = "Form Person"
            form.private_phone = '01012345678'
            form.identification_id = '29805141234515'
            self.assertEqual(form.birthday, date(1998, 5, 14))
            self.assertEqual(form.sex, 'male')
