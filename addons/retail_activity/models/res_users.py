"""Signing in opens a session and leaves a line."""
from odoo import models

from .activity_log import watched, write_event


class ResUsers(models.Model):
    _inherit = 'res.users'

    def _update_last_login(self):
        super()._update_last_login()
        # Runs on every successful authentication, as the person who just signed in.
        for user in self:
            env = self.env(user=user.id)
            if watched(env):
                write_event(env, {'user_id': user.id, 'kind': 'login', 'is_change': False,
                                  'summary': "login"})
