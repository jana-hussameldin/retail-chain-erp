"""What the three review lists share: a row waits, is approved or rejected by the administrator, and
says who decided it and when (families, items of one name, competitor links).

The lists open on every row, the ones waiting first and the most sold first in each; `state_rank` is that order. A row nobody decided
that the newest backup no longer finds is dropped: there is nothing on it to keep. A decided one
stays, marked no longer found, in case it comes back.

A 100% MATCH IS APPROVED AT ONCE. Each list says what is certain on it (`_approve_sure` callers); such a row is approved by
OdooBot when the list is refreshed, with the reason on its chatter, and the administrator can still
reject it. Anything short of certain waits for him as before.
"""
from markupsafe import Markup

from odoo import api, fields, models
from odoo.exceptions import UserError

STAMPS = ('decided_by', 'decided_on')
RANK = {'pending': 0, 'approved': 1, 'rejected': 2}


class RetailSalesDecision(models.AbstractModel):
    _name = 'retail.sales.decision'
    _description = "Smart Sales row the administrator approves or rejects"

    state = fields.Selection([('pending', "Waiting"), ('approved', "Approved"), ('rejected', "Rejected")],
                             default='pending', required=True, tracking=True)
    state_rank = fields.Integer(compute='_compute_state_rank', store=True, index=True)
    decided_by = fields.Many2one('res.users', readonly=True, tracking=True)
    decided_on = fields.Datetime(readonly=True)

    @api.depends('state')
    def _compute_state_rank(self):
        for row in self:
            row.state_rank = RANK[row.state]

    @api.model_create_multi
    def create(self, vals_list):
        for vals in vals_list:
            if vals.get('state', 'pending') != 'pending' and 'decided_by' not in vals:
                vals.update(self._stamped(vals['state']))
        rows = super().create(vals_list)
        if rows.filtered(lambda r: r.state == 'approved'):
            self._figures_changed()
        return rows

    def write(self, vals):
        if set(vals) & set(STAMPS) and 'state' not in vals:
            raise UserError(self.env._("Who decided a row, and when, is written by its buttons."))
        if 'state' not in vals:
            return super().write(vals)
        moved = self.filtered(lambda r: r.state != vals['state'])
        super().write({**vals, **self._stamped(vals['state'])})
        if moved:
            self._figures_changed()
        return True

    def _stamped(self, state):
        if state == 'pending':
            return dict.fromkeys(STAMPS, False)
        return {'decided_by': self.env.uid, 'decided_on': fields.Datetime.now()}

    def _figures_changed(self):
        # The pages and Zaki are kept until the next sync (ormcache), and a decision changes them.
        self.env.registry.clear_cache()

    def _check_admin(self):
        self.env['retail.smart.sales']._check_smart_sales_access()

    def action_approve(self):
        self._check_admin()
        self.filtered(lambda r: r.state != 'approved').state = 'approved'

    def action_reject(self):
        self._check_admin()
        self.filtered(lambda r: r.state != 'rejected').state = 'rejected'

    def action_reset(self):
        self._check_admin()
        self.filtered(lambda r: r.state != 'pending').state = 'pending'

    def _approve_sure(self, why):
        """Approves these waiting rows, a 100% match each, as OdooBot, and says `why` on each. A
        refresh does it, never a person: no access check. Returns how many."""
        rows = self.filtered(lambda r: r.state == 'pending')
        if not rows:
            return 0
        bot = self.env.ref('base.user_root')
        rows.with_user(bot).with_context(mail_notrack=True).write({'state': 'approved'})
        for row in rows:
            row.with_user(bot).message_post(body=Markup('%s') % why, subtype_xmlid='mail.mt_note')
        return len(rows)

    @api.model
    def _refreshed(self, counts):
        """The notification a refresh button shows, then the list read again."""
        _ = self.env._
        if counts is None:
            kind, message = 'warning', _("The agent is still writing the latest backup: refresh when it is done.")
        else:
            kind, message = 'success', _("%(new)s new to decide, %(refreshed)s refreshed, %(gone)s no longer found, "
                                         "%(approved)s approved at once as a 100%% match.",
                                         **{'approved': 0, **counts})
        return {
            'type': 'ir.actions.client', 'tag': 'display_notification',
            'params': {'type': kind, 'message': message, 'next': {'type': 'ir.actions.client', 'tag': 'soft_reload'}},
        }

    @api.model
    def _set_aside(self, gone):
        """The rows the newest backup no longer finds: an undecided one is dropped, a decided one kept
        and marked. Returns how many."""
        gone.filtered(lambda r: r._undecided() and not r._kept_by_hand()).unlink()
        gone.exists().write({'still_found': False})
        return len(gone)

    def _kept_by_hand(self):
        return False

    def _undecided(self):
        """Nobody decided it: dropped once the backup no longer finds it."""
        return self.state == 'pending'

    @api.model
    def review_counts(self):
        """{state: rows} of the whole list, for the chips over it, and the cards over them where the
        list has any (`_review_cards`)."""
        return {'counts': {state: self.search_count([('state', '=', state)]) for state in RANK},
                'cards': self._review_cards()}

    @api.model
    def _review_cards(self):
        """[{'label', 'value', 'sub', 'tone'}]: the figures the list shows over its chips."""
        return []
