"""The owner and the CCO are never offered as an employee to pick."""
from odoo.tests import TransactionCase, new_test_user, tagged


@tagged('post_install', '-at_install')
class TestWatchOnlyNotOffered(TransactionCase):

    def test_dropdowns_leave_the_watch_only_out(self):
        watch = self.env.ref('retail_dashboard.group_watch_only', raise_if_not_found=False)
        if not watch:
            self.skipTest("retail_dashboard is not installed")
        Employee = self.env['hr.employee']
        owner = new_test_user(self.env, login='rc_hidden_owner', groups='base.group_user')
        owner.group_ids |= watch
        hidden = Employee.create({'name': "مالك مخفي تجريبي", 'user_id': owner.id})
        seen = Employee.create({'name': "مالك ظاهر تجريبي"})

        ids = [i for i, _name in Employee.name_search("تجريبي")]
        self.assertIn(seen.id, ids)
        self.assertNotIn(hidden.id, ids)
        public = [i for i, _name in self.env['hr.employee.public'].name_search("تجريبي")]
        self.assertNotIn(hidden.id, public)
        self.assertTrue(hidden.exists(), "the record itself stays")
