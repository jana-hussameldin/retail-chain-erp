"""A branch given its company after its people were on file takes its people with it.

UX review, a branch given its company late left everybody already in it in the
company they had, outside the branch's lists and rules. A leaver's archived record is left where
it was closed.
"""
from odoo.tests import TransactionCase, new_test_user, tagged


@tagged('post_install', '-at_install')
class TestBranchCompanyReachesItsPeople(TransactionCase):

    def test_people_already_in_a_branch_join_the_company_it_is_given(self):
        root = self.env.ref('ar_hr.branches_department')
        Department = self.env['hr.department']
        Employee = self.env['hr.employee']
        branch = Department.create({'name': "Reach Late Branch", 'parent_id': root.id})
        section = Department.create({'name': "Reach Late Cashier", 'parent_id': branch.id})
        accountant = new_test_user(self.env, login='rc_reach_late_acc', groups='base.group_user')
        clerk = Employee.create({'name': "Reach Late Accountant", 'user_id': accountant.id,
                                 'department_id': branch.id, 'private_phone': '01012345678'})
        cashier = Employee.create({'name': "Reach Late Cashier Person",
                                   'department_id': section.id, 'private_phone': '01012345678'})
        leaver = Employee.create({'name': "Reach Late Leaver", 'department_id': section.id,
                                  'private_phone': '01012345678'})
        leaver.active = False
        before = leaver.company_id

        branch.action_create_branch_company()

        company = branch.branch_company_id
        self.assertEqual(clerk.company_id, company)
        self.assertEqual(cashier.company_id, company, "a section's people too")
        self.assertIn(company, accountant.company_ids, "and the login of someone who works there")
        self.assertEqual(leaver.company_id, before, "a leaver's archived record is left alone")
