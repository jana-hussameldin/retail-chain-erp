"""Every day in «أيام الحضور», in order.

The days nothing named -- a rest day nobody scanned on, a leave day nobody rostered, a day nobody
planned -- get their archived row, from the first day the system judged to today, for everybody
employed. At the end of the upgrade, once leave (ar_leave) can say which of them were leave.
"""
from odoo import SUPERUSER_ID, api


def migrate(cr, version):
    if not version:
        return
    env = api.Environment(cr, SUPERUSER_ID, {})
    Day = env['retail.attendance.day']
    Day._retail_fill_gaps(env['hr.employee'].search([]))
    env.flush_all()
