"""An absence without permission costs one day from 21 November 2026. The days since
then are judged again, month by month, so no open month mixes the two prices. Closed days, and
anybody a confirmed payslip of the month already paid, are left as they are."""
from datetime import timedelta

from odoo import SUPERUSER_ID, api, fields

from odoo.addons.ar_attendance.models.retail_attendance_day import NOVEMBER_RULES_FROM


def migrate(cr, version):
    if not version:
        return
    env = api.Environment(cr, SUPERUSER_ID, {})
    Day = env['retail.attendance.day']
    today, anchor = fields.Date.context_today(Day), NOVEMBER_RULES_FROM
    while anchor <= today:
        Day._retail_rebuild_open_month(anchor=anchor)
        anchor = env.company._retail_financial_month(anchor)[1] + timedelta(days=1)
