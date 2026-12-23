"""Decisions still waiting on an application HR had already refused or archived are closed, as
refusing closes them from now on. They sat in the decider's My Tasks and
reminded them of a candidate who was no longer there."""
from odoo import SUPERUSER_ID, api


def migrate(cr, version):
    env = api.Environment(cr, SUPERUSER_ID, {})
    applicants = env['hr.applicant'].with_context(active_test=False).search([
        ('active', '=', False),
        ('retail_decision_ids.state', '=', 'waiting'),
    ])
    applicants._retail_close_waiting_decisions()
