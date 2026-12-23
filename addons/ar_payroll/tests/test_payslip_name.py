"""The payslip's own name, in Arabic and built from the employee and the period, rather than
OCA's English default -- at the owner's instruction, spelling the day and month out
rather than giving a numeral date."""
from datetime import date
from itertools import count

from odoo.tests import TransactionCase, tagged

_SERIAL = count(1)


@tagged('post_install', '-at_install')
class TestPayslipName(TransactionCase):

    def setUp(self):
        super().setUp()
        self.branches_root = self.env.ref('ar_hr.branches_department')
        self.branch = self.env['hr.department'].create(
            {'name': "Payslip Name Branch", 'parent_id': self.branches_root.id})
        self.structure = self.env.ref('ar_payroll.structure_retail')
        n = next(_SERIAL)
        self.employee = self.env['hr.employee'].create({
            'retail_insurance_status': 'uninsured',
            'name': "Named Employee %s" % n,
            'private_phone': '01012345678',
            'identification_id': '29801029%06d' % n,
            'department_id': self.branch.id,
        })
        self.employee.sudo().write({
            'wage': 5000.0, 'contract_date_start': date(2024, 1, 1),
            'struct_id': self.structure.id,
        })

    def _payslip(self, **values):
        return self.env['hr.payslip'].create({
            'employee_id': self.employee.id,
            'contract_id': self.employee.version_id.id,
            'date_from': date(2026, 8, 21), 'date_to': date(2026, 9, 20),
            **values,
        })

    def test_a_payslip_created_directly_is_named_without_going_through_a_wizard_or_a_form(self):
        payslip = self._payslip()

        self.assertIn(self.employee.name, payslip.name)
        self.assertIn("21 أغسطس", payslip.name)
        self.assertIn("20 سبتمبر", payslip.name)
        self.assertIn("←", payslip.name)

    def test_changing_the_period_renames_the_payslip(self):
        payslip = self._payslip()

        payslip.write({'date_from': date(2026, 9, 21), 'date_to': date(2026, 10, 20)})

        self.assertIn("21 سبتمبر", payslip.name)
        self.assertIn("20 أكتوبر", payslip.name)

    def test_an_explicit_name_passed_on_create_is_not_overwritten(self):
        """The exact path refund_sheet uses: copy passes a name in vals, and it must survive."""
        payslip = self._payslip(name="Refund: something specific")

        self.assertEqual(payslip.name, "Refund: something specific")

    def test_an_explicit_rename_on_write_is_not_immediately_overwritten(self):
        payslip = self._payslip()

        payslip.write({'date_from': date(2026, 9, 21), 'date_to': date(2026, 10, 20),
                       'name': "Corrected by hand"})

        self.assertEqual(payslip.name, "Corrected by hand")
