"""A section made in a branch's company with no parent goes under that branch. HR made التشغيل, الكاشير and المالية in Dar Es-Saada and Dokki with the
parent left empty: they had no branch, and moving the branch's cashier into one was refused as a
move to another branch."""
from odoo.tests import TransactionCase, tagged


@tagged('post_install', '-at_install')
class TestSectionLandsInBranch(TransactionCase):

    def setUp(self):
        super().setUp()
        root = self.env.ref('ar_hr.branches_department')
        self.branch = self.env['hr.department'].create({'name': "Test Branch S", 'parent_id': root.id})
        self.branch.action_create_branch_company()
        self.company = self.branch.branch_company_id

    def test_no_parent_lands_under_the_branch_of_its_company(self):
        section = self.env['hr.department'].create({'name': "Cashier", 'company_id': self.company.id})
        self.assertEqual(section.parent_id, self.branch)
        self.assertEqual(section.branch_company_owner_id, self.company)

    def test_a_parent_given_is_kept(self):
        other = self.env['hr.department'].create({'name': "Elsewhere"})
        section = self.env['hr.department'].create(
            {'name': "Cashier", 'company_id': self.company.id, 'parent_id': other.id})
        self.assertEqual(section.parent_id, other)

    def test_the_branch_itself_is_not_made_its_own_child(self):
        self.assertNotEqual(self.branch.parent_id, self.branch)
