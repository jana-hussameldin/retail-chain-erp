"""Route the deductions and advances still open by the rules of this version.

gm_required changed what it computes but not what it depends on, so the upgrade left it as stored:
a branch employee's heavy penalty already waiting kept the General Manager's step, sat in his queue
and failed when he approved it, and an HR officer's own advance below the cap never reached him.
Only what is not decided yet is routed again; an approved entry keeps the signatures it was given.
"""
import logging

from odoo import SUPERUSER_ID, api

_logger = logging.getLogger(__name__)


def migrate(cr, version):
    env = api.Environment(cr, SUPERUSER_ID, {})
    charges = env['retail.salary.charge'].search([('state', 'in', ('draft', 'to_approve'))])
    charges.modified(['employee_id'])
    env.flush_all()
    _logger.info("ar_payroll: routed %d open deduction(s) and advance(s) again", len(charges))
