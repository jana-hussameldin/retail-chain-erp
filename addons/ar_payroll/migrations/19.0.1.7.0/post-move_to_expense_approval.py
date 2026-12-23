"""Retire the payroll-owned approval and re-raise its months in the standalone expense module.

The first design put the approval inside payroll, carrying a per-branch breakdown, an employee
count and a button through to the payslips. Finance was given read access on hr.payslip so that
button would work, and that grant is what showed the shape was wrong: approving a total had grown
into reading the payroll.

So the model goes and its tables with it, and every closed month raises a fresh request through
the new bridge -- which computes the figure from the payslips rather than carrying anything across
from the old schema. Two reasons for recomputing rather than copying: the old total was a
NON-STORED computed field and has no column to copy from, and a request built from a screen that
showed individual data is not the same request.

Re-raised as awaiting Finance regardless of what the old one said. A decision taken against a
different question is not an answer to this one.

The 19.0.1.6.0 script that backfilled the old model is deleted with it: left in place it would run
on any database below that version and fail on tables this script removes.
"""
import logging

from odoo import SUPERUSER_ID, api

_logger = logging.getLogger(__name__)


def migrate(cr, version):
    cr.execute("""
        select 1 from information_schema.tables where table_name = 'retail_payroll_approval'
    """)
    had_old = bool(cr.fetchone())

    for table in ('retail_payroll_approval_slip_rel',
                  'retail_payroll_refusal_rel',
                  'retail_payroll_refusal_wizard',
                  'retail_payroll_approval_line',
                  'retail_payroll_approval'):
        cr.execute('drop table if exists %s cascade' % table)

    cr.execute("""
        alter table retail_attendance_month_close
          drop column if exists payroll_approval_id,
          drop column if exists payroll_approval_state
    """)

    # Deliberately NOT deleting ir_model_data for the removed models here. Deleting an external
    # ID does not delete the record it names, it orphans it -- which is how a dead menu survived
    # every later upgrade earlier the same day. The ir.model rows are removed as records in
    # 19.0.1.8.0, and their external IDs go with them.

    env = api.Environment(cr, SUPERUSER_ID, {})
    closes = env['retail.attendance.month.close'].search([
        ('state', '=', 'closed'), ('expense_approval_id', '=', False),
    ])
    raised = 0
    for close in closes:
        request = env['retail.expense.approval']._retail_raise_request(
            expense_type='payroll',
            description=close._retail_expense_description(),
            period_from=close.date_from,
            period_to=close.date_to,
            total_amount=close._retail_payroll_total(),
            source_model=close._name,
            source_id=close.id,
            requested_by=close.closed_by or env.user,
        )
        close.expense_approval_id = request
        raised += 1

    _logger.warning(
        "retail payroll: %s the payroll-owned approval, and raised %s request(s) in the "
        "standalone expense module -- each carrying a description, a period and a total, and "
        "nothing else. Finance no longer has any access to payroll or attendance.",
        "retired" if had_old else "found no", raised)
