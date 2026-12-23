"""The operations manager has left. His approvals are HR's now, and overtime the General Manager's; nobody
holds the role any more, so nothing waits on it. His login stays as it is: who he was on the
records he signed still reads."""
from odoo import SUPERUSER_ID, api


def migrate(cr, version):
    if not version:
        return
    env = api.Environment(cr, SUPERUSER_ID, {})
    group = env.ref('ar_hr.group_operations_manager', raise_if_not_found=False)
    if not group:
        return
    holders = group.user_ids.filtered(lambda u: not u._is_system())
    if holders:
        holders.write({'group_ids': [(3, group.id)]})
