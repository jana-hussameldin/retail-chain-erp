"""A second interview waiting on a branch manager goes to an HR officer: another
than the one who passed the HR interview, as a new one does. With no other officer it stays where
it is, and is logged."""
import logging

from odoo import SUPERUSER_ID, api

_logger = logging.getLogger(__name__)


def migrate(cr, version):
    if not version:
        return
    env = api.Environment(cr, SUPERUSER_ID, {})
    officers = env['retail.task.board']._retail_hr_deciders().sorted('id')
    waiting = env['retail.applicant.decision'].search([
        ('state', '=', 'waiting'), ('level', '=', 'hr_branch'),
        ('decider_id', 'not in', officers.ids)])
    for decision in waiting:
        officer = (officers - decision.applicant_id.retail_hr_interview_by)[:1]
        if officer:
            decision.decider_id = officer
        else:
            _logger.warning("ar_recruitment: no other HR officer for the second interview of %s",
                            decision.applicant_id.display_name)
