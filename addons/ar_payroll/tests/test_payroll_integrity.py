"""What Postgres holds for payroll, and what an upgrade refuses to build over.

Each of these failed in silence before: a missing index is only slow, an index Odoo cannot build is
a warning on an upgrade that exits 0, and a waiver deleted with its day leaves nothing behind.
"""
import importlib.util
import os
from datetime import date

from psycopg2 import IntegrityError

from odoo.exceptions import UserError
from odoo.tests import tagged
from odoo.tools import mute_logger

from .test_payroll_end_to_end import PayrollCase

MIGRATIONS = os.path.join(os.path.dirname(os.path.dirname(__file__)), 'migrations', '19.0.1.34.0')


def _migration(name):
    spec = importlib.util.spec_from_file_location(name, os.path.join(MIGRATIONS, name + '.py'))
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


@tagged('post_install', '-at_install')
class TestPayrollIntegrity(PayrollCase):

    def _indexes(self, table):
        self.env.cr.execute("SELECT indexdef FROM pg_indexes WHERE tablename = %s", [table])
        return [row[0] for row in self.env.cr.fetchall()]

    def test_the_payslip_tables_carry_their_indexes(self):
        lines = self._indexes('hr_payslip_line')
        self.assertTrue(any('(slip_id)' in index for index in lines), lines)
        self.assertTrue(any('(parent_line_id)' in index and 'IS NOT NULL' in index
                            for index in lines), lines)
        self.assertTrue(any('(employee_id, date_from)' in index and 'UNIQUE' not in index
                            for index in self._indexes('hr_payslip')))
        self.assertTrue(any('UNIQUE' in index and '(advance_id, payslip_id)' in index
                            for index in self._indexes('retail_advance_repayment')))

    def _advance(self, employee):
        advance = self.Charge.sudo().create({
            'employee_id': employee.id, 'charge_type': 'advance', 'reason_type': 'advance',
            'reason': "Advance.", 'amount': 900.0, 'date': date(2026, 8, 25),
            'installment_count': 3})
        advance.state = 'approved'
        return advance

    def test_a_retried_confirm_does_not_book_the_instalment_twice(self):
        employee = self._employee(wage=5200.0)
        advance = self._advance(employee)
        payslip = self._payslip(employee)
        payslip.action_payslip_done()

        payslip._retail_settle_charges(self.Charge, [(advance, 300.0)])

        self.assertAlmostEqual(advance.amount_repaid, 300.0)

    @mute_logger('odoo.sql_db')
    def test_postgres_refuses_a_second_instalment_on_the_same_payslip(self):
        employee = self._employee(wage=5200.0)
        advance = self._advance(employee)
        payslip = self._payslip(employee)
        payslip.action_payslip_done()

        with self.assertRaises(IntegrityError):
            self.env['retail.advance.repayment'].create({
                'advance_id': advance.id, 'payslip_id': payslip.id,
                'date': payslip.date_to, 'amount': 300.0})
            self.env.flush_all()

    def test_the_upgrade_names_instalments_booked_twice_instead_of_skipping_the_index(self):
        employee = self._employee(wage=5200.0)
        advance = self._advance(employee)
        payslip = self._payslip(employee)
        payslip.action_payslip_done()
        cr = self.env.cr
        # Rolled back: the index comes back, and the duplicate goes with it.
        savepoint = cr.savepoint()
        try:
            cr.execute("DROP INDEX retail_advance_repayment_one_instalment_per_payslip")
            cr.execute("""INSERT INTO retail_advance_repayment
                          (advance_id, payslip_id, date, amount)
                          SELECT advance_id, payslip_id, date, amount
                            FROM retail_advance_repayment WHERE advance_id = %s""",
                       [advance.id])
            with self.assertRaises(Exception) as caught:
                _migration('pre-refuse_duplicate_instalments').migrate(cr, '19.0.1.33.0')
            self.assertIn("payslip %s" % payslip.id, str(caught.exception))
        finally:
            savepoint.close(rollback=True)
        self.env.invalidate_all()
        _migration('pre-refuse_duplicate_instalments').migrate(cr, '19.0.1.33.0')

    def test_the_upgrade_names_a_month_settled_twice_instead_of_skipping_the_index(self):
        first = self._payslip(self._employee(wage=5200.0))
        first.action_payslip_done()
        cr = self.env.cr
        savepoint = cr.savepoint()
        try:
            cr.execute("DROP INDEX hr_payslip_one_settled_payslip_per_cycle")
            second = self._payslip(first.employee_id)
            cr.execute("UPDATE hr_payslip SET state = 'done' WHERE id = %s", [second.id])
            with self.assertRaises(Exception) as caught:
                _migration('pre-refuse_duplicate_settled_months').migrate(cr, '19.0.1.33.0')
            self.assertIn(str(first.id), str(caught.exception))
        finally:
            savepoint.close(rollback=True)
        self.env.invalidate_all()
        _migration('pre-refuse_duplicate_settled_months').migrate(cr, '19.0.1.33.0')

    # ---------------------------------------------------------------- HR's waiver keeps its day

    def test_a_waived_day_cannot_be_deleted_by_hand(self):
        employee = self._employee(wage=5200.0)
        day = self._day(employee, date(2026, 8, 25), 'deduction', 0.5)
        self.env['retail.deduction.waiver'].create(
            {'day_id': day.id, 'reason': "The terminal was down."})
        manager = self.env['res.users'].create({
            'name': "Waiver Day HR Manager", 'login': 'rc_waiver_day_mgr',
            'group_ids': [(6, 0, [self.env.ref('base.group_user').id,
                                  self.env.ref('hr.group_hr_manager').id])]})

        with self.assertRaises(UserError):
            day.with_user(manager).unlink()

        self.assertTrue(day.exists())
        self.assertTrue(self.env['retail.deduction.waiver'].search([('day_id', '=', day.id)]))
