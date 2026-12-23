"""Where each person's choice of light or dark is kept.

res.users.settings is the model Odoo keeps per-user preferences in, one row created on demand,
and the dashboard already used it for the same choice on its own screen. That screen-local switch
is gone: the setting here drives every screen, the dashboard included.
"""
from odoo import api, fields, models

SCHEMES = ('light', 'dark')


class ResUsersSettings(models.Model):
    _inherit = 'res.users.settings'

    retail_color_scheme = fields.Selection(
        [('light', "Light"), ('dark', "Dark")],
        default='light',
        string="Colour Scheme",
        help="Light or dark for every screen. Chosen from the user menu and kept per person.",
    )

    @api.model
    def _retail_color_scheme(self):
        """The current user's scheme, defaulting to light.

        Read with sudo and without creating a row: this runs on every page render, including for
        the public user before anybody has logged in, and a render is not the moment to write to
        the database.
        """
        user = self.env.user
        if not user or user._is_public():
            return 'light'
        settings = self.sudo().search([('user_id', '=', user.id)], limit=1)
        return settings.retail_color_scheme or 'light'

    @api.model
    def retail_set_color_scheme(self, scheme):
        """Save the choice for the person making the call. Returns what was saved."""
        if scheme not in SCHEMES:
            scheme = 'light'
        settings = self._find_or_create_for_user(self.env.user)
        # set_res_users_settings and not write: it is the method the rest of Odoo uses for this
        # table -- it writes only what changed and notifies the user's other open tabs.
        settings.set_res_users_settings({'retail_color_scheme': scheme})
        return scheme
