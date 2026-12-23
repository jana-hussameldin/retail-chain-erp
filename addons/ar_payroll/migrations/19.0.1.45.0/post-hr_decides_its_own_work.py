"""HR approves its own work from this version, so what still waits for the General Manager or the operations
manager on it moves to HR -- the General Manager does not use the system, and it would wait for
ever:

  * a wage change, a settlement, a violation or a settlement's undoing still waiting is HR's to
    approve or refuse, with the buttons it already has;
  * a deduction or an advance still open is routed by the new rule, under which a penalty of any
    size needs HR's signature alone. One HR already signed that waited only for the General
    Manager or the operations manager is approved now, through the same five-day cap and written
    investigation checks a signature makes; one they refuse goes back to HR's queue unsigned, to
    be decided again.

A deduction waiver still waiting for the General Manager (some from 4-7 October, when he was still
asked first) is HR's to confirm or refuse from the upgrade on, with the same buttons: the queue and
the buttons ask res.users._retail_decides_hr_work, and nobody decides about their own pay.

A payslip or a day confirmed by hand that waits needs nothing here: who approves those is asked
of the person pressing, at the moment (res.users._retail_decides_hr_work).
"""
import logging

from odoo import SUPERUSER_ID, api
from odoo.exceptions import UserError

_logger = logging.getLogger(__name__)


def migrate(cr, version):
    if not version:
        return
    # One statement per table rather than a name pasted into SQL.
    for statement in (
            "UPDATE retail_wage_change SET gm_approver = 'hr' WHERE gm_state = 'pending'",
            "UPDATE retail_final_settlement SET gm_approver = 'hr' WHERE gm_state = 'pending'",
            "UPDATE retail_violation SET gm_approver = 'hr' WHERE gm_state = 'pending'",
            "UPDATE retail_settlement_undo SET gm_approver = 'hr' WHERE gm_state = 'pending'"):
        cr.execute(statement)
        if cr.rowcount:
            _logger.info("ar_payroll: %d request(s) now wait for HR (%s)", cr.rowcount,
                         statement.split()[1])

    cr.execute("SELECT count(*) FROM retail_deduction_waiver WHERE state = 'pending'")
    waiting = cr.fetchone()[0]
    if waiting:
        _logger.info("ar_payroll: %d waived deduction(s) still waiting now wait for HR", waiting)

    env = api.Environment(cr, SUPERUSER_ID, {})
    charges = env['retail.salary.charge'].search([('state', 'in', ('draft', 'to_approve'))])
    # gm_required and operations_required changed what they compute but not what they depend
    # on, so the upgrade leaves them as stored (the lesson of 19.0.1.35.0).
    charges.modified(['employee_id'])
    env.flush_all()
    signed = charges.filtered(lambda charge: charge.state == 'to_approve'
                              and charge.approved_hr_by and charge._has_required_approvals())
    approved = returned = 0
    # One at a time, in the order they were dated, each read against the room the ones approved
    # before it left: the cap counts approved entries only, so read once before the loop, two
    # three-day penalties on one person in one month both fitted, six days against five.
    for charge in signed.sorted(lambda c: (c.date, c.id)):
        try:
            with cr.savepoint():
                charge._retail_refresh_caps()
                charge._retail_check_disciplinary_room()
                charge._retail_check_investigation()
                charge._retail_move({'state': 'approved'})
            approved += 1
        except UserError as error:
            charge.invalidate_recordset()
            charge._retail_move({'approved_hr_by': False, 'approved_hr_on': False})
            returned += 1
            _logger.warning("ar_payroll: charge %s goes back to HR unsigned: %s", charge.id,
                            error.args[0])
    _logger.info("ar_payroll: routed %d open deduction(s) and advance(s) again; %d approved on "
                 "HR's signature, %d back with HR", len(charges), approved, returned)
