"""Remove the deduction approval that should never have existed.

Lateness deductions briefly carried proposed -> approved -> waived. HR corrected the design: HR
owns the attendance policy, so calculating lateness against it applies an approved rule rather
than taking a new decision, and asking HR to approve the output of HR's own rule is a signature
with no judgement in it. The workflow had already produced a 948-day queue that nobody had time
to clear, which is precisely the failure the approval was meant to prevent.

The columns go rather than being left in place unused. A dormant `deduction_state` reading
'proposed' on 948 rows is a standing invitation for somebody to wire it back up, or to read it as
though it still meant something -- and the whole point of the correction is that it never did.

The figures themselves are untouched: `deduction_days` is what the rules produced and it is still
what reaches the payslip. What is dropped is only the ceremony around it.

The 19.0.1.7.0 script that populated these columns is deleted with them. It would otherwise run
on any database still below that version and fail on a column this script has removed.
"""
import logging

_logger = logging.getLogger(__name__)

COLUMNS = (
    'deduction_state',
    'deduction_proposed_on',
    'deduction_decided_by',
    'deduction_decided_on',
    'deduction_waiver_reason',
)


def migrate(cr, version):
    cr.execute("""
        select count(*) from retail_attendance_day where deduction_days > 0
    """)
    carrying = cr.fetchone()[0]

    dropped = []
    for column in COLUMNS:
        cr.execute("""
            select 1 from information_schema.columns
             where table_name = 'retail_attendance_day' and column_name = %s
        """, (column,))
        if cr.fetchone():
            cr.execute(
                'alter table retail_attendance_day drop column "%s"' % column)
            dropped.append(column)

    # The waiver wizard and its relation table go too; the model no longer exists.
    cr.execute("drop table if exists retail_deduction_waiver_day_rel")
    cr.execute("drop table if exists retail_deduction_waiver_wizard")
    cr.execute("""
        delete from ir_model_data
         where module = 'ar_attendance'
           and name in ('action_deduction_approvals', 'menu_deduction_approvals',
                        'view_deduction_waiver_wizard_form',
                        'access_deduction_waiver_wizard')
    """)

    _logger.info(
        "retail attendance: dropped the deduction approval (%s); %s days still carry a "
        "deduction and every one of them now reaches the payslip without a signature, which is "
        "the corrected design",
        ", ".join(dropped) or "already gone", carrying)
