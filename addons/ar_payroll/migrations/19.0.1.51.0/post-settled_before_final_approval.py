"""Final settlements settled before the General Manager's final approval reached them
were paid on paper: they are stamped paid, with the final month's payslip they paid, so they do
not wait for a final approval they never needed. A draft waits for it like any new one."""
import logging

from odoo import SUPERUSER_ID, api

_logger = logging.getLogger(__name__)

NOTE = 'صُرفت قبل الاعتماد النهائي'


def migrate(cr, version):
    env = api.Environment(cr, SUPERUSER_ID, {})
    settlements = env['retail.final.settlement'].search(
        [('state', '=', 'done'), ('retail_paid_on', '=', False)])
    for settlement in settlements:
        settlement._retail_stamp_paid(
            settlement.write_date.date(), settlement._retail_pay_method() or False, NOTE)
    _logger.info("retail payroll: %s settled final settlements stamped paid",
                 len(settlements))
