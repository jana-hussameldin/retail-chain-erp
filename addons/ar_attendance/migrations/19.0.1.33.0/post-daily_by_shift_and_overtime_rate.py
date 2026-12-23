""", three owner decisions that change stored figures:

1. The daily check in / out is read against the shift: repeated scans count once, each scan
   counts in its zone, and a night shift stays on the day it started. The rows from the last
   financial month onward are rebuilt so the screens show the new reading, not a mix of both.
2. An overtime hour is paid as an hour and a half, from the financial month that started on
   21 September 2026 -- the month whose pay has not gone out. Rates and amounts before it are
   left exactly as they were paid. Plain SQL, not the ORM: an approved record must not be pushed
   back through the approval steps by a recalculation.
3. The monthly board no longer allows only one board per month and branch: the branch and the
   employee are filters now, and the constraint that enforced it goes.
"""
import logging
from datetime import date

from odoo import SUPERUSER_ID, api

_logger = logging.getLogger(__name__)

REBUILD_FROM = date(2026, 8, 21)
OVERTIME_FROM = date(2026, 9, 21)


def migrate(cr, version):
    if not version:
        return
    env = api.Environment(cr, SUPERUSER_ID, {})

    cr.execute("""
        ALTER TABLE retail_attendance_cycle_board
        DROP CONSTRAINT IF EXISTS retail_attendance_cycle_board__cycle_scope_unique
    """)
    cr.execute("""
        ALTER TABLE retail_attendance_cycle_board
        DROP CONSTRAINT IF EXISTS retail_attendance_cycle_board_cycle_scope_unique
    """)

    cr.execute("""
        UPDATE hr_attendance
           SET retail_overtime_rate = ROUND((retail_overtime_rate * 1.5)::numeric, 4),
               retail_overtime_amount = ROUND((retail_overtime_hours
                                                   * retail_overtime_rate * 1.5)::numeric, 2)
         WHERE retail_shift_day >= %s
           AND retail_overtime_hours > 0
           AND retail_overtime_rate > 0
    """, (OVERTIME_FROM,))
    _logger.info("retail: %s overtime record(s) repriced at an hour and a half", cr.rowcount)

    Daily = env['ar.daily.attendance']
    tz = Daily._local_timezone()
    start, _ = Daily._day_bounds_utc(REBUILD_FROM, tz)
    cr.execute("""
        SELECT employee_id, MIN(punch_time), MAX(punch_time)
          FROM retail_attendance_punch
         WHERE employee_id IS NOT NULL AND state != 'error' AND punch_time >= %s
         GROUP BY employee_id
    """, (start,))
    rows = cr.fetchall()
    Employee = env['hr.employee'].with_context(active_test=False)
    for employee_id, first, last in rows:
        Daily._rebuild_employee(Employee.browse(employee_id),
                                max(Daily._local(first, tz).date(), REBUILD_FROM),
                                Daily._local(last, tz).date(), tz)
    _logger.info("retail: daily check in / out rebuilt for %s employee(s)", len(rows))
