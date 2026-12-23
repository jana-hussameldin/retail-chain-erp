"""Early leave and a short day with no shift became time not worked. The open
financial month is judged again so it does not mix the two rules; closed days and anybody a
confirmed payslip of the month already paid are left as they are."""
from odoo import SUPERUSER_ID, api


def migrate(cr, version):
    env = api.Environment(cr, SUPERUSER_ID, {})
    env['retail.attendance.day']._retail_rebuild_open_month()
