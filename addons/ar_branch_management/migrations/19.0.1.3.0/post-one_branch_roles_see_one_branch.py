"""Give branch managers, team leaders and branch accountants back exactly their own branch.

House rule 10: a branch manager sees nothing of another branch. Until this
version every upgrade widened every login to every branch, so on a live database those roles
hold all of them. See _narrow_one_branch_roles for who is narrowed, who is left alone, and why.
"""
from odoo import SUPERUSER_ID, api


def migrate(cr, version):
    if not version:
        return
    env = api.Environment(cr, SUPERUSER_ID, {})
    env['retail.branch.alignment']._narrow_one_branch_roles()
