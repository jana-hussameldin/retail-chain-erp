"""Fold the two old Operations Manager groups into the one this module now defines.

THE ROLE
ar_attendance defined `group_operations_manager` for the final word on overtime, and ar_travel
defined `group_travel_approver` for a journey between branches. The same human does both, so
appointing them meant ticking two boxes in two modules, and forgetting the second one does not
fail loudly: the request simply waits on a person who sees no button and no reason. The role now
lives here, where the other org roles are.

WHY THE FOLD HAPPENS HERE, IN THE MODULE THAT DEFINES THE NEW GROUP
Odoo removes a record whose xml id has vanished from a module only at the very END of the whole
upgrade, and the old groups cannot survive that long:

  * res_groups has UNIQUE (privilege_id, name). The new group has the same name and privilege as
    the attendance one, which is survivable while one of them is English-only -- the stored name
    is a jsonb of every language. Then ar_hr's translations load, the new group's name becomes
    exactly the jsonb the old group already has, and the insert is refused. The upgrade dies in a
    translation query, which is not where anybody would look for a group problem. This module's
    translations load moments after this script, so the old group has to be gone by then, and a
    migration in ar_attendance would run far too late: the whole of ar_hr is loaded first.

  * ir_model_access.group_id and rule_group_rel.group_id are ON DELETE RESTRICT. Postgres refuses
    to delete a group anything still points at, and `(4, ...)` in a rule's groups only ever ADDS,
    so a rule kept pointing at the old group after the XML had been changed to the new one. Those
    rules are written as `(6, 0, ...)` now, which replaces the set; the access lines are moved
    here, so no model is left without one for an instant.

The new group does not exist yet when this runs -- this module's own data is loaded afterwards --
so it is created here with its external id, and the data load fills in its name, privilege and
comment a moment later.

ar_attendance and ar_travel each keep a migration of their own doing the same thing for their own
group. Those cover the case this one cannot: `-u ar_attendance` on its own, which is how the
server is updated, and which never runs this script at all.
"""
import logging

from odoo import SUPERUSER_ID, api

_logger = logging.getLogger(__name__)

NEW_GROUP = 'ar_hr.group_operations_manager'
OLD_GROUPS = (
    'ar_attendance.group_operations_manager',
    'ar_travel.group_travel_approver',
)


def _operations_manager(env):
    """The unified role. Created bare: the data load gives it the rest of its definition."""
    group = env.ref(NEW_GROUP, raise_if_not_found=False)
    if group:
        return group

    module, name = NEW_GROUP.split('.')
    group = env['res.groups'].create({'name': 'Operations Manager'})
    env['ir.model.data'].create({
        'module': module, 'name': name, 'model': 'res.groups', 'res_id': group.id,
    })
    return group


def _fold(env, new, old_xmlid):
    old = env.ref(old_xmlid, raise_if_not_found=False)
    if not old:
        return False

    movers = old.user_ids - new.user_ids
    if movers:
        new.write({'user_ids': [(4, user.id) for user in movers]})
        _logger.info(
            "moved %(count)s user(s) from %(old)s to %(new)s: %(logins)s",
            {'count': len(movers), 'old': old_xmlid, 'new': NEW_GROUP,
             'logins': ', '.join(movers.mapped('login'))})

    env.cr.execute("DELETE FROM rule_group_rel WHERE group_id = %s", (old.id,))
    rules = env.cr.rowcount
    env.cr.execute(
        "UPDATE ir_model_access SET group_id = %s WHERE group_id = %s", (new.id, old.id))
    accesses = env.cr.rowcount

    old.unlink()
    _logger.info(
        "removed %(old)s: %(rules)s record rule link(s) dropped, %(accesses)s access line(s) "
        "moved to %(new)s",
        {'old': old_xmlid, 'new': NEW_GROUP, 'rules': rules, 'accesses': accesses})
    return True


def migrate(cr, version):
    # No version means a fresh install: there are no old groups to fold.
    if not version:
        return

    env = api.Environment(cr, SUPERUSER_ID, {})
    if not any(env.ref(xmlid, raise_if_not_found=False) for xmlid in OLD_GROUPS):
        return

    new = _operations_manager(env)
    for xmlid in OLD_GROUPS:
        _fold(env, new, xmlid)
