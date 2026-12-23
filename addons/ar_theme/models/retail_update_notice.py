"""The people inside the system are told a few minutes before an update starts.

A production release freezes the site for writes for a few minutes (deploy/server/maintenance.sh).
The maintenance page and the notice of static/src/maintenance_notice.js say so once it has
started; this says it before, so a form half filled is saved first and nobody is surprised.

The deploy calls `_announce` from an `odoo shell` (deploy/server/announce_update.py), then waits
the minutes it promised before it freezes. Two ways reach a person:

- the bus, for every page already open: a `retail_update_soon` message on the channel every
  web client listens to;
- `session_info`, for a page opened or reloaded in between.

What is sent is the seconds left, not a time of day: a workstation whose clock is wrong would
count down to the wrong minute. Nothing has to take the notice down afterwards: it carries its
own end, and a moment after it the answer is "nothing pending" again, whether the update went
through or was called off.
"""
from datetime import timedelta

from odoo import api, fields, models

PARAM = 'retail.update_at'
# How long past the announced minute the notice is still handed out: the freeze follows the
# announcement by the wait plus the seconds the deploy's own steps take.
GRACE = 120


class RetailUpdateNotice(models.AbstractModel):
    _name = 'retail.update.notice'
    _description = "Notice that an update is about to start"

    @api.model
    def _announce(self, minutes):
        """Tell every open page that the update starts in ``minutes``; return when (UTC)."""
        at = fields.Datetime.now() + timedelta(minutes=minutes)
        self.env['ir.config_parameter'].sudo().set_param(PARAM, fields.Datetime.to_string(at))
        self.env['bus.bus']._sendone('broadcast', 'retail_update_soon', self._pending())
        return at

    @api.model
    def _pending(self):
        """``{'id', 'left'}`` while an update is announced, else False. ``left`` is in seconds
        and goes below zero for the grace after the announced minute."""
        # Searched, not get_param: that one is cached per worker, and the value is written by a
        # shell outside the workers, which do not hear of it until something else clears the cache.
        parameter = self.env['ir.config_parameter'].sudo().search([('key', '=', PARAM)], limit=1)
        if not parameter.value:
            return False
        left = (fields.Datetime.to_datetime(parameter.value) - fields.Datetime.now()).total_seconds()
        if left < -GRACE:
            return False
        return {'id': parameter.value, 'left': int(left)}
