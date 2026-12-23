"""The one helper that flattens a department sub-tree, and the trap it closes.

Sixteen places wrote search([('id', 'child_of', X)]) by hand. The hand-written form carries a
trap every time: child_of on an empty list is not a guaranteed non-match, and child_of [0]
RAISES, because Odoo resolves hierarchy through parent_path and department 0 has none. Some call
sites guarded for it, most did not, and the ones that did each invented their own guard.
"""
from odoo.tests import TransactionCase, tagged


@tagged('post_install', '-at_install')
class TestDepartmentSubtree(TransactionCase):

    def setUp(self):
        super().setUp()
        Department = self.env['hr.department']
        self.root = Department.create({'name': "Subtree Root"})
        self.child = Department.create({'name': "Subtree Child", 'parent_id': self.root.id})
        self.grandchild = Department.create(
            {'name': "Subtree Grandchild", 'parent_id': self.child.id})
        self.outsider = Department.create({'name': "Subtree Outsider"})

    def test_it_returns_the_department_and_everything_under_it(self):
        subtree = self.root._retail_subtree()

        self.assertIn(self.root, subtree)
        self.assertIn(self.child, subtree)
        self.assertIn(self.grandchild, subtree)
        self.assertNotIn(self.outsider, subtree)

    def test_a_leaf_is_its_own_subtree(self):
        self.assertEqual(self.grandchild._retail_subtree(), self.grandchild)

    def test_several_departments_at_once(self):
        subtree = (self.child | self.outsider)._retail_subtree()

        self.assertIn(self.grandchild, subtree, "the child's own subtree came along")
        self.assertIn(self.outsider, subtree)
        self.assertNotIn(self.root, subtree, "it does not walk upwards")

    def test_nothing_in_means_nothing_out_rather_than_an_exception(self):
        """The whole reason the helper exists. child_of [] is not a guaranteed non-match and
        child_of [0] raises, so every hand-written call site needed its own guard."""
        empty = self.env['hr.department'].browse()

        self.assertEqual(empty._retail_subtree(), empty)

    def test_an_employee_with_no_department_gets_an_empty_charge_scope(self):
        """The call site that used to carry its own if/else for exactly this case."""
        employee = self.env['hr.employee'].create({
            'name': "Subtree No Department", 'private_phone': '01012345678'})

        self.assertFalse(employee.retail_charge_scope_ids)
