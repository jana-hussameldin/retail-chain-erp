"""Who the view-only role is, and what it sees.

one user (and any later) opens every app and reads everything, payroll included,
without adding, editing, deleting or exporting. The module runs as is on Odoo 19 and Odoo 20.

A view-only user is seen by Odoo as a member of every group except the ones listed in WITHHELD.
Every check that decides what a user may read -- model access, record rules, menus, fields and
view elements -- asks for the user's group ids, so all of them open at once, on Odoo 19 and on
Odoo 20 alike. Writing is closed separately, for every model, in models/base.py.

The groups stored on the user stay the real ones: the user form, the list of a group's members and
anything that reads them directly are unchanged.
"""
from odoo import api, models, tools
from odoo.exceptions import AccessDenied
from odoo.http import request

VIEW_ONLY = 'ar_view_only.group_view_only'

# Never lent to the role: administration and settings, debug mode, the portal and public user
# types (a user is exactly one type), and exporting (owner: print yes, export no).
WITHHELD = (
    'base.group_system',
    'base.group_erp_manager',
    'base.group_no_one',
    'base.group_portal',
    'base.group_public',
    'base.group_allow_export',
)

# Odoo 20 moved the cache decorator from tools to api.
ormcache = getattr(api, 'ormcache', None) or tools.ormcache


class ResGroups(models.Model):
    _inherit = 'res.groups'

    @api.model
    @ormcache(cache='groups')
    def _ar_view_only_group_ids(self):
        """Every group the role is lent: all of them but the withheld ones and the portal-like
        share groups. Cached with the group definitions, so a new group joins on the next load."""
        definitions = self._get_group_definitions()
        withheld = {definitions.get_id(xmlid) for xmlid in WITHHELD} - {None}
        groups = self.sudo().with_context(active_test=False).search([])
        if 'share' in groups._fields:
            groups = groups.filtered(lambda group: not group.share)
        return tuple(sorted(set(groups.ids) - withheld))


class ResUsers(models.Model):
    _inherit = 'res.users'

    def _ar_is_view_only(self):
        """Whether the user really holds the role, read from the stored groups."""
        self.ensure_one()
        group_id = self.env['res.groups']._get_group_definitions().get_id(VIEW_ONLY)
        return bool(group_id) and group_id in super()._get_group_ids()

    def _get_group_ids(self):
        if self.id and self._ar_is_view_only():
            return self.env['res.groups']._ar_view_only_group_ids()
        return super()._get_group_ids()

    def _check_credentials(self, credential, env):
        """The role signs in from the browser only. XML-RPC and JSON-RPC would let it pull every
        table at once, which is the export the owner withheld."""
        result = super()._check_credentials(credential, env)
        if request and self._ar_is_view_only() and not request.httprequest.path.startswith('/web'):
            raise AccessDenied()
        return result
