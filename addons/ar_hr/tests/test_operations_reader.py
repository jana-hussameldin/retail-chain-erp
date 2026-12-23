"""The Operations Manager reads every employee's file but the pay, the national ID and the bank
."""
from datetime import date

from odoo.exceptions import AccessError
from odoo.tests import new_test_user, tagged

from odoo.addons.ar_hr.tests.common import RetailHrCase


@tagged('post_install', '-at_install')
class TestOperationsReader(RetailHrCase):

    def setUp(self):
        super().setUp()
        self.ops = new_test_user(self.env, login='rc_ops_reader',
                                 groups='base.group_user,ar_hr.group_operations_manager')
        self.employee = self.env['hr.employee'].create({
            'name': 'Ops Reader Subject', 'private_phone': '01000000001',
            'identification_id': '29001010101010', 'wage': 9000})

    def test_the_file_reads_but_for_the_pay_the_id_and_the_bank(self):
        seen = self.employee.with_user(self.ops)
        self.assertEqual(seen.name, 'Ops Reader Subject')
        self.assertEqual(seen.private_phone, '01000000001')
        # The contract's dates and type too, though hr keeps them with the pay.
        seen.read(['departure_date', 'birthday', 'private_street', 'contract_date_start',
                   'contract_date_end', 'contract_type_id'])
        for name in ('wage', 'identification_id', 'bank_account_ids', 'grade_id'):
            with self.assertRaises(AccessError, msg=name):
                seen.read([name])

    def test_the_employees_menu_is_his(self):
        menus = self.env['ir.ui.menu'].with_user(self.ops)._visible_menu_ids()
        self.assertIn(self.env.ref('hr.menu_hr_employee_payroll').id, menus)

    def test_he_still_writes_nothing(self):
        with self.assertRaises(AccessError):
            self.employee.with_user(self.ops).write({'private_phone': '01100000000'})

    def test_an_ops_manager_who_also_leads_a_team_still_sees_every_branch(self):
        """Odoo ORs the rules of a user's own groups, and a group with no rule on the model opens
        nothing: the team-leader rule cut a combined ops manager down to his own reports."""
        root = self.env.ref('ar_hr.branches_department')
        Department = self.env['hr.department']
        other = Department.create({'name': 'Ops Other Branch', 'parent_id': root.id})
        boss = new_test_user(self.env, login='rc_ops_branch_boss', groups=(
            'base.group_user,ar_hr.group_operations_manager,ar_hr.group_team_leader'))
        stranger = self.env['hr.employee'].create({
            'name': 'Ops Other Branch Clerk', 'department_id': other.id,
            'private_phone': '01000000002', 'identification_id': '29001010101011',
            'hire_date': date(2026, 1, 1)})
        resignation = self.env['retail.resignation'].create({
            'employee_id': stranger.id, 'submitted_on': date(2026, 9, 1),
            'last_working_day': date(2026, 9, 30), 'reason': 'Moving away.',
            'custody_ids': [(0, 0, {'name': 'Locker key'})]})
        self.env.flush_all()
        as_boss = self.env(user=boss)
        self.assertIn(stranger, as_boss['hr.employee'].search([]))
        self.assertIn(stranger.version_id, as_boss['hr.version'].search([]))
        self.assertIn(resignation, as_boss['retail.resignation'].search([]))
        self.assertIn(resignation.custody_ids, as_boss['retail.resignation.custody'].search([]))
