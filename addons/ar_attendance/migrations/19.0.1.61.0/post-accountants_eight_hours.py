"""The accountants, at the branches and at head office, work an eight-hour day, so a day nobody rostered is measured against eight hours for them, not nine. Every
job named for accounts -- «محاسب عام», «محاسب موردين», «رئيس قسم الحسابات» -- starts at eight; HR
can change any job from its form."""
import logging

_logger = logging.getLogger(__name__)


def migrate(cr, version):
    cr.execute("""
        UPDATE hr_job
           SET retail_full_day_hours = 8
         WHERE name::text ~ '(محاسب|حسابات)'
            OR name::text ~* 'accountant'
    """)
    _logger.info("ar_attendance: %s accounting jobs set to an eight-hour full day", cr.rowcount)
