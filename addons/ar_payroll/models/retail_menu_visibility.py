import logging

from odoo import api, fields, models

_logger = logging.getLogger(__name__)

# Applications that arrive as dependencies and that nobody at Retail Chain asked for. Hidden, not
# uninstalled -- every one of them is depended upon by something we actually use, so removing them
# would break the system. Hiding a menu costs nothing and is reversible in one click.
#
#   calendar -> hr_holidays depends on it
#   mail -> ar_hr and payroll both depend on it
#   base.Tests -> a technical menu, never meant for end users.
#
# hr_holidays.menu_hr_holidays_root used to be here too, hidden while the leave module was
# deferred. ar_leave brought it back (its own post_init_hook un-archives the menu
# this hook already hid); left off the list here so a fresh install of both together does not hide
# it again the moment ar_leave has just shown it.
MENUS_TO_HIDE = [
    'calendar.mail_menu_calendar',
    'mail.menu_root_discuss',
    'base.menu_tests',
]


class IrUiMenuVisibility(models.Model):
    """Keep the app drawer to what this company actually uses.

    Archiving rather than deleting, and hiding rather than uninstalling. Both choices are about
    being able to change your mind: the leave app comes back the day the leave module is built,
    and nothing about the underlying modules is disturbed in the meantime.
    """
    _inherit = 'ir.ui.menu'

    @api.model
    def _retail_hide_unused_apps(self):
        """Archive the root menus of modules we depend on but do not offer.

        Run once behind a marker. Not on every upgrade, because somebody may deliberately bring
        one back -- reopening the Time Off app is exactly what happens when the leave module is
        finally built, and an upgrade must not undo that decision the next morning.
        """
        marker = 'ar_payroll.unused_apps_hidden'
        parameters = self.env['ir.config_parameter'].sudo()
        if parameters.get_param(marker):
            return 0

        hidden = []
        for xmlid in MENUS_TO_HIDE:
            menu = self.env.ref(xmlid, raise_if_not_found=False)
            if menu and menu.active:
                menu.sudo().active = False
                hidden.append(xmlid)

        parameters.set_param(marker, fields.Date.context_today(self).isoformat())
        if hidden:
            _logger.info("retail: hid unused application menus: %s", ", ".join(hidden))
        return len(hidden)
