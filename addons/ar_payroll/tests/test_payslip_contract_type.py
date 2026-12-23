"""Contract type on the payslip: read-only always, taken from the employee's own contract -- at
the owner's instruction, which closes the gap a prompt left open (an
employee with no contract type could still have one picked by hand on the payslip itself)."""
from datetime import date
from itertools import count

from odoo.tests import TransactionCase, tagged

_SERIAL = count(1)


@tagged('post_install', '-at_install')
class TestPayslipContractType(TransactionCase):

    def setUp(self):
        super().setUp()
        self.branches_root = self.env.ref('ar_hr.branches_department')
        self.branch = self.env['hr.department'].create(
            {'name': "Contract Type Branch", 'parent_id': self.branches_root.id})
        self.structure = self.env.ref('ar_payroll.structure_retail')

    def _employee(self, **values):
        n = next(_SERIAL)
        employee = self.env['hr.employee'].create({
            'retail_insurance_status': 'uninsured',
            'name': "Typed %s" % n,
            'private_phone': '01012345678',
            'identification_id': '29801029%06d' % n,
            'department_id': self.branch.id,
            **values,
        })
        employee.sudo().write({
            'wage': 5000.0, 'contract_date_start': date(2024, 1, 1),
            'struct_id': self.structure.id,
        })
        return employee

    def _payslip(self, employee):
        return self.env['hr.payslip'].create({
            'employee_id': employee.id,
            'contract_id': employee.version_id.id,
            'date_from': date(2026, 8, 21), 'date_to': date(2026, 9, 20),
        })

    def test_the_payslip_takes_the_employees_contract_type(self):
        permanent = self.env.ref('hr.contract_type_permanent')
        employee = self._employee(contract_type_id=permanent.id)

        payslip = self._payslip(employee)

        self.assertEqual(payslip.retail_contract_type_id, permanent)

    def test_a_new_employee_always_has_a_contract_type(self):
        """Everybody starts on probation (work regulation, clause 9), so an employee created
        without a contract type still has one on their file -- Probation, set on create."""
        employee = self._employee()

        payslip = self._payslip(employee)

        self.assertEqual(payslip.retail_contract_type_id,
                         self.env.ref('ar_hr.contract_type_probation'))

    def test_the_contract_type_follows_the_contract_not_a_hand_pick(self):
        """No fallback left to test: a payslip no longer accepts one at all, hand-picked or not --
        writing to the field directly is the only way left to change it, and the very next
        recompute (any write touching employee_id/date_from/date_to) puts the contract's own
        value straight back."""
        permanent = self.env.ref('hr.contract_type_permanent')
        temporary = self.env.ref('hr.contract_type_temporary')
        employee = self._employee(contract_type_id=permanent.id)
        payslip = self._payslip(employee)

        payslip.retail_contract_type_id = temporary
        payslip._compute_retail_contract_type()

        self.assertEqual(payslip.retail_contract_type_id, permanent)
