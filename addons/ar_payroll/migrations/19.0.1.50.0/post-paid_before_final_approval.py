"""The payslips of a run already closed were paid before the General Manager's final approval
existed: they are stamped paid, so the months behind do not read «not paid yet» and
their runs do not wait for an approval. A run still open waits for the final approval like any
new one, and a held payment stays held.
"""
import logging

from odoo import SUPERUSER_ID, api

_logger = logging.getLogger(__name__)

NOTE = 'صُرف قبل الاعتماد النهائي (دفعة مُقفلة)'


def migrate(cr, version):
    env = api.Environment(cr, SUPERUSER_ID, {})
    payslips = env['hr.payslip'].search([
        ('state', '=', 'done'), ('retail_paid_on', '=', False),
        ('retail_payment_hold', '=', False), ('payslip_run_id.state', '=', 'close')])
    for run, slips in payslips.grouped('payslip_run_id').items():
        day = run.write_date.date()
        for method, group in slips.grouped(lambda slip: slip._retail_pay_method()).items():
            group.write({'retail_paid_on': day, 'retail_paid_method': method or False,
                         'retail_paid_note': NOTE})
    _logger.info("retail payroll: %s payslips of closed runs stamped paid", len(payslips))
