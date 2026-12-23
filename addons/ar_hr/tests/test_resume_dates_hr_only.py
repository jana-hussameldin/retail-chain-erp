"""Rule 10: the contract dates hr_skills lists on every employee page are HR's and management's.

hr_skills checked only that the reader may open the colleague's public card, then read the
contracts as superuser, so a branch manager read anybody's hire and contract-end dates."""
from datetime import date

from odoo.tests import new_test_user, tagged

from .common import RetailHrCase


@tagged('post_install', '-at_install')
class TestResumeDatesHrOnly(RetailHrCase):

    def setUp(self):
        super().setUp()
        self.employee = self._create_employee(name="Resume Dates", job_title="Cashier")
        self.employee.version_id.sudo().write({'contract_date_start': date(2024, 1, 1),
                                               'job_title': "Cashier"})

    def _lines(self, user):
        return self.env['hr.employee'].with_user(user).get_internal_resume_lines(
            self.employee.id, 'hr.employee')

    def test_a_branch_manager_and_a_colleague_get_no_dates(self):
        for group in ('ar_hr.group_team_leader', 'base.group_user'):
            user = new_test_user(self.env, login='rc_resume_%s' % group.split('.')[1],
                                 groups='base.group_user,%s' % group)
            with self.subTest(group=group):
                self.assertEqual(self._lines(user), [])

    def test_hr_and_the_employee_themselves_still_see_them(self):
        hr = new_test_user(self.env, login='rc_resume_hr', groups='base.group_user,hr.group_hr_user')
        self.assertTrue(self._lines(hr))
        own = new_test_user(self.env, login='rc_resume_own', groups='base.group_user')
        self.employee.user_id = own
        self.assertEqual(self._lines(own), self._lines(hr))
