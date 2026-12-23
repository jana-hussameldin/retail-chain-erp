"""The final pay day is the 10th after the financial month of the last working day, no longer the first 10th after the last day. A resignation still open reads the new
day; one already cleared or withdrawn keeps the day it had."""
import logging

from odoo import SUPERUSER_ID, api

_logger = logging.getLogger(__name__)


def migrate(cr, version):
    env = api.Environment(cr, SUPERUSER_ID, {})
    resignations = env['retail.resignation'].with_context(active_test=False).search(
        [('state', 'not in', ('cleared', 'cancelled'))])
    resignations.modified(['last_working_day'])
    env.flush_all()
    _logger.info("retail hr: the final pay day of %s open resignations read again",
                 len(resignations))
