"""One payslip per person per month, and no OCA refund that pays the month a second time."""
from datetime import timedelta

from psycopg2 import IntegrityError

from odoo.exceptions import UserError, ValidationError
from odoo.tests import tagged
from odoo.tools import mute_logger

from .test_payroll_end_to_end import MONTH_TO, PayrollCase


@tagged('post_install', '-at_install')
class TestOnePayslipAMonth(PayrollCase):

    def test_a_second_payslip_for_the_same_month_is_refused_until_the_first_is_cancelled(self):
        employee = self._employee(wage=5200.0)
        first = self._payslip(employee)

        with self.assertRaises(ValidationError):
            self._payslip(employee)

        first.action_payslip_cancel()
        second = self._payslip(employee)
        second.action_payslip_done()
        self.assertEqual(second.state, 'done')

    def test_new_pressed_again_names_the_open_payslip(self):
        """one person had seven payslips for October, six of them open, from
        New pressed again and again. The run skipped him; the New button never asked."""
        employee = self._employee(wage=5200.0)
        first = self._payslip(employee)

        with self.assertRaises(ValidationError) as refused:
            self._payslip(employee)
        self.assertIn(first.display_name, str(refused.exception))

    def test_a_refused_payslip_is_corrected_not_made_again(self):
        """The General Manager's refusal sends the payslip back to HR as a draft to correct."""
        employee = self._employee(wage=5200.0)
        first = self._payslip(employee)
        first.sudo().write({'retail_gm_state': 'refused'})

        with self.assertRaises(ValidationError):
            self._payslip(employee)

    def test_another_month_and_another_person_are_not_held_up(self):
        employee = self._employee(wage=5200.0)
        self._payslip(employee)

        self._payslip(self._employee(wage=5200.0))
        self._payslip(employee, date_from=MONTH_TO + timedelta(days=1),
                      date_to=MONTH_TO + timedelta(days=30))

    def test_a_cancelled_payslip_cannot_be_reopened_beside_an_open_one(self):
        employee = self._employee(wage=5200.0)
        first = self._payslip(employee)
        first.action_payslip_cancel()
        self._payslip(employee)

        with self.assertRaises(ValidationError):
            first.action_payslip_draft()

    def test_a_confirmed_month_is_not_refunded_into_a_second_payment(self):
        employee = self._employee(wage=5200.0)
        payslip = self._payslip(employee)
        payslip.action_payslip_done()

        with self.assertRaises(UserError):
            payslip.refund_sheet()

    def test_the_settled_month_is_locked_in_postgres_not_only_in_python(self):
        """The Python check cannot see a confirm that has not COMMITted yet.

        Two transactions confirming the same month each SELECT before the other commits, both
        find no sibling, and both succeed -- and the monthly report then pays the month twice.
        So the rule is a partial unique index as well, and this asserts Postgres refuses the
        write even when the Python guard is bypassed entirely.
        """
        employee = self._employee(wage=5200.0)
        first = self._payslip(employee)
        first.action_payslip_done()
        second = self._payslip(employee)
        second.compute_sheet()

        # Straight to the column the index covers, without going through action_payslip_done.
        with self.assertRaises(IntegrityError):
            with mute_logger('odoo.sql_db'):
                second.sudo().write({'state': 'done'})
                self.env.flush_all()

    def test_a_refund_is_not_what_the_index_refuses(self):
        """credit_note rows are outside the index: a refund legitimately repeats the cycle."""
        employee = self._employee(wage=5200.0)
        payslip = self._payslip(employee)
        payslip.action_payslip_done()

        refund = self._payslip(employee)
        refund.sudo().write({'credit_note': True, 'state': 'done'})
        self.env.flush_all()

        self.assertEqual(refund.state, 'done')

    def test_a_draft_second_payslip_is_allowed_to_exist(self):
        """The index covers settled months only -- a draft is how somebody corrects a mistake."""
        employee = self._employee(wage=5200.0)
        self._payslip(employee).action_payslip_done()

        draft = self._payslip(employee)
        self.env.flush_all()

        self.assertEqual(draft.state, 'draft')
