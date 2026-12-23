"""The five HR officers hold identical rights."""
from odoo.tests import TransactionCase, new_test_user, tagged


@tagged('post_install', '-at_install')
class TestHrOfficersIdentical(TransactionCase):

    def test_a_hand_given_oca_payroll_role_is_taken_off_and_all_can_export(self):
        plain = new_test_user(self.env, login='rc_same_plain', groups='base.group_user,hr.group_hr_user')
        extra = new_test_user(self.env, login='rc_same_extra',
                              groups='base.group_user,hr.group_hr_user,payroll.group_payroll_user')
        self.assertIn(self.env.ref('hr.group_hr_manager'), extra.all_group_ids)

        self.env['ir.config_parameter'].sudo().set_param('ar_hr.oca_payroll_user_dropped', '')
        self.env['res.users']._retail_drop_oca_payroll_user()

        self.assertEqual(plain.all_group_ids, extra.all_group_ids)
        self.assertTrue(plain.has_group('base.group_allow_export'))
        self.assertTrue(plain.has_group('ar_payroll.group_payroll_officer'))
        self.assertTrue(self.env.ref('base.user_admin').has_group('payroll.group_payroll_manager'),
                        "the administrator keeps everything")
