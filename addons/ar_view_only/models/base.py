"""Nothing a view-only user does creates, changes or deletes a record.

The check sits on create, write and unlink of every model and reads the acting user id, which
sudo keeps. So it holds on every path: a form, a button, a wizard's action, a controller, code
that switches to sudo on the user's behalf.

What stays open is what using the screens writes by itself. Opening a page (a GET request) and
signing in only read for the user, but Odoo and its apps write their own bookkeeping on the way:
the last sign-in, the visit log, the company channels a new employee is added to. Those requests
are not refused, so each such side effect needs no listing of its own. Every change the user can
ask for goes through a POST (a form, a button, a controller) and is refused. Also open: wizards
(transient records, discarded), presence, the user's own settings and notifications. The password is set by an
administrator: changing it sends a security notice, which is a message like any other.

The same answer is given to has_access, which is what Odoo asks before it draws New, the edit
mode, "Add a line" and the chatter's buttons: they are not shown at all, rather than refused.
"""
import functools

from odoo import _, api, models
from odoo.http import request
from odoo.exceptions import AccessError

# The bookkeeping the web client writes for any signed-in user, and the emails Odoo sends by itself
# (the notice that a password changed). A message in the chatter is a mail.message, which stays closed.
HOUSEKEEPING = frozenset({
    'mail.mail',
    'res.users.log',
    'res.users.settings',
    'res.users.settings.volumes',
    'res.device',
    'res.device.log',
    'bus.bus',
    'bus.presence',
    'mail.presence',
    'mail.notification',
    'mail.push.device',
    'discuss.channel.member',
    'web_tour.tour',
    # Signing in links the website visitor to the user and stamps the visit.
    'website.visitor',
    'website.track',
})

# Each system's own sign-in lock and its log of who opened what, whatever the system's prefix.
HOUSEKEEPING_ENDINGS = ('.login.attempt', '.activity.event', '.activity.session')

# The first sign-in sets the user's own time zone from the browser (and Odoo may set the language);
# both sit on the user's partner. Only these, only on the user's own records.
OWN_SETTINGS = frozenset({'tz', 'lang'})

# Requests that only show something: Odoo writes its own bookkeeping while serving them.
# /report/download prints the same page as a GET of /report/pdf.
READING_PATHS = ('/web/login', '/report/download')


def _serving_a_page():
    if not request:
        return False
    http = request.httprequest
    return http.method in ('GET', 'HEAD') or http.path in READING_PATHS


# Wizards that are not harmless: an API key reads every table outside the browser.
CLOSED_WIZARDS = frozenset({
    'res.users.apikeys.description',
})


class Base(models.AbstractModel):
    _inherit = 'base'

    # Set on a model whose rows the system rewrites by itself while a screen opens (a board worked
    # out again from other records): nobody edits them, so refusing the write only breaks the screen.
    _ar_rebuilt_on_read = False

    def _ar_view_only_uid(self):
        """Whether the acting user holds the view-only role, once per transaction."""
        known = self.env.cr.cache.setdefault('ar_view_only', {})
        uid = self.env.uid
        if uid not in known:
            user = self.env['res.users'].sudo().browse(uid)
            known[uid] = bool(uid) and user.exists() and user._ar_is_view_only()
        return known[uid]

    def _ar_view_only_own_settings(self, vals):
        if not vals or not set(vals) <= OWN_SETTINGS:
            return False
        user = self.env['res.users'].sudo().browse(self.env.uid)
        own = {'res.users': user.ids, 'res.partner': user.partner_id.ids}.get(self._name)
        return own is not None and set(self.ids) <= set(own)

    def _ar_view_only_closed(self):
        """Whether the acting user is view-only and this model is not one that stays open."""
        if self._name in HOUSEKEEPING or self._name.endswith(HOUSEKEEPING_ENDINGS) \
                or self._ar_rebuilt_on_read:
            return False
        if self._transient and self._name not in CLOSED_WIZARDS:
            return False
        return self._ar_view_only_uid() and not _serving_a_page()

    def _ar_view_only_error(self):
        return AccessError(_("View only: you can see this, but not add, change or delete it."))

    def _ar_view_only_check(self, vals=None):
        if self._ar_view_only_closed() and not self._ar_view_only_own_settings(vals):
            raise self._ar_view_only_error()

    def _check_access(self, operation):
        if operation != 'read' and self._ar_view_only_closed():
            return self, functools.partial(type(self)._ar_view_only_error, self)
        return super()._check_access(operation)

    @api.model_create_multi
    def create(self, vals_list):
        self._ar_view_only_check()
        return super().create(vals_list)

    def write(self, vals):
        self._ar_view_only_check(vals)
        return super().write(vals)

    def unlink(self):
        self._ar_view_only_check()
        return super().unlink()
