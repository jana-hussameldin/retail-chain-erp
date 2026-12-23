"""The sales reps work outside and scan in once a day. Every one of them read as a forgotten punch every day -- 9.25, 7.75 and 7.25 days off in
November. Every employee whose job is «مندوب مبيعات» starts as check-in only; HR sets it on the
Work tab for anyone else."""
import logging

_logger = logging.getLogger(__name__)


def migrate(cr, version):
    cr.execute("""
        UPDATE hr_employee e
           SET retail_check_in_only = TRUE
          FROM hr_version v
          JOIN hr_job j ON j.id = v.job_id
         WHERE v.id = e.current_version_id
           AND j.name::text ~ 'مندوب مبيعات'
           AND e.no_fingerprint_expected IS NOT TRUE
    """)
    _logger.info("ar_attendance: %s sales reps set to check-in only", cr.rowcount)
