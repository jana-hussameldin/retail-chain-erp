"""The days already waived read their final figure as the payslip does: nothing deducted.

final_deduction_days is new in ar_attendance 19.0.1.65.0, stored, and filled for every existing
day while ar_attendance loads -- before this module's override, which takes a waived deduction
off it, exists in the registry. Every day HR had already waived kept its deduction in the final
figure, and the month close, the Days Deducted list, the reports and the month's summary all
counted it, while payroll, which asks the waivers themselves, did not. Worked out again here for
the days with a confirmed waiver, closed months included: the figure is what the screens show,
and payroll never read it.
"""
import logging

from odoo import SUPERUSER_ID, api

_logger = logging.getLogger(__name__)


def migrate(cr, version):
    if not version:
        return
    env = api.Environment(cr, SUPERUSER_ID, {})
    waivers = env['retail.deduction.waiver'].search([('state', '=', 'confirmed')])
    days = waivers.day_id
    if not days:
        return
    env.add_to_compute(days._fields['final_deduction_days'], days)
    env.flush_all()
    _logger.info("ar_payroll: the final figure of %d waived day(s) worked out again", len(days))
