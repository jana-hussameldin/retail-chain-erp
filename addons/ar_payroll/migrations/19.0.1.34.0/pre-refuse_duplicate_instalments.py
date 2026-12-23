"""Stop the upgrade when one payslip booked the same advance's instalment twice.

retail_advance_repayment._one_instalment_per_payslip is a partial UNIQUE index, and an index
Odoo cannot build on an upgrade is logged as a warning and skipped: the upgrade exits 0 and the
double booking stays possible. Which of two repayments is the real one -- and whether the employee
has been under-paid for it -- is a payroll decision, so this names them instead of deleting one.
"""
import logging

_logger = logging.getLogger(__name__)


def migrate(cr, version):
    cr.execute("""
        SELECT advance_id, payslip_id, array_agg(id ORDER BY id)
          FROM retail_advance_repayment
         WHERE payslip_id IS NOT NULL
         GROUP BY advance_id, payslip_id
        HAVING count(*) > 1
    """)
    rows = cr.fetchall()
    if rows:
        raise Exception(
            "ar_payroll: %d advance/payslip pair(s) have more than one instalment booked, so the "
            "one-instalment-per-payslip index cannot be built. Remove the extra repayments after "
            "checking the payslips: %s"
            % (len(rows), "; ".join("advance %s, payslip %s: repayments %s" % r for r in rows)))
    _logger.info("ar_payroll: no instalment booked twice, the unique index can be built")
