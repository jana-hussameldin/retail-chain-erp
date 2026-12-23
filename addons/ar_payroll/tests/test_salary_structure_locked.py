"""One salary structure for the whole company, at the owner's instruction: every
contract gets it automatically, and every screen that used to offer a choice shows it read-only
instead -- the employee form's own Payroll tab and the contract template both do."""
from datetime import date
from itertools import count
from lxml import etree

from odoo.tests import TransactionCase, tagged

_SERIAL = count(1)


@tagged('post_install', '-at_install')
class TestSalaryStructureLocked(TransactionCase):

    def setUp(self):
        super().setUp()
        self.branches_root = self.env.ref('ar_hr.branches_department')
        self.branch = self.env['hr.department'].create(
            {'name': "Structure Lock Branch", 'parent_id': self.branches_root.id})
        self.structure = self.env.ref('ar_payroll.structure_retail')

    def _employee(self, **values):
        n = next(_SERIAL)
        return self.env['hr.employee'].create({
            'name': "Structure Locked %s" % n,
            'private_phone': '01012345678',
            'identification_id': '29801029%06d' % n,
            'department_id': self.branch.id,
            **values,
        })

    def test_a_new_contract_gets_the_one_structure_without_being_asked(self):
        employee = self._employee()
        employee.sudo().write({'wage': 5000.0, 'contract_date_start': date(2024, 1, 1)})

        self.assertEqual(employee.version_id.struct_id, self.structure)

    def test_an_explicit_structure_passed_on_create_still_wins(self):
        """Nothing today creates a version with a different structure -- there is only the one --
        but the default must not clobber a value a caller did supply."""
        other_structure = self.env['hr.payroll.structure'].create({
            'name': "Some Other Structure", 'code': "TEST_OTHER"})
        employee = self._employee()

        # A distinct date_version: the employee already got one today, when it was created, and
        # hr.version allows only one per employee per day.
        version = self.env['hr.version'].sudo().create({
            'employee_id': employee.id,
            'date_version': date(2024, 1, 1),
            'struct_id': other_structure.id,
        })

        self.assertEqual(version.struct_id, other_structure)

    def test_the_structure_is_read_only_on_the_employee_form(self):
        view = self.env['hr.employee'].get_view(view_type='form')
        struct_field = etree.fromstring(view['arch']).find(".//field[@name='struct_id']")

        self.assertEqual(struct_field.get('readonly'), '1')

    def test_the_structure_is_read_only_on_the_contract_template(self):
        view = self.env['hr.version'].get_view(view_type='form')
        struct_field = etree.fromstring(view['arch']).find(".//field[@name='struct_id']")

        self.assertEqual(struct_field.get('readonly'), '1')
