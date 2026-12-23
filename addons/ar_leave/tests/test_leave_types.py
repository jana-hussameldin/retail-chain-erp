"""The ten leave types this module keeps, and nothing else active.

Whatever localisation package happens to be installed alongside OCA payroll ships its own leave
types -- 73 of them on production, in languages nobody here reads. hooks.py archives every one of
them that is not ours; these tests pin the ten that survive and what each one is set to. The
ninth, a day off from the official holiday balance, came; the tenth is the day off
for a weekly rest day worked.
"""
from odoo.tests import tagged

from .common import RetailLeaveCase

NAMES = {
    'إجازة سنوية', 'إجازة مرضية', 'إجازة وضع', 'إجازة زواج',
    'إجازة وفاة', 'إجازة أبوة', 'إجازة حج', 'إجازة بدون أجر', 'بدل إجازة رسمية',
    'بدل راحة',
}


@tagged('post_install', '-at_install')
class TestLeaveTypes(RetailLeaveCase):

    def setUp(self):
        super().setUp()
        self.LeaveType = self.env['hr.leave.type']

    def test_only_the_ten_named_types_are_active(self):
        active = self.LeaveType.search([('active', '=', True)])

        self.assertEqual(set(active.mapped('name')), NAMES)

    def test_none_of_them_require_an_allocation(self):
        """Phase 2's own decision, not yet built: any request can be made without a balance."""
        active = self.LeaveType.search([('active', '=', True)])

        self.assertFalse(any(active.mapped('requires_allocation')))

    def test_a_single_manager_approval_and_no_company_restriction(self):
        active = self.LeaveType.search([('active', '=', True)])

        self.assertEqual(set(active.mapped('leave_validation_type')), {'manager'})
        self.assertFalse(any(active.mapped('company_id')),
                         "nine branch companies under one registration must all offer them")

    def test_only_the_unpaid_type_is_marked_unpaid(self):
        unpaid = self.LeaveType.search([('name', '=', 'إجازة بدون أجر')])
        others = self.LeaveType.search([('active', '=', True), ('id', '!=', unpaid.id)])

        self.assertTrue(unpaid.unpaid)
        self.assertFalse(any(others.mapped('unpaid')))

    def test_a_foreign_type_created_after_install_is_left_alone(self):
        """The archiving happens once, on install. A type added afterwards -- by hand, or by
        installing a further localisation package later -- is not swept up retroactively."""
        stray = self.LeaveType.create({'name': "Stray Localisation Type"})

        self.assertTrue(stray.active)
