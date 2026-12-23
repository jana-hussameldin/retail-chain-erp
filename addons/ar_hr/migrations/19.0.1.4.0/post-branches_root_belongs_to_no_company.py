"""Take the parent company off the department every branch hangs under.

WHAT WAS BROKEN
hr.department.complete_name is computed up the tree: reading "الفروع / فرع المعادي" reads the
parent row. The parent, الفروع, was created without a company and so took the installing user's,
which is the group company; every branch under it belongs to its own company. A branch manager,
who is allowed that one company and not the group, could therefore read their own department but
not its parent -- and Odoo's _search_complete_name reads complete_name on everything it finds. So
every department dropdown that user opened answered with "Uh-oh! Looks like you have stumbled
upon some top-secret records". A branch manager reported exactly that.

A grouping node shared by several companies belongs to none of them. The seed says so now, but
the record carries noupdate="1" -- HR edits the branch rows, and an upgrade must not revert
that -- so the seed alone never reaches a database that already has it. Hence this.

GUARDED, NOT UNCONDITIONAL
It clears the company only while it is still the group company, which is what the default put
there. If somebody has since set it deliberately to something else, that is a decision and this
leaves it alone. Running twice does nothing the second time.
"""
import logging

from odoo import SUPERUSER_ID, api

_logger = logging.getLogger(__name__)


def migrate(cr, version):
    if not version:
        return

    env = api.Environment(cr, SUPERUSER_ID, {})
    branches = env.ref('ar_hr.branches_department', raise_if_not_found=False)
    if not branches or not branches.company_id:
        return

    group = env['res.company'].search([('parent_id', '=', False)], order='id', limit=1)
    if branches.company_id != group:
        _logger.info(
            "ar_hr.branches_department belongs to %s rather than the group company; leaving it",
            branches.company_id.display_name)
        return

    branches.company_id = False
    _logger.info(
        "ar_hr.branches_department no longer belongs to %s: a node shared by every branch company "
        "cannot be readable by only one of them", group.display_name)
