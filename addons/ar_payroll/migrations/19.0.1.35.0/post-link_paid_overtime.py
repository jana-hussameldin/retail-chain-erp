"""Link the approved overtime of every settled month to the payslip that settled it.

A payslip now also carries approved overtime of an earlier, settled month that no payslip has
paid yet, and hr.attendance.retail_payslip_id is how it tells. Before this version nothing
wrote that link, so without this every hour already paid would look unpaid and be paid again.

Overtime approved after its month's payslip was confirmed is linked too: whether those hours were
in the figure cannot be told any more, and paying an hour twice is the worse mistake of the two.
"""
import logging

_logger = logging.getLogger(__name__)


def migrate(cr, version):
    cr.execute("""
        UPDATE hr_attendance a
           SET retail_payslip_id = p.id
          FROM hr_payslip p
         WHERE a.retail_payslip_id IS NULL
           AND a.retail_overtime_state = 'approved'
           AND p.employee_id = a.employee_id
           AND p.state IN ('done', 'paid')
           AND p.credit_note IS NOT TRUE
           AND a.retail_shift_day BETWEEN p.date_from AND p.date_to
    """)
    _logger.info("ar_payroll: linked %d approved overtime record(s) to the payslip that paid them",
                 cr.rowcount)
