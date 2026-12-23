"""What the bank and the wallets take on what was paid through them (owner's design,. True5 says how each sale was paid -- in cash, by card, or
another way (a wallet, InstaPay, on account) -- and nothing of what that costs: the rate is the
administrator's, here, from the day it applies. A rate holds until the next one of the same way
starts, so a period across a change reads each day at its own rate.

A sale on account to a company carries no fee, but which of True5's payment types is on account
is not known yet: the other ways' rate is taken on both, and the payment card
says so (features/charts.py, `_payments`)."""
from bisect import bisect_right

from odoo import api, fields, models
from odoo.exceptions import ValidationError


class RetailSalesPaymentFee(models.Model):
    _name = 'retail.sales.payment.fee'
    _description = "Smart Sales fee on a way of paying"
    _order = 'method, date_from desc'
    _rec_name = 'method'

    method = fields.Selection([('card', "Card"), ('other', "Wallets and other ways")], string="Paid by",
                              required=True, default='card',
                              help="Card: what True5 records as paid by card. Wallets and other ways: anything paid "
                                   "neither in cash nor by card, sales on account included: Smart Sales cannot "
                                   "tell them from a wallet yet, so this rate is taken on them too.")
    rate = fields.Float(string="Fee %", digits=(5, 2), required=True,
                        help="What the bank or the wallet takes, as a share of what was paid through it.")
    date_from = fields.Date(string="From", required=True, default=fields.Date.context_today,
                            help="The first day this rate applies; it holds until the next rate of the same way "
                                 "starts.")
    note = fields.Char()

    _method_day_unique = models.Constraint('UNIQUE(method, date_from)', "One rate a way of paying starts on a day.")

    @api.constrains('rate')
    def _check_rate(self):
        for fee in self:
            if not 0 <= fee.rate < 100:
                raise ValidationError(self.env._("A fee is a share of what was paid: from 0 up to 100%."))

    @api.model
    def _spans(self):
        """{method: [(date_from, rate)]}, the oldest first."""
        spans = {}
        for fee in self.sudo().search([], order='method, date_from'):
            spans.setdefault(fee.method, []).append((fee.date_from, fee.rate))
        return spans

    @api.model
    def _rate_on(self, spans, method, day):
        """The rate of `method` on `day` in `_spans`, or None before its first."""
        found = spans.get(method) or []
        at = bisect_right([start for start, _rate in found], day)
        return found[at - 1][1] if at else None

    @api.model
    def _fingerprint(self):
        """For the pages' cache key: another rate is another page."""
        return [[method, [[start.isoformat(), rate] for start, rate in found]]
                for method, found in sorted(self._spans().items())]
