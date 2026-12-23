"""HR decides before the month is paid.

A deduction or an advance still waiting for a signature is neither taken nor left out on purpose.
Confirming over it settled the month on an open question, and the entry then fell into a month
already paid. Only an approved entry deducts; until every entry of the month is approved or
refused, the payslip is not confirmed -- alone or from the run.
"""
from datetime import date

from odoo.exceptions import RedirectWarning
from odoo.tests import tagged

from .test_payroll_end_to_end import MONTH_FROM, MONTH_TO, PayrollCase


@tagged('post_install', '-at_install')
class TestDecideBeforePay(PayrollCase):

    def _waiting(self, employee, **values):
        charge = self.Charge.sudo().create(dict({
            'employee_id': employee.id, 'charge_type': 'deduction',
            'reason_type': 'cashier_shortage', 'reason': "Till short.", 'amount': 150.0,
            'date': date(2026, 9, 1)}, **values))
        charge.state = 'to_approve'
        return charge

    def test_a_deduction_waiting_for_hr_stops_the_payslip_and_opens_it(self):
        employee = self._employee(wage=5200.0)
        waiting = self._waiting(employee)
        payslip = self._payslip(employee)

        with self.assertRaises(RedirectWarning) as caught:
            payslip.action_payslip_done()

        self.assertIn(waiting.display_name, caught.exception.args[0])
        self.assertEqual(caught.exception.args[1]['domain'], [('id', 'in', waiting.ids)])
        self.assertNotEqual(payslip.state, 'done')

    def test_once_approved_it_is_paid_and_deducted(self):
        employee = self._employee(wage=5200.0)
        waiting = self._waiting(employee)
        payslip = self._payslip(employee)
        waiting.state = 'approved'

        payslip.action_payslip_done()

        self.assertEqual(payslip.state, 'done')
        self.assertEqual(self._lines(payslip)['NET'], 5050.0)

    def test_once_refused_it_is_paid_without_it(self):
        employee = self._employee(wage=5200.0)
        waiting = self._waiting(employee, charge_type='advance', reason_type='advance',
                                amount=500.0, date=date(2026, 8, 25))
        payslip = self._payslip(employee)
        waiting.state = 'refused'

        payslip.action_payslip_done()

        self.assertEqual(payslip.state, 'done')
        self.assertEqual(self._lines(payslip)['NET'], 5200.0)

    def test_a_draft_counts_as_waiting_too_and_another_month_does_not(self):
        employee = self._employee(wage=5200.0)
        draft = self._waiting(employee)
        draft.state = 'draft'
        self._waiting(employee, date=date(2026, 9, 25))
        payslip = self._payslip(employee)

        self.assertEqual(payslip._retail_undecided_charges(), draft)

    def test_a_branch_with_something_waiting_gets_no_payslips_until_it_is_decided(self):
        """a branch's payslips are made once its attendance is closed and
        nothing is left waiting for approval. the run no longer refuses the
        month over it -- that branch gets none, and its people are named instead."""
        waiting_for = self._employee(wage=5200.0)
        colleague = self._employee(wage=5200.0)
        charge = self._waiting(waiting_for)
        run = self.env['hr.payslip.run'].create({
            'date_start': MONTH_FROM, 'date_end': MONTH_TO,
            'retail_department_ids': [(6, 0, self.branch.ids)]})

        # Names, not the reason: the reason is translated, and asserting its English source is
        # the mistake that failed four tests on the Arabic database.
        run.action_retail_generate()
        self.assertFalse(run.slip_ids)
        self.assertIn(waiting_for.name, run.retail_skipped_html)
        self.assertIn(colleague.name, run.retail_skipped_html,
                      "the whole branch waits, not only the person with something open")

        self._close_attendance()
        run.action_retail_generate()
        self.assertFalse(run.slip_ids, "the attendance is closed but the charge still waits")

        charge.sudo().state = 'approved'
        run.action_retail_generate()
        self.assertEqual(len(run.slip_ids), 2)
