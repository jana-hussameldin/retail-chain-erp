"""File the whole month of a transfer under the new branch.

Until this version a transfer split its month between the two branches at its own day. Every
applied transfer whose month is still open for both branches and not paid now counts from the
first day of that month; one whose month is already closed or paid keeps its own day, so a closed
month does not move. Writing filed_from recomputes the branch of every dated record of those
employees -- days, attendance, rosters, deductions -- which is why this runs at the end of the
upgrade, once every module filing a record by branch is loaded.
"""
from odoo import SUPERUSER_ID, api


def migrate(cr, version):
    if not version:
        return
    env = api.Environment(cr, SUPERUSER_ID, {})
    Transfer = env['retail.employee.transfer']
    Company = env['res.company']
    for transfer in Transfer.search([('kind', '=', 'transfer'), ('applied', '=', True),
                                     ('filed_from', '=', False)], order='date, id'):
        start, end = Company._retail_financial_month(transfer.date)
        settled = Transfer._retail_month_settled(
            transfer.employee_id, transfer.from_department_id | transfer.to_department_id,
            start, end)
        transfer.filed_from = transfer.date if settled else start
    env.flush_all()
