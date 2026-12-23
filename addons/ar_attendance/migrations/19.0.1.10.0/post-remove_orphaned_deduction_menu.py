"""Delete the Deduction Approvals menu and action, which an earlier migration only orphaned.

WHAT WENT WRONG, BECAUSE THE MISTAKE IS EASY TO REPEAT
When the deduction approval workflow was removed, its migration deleted the ir_model_data rows
for the action and the menu:

    delete from ir_model_data where module = 'ar_attendance' and name in (...)

Deleting an external ID does not delete the record it names. It ORPHANS it: the menu and the
action stayed exactly where they were, still on screen, but with no xmlid -- which also means no
later upgrade could ever find them again, because the module system only knows records by their
external ID. To remove a seeded record you delete the RECORD, and the xmlid goes with it.

The visible result was a live menu item, "Deduction Approvals", whose domain filtered on
deduction_state -- a column the same migration had dropped. Clicking it raised

    ValueError: Invalid field retail.attendance.day.deduction_state in condition ...

so the one screen a user could reach it from was broken, with nothing in the module to explain it.

Matched on shape rather than on id, since the ids differ per database: an act_window on
retail.attendance.day whose domain still mentions deduction_state and which no longer has an
external ID. Anything still carrying an xmlid is somebody else's record and is left alone.
"""
import logging

_logger = logging.getLogger(__name__)


def migrate(cr, version):
    cr.execute("""
        select a.id, a.name
          from ir_act_window a
     left join ir_model_data d
            on d.model = 'ir.actions.act_window' and d.res_id = a.id
         where a.res_model = 'retail.attendance.day'
           and a.domain like '%%deduction_state%%'
           and d.id is null
    """)
    actions = cr.fetchall()
    if not actions:
        _logger.info("retail attendance: no orphaned deduction approval action to remove")
        return

    action_ids = tuple(a[0] for a in actions)
    cr.execute("""
        select m.id from ir_ui_menu m
         where m.action = any(%s)
    """, ([('ir.actions.act_window,%s' % i) for i in action_ids],))
    menu_ids = [row[0] for row in cr.fetchall()]

    if menu_ids:
        cr.execute("delete from ir_ui_menu where id in %s", (tuple(menu_ids),))
    cr.execute("delete from ir_act_window where id in %s", (action_ids,))
    cr.execute("delete from ir_act_window_view where act_window_id in %s", (action_ids,))

    _logger.warning(
        "retail attendance: removed %s orphaned action(s) %s and %s menu item(s). They "
        "filtered on deduction_state, which no longer exists, so opening them raised a "
        "ValueError; an earlier migration had deleted their external IDs instead of the records",
        len(actions), [a[1] for a in actions], len(menu_ids))
