"""The interview days are chosen one by one; each job had one day off. Every
job interviews on every day but the one it had off -- Friday where it had none."""
import logging

from odoo import SUPERUSER_ID, api

_logger = logging.getLogger(__name__)


def migrate(cr, version):
    if not version:
        return
    cr.execute("SELECT column_name FROM information_schema.columns WHERE table_name = 'hr_job' "
               "AND column_name = 'retail_interview_day_off'")
    had = bool(cr.fetchone())
    off = {}
    if had:
        cr.execute("SELECT id, retail_interview_day_off FROM hr_job")
        off = dict(cr.fetchall())
    env = api.Environment(cr, SUPERUSER_ID, {})
    days = env['retail.weekday'].search([])
    jobs = env['hr.job'].with_context(active_test=False).search([])
    for job in jobs:
        job.retail_interview_day_ids = days.filtered(
            lambda day, rest=off.get(job.id) or '4': day.code != rest)
    _logger.info("Interview days set on %d jobs", len(jobs))
