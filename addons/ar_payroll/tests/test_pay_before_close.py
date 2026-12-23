"""A payslip confirmed on an open attendance month says so, permanently.

A confirmed payslip is never recomputed, so confirming one while its attendance days can still
be rejudged or waived settles a month on provisional figures. The first fix for that refused the
confirm outright, and the suite showed why that was wrong: no month has ever been closed on this
system, so refusing by default means nobody carrying a single deduction can be paid at all. A
control that makes payroll impossible gets worked around, not used.

So the default records the fact and the company can turn it into a refusal once closing a month
is part of the routine.
"""
from datetime import date

from odoo.exceptions import UserError
from odoo.tests import tagged

from .test_payroll_end_to_end import PayrollCase


@tagged('post_install', '-at_install')
class TestPayBeforeClose(PayrollCase):

    def _with_an_open_deduction(self):
        employee = self._employee(wage=5200.0)
        day = self._day(employee, date(2026, 8, 24), 'deduction', 0.5)
        self.assertFalse(day.is_closed, "the fixture must start open")
        return employee

    # ---------------------------------------------------------------- the default: record it

    def test_confirming_over_an_open_month_is_allowed_and_stamped(self):
        payslip = self._payslip(self._with_an_open_deduction())

        payslip.action_payslip_done()

        self.assertEqual(payslip.state, 'done')
        self.assertTrue(payslip.retail_confirmed_before_close)
        self.assertEqual(payslip.retail_open_deduction_days, 1)

    def test_a_payslip_with_nothing_open_is_not_stamped(self):
        payslip = self._payslip(self._employee(wage=5200.0))

        payslip.action_payslip_done()

        self.assertFalse(payslip.retail_confirmed_before_close)
        self.assertEqual(payslip.retail_open_deduction_days, 0)

    def test_the_stamp_still_says_so_after_the_month_is_closed(self):
        """The reason it is stamped and not computed. A computed field would be re-evaluated
        once the month was closed and would then report the comfortable answer instead of the
        true one, and the whole point is to be able to tell afterwards."""
        employee = self._with_an_open_deduction()
        payslip = self._payslip(employee)
        payslip.action_payslip_done()

        self.Day.search([('employee_id', '=', employee.id)]).write({'is_closed': True})

        self.assertTrue(payslip.retail_confirmed_before_close,
                        "closing the month afterwards rewrote history")

    # ---------------------------------------------------------------- opt in to the refusal

    def test_the_company_can_turn_it_into_a_refusal(self):
        self.env.company.sudo().retail_require_closed_month = True
        payslip = self._payslip(self._with_an_open_deduction())

        with self.assertRaises(UserError) as caught:
            payslip.action_payslip_done()

        self.assertIn("close", str(caught.exception).lower())

    def test_the_override_needs_a_reason_once_the_refusal_is_on(self):
        self.env.company.sudo().retail_require_closed_month = True
        payslip = self._payslip(self._with_an_open_deduction())
        payslip.retail_pay_before_close = True

        with self.assertRaises(UserError):
            payslip.action_payslip_done()

        payslip.retail_pay_before_close_reason = "First month; roster not in use yet"
        payslip.action_payslip_done()
        self.assertEqual(payslip.state, 'done')

    def test_the_refusal_does_not_hold_up_somebody_with_no_deduction_days(self):
        """16 of 136 have a roster. Even with the refusal on, a month with nothing in it to
        close must not stop almost everybody being paid."""
        self.env.company.sudo().retail_require_closed_month = True
        payslip = self._payslip(self._employee(wage=5200.0))

        payslip.action_payslip_done()

        self.assertEqual(payslip.state, 'done')
