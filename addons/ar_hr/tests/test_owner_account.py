from odoo.tests import TransactionCase, tagged


@tagged('post_install', '-at_install')
class TestOwnerAccount(TransactionCase):

    def test_the_owner_heads_the_chart_once_with_no_way_in_yet(self):
        Users = self.env['res.users'].with_context(active_test=False)
        Employee = self.env['hr.employee'].with_context(active_test=False)
        top = Employee.search([('name', '=', Users.OWNER_REPORTS)], limit=1) or Employee.create(
            {'name': Users.OWNER_REPORTS})
        top.parent_id = False
        existed = Users.search([('login', 'in', Users.OWNER_LOGINS)])

        Users._retail_create_owner_account()
        Users._retail_create_owner_account()

        user = Users.search([('login', 'in', Users.OWNER_LOGINS)])
        self.assertEqual(len(user), 1)
        # Made without a way in; on a copy of production the owner has since given it his own.
        if not existed:
            self.assertFalse(user.email)
        self.assertTrue(user.has_group('ar_hr.group_ceo'))
        owner = Employee.search([('user_id', '=', user.id)])
        self.assertEqual(len(owner), 1)
        self.assertFalse(owner.parent_id)
        self.assertEqual(top.parent_id, owner)
