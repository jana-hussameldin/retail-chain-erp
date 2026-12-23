"""Build ar.daily.attendance for the scans that were already here before the model existed.

Without this the screen opens empty on a database holding 5183 real scans, which reads as broken
rather than as new, and the model would only ever describe attendance from its install date
onwards -- isolated from the history it exists to summarise.

Nothing is computed here that _record_punches does not compute at reception. This only feeds it
the backlog, one employee at a time so that a fold covering two years of scans is not one
transaction-sized statement, and because the fold's query window spans the full range of days it
is handed.

Idempotent, like the fold itself: it recounts rather than increments, so running it twice leaves
the same rows. Quarantined scans are skipped by the fold, not here -- one rule, one place.
"""
import logging

from odoo import SUPERUSER_ID, api

_logger = logging.getLogger(__name__)

EXCLUDED_STATES = ('error',)


def migrate(cr, version):
    if not version:
        return

    env = api.Environment(cr, SUPERUSER_ID, {})
    Punch = env['retail.attendance.punch']
    Daily = env['ar.daily.attendance']

    cr.execute("""
        SELECT DISTINCT employee_id
          FROM retail_attendance_punch
         WHERE employee_id IS NOT NULL
           AND state NOT IN %s
    """, (EXCLUDED_STATES,))
    employee_ids = [row[0] for row in cr.fetchall()]
    if not employee_ids:
        _logger.info("retail: no matched scans to summarise; nothing to backfill")
        return

    days = 0
    for employee_id in employee_ids:
        punches = Punch.search([
            ('employee_id', '=', employee_id),
            ('state', 'not in', list(EXCLUDED_STATES)),
        ])
        if punches:
            days += len(Daily._record_punches(punches))

    _logger.info(
        "retail: daily check in/out backfilled -- %d day rows across %d employees, "
        "built from scans that were already stored",
        days, len(employee_ids))
