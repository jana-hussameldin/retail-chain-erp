"""The daily check in/out filed under the employee's own branch of the day, as the judged day and
hr.attendance are, instead of the terminal of the day's first scan. Every row stamped again in one recompute: the ORM reads
the employees and their transfers for a whole batch at a time and writes the branches together."""
from odoo import SUPERUSER_ID, api


def migrate(cr, version):
    if not version:
        return
    env = api.Environment(cr, SUPERUSER_ID, {})
    rows = env['ar.daily.attendance'].search([])
    env.add_to_compute(rows._fields['department_id'], rows)
    rows.flush_model(['department_id'])
