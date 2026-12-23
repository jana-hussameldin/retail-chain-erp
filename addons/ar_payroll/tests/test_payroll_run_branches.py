"""The payroll run, branch by branch.

. Every active employee of the run's branches who is not senior management
ends the generate either on a payslip or named with the reason; each branch says whether its month
is closed and what still waits, and opens its month close.
"""
from datetime import date
from unittest.mock import patch

from odoo.exceptions import UserError
from odoo.tests import tagged

from .test_payroll_end_to_end import MONTH_FROM, MONTH_TO, PayrollCase


@tagged('post_install', '-at_install')
class TestPayrollRunBranches(PayrollCase):

    def setUp(self):
        super().setUp()
        self.Run = self.env['hr.payslip.run']
        self.Close = self.env['retail.attendance.month.close']
        self.closed_branch = self.branch
        self.open_branch = self.env['hr.department'].create({
            'name': "Payroll Open Branch",
            'parent_id': self.env.ref('ar_hr.branches_department').id})
        # A company-wide close stands in for every branch that has none of its own, so one left
        # over the month in the database (staging gets a draft the moment someone opens Monthly
        # Close) would answer for the open branch. Open closes are dropped inside the test's
        # transaction; one already sent or closed cannot be, and the branch rows are then not
        # what these tests measure.
        company_wide = self.Close.sudo().search([
            ('department_id', '=', False),
            ('date_from', '<=', MONTH_TO), ('date_to', '>=', MONTH_FROM)])
        if company_wide.filtered(lambda close: close.state != 'open'):
            self.skipTest("A company-wide close over the month has already been sent or closed.")
        company_wide.unlink()
        self._close_attendance(self.closed_branch)

    def _in(self, branch, wage=6000.0):
        employee = self._employee(wage=wage)
        employee.department_id = branch
        return employee

    def _run(self):
        return self.Run.create({
            'date_start': MONTH_FROM, 'date_end': MONTH_TO,
            'retail_department_ids': [(6, 0, (self.closed_branch | self.open_branch).ids)]})

    def _line(self, run, branch):
        self.env.invalidate_all()
        return run.retail_branch_ids.filtered(lambda line: line.department_id == branch)

    def test_every_employee_is_paid_or_named(self):
        paid = self._in(self.closed_branch) | self._in(self.closed_branch)
        held = self._in(self.open_branch)
        no_wage = self._in(self.closed_branch, wage=0.0)
        executive = self._in(self.closed_branch)
        executive.sudo().retail_is_executive = True
        run = self._run()

        run.action_retail_generate()

        self.assertEqual(run.slip_ids.employee_id, paid)
        for employee, reason in ((held, "attendance not closed"),
                                 (no_wage, "no basic wage")):
            with self.subTest(employee=employee.name):
                self.assertIn(employee.name, run.retail_skipped_html)
                self.assertIn(reason, run.retail_skipped_html)
        self.assertNotIn(executive, run.slip_ids.employee_id,
                         "senior management is not paid through the run (owner, 2026-10-04)")

    def test_each_branch_says_whether_its_month_is_closed(self):
        self._in(self.closed_branch)
        self._in(self.open_branch)
        run = self._run()

        closed, open_ = self._line(run, self.closed_branch), self._line(run, self.open_branch)

        self.assertEqual((closed.attendance_state, closed.is_ready, closed.employee_count),
                         ('closed', True, 1))
        self.assertEqual((open_.attendance_state, open_.is_ready), ('none', False))
        self.assertEqual((run.retail_branch_count, run.retail_branch_ready_count), (2, 1))

    def test_the_row_opens_the_branch_close_and_closing_it_frees_the_branch(self):
        person = self._in(self.open_branch)
        run = self._run()
        line = self._line(run, self.open_branch)

        action = line.action_open_close()
        close = self.Close.browse(action['res_id'])
        self.assertEqual((close.department_id, close.date_from, close.date_to, close.state),
                         (self.open_branch, MONTH_FROM, MONTH_TO, 'open'))
        self.assertEqual(self._line(run, self.open_branch).attendance_state, 'open')
        self.assertEqual(line.action_open_close()['res_id'], close.id, "opened, not doubled")

        close.sudo().state = 'closed'
        line = self._line(run, self.open_branch)
        self.assertTrue(line.is_ready)
        run.action_retail_generate()
        self.assertIn(person, run.slip_ids.employee_id)

    def test_what_still_waits_for_approval_is_named_on_the_row(self):
        person = self._in(self.closed_branch)
        charge = self.Charge.sudo().create({
            'employee_id': person.id, 'charge_type': 'deduction',
            'reason_type': 'cashier_shortage', 'reason': "Till short.", 'amount': 100.0,
            'date': date(2026, 9, 1)})
        charge.sudo().state = 'to_approve'
        run = self._run()

        line = self._line(run, self.closed_branch)

        self.assertEqual(line.attendance_state, 'closed')
        self.assertFalse(line.is_ready)
        self.assertIn("deductions or advances", line.waiting)

    def test_a_leaver_with_a_stale_contract_end_is_named_not_dropped(self):
        """Archived after leaving on 5 September, with a contract end left over from long ago:
        the earlier of the two dates dropped them from the run, unnamed. The departure date
        decides: he left inside the cycle, so the end-of-service settlement pays him, and the run says so."""
        leaver = self._in(self.closed_branch)
        leaver.sudo().write({'departure_date': date(2026, 9, 5), 'active': False})
        leaver.version_id.sudo().contract_date_end = date(2025, 12, 31)
        run = self._run()

        run.action_retail_generate()

        self.assertIn(leaver, run._retail_employees())
        self.assertNotIn(leaver, run.slip_ids.employee_id)
        self.assertIn(leaver.name, run.retail_skipped_html)
        self.assertIn("paid in the end-of-service settlement", run.retail_skipped_html)

    def test_one_sheet_that_fails_does_not_stop_the_month(self):
        first, second = self._in(self.closed_branch), self._in(self.closed_branch)
        Payslip = type(self.env['hr.payslip'])
        original = Payslip.compute_sheet

        def compute_sheet(slips):
            if first in slips.employee_id:
                raise UserError("The sheet could not be computed.")
            return original(slips)

        run = self._run()
        with patch.object(Payslip, 'compute_sheet', compute_sheet):
            run.action_retail_generate()

        self.assertEqual(run.slip_ids.employee_id, second)
        self.assertIn(first.name, run.retail_skipped_html)
        self.assertIn("could not be computed", run.retail_skipped_html)

    def test_the_run_form_shows_the_branches(self):
        arch = self.Run.get_views([(False, 'form')])['views']['form']['arch']
        self.assertIn('retail_branch_ids', arch)
        self.assertIn('action_open_close', arch)
