"""The branch manager's role goes.

Dropping it from the data files is not enough. Deleting a group takes its links to the rules with
it, and a record rule left with no group applies to EVERYBODY, so a rule that was the role's alone
would open the branch's records to every login. The role's own rules and access lines go first,
here, before any module loads, and then the role.

The logins themselves stay, active, as ordinary internal users with whatever else they hold: most
had the role alone, and "internal user" came with it. Closing an account is HR's.
"""
import logging

_logger = logging.getLogger(__name__)


def migrate(cr, version):
    if not version:
        return
    cr.execute("""SELECT res_id FROM ir_model_data
                  WHERE module = 'ar_hr' AND name = 'group_department_manager'""")
    group = (cr.fetchone() or [None])[0]
    if not group:
        return
    cr.execute("""SELECT u.login FROM res_groups_users_rel r JOIN res_users u ON u.id = r.uid
                  WHERE r.gid = %s ORDER BY u.login""", (group,))
    logins = [row[0] for row in cr.fetchall()]
    cr.execute("""INSERT INTO res_groups_users_rel (uid, gid)
                  SELECT r.uid, d.res_id FROM res_groups_users_rel r, ir_model_data d
                  WHERE r.gid = %s AND d.module = 'base' AND d.name = 'group_user'
                  ON CONFLICT DO NOTHING""", (group,))
    # Only the rules that are nobody else's: one shared with another role keeps that role.
    cr.execute("""SELECT rule_group_id FROM rule_group_rel GROUP BY rule_group_id
                  HAVING array_agg(group_id) = ARRAY[%s]""", (group,))
    rules = [row[0] for row in cr.fetchall()]
    cr.execute("DELETE FROM rule_group_rel WHERE group_id = %s", (group,))
    cr.execute("SELECT id FROM ir_model_access WHERE group_id = %s", (group,))
    lines = [row[0] for row in cr.fetchall()]
    for model, table, ids in (('ir.rule', 'ir_rule', rules),
                              ('ir.model.access', 'ir_model_access', lines),
                              ('res.groups', 'res_groups', [group])):
        cr.execute("DELETE FROM ir_model_data WHERE model = %s AND res_id = ANY(%s)", (model, ids))
        cr.execute("DELETE FROM " + table + " WHERE id = ANY(%s)", (ids,))
    _logger.info("ar_hr: the branch manager role is gone, with %d rules and %d access lines; its "
                 "logins stay without it: %s", len(rules), len(lines), ", ".join(logins) or "none")
