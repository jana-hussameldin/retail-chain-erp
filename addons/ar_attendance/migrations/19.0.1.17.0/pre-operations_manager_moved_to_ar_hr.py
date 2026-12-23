"""Fold this module's Operations Manager group into the ar_hr one, if it is still here.

The role was defined twice: here for the final word on overtime, and in ar_travel for a
journey between branches. The same human does both, so appointing them meant ticking two
boxes, and forgetting the second does not fail loudly -- the request waits on somebody who
sees no button. It now lives in ar_hr, where the other org roles are.

The fold normally happens in ar_hr's own pre-migration, which is the only place early enough when
the modules are upgraded together: the whole of ar_hr, translations included, is loaded before
this module is looked at, and the reasoning for why that matters -- a unique group name and two
ON DELETE RESTRICT foreign keys -- is written there.

This script covers the case that one cannot: `-u ar_attendance` on its own, which is how the server is
updated and which never runs ar_hr's migrations at all. Then the group has to be created here,
with its external id, and a later `-u ar_hr` fills in the rest of its definition.

Whichever of the two runs second finds the old group gone and returns.
"""
import logging

from odoo import SUPERUSER_ID, api

_logger = logging.getLogger(__name__)

OLD_GROUP = 'ar_attendance.group_operations_manager'
NEW_GROUP = 'ar_hr.group_operations_manager'


def _operations_manager(env):
    """The unified role, created if this upgrade has not seen ar_hr's data."""
    group = env.ref(NEW_GROUP, raise_if_not_found=False)
    if group:
        return group

    module, name = NEW_GROUP.split('.')
    group = env['res.groups'].create({'name': 'Operations Manager'})
    env['ir.model.data'].create({
        'module': module, 'name': name, 'model': 'res.groups', 'res_id': group.id,
    })
    _logger.info("created %s -- ar_hr was not part of this upgrade", NEW_GROUP)
    return group


def migrate(cr, version):
    # No version means a fresh install, where there is no old group and nothing to move.
    if not version:
        return

    env = api.Environment(cr, SUPERUSER_ID, {})
    old = env.ref(OLD_GROUP, raise_if_not_found=False)
    if not old:
        return

    new = _operations_manager(env)

    movers = old.user_ids - new.user_ids
    if movers:
        new.write({'user_ids': [(4, user.id) for user in movers]})
        _logger.info(
            "moved %(count)s user(s) from %(old)s to %(new)s: %(logins)s",
            {'count': len(movers), 'old': OLD_GROUP, 'new': NEW_GROUP,
             'logins': ', '.join(movers.mapped('login'))})

    # A rule's group set is rewritten from the XML moments from now, so the stale link is simply
    # dropped; an access line is not rewritten until its csv is read, so it is MOVED rather than
    # deleted and the model is never left without one.
    cr.execute("DELETE FROM rule_group_rel WHERE group_id = %s", (old.id,))
    rules = cr.rowcount
    cr.execute("UPDATE ir_model_access SET group_id = %s WHERE group_id = %s", (new.id, old.id))
    accesses = cr.rowcount

    old.unlink()
    _logger.info(
        "removed %(old)s: %(rules)s record rule link(s) dropped, %(accesses)s access line(s) "
        "moved to %(new)s",
        {'old': OLD_GROUP, 'new': NEW_GROUP, 'rules': rules, 'accesses': accesses})
