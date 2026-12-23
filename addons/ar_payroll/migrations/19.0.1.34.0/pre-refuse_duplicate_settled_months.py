"""Stop the upgrade when two settled payslips share an employee and a cycle.

hr_payslip._one_settled_payslip_per_cycle is a partial UNIQUE index. On an upgrade, Odoo builds it
through registry.post_constraint, which on failure logs at INFO, retries at the end, logs a
WARNING, and carries on: the upgrade exits 0 with no index and nothing in the log that deploy's
ERROR|CRITICAL|Traceback grep matches. Which of two settled payslips is the real one is a payroll
decision, not something a script may pick, so this refuses and names them instead.
"""
import logging

_logger = logging.getLogger(__name__)


def migrate(cr, version):
    cr.execute("""
        SELECT employee_id, date_from, array_agg(id ORDER BY id)
          FROM hr_payslip
         WHERE state IN ('done', 'paid') AND credit_note IS NOT TRUE
         GROUP BY employee_id, date_from
        HAVING count(*) > 1
    """)
    rows = cr.fetchall()
    if rows:
        raise Exception(
            "ar_payroll: %d employee/cycle pair(s) have more than one settled payslip, so the "
            "one-settled-payslip-per-cycle index cannot be built. Cancel the extra ones first: %s"
            % (len(rows), "; ".join("employee %s, cycle %s: payslips %s" % r for r in rows)))
    _logger.info("ar_payroll: no duplicate settled payslips, the unique index can be built")
