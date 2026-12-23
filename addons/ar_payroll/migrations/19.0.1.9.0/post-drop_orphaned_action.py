"""Remove the Payroll Approvals action and menu, orphaned when the model behind them was retired.

Caught by the guard test written the same morning for exactly this: every act_window on one of
our models must have a domain that still resolves. It reported

    Payroll Approvals -> missing model retail.payroll.approval

The action survived because the first version of the retiring migration deleted its external ID.
That orphans rather than deletes -- the record stays, invisible to every later upgrade, because
the module system only knows records by their xmlid. Third occurrence in one day, all from the
same reflex.

Matched on the model rather than on an xmlid or an id: an orphan has neither left.
"""
import logging

_logger = logging.getLogger(__name__)

GONE = (
    'retail.payroll.approval',
    'retail.payroll.approval.line',
    'retail.payroll.refusal.wizard',
)


def migrate(cr, version):
    cr.execute("select id, name->>'en_US' from ir_act_window where res_model in %s", (GONE,))
    actions = cr.fetchall()
    if not actions:
        _logger.info("retail payroll: no orphaned action to remove")
        return

    action_ids = tuple(a[0] for a in actions)
    refs = ['ir.actions.act_window,%s' % i for i in action_ids]

    cr.execute("select id from ir_ui_menu where action = any(%s)", (refs,))
    menu_ids = tuple(r[0] for r in cr.fetchall())

    if menu_ids:
        cr.execute("""delete from ir_model_data
                       where model = 'ir.ui.menu' and res_id in %s""", (menu_ids,))
        cr.execute("delete from ir_ui_menu where id in %s", (menu_ids,))

    cr.execute("delete from ir_act_window_view where act_window_id in %s", (action_ids,))
    cr.execute("""delete from ir_model_data
                   where model = 'ir.actions.act_window' and res_id in %s""", (action_ids,))
    cr.execute("delete from ir_act_window where id in %s", (action_ids,))

    _logger.warning(
        "retail payroll: removed %s orphaned action(s) %s and %s menu item(s), left pointing "
        "at models that no longer exist",
        len(actions), [a[1] for a in actions], len(menu_ids))
