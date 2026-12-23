"""Rename the payroll runs named for the month their cycle started in.

21 September to 20 October is October's payroll. The runs the old default named «Payroll
September 2026» are renamed for the month they end in; a name somebody typed is left alone, so
only a name equal to the old default, in Arabic or English, is touched.
"""
import logging


from odoo import SUPERUSER_ID, api

_logger = logging.getLogger(__name__)


def migrate(cr, version):
    env = api.Environment(cr, SUPERUSER_ID, {})
    renamed = 0
    for run in env['hr.payslip.run'].with_context(active_test=False).search([]):
        if not (run.date_start and run.date_end):
            continue
        for lang, _locale in (('ar_001', 'ar'), ('en_US', 'en_US')):
            Run = run.with_context(lang=lang)
            old = Run._retail_default_name({'date_end': run.date_start})
            if run.with_context(lang=lang).name != old:
                continue
            new = Run._retail_default_name({'date_end': run.date_end})
            if new != old:
                run.with_context(lang=lang).name = new
                renamed += 1
            break
    _logger.info("retail payroll: %s run(s) renamed for the month they end in", renamed)
