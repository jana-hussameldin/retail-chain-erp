"""The settlement's reason for leaving now reads the employee's file, its one source.

The column was typed by hand until now. Turning it into a stored related field does not recompute
the rows already there, so a settlement whose reason differs from its employee's would keep
showing the old one. A reason typed only on the settlement is not lost: it is copied onto an
employee whose file has none first. Where both have one and they differ, the employee's file
wins, and the count is logged.
"""
import logging

from odoo import SUPERUSER_ID, api

_logger = logging.getLogger(__name__)


def migrate(cr, version):
    # Read before the recompute below replaces them: the reasons as typed on the settlements,
    # a settled one before a draft, the newest first.
    cr.execute("""
        SELECT DISTINCT ON (employee_id) employee_id, departure_reason_id
          FROM retail_final_settlement
         WHERE departure_reason_id IS NOT NULL
         ORDER BY employee_id, (state = 'done') DESC, id DESC
    """)
    typed = dict(cr.fetchall())
    env = api.Environment(cr, SUPERUSER_ID, {'active_test': False})
    copied = differing = 0
    for employee in env['hr.employee'].browse(list(typed)).exists():
        reason = typed[employee.id]
        if not employee.departure_reason_id:
            # On the contract version, where hr.employee keeps it, so the archive guard on the
            # employee is not involved: nothing is archived here.
            employee.version_id.departure_reason_id = reason
            copied += 1
        elif employee.departure_reason_id.id != reason:
            differing += 1
    Settlement = env['retail.final.settlement']
    env.add_to_compute(Settlement._fields['departure_reason_id'], Settlement.search([]))
    Settlement.flush_model(['departure_reason_id'])
    _logger.info("ar_payroll: settlement reasons now read from the employee; %d copied onto "
                 "files that had none, %d employee(s) whose settlement showed another reason",
                 copied, differing)
