"""The personal welcome page a printed sign-in sheet's QR code opens.

The sheet goes to one person -- the CCO first -- and the code on it has to lead to a page that is
his and nobody else's, without anybody being signed in. A random token per user does that: it is
the only thing the address carries, it opens a page that shows a name and a login and nothing a
password could be read from, and clearing it closes the page.
"""
import secrets
from urllib.parse import quote

from odoo import _, api, fields, models
from odoo.exceptions import ValidationError

# The token is the page's only key: at least the length of secrets.token_urlsafe(16), 128 bits.
WELCOME_TOKEN_MIN_LENGTH = 22


class ResUsers(models.Model):
    _inherit = 'res.users'

    # Administrators only: whoever reads it can open the person's page, so a colleague browsing
    # the user list must not.
    retail_welcome_token = fields.Char(copy=False, index=True, groups='base.group_system')

    @api.constrains('retail_welcome_token')
    def _check_retail_welcome_token(self):
        for user in self.sudo():
            token = user.retail_welcome_token
            if token and len(token) < WELCOME_TOKEN_MIN_LENGTH:
                raise ValidationError(_(
                    "A welcome page token must be at least %(length)s characters long, so that "
                    "it cannot be guessed.", length=WELCOME_TOKEN_MIN_LENGTH))

    @api.model
    def _retail_set_welcome_token(self, login, token):
        """Give the user with this login the welcome page at /welcome/<token>; returns its address.

        The token is chosen by whoever prints the sheet, so the same code stays valid if the sheet
        is printed again; a token shorter than WELCOME_TOKEN_MIN_LENGTH is refused. An unknown
        login raises rather than printing a code that leads nowhere.
        """
        user = self.sudo().search([('login', '=', login)], limit=1)
        if not user:
            raise ValueError("No user with login %r" % login)
        user.retail_welcome_token = token
        return '%s/welcome/%s' % (user.get_base_url(), quote(token, safe=''))

    @api.model
    def _retail_ensure_welcome_tokens(self):
        """Give every active internal user without a welcome page one; returns {login: address}.

        Run by hand, never on install or upgrade: the owner prints the sheets person by person and
        decides when a page exists. Tokens already set are left alone, so a sheet already in
        somebody's hand keeps working.
        """
        users = self.sudo().search([('share', '=', False),
                                    ('retail_welcome_token', '=', False)])
        urls = {}
        for user in users:
            user.retail_welcome_token = secrets.token_urlsafe(18)
            urls[user.login] = '%s/welcome/%s' % (user.get_base_url(),
                                                  quote(user.retail_welcome_token, safe=''))
        return urls
