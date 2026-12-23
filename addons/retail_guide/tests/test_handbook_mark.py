"""The handbook's mark is decided with the page, not over four calls."""
from odoo.tests import TransactionCase, new_test_user, tagged


@tagged('post_install', '-at_install')
class TestHandbookMark(TransactionCase):

    def _info(self, groups, login):
        return new_test_user(self.env, login=login, groups=groups)._retail_handbook_reader()

    def test_hr_is_told_with_the_page(self):
        self.assertIs(self._info('base.group_user,hr.group_hr_user', 'rc_mark_hr'), True)

    def test_a_plain_employee_is_not(self):
        self.assertIs(self._info('base.group_user', 'rc_mark_staff'), False)

    # The «i» itself: the handbook for the administrator and HR, everybody else's own page --
    # management included, who reach the handbook from the card on that page.

    def _opens_handbook(self, groups, login):
        return new_test_user(self.env, login=login, groups=groups)._retail_i_opens_handbook()

    def test_the_i_opens_the_handbook_for_the_administrator_and_hr(self):
        self.assertIs(self._opens_handbook('base.group_user,base.group_system', 'rc_i_admin'), True)
        self.assertIs(self._opens_handbook('base.group_user,hr.group_hr_user', 'rc_i_hr'), True)

    def test_the_i_opens_everybody_else_his_own_page(self):
        for index, groups in enumerate(('ar_hr.group_ceo', 'ar_hr.group_operations_manager',
                                        'ar_hr.group_executive_viewer',
                                        'ar_hr.group_team_leader', 'base.group_user')):
            with self.subTest(groups=groups):
                self.assertIs(self._opens_handbook('base.group_user,' + groups,
                                                   'rc_i_other_%d' % index), False)
