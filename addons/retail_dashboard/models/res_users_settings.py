"""Where the dashboard remembers the filter each person left it on.

res.users.settings already exists for exactly this -- one row per user, created on demand -- so
the alternative would have been a second table holding the same thing. The saved filter is per
person and never read by anybody else, which is what that model is for.

The light/dark choice used to live here too, as this screen's own setting. It is now one setting
for the whole system, in ar_theme, and this screen follows it like every other.
"""
import json

from odoo import api, fields, models


class ResUsersSettings(models.Model):
    _inherit = 'res.users.settings'

    retail_dashboard_filters = fields.Text(
        help="The filter the person chose to keep, as JSON. Stored rather than derived because it "
             "is a preference, not a fact about the data.")

    @api.model
    def retail_dashboard_preferences(self):
        settings = self._find_or_create_for_user(self.env.user)
        saved = None
        if settings.retail_dashboard_filters:
            try:
                saved = json.loads(settings.retail_dashboard_filters)
            except ValueError:
                # A preference that cannot be read is a preference nobody set. Refusing to open
                # the dashboard over it would be worse than starting from the defaults.
                saved = None
        return {'filters': saved}

    @api.model
    def retail_dashboard_save(self, filters=None, **superseded):
        """Written through set_res_users_settings rather than write.

        That method is the one the rest of Odoo uses for this table: it compares against what is
        already stored, writes only what changed, and tells the open tabs. Reaching past it with
        sudo.write would save the same value and skip all three.

        A browser tab opened before this module was last deployed still sends `theme`, which this
        screen used to own before the system-wide switch replaced it. Such a call is accepted and
        the extra argument dropped: the alternative is what happened, when every tab
        left open threw "unexpected keyword argument" until its owner reloaded the page.
        """
        settings = self._find_or_create_for_user(self.env.user)
        values = {}
        if filters is not None:
            values['retail_dashboard_filters'] = json.dumps(filters) if filters else False
        if values:
            settings.set_res_users_settings(values)
        return True
