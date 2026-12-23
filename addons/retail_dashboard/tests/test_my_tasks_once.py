"""Nothing on My Tasks twice: «مهامي متكرره مرتيين» and «مصروفات للاعتماد
موجوده مرتين»."""
from odoo.tests import TransactionCase, new_test_user, tagged


@tagged('post_install', '-at_install')
class TestMyTasksOnce(TransactionCase):

    def test_both_expense_roles_are_one_card(self):
        """Approving signs every role the user holds, so one card counts what waits on either."""
        user = new_test_user(
            self.env, login='rc_tasks_once_both',
            groups='base.group_user,ar_expense_approval.group_expense_approver,'
                   'ar_expense_approval.group_expense_approver_gm')
        tasks = self.env['retail.task.board'].with_user(user)._retail_tasks()
        expenses = [task for task in tasks
                    if task and task['model'] == 'retail.expense.approval']
        self.assertEqual(len(expenses), 1)
        domain = expenses[0]['domain']
        self.assertIn(('approved_finance_by', '=', False), domain)
        self.assertIn(('approved_gm_by', '=', False), domain)

    def test_one_role_waits_on_its_own_signature_only(self):
        user = new_test_user(
            self.env, login='rc_tasks_once_finance',
            groups='base.group_user,ar_expense_approval.group_expense_approver')
        tasks = self.env['retail.task.board'].with_user(user)._retail_tasks()
        expenses = [task for task in tasks
                    if task and task['model'] == 'retail.expense.approval']
        self.assertEqual([task['domain'] for task in expenses],
                         [[('state', '=', 'to_approve'), ('approved_finance_by', '=', False)]])

    def test_the_app_has_no_entry_repeating_its_own_name(self):
        app = self.env.ref('retail_dashboard.menu_branch_home')
        entries = self.env['ir.ui.menu'].sudo().search([('parent_id', '=', app.id)])
        self.assertFalse(entries.filtered(lambda menu: menu.action == app.action))
