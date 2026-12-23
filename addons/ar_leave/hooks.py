"""What happens once, when Time Off is switched on -- and once, if it is ever switched off again.

Three things a plain data file cannot do: archive rows this module does not own the ids of,
recompute a stored field for people who already existed before this module could route it, and
flip a menu that another module archived a while ago.
"""
import logging

_logger = logging.getLogger(__name__)


def post_init_hook(env):
    _archive_foreign_leave_types(env)
    _route_existing_employees(env)
    _show_the_menu(env, True)


def uninstall_hook(env):
    # The eight leave types and any request already made on them are left exactly as they are --
    # uninstalling the routing is not a decision about data that already exists. Only the menu,
    # which this module is what put back, is undone.
    _show_the_menu(env, False)


def _archive_foreign_leave_types(env):
    """Keep only the types this module ships. Not sixty-five names picked out one by one:
    whatever localisation package happens to be installed, everything that is not one of ours
    is archived, never deleted -- reversible, and nothing about the underlying rows is disturbed.
    """
    LeaveType = env['hr.leave.type'].sudo()
    ours = env['ir.model.data'].sudo().search(
        [('module', '=', 'ar_leave'), ('model', '=', 'hr.leave.type')]).mapped('res_id')
    foreign = LeaveType.search([('active', '=', True), ('id', 'not in', ours)])
    if foreign:
        foreign.write({'active': False})
        _logger.info("ar_leave: archived %s leave type(s) that were not one of ours",
                    len(foreign))


def _route_existing_employees(env):
    """Give every employee who already existed the approver hr_holidays would have computed had
    this module been installed from the start. A stored field only ever recomputes when its own
    dependencies change; installing a module that changes WHAT it is computed from does not touch
    a single existing row on its own. data/retail_leave_routing.xml does the same on every
    upgrade, for changes to the routing made after install.
    """
    env['hr.employee']._retail_reroute_leave()


def _show_the_menu(env, visible):
    menu = env.ref('hr_holidays.menu_hr_holidays_root', raise_if_not_found=False)
    if menu:
        menu.sudo().active = visible
