"""The first scan in and the last scan out from the financial month open now.

Every branch reads its days that way from 21 November 2026 at the latest; a branch already on an
earlier date keeps it. The scans of those days are then paired again and the days judged again,
so a day spent at two branches -- an odd number of scans, a gap for the road -- is one stretch
from the first scan to the last instead of a short day or an early leaving.

The ladders with no half day (changes #21 and #22, quarter_day_only_from) start on the same date,
set before the days are judged again so those days are judged on them too.

Only what the engine decided is paired again (_unwind_guessed_pairs): a pair HR confirmed, overtime
somebody decided, and a closed month stay as they are. An employee a confirmed payslip has already
paid on any of these days is left out entirely: his days were settled on the old reading. At the
end of the upgrade, so payroll is loaded and can say who that is.
"""
import logging
from datetime import date, datetime

from odoo import SUPERUSER_ID, api, fields

_logger = logging.getLogger(__name__)

FROM = date(2026, 11, 21)
# Midnight in Cairo on the 21st: Cairo is UTC+2 in November.
FROM_UTC = datetime(2026, 11, 20, 22, 0)
REVIEW_REASONS = ('no_shift', 'rest_day', 'before_shift', 'outside_shift', 'no_check_out')


def migrate(cr, version):
    if not version:
        return
    for column in ('first_last_scan_from', 'quarter_day_only_from'):
        cr.execute("""
            UPDATE retail_branch_policy SET {0} = %s
             WHERE {0} IS NULL OR {0} > %s
        """.format(column), (FROM, FROM))
    env = api.Environment(cr, SUPERUSER_ID, {})
    Punch = env['retail.attendance.punch'].sudo()
    employees = Punch.search([('employee_id', '!=', False),
                              ('punch_time', '>=', FROM_UTC)]).employee_id
    if 'hr.payslip' in env:
        employees -= env['hr.payslip'].sudo().search([
            ('employee_id', 'in', employees.ids), ('state', '=', 'done'),
            ('credit_note', '!=', True), ('date_to', '>=', FROM)]).employee_id
    if not employees:
        return
    now = fields.Datetime.now()
    env['retail.shift.roster']._unwind_guessed_pairs(employees, FROM_UTC, now)
    Punch.search([
        ('employee_id', 'in', employees.ids), ('state', '=', 'review'),
        ('attendance_id', '=', False), ('review_reason', 'in', REVIEW_REASONS),
        ('punch_time', '>=', FROM_UTC),
    ]).write({'state': 'matched', 'error_message': False, 'review_reason': False})
    Punch._cron_build_attendances(employee_ids=employees.ids, employees_per_run=len(employees))
    env['retail.attendance.day']._retail_rejudge_from(
        employees, FROM, fields.Date.context_today(Punch))
    env.flush_all()
    _logger.info("retail attendance: first and last scan from %s, %s employees paired and "
                 "judged again", FROM, len(employees))
