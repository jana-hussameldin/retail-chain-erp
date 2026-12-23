"""the salary certificate, the experience certificate and the salary breakdown,
on the shared letterhead, numbered, and kept as they were issued."""
from datetime import date

from odoo.exceptions import AccessError, UserError
from odoo.tests import new_test_user, tagged

from odoo.addons.ar_payroll.tests.test_payroll_end_to_end import PayrollCase


@tagged('post_install', '-at_install')
class TestHrLetters(PayrollCase):

    def setUp(self):
        super().setUp()
        self.hr = new_test_user(self.env, login='rc_letter_hr',
                                groups='base.group_user,hr.group_hr_user')
        self.employee = self._employee(wage=6000.0, transport=400.0, start=date(2024, 3, 1))
        self.Letter = self.env['retail.hr.letter'].with_user(self.hr)

    def _html(self, letter):
        return self.env['ir.actions.report'].with_user(self.hr)._render_qweb_html(
            'retail_reports.report_hr_letter', letter.ids)[0].decode()

    def test_a_salary_certificate_states_the_pay_and_is_numbered(self):
        letter = self.Letter.create({'employee_id': self.employee.id, 'kind': 'salary',
                                     'addressed_to': "بنك مصر"})

        self.assertTrue(letter.number.startswith('HR/'))
        self.assertEqual((letter.basic_wage, letter.transport, letter.total_wage),
                         (6000.0, 400.0, 6400.0))
        html = self._html(letter)
        for expected in (self.employee.name, self.employee.identification_id, "شهادة راتب",
                         "بنك مصر", letter.number, "6,400.00"):
            self.assertIn(expected, html)

    def test_a_letter_that_leaves_the_company_carries_no_internal_stamp(self):
        """the bank or «whom it may concern» read the company's name at the foot,
        not «for internal use» and the name of whoever printed it."""
        letter = self.Letter.create({'employee_id': self.employee.id, 'kind': 'experience'})
        html = self._html(letter)

        self.assertNotIn('Printed by', html)
        self.assertNotIn('internal use', html)
        self.assertNotIn(self.hr.name, html.split('class="footer"')[-1])

    def test_a_letter_keeps_what_it_said_the_day_it_was_issued(self):
        letter = self.Letter.create({'employee_id': self.employee.id, 'kind': 'breakdown'})
        self.employee.version_id.sudo().wage = 9000.0

        self.assertEqual(letter.basic_wage, 6000.0)
        self.assertIn("6,000.00", self._html(letter))
        with self.assertRaises(UserError):
            letter.write({'kind': 'salary'})
        letter.write({'addressed_to': "سفارة"})

    def test_two_letters_take_two_numbers(self):
        first = self.Letter.create({'employee_id': self.employee.id, 'kind': 'salary'})
        second = self.Letter.create({'employee_id': self.employee.id, 'kind': 'experience'})
        self.assertNotEqual(first.number, second.number)

    def test_an_experience_certificate_says_still_working_or_until_when(self):
        working = self.Letter.create({'employee_id': self.employee.id, 'kind': 'experience'})
        self.assertFalse(working.left_on)
        self.assertIn("ولا يزال على رأس عمله", self._html(working))

        self.employee.sudo().departure_date = date(2026, 9, 1)
        left = self.Letter.create({'employee_id': self.employee.id, 'kind': 'experience'})
        self.assertEqual(left.left_on, date(2026, 9, 1))
        self.assertIn("في الفترة من", self._html(left))

    def test_no_salary_letter_for_a_person_with_no_wage(self):
        unpaid = self._employee(wage=0.0)
        with self.assertRaises(UserError):
            self.Letter.create({'employee_id': unpaid.id, 'kind': 'salary'})
        self.Letter.create({'employee_id': unpaid.id, 'kind': 'experience'})

    def test_a_team_leader_issues_and_reads_no_letter(self):
        """Pay, a national ID and dates of employment (house rule 10)."""
        manager = new_test_user(self.env, login='rc_letter_manager',
                                groups='base.group_user,ar_hr.group_team_leader')
        letter = self.Letter.create({'employee_id': self.employee.id, 'kind': 'salary'})
        with self.assertRaises(AccessError):
            self.env['retail.hr.letter'].with_user(manager).create(
                {'employee_id': self.employee.id, 'kind': 'salary'})
        with self.assertRaises(AccessError):
            letter.with_user(manager).read(['total_wage'])
