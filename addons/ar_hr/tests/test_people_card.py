"""The people board's card: the initial where there is no photo, and the years
with the company for HR alone."""
from dateutil.relativedelta import relativedelta

from odoo.tests import TransactionCase, new_test_user, tagged


@tagged('post_install', '-at_install')
class TestPeopleCard(TransactionCase):

    def test_years_with_us_said_the_way_hr_says_it_and_only_to_hr(self):
        today = self.env['res.company']._retail_today()
        employee = self.env['hr.employee'].create({
            'name': "Card Person", 'hire_date': today - relativedelta(years=3, months=2)})
        self.assertEqual(employee.retail_initial, "C")
        self.assertEqual(employee.retail_tenure_label, "3 years with us")
        employee.hire_date = today - relativedelta(months=5)
        self.assertEqual(employee.retail_tenure_label, "5 months with us")
        employee.hire_date = today
        self.assertEqual(employee.retail_tenure_label, "New this month")
        manager = new_test_user(self.env, login='rc_card_bm',
                                groups='base.group_user,ar_hr.group_team_leader')
        self.assertNotIn('retail_tenure_label',
                         self.env['hr.employee'].with_user(manager).fields_get())
