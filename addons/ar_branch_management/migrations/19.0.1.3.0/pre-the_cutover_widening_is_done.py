"""Record that the cutover widening has already happened on this database.

_widen_existing_users gives every login every branch, once, at the move onto branch companies. It
now runs only while its marker is missing, and every database that already has branch companies
went through that move long ago. Without the marker it would widen everybody one last time on this
very upgrade, before the narrowing that follows it.

Pre, so the marker is there before this upgrade's own data calls the widening.
"""
from odoo import SUPERUSER_ID, api


def migrate(cr, version):
    if not version:
        return
    env = api.Environment(cr, SUPERUSER_ID, {})
    env['ir.config_parameter'].set_param('ar_branch_management.existing_users_widened', '1')
