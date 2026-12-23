"""One row per time a user opens the system and works in it.

A session opens on login and stays open while the user keeps touching the system. The web
client pings _retail_heartbeat every few minutes; each ping moves last_seen. When the gap
since the last ping passes IDLE_MINUTES the session is treated as ended -- the user closed the
tab without logging out, which is the normal case -- and the next ping opens a fresh one. So
"how long did each person stay" is the span from the first touch to the last, not a guess.
"""
import logging
from datetime import timedelta

import psycopg2

from odoo import api, fields, models

_logger = logging.getLogger(__name__)

# A quiet stretch longer than this ends the session. A ping every ~2 minutes from the client
# keeps it alive; two missed pings in a row close it.
IDLE_MINUTES = 15
# last_seen moves at most this often. Every request of a person touches their session; moving it
# each time wrote the same row from several workers at once.
TOUCH_SECONDS = 60


class RetailActivitySession(models.Model):
    _name = 'retail.activity.session'
    _description = "System usage session"
    _order = 'date_start desc'

    user_id = fields.Many2one('res.users', required=True, ondelete='cascade', index=True)
    employee_id = fields.Many2one('hr.employee', compute='_compute_employee', store=True)
    branch_id = fields.Many2one('hr.department', compute='_compute_employee', store=True,
                                string="Branch")
    date_start = fields.Datetime(required=True, index=True)
    last_seen = fields.Datetime(required=True)
    date_end = fields.Datetime(help="Set once the session is closed; empty while it is live.")
    duration_hours = fields.Float(compute='_compute_duration', store=True, string="Duration (h)")
    is_live = fields.Boolean(compute='_compute_is_live', search='_search_is_live',
                             string="Online now")
    # The same fact as a badge, the way every other list in the system shows a state.
    state = fields.Selection([('live', "Online now"), ('done', "Ended")],
                             compute='_compute_is_live', string="Status")
    device = fields.Char(help="Browser and platform, read from the first request.")
    ip_address = fields.Char(string="IP")
    event_count = fields.Integer(compute='_compute_counts', string="Screens / actions")
    change_count = fields.Integer(compute='_compute_counts', string="Changes")
    event_ids = fields.One2many('retail.activity.event', 'session_id')

    @api.depends('user_id')
    def _compute_employee(self):
        Employee = self.env['hr.employee'].sudo()
        for session in self:
            employee = Employee.search([('user_id', '=', session.user_id.id)], limit=1)
            session.employee_id = employee
            session.branch_id = employee.department_id

    @api.depends('date_start', 'last_seen', 'date_end')
    def _compute_duration(self):
        for session in self:
            end = session.date_end or session.last_seen
            if session.date_start and end:
                session.duration_hours = (end - session.date_start).total_seconds() / 3600.0
            else:
                session.duration_hours = 0.0

    def _compute_is_live(self):
        cutoff = fields.Datetime.now() - timedelta(minutes=IDLE_MINUTES)
        for session in self:
            session.is_live = not session.date_end and session.last_seen >= cutoff
            session.state = 'live' if session.is_live else 'done'

    def _search_is_live(self, operator, value):
        if operator not in ('=', '!='):
            return NotImplemented
        cutoff = fields.Datetime.now() - timedelta(minutes=IDLE_MINUTES)
        live = ['&', ('date_end', '=', False), ('last_seen', '>=', cutoff)]
        if (operator == '=') == bool(value):
            return live
        return ['|', ('date_end', '!=', False), ('last_seen', '<', cutoff)]

    def _compute_counts(self):
        # One grouped read rather than a query per session.
        data = self.env['retail.activity.event'].sudo()._read_group(
            [('session_id', 'in', self.ids)],
            groupby=['session_id', 'is_change'],
            aggregates=['__count'])
        totals = {}
        for session, is_change, count in data:
            events, changes = totals.get(session.id, (0, 0))
            totals[session.id] = (events + count, changes + (count if is_change else 0))
        for session in self:
            session.event_count, session.change_count = totals.get(session.id, (0, 0))

    @api.model
    def _retail_open_or_touch(self, user_id, device=None, ip=None):
        """Called on login and on every heartbeat. Returns the live session for the user,
        opening one when the last has gone idle or been closed."""
        now = fields.Datetime.now()
        cutoff = now - timedelta(minutes=IDLE_MINUTES)
        session = self.sudo().search([
            ('user_id', '=', user_id),
            ('date_end', '=', False),
            ('last_seen', '>=', cutoff),
        ], limit=1, order='last_seen desc')
        if session:
            if session.last_seen < now - timedelta(seconds=TOUCH_SECONDS):
                session._retail_touch(now)
            return session
        # Close anything left hanging from an older, now-idle session of this user.
        self.sudo().search([('user_id', '=', user_id), ('date_end', '=', False)])._retail_close()
        return self.sudo().create({
            'user_id': user_id,
            'date_start': now,
            'last_seen': now,
            'device': device,
            'ip_address': ip,
        })

    def _retail_touch(self, now):
        """Move last_seen, or leave it when another request holds the row.

        The row is locked by whichever transaction wrote it last until that transaction ends. A
        change to a tracked record writes its event, and so this row, inside the request that made
        the change -- a long button kept it locked for its whole run, and every other request of
        the same person, its own activity line included, waited behind it: HR's screen hung for up
        to twenty minutes until the worker was killed. A heartbeat skipped costs
        nothing: the next one moves it."""
        self.ensure_one()
        try:
            with self.env.cr.savepoint(flush=False):
                self.env.cr.execute(
                    "SELECT id FROM retail_activity_session"
                    " WHERE id = %s FOR NO KEY UPDATE NOWAIT", [self.id])
                self.last_seen = now
                self.flush_recordset(['last_seen', 'duration_hours'])
        except psycopg2.Error as error:
            # Locked by another request, or written by one since this transaction began.
            self.invalidate_recordset(['last_seen', 'duration_hours'])
            _logger.debug("activity session %s not touched: %s", self.id, error)

    def _retail_close(self):
        for session in self:
            session.date_end = session.last_seen

    @api.model
    def _retail_close_idle(self):
        """Cron: close sessions whose last ping is older than the idle window, so a user who
        shut the laptop stops counting as online and their stay is measured to their last touch."""
        cutoff = fields.Datetime.now() - timedelta(minutes=IDLE_MINUTES)
        self.sudo().search([('date_end', '=', False),
                            ('last_seen', '<', cutoff)])._retail_close()
