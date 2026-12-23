"""Every settlement is numbered when it is drawn up. The drafts already there read "/" until settled: they take their number now,
oldest first, from the same sequence."""
import logging

from odoo import SUPERUSER_ID, api

_logger = logging.getLogger(__name__)


def migrate(cr, version):
    if not version:
        return
    env = api.Environment(cr, SUPERUSER_ID, {})
    drafts = env['retail.final.settlement'].search([('name', '=', '/')], order='id')
    for settlement in drafts:
        settlement.name = env['ir.sequence'].next_by_code('retail.final.settlement') or '/'
    _logger.info("Settlements numbered: %d", len(drafts))
