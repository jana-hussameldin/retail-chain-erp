"""File the attendance of transferred employees under the branch of its own date.

hr.attendance.department_id stayed Odoo's related field until this version (see
models/retail_dated_branch.py), so the check-ins from before a transfer were stored under the
branch the employee moved to. Only the people with a transfer have anything to move.
"""
from odoo import SUPERUSER_ID, api


def migrate(cr, version):
    if not version:
        return
    env = api.Environment(cr, SUPERUSER_ID, {})
    moved = env['retail.employee.transfer'].search([('applied', '=', True)]).employee_id
    if not moved:
        return
    Attendance = env['hr.attendance'].with_context(active_test=False)
    attendances = Attendance.search([('employee_id', 'in', moved.ids)])
    env.add_to_compute(Attendance._fields['department_id'], attendances)
    attendances.flush_recordset(['department_id'])
