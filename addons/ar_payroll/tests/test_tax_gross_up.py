"""The tax the company bears is itself taxable, so its base includes it.

Law 91/2005 counts a tax paid on an employee's behalf as a cash benefit accruing to them. The
owner's rule is that the company bears the salary income tax, so taking the statute
literally -- the standing instruction for the tax and insurance rules -- means the declared
figure is grossed up. Computing it on the bare pay is the lower number and leaves a shortfall.
"""
from datetime import date

from odoo.exceptions import UserError
from odoo.tests import tagged

from odoo.addons.ar_payroll.models.retail_payroll_law import (
    monthly_income_tax, monthly_income_tax_grossed_up,
)

from .test_payroll_end_to_end import PayrollCase


@tagged('post_install', '-at_install')
class TestTaxGrossUp(PayrollCase):

    def test_the_grossed_up_tax_is_the_tax_on_the_pay_plus_itself(self):
        """The defining property, checked rather than a number copied out of the code."""
        taxable = 26000.0

        tax = monthly_income_tax_grossed_up(taxable)

        self.assertAlmostEqual(tax, monthly_income_tax(taxable + tax), places=2)

    def test_it_is_more_than_the_tax_on_the_bare_pay(self):
        taxable = 26000.0

        self.assertGreater(monthly_income_tax_grossed_up(taxable),
                           monthly_income_tax(taxable))

    def test_a_month_inside_the_zero_band_is_still_nothing(self):
        """Grossing up must not invent tax where the brackets charge none."""
        self.assertEqual(monthly_income_tax_grossed_up(4000.0), 0.0)
        self.assertEqual(monthly_income_tax_grossed_up(0.0), 0.0)
        self.assertEqual(monthly_income_tax_grossed_up(-100.0), 0.0)

    def test_the_figure_does_not_move_until_somebody_turns_it_on(self):
        """Default off: the gross-up raises what the company declares on a live system, on a
        question the accountant has not answered. The capability ships, the number waits."""
        employee = self._employee(wage=26000.0)

        payslip = self._payslip(employee)

        self.assertFalse(self.env.company.root_id.retail_tax_gross_up)
        self.assertAlmostEqual(payslip.retail_income_tax,
                               monthly_income_tax(payslip.retail_taxable_amount),
                               places=2)

    def test_turning_it_on_is_all_it_takes(self):
        """Answering the accountant's question must be a tick box, not a code change."""
        self.env.company.root_id.sudo().retail_tax_gross_up = True
        employee = self._employee(wage=26000.0)

        payslip = self._payslip(employee)

        self.assertAlmostEqual(payslip.retail_income_tax,
                               monthly_income_tax_grossed_up(payslip.retail_taxable_amount),
                               places=2)
        self.assertGreater(payslip.retail_income_tax,
                           monthly_income_tax(payslip.retail_taxable_amount))

    def test_the_tax_never_reduces_what_the_employee_is_paid(self):
        """Grossing up raises what the company remits and must not touch the net. If it ever
        does, the owner's rule that the employee bears no tax has been broken."""
        bare_net = self._payslip(self._employee(wage=26000.0)).retail_net_amount

        self.env.company.root_id.sudo().retail_tax_gross_up = True
        grossed = self._payslip(self._employee(wage=26000.0))

        self.assertAlmostEqual(bare_net, grossed.retail_net_amount, places=2)
        self.assertGreater(grossed.retail_income_tax, 0.0)

    # ---------------------------------------------------------------- set on the root company

    def _in_a_branch_company(self, wage):
        branch_company = self.env['res.company'].create({
            'name': "Gross-up Branch Co", 'parent_id': self.env.company.root_id.id})
        employee = self._employee(wage=wage)
        employee.sudo().company_id = branch_company
        return employee

    def test_the_switch_on_the_parent_reaches_a_branch_companys_payslip(self):
        """Tester D5: gross-up ON at the parent, and a branch payslip still taxed the bare 26,000
        at 4,204.17. Every payslip sits in its branch company, so the parent's switch never
        reached one."""
        payslip = self._payslip(self._in_a_branch_company(26000.0))
        self.assertAlmostEqual(self._lines(payslip)['TAX'], 4204.17)

        self.env.company.root_id.sudo().retail_tax_gross_up = True
        payslip.compute_sheet()

        self.assertNotEqual(payslip.company_id, self.env.company.root_id)
        self.assertAlmostEqual(self._lines(payslip)['TAX'], monthly_income_tax_grossed_up(26000.0))
        self.assertGreater(self._lines(payslip)['TAX'], 4204.17)

    def test_the_tax_reference_says_what_the_payslip_did(self):
        payslip = self._payslip(self._in_a_branch_company(26000.0))
        tax = payslip.line_ids.filtered(lambda l: l.code == 'TAX')
        self.assertNotIn("grossed up", tax.retail_legal_reference)
        self.assertIn("never deducted from the employee's net", tax.retail_legal_reference)

        self.env.company.root_id.sudo().retail_tax_gross_up = True
        payslip.compute_sheet()
        tax = payslip.line_ids.filtered(lambda l: l.code == 'TAX')
        self.assertIn("included in the base (grossed up)", tax.retail_legal_reference)

    def test_refusing_an_open_month_on_the_parent_refuses_a_branch_payslip(self):
        employee = self._in_a_branch_company(5200.0)
        self._day(employee, date(2026, 8, 24), 'deduction', 0.5)
        self.env.company.root_id.sudo().retail_require_closed_month = True

        with self.assertRaises(UserError):
            self._payslip(employee).action_payslip_done()

    def test_the_payroll_page_shows_on_the_root_company_only(self):
        arch = self.env['res.company'].get_views([(False, 'form')])['views']['form']['arch']
        self.assertIn('name="retail_payroll" invisible="parent_id"', arch)

    def test_the_leave_adjustments_use_the_same_treatment_as_the_rest_of_the_payslip(self):
        """Three computes reach a taxable base; before this they each called the bare function,
        so the setting applied to one and not the others."""
        employee = self._employee(wage=26000.0)
        payslip = self._payslip(employee)

        self.assertAlmostEqual(
            payslip.retail_income_tax,
            payslip._retail_tax_on(payslip.retail_taxable_amount), places=2)
