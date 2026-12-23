"""A correction of a payslip confirmed and not paid yet is paid with it. The stage of
the corrections already approved is read again under the new rule."""
import logging

from odoo import SUPERUSER_ID, api

_logger = logging.getLogger(__name__)


def migrate(cr, version):
    env = api.Environment(cr, SUPERUSER_ID, {})
    corrections = env['retail.payroll.correction'].search([('state', '=', 'approved')])
    env.add_to_compute(corrections._fields['stage'], corrections)
    env.flush_all()
    _logger.info("retail payroll: the stage of %s approved corrections read again",
                 len(corrections))
