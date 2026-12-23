"""The «الفروع» side panels list every branch, with 0 beside the ones that have nothing yet."""
from odoo.tests import tagged

from .test_payroll_end_to_end import MONTH_FROM, PayrollCase


@tagged('post_install', '-at_install')
class TestBranchPanel(PayrollCase):

    def setUp(self):
        super().setUp()
        self.root = self.env.ref('ar_hr.branches_department')
        self.empty_branch = self.env['hr.department'].create({
            'name': "Panel Empty Branch", 'parent_id': self.root.id})
        self.section = self.env['hr.department'].create({
            'name': "Panel Cashiers", 'parent_id': self.branch.id})

    def _panel(self, **kwargs):
        result = self.env['hr.payslip'].search_panel_select_range(
            'retail_department_id', enable_counters=True,
            search_domain=[('date_from', '=', MONTH_FROM)], **kwargs)
        return result, {value['id']: value['__count'] for value in result['values']}

    def _employee_in(self, department, wage=5000.0):
        branch, self.branch = self.branch, department
        try:
            return self._employee(wage=wage)
        finally:
            self.branch = branch

    def test_every_branch_is_listed_even_with_nothing_in_it(self):
        self._payslip(self._employee(wage=5000.0))
        result, counts = self._panel()
        self.assertEqual(counts[self.branch.id], 1)
        self.assertEqual(counts[self.empty_branch.id], 0, "listed with no payslip yet")
        self.assertNotIn(self.root.id, counts, "the branches themselves, not «الفروع» above them")
        self.assertNotIn(self.section.id, counts, "nor the sections under them")
        self.assertFalse(any(value['parent_id'] for value in result['values']))

    def test_a_section_counts_under_its_branch_and_picking_the_branch_finds_it(self):
        payslip = self._payslip(self._employee_in(self.section))
        self.assertEqual(payslip.retail_department_id, self.section)
        result, counts = self._panel()
        self.assertEqual(counts[self.branch.id], 1)
        # Picking a branch filters child_of because the panel names a parent field.
        self.assertEqual(result['parent_field'], 'parent_id')
        self.assertEqual(self.env['hr.payslip'].search([
            ('retail_department_id', 'child_of', self.branch.id),
            ('date_from', '=', MONTH_FROM)]), payslip)

    def test_the_filters_in_force_are_counted(self):
        self._payslip(self._employee(wage=5000.0))
        _result, counts = self._panel(filter_domain=[('state', '=', 'done')])
        self.assertEqual(counts[self.branch.id], 0)

    def test_head_office_first(self):
        head_office = self.env.ref('hr.dep_administration', raise_if_not_found=False)
        branches = self.env['hr.department']._retail_panel_branches()
        self.assertIn(self.empty_branch, branches)
        if head_office in branches:
            self.assertEqual(branches[0], head_office)

    def test_a_panel_not_named_is_left_to_odoo(self):
        result = self.env['hr.payslip'].search_panel_select_range(
            'employee_id', enable_counters=True, search_domain=[('id', '=', 0)])
        self.assertEqual(result['values'], [])
