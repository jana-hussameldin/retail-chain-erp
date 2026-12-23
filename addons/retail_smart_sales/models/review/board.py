"""The review board: every alert of the control pages and the reorder page is a
card that moves Needs review -> Reviewed -> Closed, with who moved it, when, and a note.

THE ONLY RECORD HERE OF WHAT PEOPLE DID
Everything else in this module reads the True5 mirror and keeps nothing. A card is the one thing
written: the alert as the pages raised it, and the decision taken on it. The figures on a card come
from the pages themselves (`_page_returns`, `_page_discounts`, `_page_odd`, `_page_loss` and
`_runs_out_rows`), never from SQL of its own, so a card says what its page says.

WHICH DAYS RAISE A CARD
The control pages are read over the last complete week (`_period` 'week'), so one quiet day does not
drop an alert and a day still being sold never raises one. Reorder reads what its page reads: the
speed of the last SPEED_DAYS complete days against the newest stock.

ONE CARD PER ALERT, AND A CLOSED ONE STAYS CLOSED
An alert is its kind and its key, True5's own ids (the cashier, the item in its branch, the check in
its branch). While its card is not closed, every sync refreshes the figures on it and nothing else:
the sync never moves a card, and only a person does. A closed card is the decision on what it showed.
The same alert raised again is a new card only when it is a new occurrence: it had stopped being
raised since (`still_open` false) and came back, or the days that raise it now all come after the day
it was closed, so the closer never saw any of them. Until then the closed card only says it is still
raised. A sync that cannot read a kind (a page past the statement timeout) leaves that kind's cards
alone, and none runs while the agent is still writing the mirror: a half-written backup would read as
alerts gone, and they would come back as new cards.

SAID AT ONCE
The kinds in WATCHED are also told to every administrator by OdooBot, one chat message a kind
listing what is new, each thing once a day: what was said is kept in that kind's TOLD_PARAM, so no
later sync says it again. All of them read the last complete day ('complete'), never a day still
being sold:
  returns_rate a branch's returns above its own normal (`_returns_vs_normal`); key branch:day
  reorder the reorder cards; only an item already out and still asked for, worth
                  OUT_MIN_A_DAY of sales a day or more, is said, under its card's own key
  discount_spike a cashier's own discounts far above the cashier's normal (`_discounts_vs_normal`);
                  key cashier:day
  sales_drop a branch's net sales far under its normal (`_net_vs_normal`); key branch:day. A
                  branch the backup has no figures for that day is not in it: a missing backup is
                  not a drop
The normal of each is the same day of the week in the weeks before. The daily sync files them with
the rest, and a cron every 30 minutes files these kinds alone, once per complete day each, so a
backup brought in at any hour is said within the half hour of it being whole.
"""
import logging
from datetime import timedelta

import psycopg2
from markupsafe import Markup

from odoo import SUPERUSER_ID, api, fields, models
from odoo.exceptions import UserError

from ..core.sections import _comma, _drill, _fmt_money, _fmt_pct
from ..core.sql import FRESH, RETURN, SPEED_DAYS
from ..features.watch import OUT_MIN_A_DAY, TELL_TOP

_logger = logging.getLogger(__name__)

# A sync opens cards for at most this many alerts of each kind, the most money at stake first. A
# card already on the board is refreshed whatever its rank.
REVIEW_TOP = 30
# The Smart Sales page each kind of card comes from, and opens again.
PAGE_OF = {'reorder': 'reorder', 'returns': 'returns', 'returns_rate': 'returns', 'discount': 'discounts',
           'discount_spike': 'discounts', 'odd': 'odd', 'loss': 'loss', 'sales_drop': 'owner'}
# The tab of that page a card opens on, where the page has tabs (core/model.py TABS).
TAB_OF = {'discount': 'cashiers', 'discount_spike': 'cashiers'}
STAMPS = ('reviewed_by', 'reviewed_on', 'closed_by', 'closed_on')
# The context key the sync writes under: the only writer of the stamps besides a move of the card.
SYNC = 'retail_review_sync'
# The kinds said at once to the administrators (see the docstring).
WATCHED = ('returns_rate', 'reorder', 'discount_spike', 'sales_drop')
# Per kind, 'day:what,what' -- what the administrators were told of on the one day the watch reads,
# each its key without the day (`_told_as`). A new day starts it again, and a kind whose day is
# already there is not read again by the half-hourly watch.
TOLD_PARAM = 'retail_smart_sales.%s_told'


def _store_of(drill):
    return (drill['params'].get('stores') or [None])[0]


def _told_as(alert):
    """What marks an alert said: its key without its day, so a branch is said once a day."""
    return alert['key'].removesuffix(f":{alert['day'].isoformat()}")


class RetailSalesReview(models.Model):
    _name = 'retail.sales.review'
    _inherit = ['mail.thread']
    _description = "Smart Sales alert to review"
    _order = 'still_open desc, amount desc, id desc'
    _rec_names_search = ['subject', 'branch']

    kind = fields.Selection([
        ('reorder', "Reorder"), ('returns', "Cashier returns"), ('returns_rate', "Branch returns above normal"),
        ('discount', "Cashier's own discount"), ('discount_spike', "Cashier's discounts above normal"),
        ('sales_drop', "Branch sales far under normal"), ('odd', "Odd value"), ('loss', "Cash short at closing"),
    ], required=True, readonly=True)
    key = fields.Char(required=True, readonly=True,
                      help="What the alert is about, in True5's ids: one card at a time per kind and key.")
    name = fields.Char(string="Alert", compute='_compute_name')
    window = fields.Char(string="Raised by", compute='_compute_name')
    subject = fields.Char(string="About", readonly=True, help="The cashier, the item or the check.")
    branch = fields.Char(readonly=True)
    amount = fields.Float(string="At stake", digits=(16, 0), readonly=True,
                          help="Returns, discounts given, odd lines' value, cash short, or the sales a "
                               "day of an item running out, in EGP.")
    facts = fields.Json(readonly=True)
    drill = fields.Json(readonly=True)
    first_seen = fields.Date(readonly=True, help="The last complete day of the first sync that raised it.")
    last_seen = fields.Date(readonly=True, help="The last complete day of the latest sync that raised it.")
    still_open = fields.Boolean(string="Still raised", default=True, readonly=True,
                                help="The latest sync still raises it.")
    state = fields.Selection([('todo', "Needs review"), ('reviewed', "Reviewed"), ('closed', "Closed")],
                             default='todo', required=True, group_expand=True, tracking=True)
    reviewed_by = fields.Many2one('res.users', readonly=True, tracking=True)
    reviewed_on = fields.Datetime(readonly=True)
    closed_by = fields.Many2one('res.users', readonly=True, tracking=True)
    closed_on = fields.Datetime(readonly=True)
    note = fields.Text(tracking=True)

    # A closed card is history; any other is the alert's one card on the board.
    _live_unique = models.UniqueIndex("(kind, key) WHERE state != 'closed'",
                                      "This alert already has a card on the board.")

    @api.depends('kind', 'subject', 'branch', 'amount', 'facts')
    def _compute_name(self):
        _ = self.env._
        checks = {c['kind']: c['label'] for c in self.env['retail.smart.sales']._odd_checks()}
        for card in self:
            facts = card.facts or {}
            value = _fmt_money(card.amount)
            if card.kind in ('returns_rate', 'discount_spike', 'sales_drop'):
                text = self._watch_text(card.kind, card.subject, card.branch, card.amount, facts)
            elif card.kind == 'returns' and facts.get('share') is None:
                text = _("The account %(name)s returned %(value)s EGP in %(branches)s without selling anything.",
                         name=card.subject, value=value, branches=card.branch)
            elif card.kind == 'returns':
                text = _("The account %(name)s returned %(value)s EGP (%(share)s of its own sales) in %(branches)s.",
                         name=card.subject, value=value, share=_fmt_pct(facts['share']), branches=card.branch)
            elif card.kind == 'discount':
                text = _("%(cashier)s gave %(value)s EGP in their own discounts under the price of the day, "
                         "%(share)s of the cashiers' discounts.", cashier=card.subject, value=value,
                         share=_fmt_pct(facts.get('share')))
            elif card.kind == 'odd':
                text = _("%(count)s sale lines: %(check)s.", count=facts.get('lines'),
                         check=checks.get(facts.get('check'), card.subject))
            elif card.kind == 'loss':
                text = _("Counted tills came out %(value)s EGP short.", value=value)
            elif card.kind == 'reorder' and facts.get('out'):
                text = _("%(item)s is out and still asked for: it sold about %(value)s EGP a day: order it so the sales go on.",
                         item=card.subject, value=value)
            elif card.kind == 'reorder':
                text = _("%(item)s runs out: %(balance)s left, %(days)s days at %(per_day)s a day.",
                         item=card.subject, balance=facts.get('balance'), days=facts.get('days_left'),
                         per_day=facts.get('per_day'))
            else:
                text = card.subject or ''
            card.name = text
            card.window = (_("From %(start)s to %(end)s", start=facts['start'], end=facts['end'])
                           if facts.get('start') else False)

    @api.model
    def _watch_text(self, kind, subject, branch, amount, facts):
        """The sentence of an alert said at once: on its card and in the chat line."""
        _ = self.env._
        if kind == 'returns_rate':
            return _("%(branch)s returned %(rate)s of its sales on %(day)s, against its normal %(normal)s.",
                     branch=branch, rate=_fmt_pct(facts.get('rate')), day=facts.get('end'),
                     normal=_fmt_pct(facts.get('normal')))
        if kind == 'discount_spike':
            return _("%(cashier)s gave %(value)s EGP under the price of the day on their own in %(branches)s "
                     "on %(day)s, against their normal %(normal)s EGP for that day of the week.",
                     cashier=subject, value=_fmt_money(amount), branches=branch, day=facts.get('end'),
                     normal=_fmt_money(facts.get('normal')))
        if kind == 'sales_drop':
            return _("%(branch)s sold %(net)s EGP on %(day)s, %(share)s of its normal %(normal)s EGP for that "
                     "day of the week.", branch=branch, net=_fmt_money(facts.get('net')), day=facts.get('end'),
                     share=_fmt_pct(facts.get('share')), normal=_fmt_money(facts.get('normal')))
        return _("%(item)s is out in %(branch)s and still asked for: it sold about %(value)s EGP a day: order it so the sales go on.",
                 item=subject, branch=branch, value=_fmt_money(amount))

    @api.depends('name')
    def _compute_display_name(self):
        for card in self:
            card.display_name = card.name

    # ------------------------------------------------------------------ moving a card

    def _stamps(self, state):
        """Who moved the card and when, for a move to `state`. Straight to closed counts as reviewed
        by the one who closed it; back to Needs review clears both (the chatter keeps who they were)."""
        if state == self.state:
            return {}
        if state == 'todo':
            return dict.fromkeys(STAMPS, False)
        now = fields.Datetime.now()
        stamps = {'closed_by': False, 'closed_on': False}
        if not self.reviewed_by:
            stamps.update(reviewed_by=self.env.uid, reviewed_on=now)
        if state == 'closed':
            stamps.update(closed_by=self.env.uid, closed_on=now)
        return stamps

    def _refuse_stamps(self, vals):
        _ = self.env._
        if not self.env.context.get(SYNC) and set(vals) & set(STAMPS):
            raise UserError(_("Who reviewed or closed an alert, and when, is written by the board: move the "
                              "card instead."))

    @api.model_create_multi
    def create(self, vals_list):
        for vals in vals_list:
            self._refuse_stamps(vals)
            if vals.get('state', 'todo') != 'todo':
                vals.update(self.browse()._stamps(vals['state']))
        return super().create(vals_list)

    def write(self, vals):
        self._refuse_stamps(vals)
        if 'state' not in vals:
            return super().write(vals)
        # One write a card: each was in its own state, so each gets its own stamps.
        for card in self:
            super(RetailSalesReview, card).write({**vals, **card._stamps(vals['state'])})
        return True

    def action_mark_reviewed(self):
        self.filtered(lambda c: c.state == 'todo').state = 'reviewed'

    def action_close(self):
        self.filtered(lambda c: c.state != 'closed').state = 'closed'

    def action_reopen(self):
        self.filtered(lambda c: c.state == 'closed').state = 'todo'

    def action_open_rows(self):
        """The card's page on the days that raised it, with the rows behind its figure open."""
        self.ensure_one()
        self.env['retail.smart.sales']._check_smart_sales_access()
        facts = self.facts or {}
        return {
            'type': 'ir.actions.client', 'tag': 'retail_smart_sales', 'name': self.name,
            'params': {'page': PAGE_OF[self.kind], 'tab': TAB_OF.get(self.kind), 'drill': self.drill,
                       'filters': {'period': 'custom', 'date_from': facts.get('start'),
                                   'date_to': facts.get('end')} if facts.get('start') else None},
        }

    # ------------------------------------------------------------------ filling the board

    # Not @api.model: the kanban's header button sends the ticked cards (none) as the records, and
    # Odoo 19 refuses them to a model method.
    def action_refresh_reviews(self):
        _ = self.env._
        # Before the mirror is opened, as every Smart Sales entry point.
        self.env['retail.smart.sales']._check_smart_sales_access()
        counts = self.browse()._retail_sync_reviews()
        if counts is None:
            kind, message = 'warning', _("The agent is still writing the latest backup: refresh when it is done.")
        else:
            kind, message = 'success', _("%(opened)s new cards, %(refreshed)s refreshed, %(gone)s no longer raised.",
                                         **counts)
        return {
            'type': 'ir.actions.client', 'tag': 'display_notification',
            'params': {'type': kind, 'message': message, 'next': {'type': 'ir.actions.client', 'tag': 'soft_reload'}},
        }

    @api.model
    def _cron_retail_sync_reviews(self):
        """Daily. In the owner's language, which names a check or a store not linked yet on a card."""
        if not self.env['retail.smart.sales']._dsn():
            return
        admin = self.env.ref('base.user_admin', raise_if_not_found=False)
        board = self.with_context(lang=admin.lang) if admin and admin.lang else self
        try:
            board._retail_sync_reviews()
        except UserError as error:
            _logger.warning("retail: the review board was not refreshed: %s", error.args[0])

    @api.model
    def _cron_retail_watch(self):
        """Every 30 minutes: the WATCHED kinds on the last complete day, filed and said to the
        administrators once. A kind already read for that day is not read again: a complete day does
        not change, and the cashiers' normal alone reads nine days of lines. Waits while the agent
        writes, as the daily sync does."""
        Sales = self.env['retail.smart.sales']
        if not Sales._dsn():
            return
        admin = self.env.ref('base.user_admin', raise_if_not_found=False)
        board = self.with_context(lang=admin.lang) if admin and admin.lang else self
        Params = self.env['ir.config_parameter'].sudo()
        try:
            day = Sales._complete_through()
            kinds = tuple(kind for kind in WATCHED if not day
                          or (Params.get_param(TOLD_PARAM % kind) or '').partition(':')[0] != day.isoformat())
            if kinds:
                board._retail_sync_reviews(kinds=kinds)
        except UserError as error:
            _logger.warning("retail: the alerts said at once were not watched: %s", error.args[0])

    @api.model
    def _cron_retail_watch_returns_rate(self):
        # The cron's code when it watched the returns rate alone; its record is noupdate.
        return self._cron_retail_watch()

    @api.model
    def _retail_sync_reviews(self, kinds=None):
        """Reads the alerts of `kinds` (every kind by default) from the newest backup and files them
        on the board, then tells the administrators of a branch's returns above its normal. Returns
        the counts {'opened', 'refreshed', 'gone'}, or None while the agent is still writing the
        mirror."""
        Sales = self.env['retail.smart.sales']
        with Sales._cursor() as cur:
            cur.execute(FRESH + "SELECT status FROM sync_run ORDER BY run_id DESC LIMIT 1")  # nosec B608 # SQL constants only; values are %(name)s params
            run = cur.fetchone()
            if run and run[0] == 'running':
                return None
            alerts, read = self._retail_review_alerts(cur, kinds)
            complete = Sales._last_days(cur)[1]
        counts = self._retail_file_reviews(alerts, read)
        for kind in WATCHED:
            if kind in read:
                self._retail_tell(kind, [a for a in alerts if a['kind'] == kind], complete)
        return counts

    @api.model
    def _retail_review_alerts(self, cur, kinds=None):
        """(every alert the pages raise, the kinds that were read). Each kind is read inside its own
        savepoint, as the advisor reads its pages: one past the statement timeout loses only itself."""
        Sales = self.env['retail.smart.sales']
        p = Sales._period(cur, {'period': 'week'})
        names = Sales._store_names(cur)
        collectors = {'returns': self._review_returns, 'discount': self._review_discounts,
                      'odd': self._review_odd, 'loss': self._review_loss, 'reorder': self._review_reorder,
                      'returns_rate': self._review_returns_rate, 'discount_spike': self._review_discount_spike,
                      'sales_drop': self._review_sales_drop}
        alerts, read = [], set()
        for kind, collect in collectors.items():
            if kinds is not None and kind not in kinds:
                continue
            cur.execute("SAVEPOINT review_kind")
            try:
                found = collect(cur, p, names)
            except psycopg2.errors.QueryCanceled:
                cur.execute("ROLLBACK TO SAVEPOINT review_kind")
                _logger.warning("retail: the review board could not read %s in time", kind)
                continue
            cur.execute("RELEASE SAVEPOINT review_kind")
            alerts += [{**alert, 'kind': kind} for alert in found]
            read.add(kind)
        return alerts, read

    @staticmethod
    def _alert(key, subject, branch, amount, drill, start, end, **facts):
        return {'key': key, 'subject': subject, 'branch': branch, 'amount': float(amount or 0), 'drill': drill,
                'start': start, 'day': end, 'facts': {**facts, 'start': start.isoformat(), 'end': end.isoformat()}}

    def _review_returns(self, cur, p, names):
        """The accounts the returns page marks red: above RETURNS_ALERT of their own sales, or
        returning without selling."""
        page = self.env['retail.smart.sales']._page_returns(cur, p, None, names)
        rows = next(s for s in page['sections'] if s['key'] == 'cashiers')['rows']
        return [self._alert(f"cashier:{r['drill']['params']['cashier_id']}", r['name'], r['branches'], r['returns'],
                            r['drill'], p['start'], p['end'], share=r['share'], sales=r['sales'], count=r['count'])
                for r in rows if r['tone'] == 'bad']

    def _review_returns_rate(self, cur, p, names):
        """The branches whose returns on the last complete day are above their own normal, as the
        returns page reads that day."""
        Sales = self.env['retail.smart.sales']
        day = p['complete']
        totals = Sales._store_totals(cur, day, day, None)
        rates = Sales._returns_vs_normal(cur, day, day, None, totals)[0]
        return [self._alert(f"{sto}:{day}", names.get(sto, str(sto)), names.get(sto, str(sto)), r['returns'],
                            _drill('invoices', doc_type=RETURN, stores=[sto], start=day, end=day),
                            day, day, sto_id=sto, rate=r['rate'], normal=r['normal'], gross=r['gross'])
                for sto, r in rates.items() if r['above']]

    def _review_discount_spike(self, cur, p, names):
        """The cashiers whose own discounts on the last complete day are far above their normal."""
        Sales = self.env['retail.smart.sales']
        day = p['complete']
        cashiers = Sales._cashier_names(cur)
        sep = _comma(self.env)
        return [self._alert(f"{cid}:{day}", cashiers.get(cid, str(cid)),
                            sep.join(names.get(s, str(s)) for s in r['stores']), r['lost'],
                            _drill('offer_lines', offer=False, cashier_id=cid, stores=None, start=day, end=day),
                            day, day, cashier_id=cid, normal=r['normal'])
                for cid, r in Sales._discounts_vs_normal(cur, day).items() if r['above']]

    def _review_sales_drop(self, cur, p, names):
        """The branches whose net sales on the last complete day fell far under their normal. The
        money at stake is what the day fell short of it."""
        day = p['complete']
        return [self._alert(f"{sto}:{day}", names.get(sto, str(sto)), names.get(sto, str(sto)),
                            r['normal'] - r['net'], _drill('branch_days', sto_id=sto, start=day, end=day),
                            day, day, sto_id=sto, net=r['net'], normal=r['normal'], share=r['share'])
                for sto, r in self.env['retail.smart.sales']._net_vs_normal(cur, day).items() if r['dropped']]

    @staticmethod
    def _tellable(kind, alert):
        """Reorder cards are said only for an item already out and worth saying (OUT_MIN_A_DAY)."""
        return kind != 'reorder' or (alert['facts'].get('out') and alert['amount'] >= OUT_MIN_A_DAY)

    @api.model
    def _retail_alert_recipients(self):
        return self.env.ref('base.group_system').sudo().all_user_ids.filtered(
            lambda user: user.active and not user.share and user.id != SUPERUSER_ID)

    @api.model
    def _retail_tell(self, kind, alerts, day):
        """One chat message from OdooBot to every administrator listing the alerts of `kind` on `day`
        not said before (TOLD_PARAM), at most TELL_TOP of them, the most money first. Everything new
        is marked said once the message went, whoever failed: one administrator's broken chat must not
        have the others told again every half hour. The day is marked read even with nothing to say,
        so the half-hourly watch does not read it again."""
        if not day:
            return
        Params = self.env['ir.config_parameter'].sudo()
        day = day.isoformat()
        on, _sep, ids = (Params.get_param(TOLD_PARAM % kind) or '').partition(':')
        told = {key for key in ids.split(',') if key} if on == day else set()
        fresh = sorted((a for a in alerts if a['day'].isoformat() == day and self._tellable(kind, a)
                        and _told_as(a) not in told), key=lambda a: (-a['amount'], a['key']))
        if fresh:
            self._retail_post_alerts(kind, fresh)
        told |= {_told_as(a) for a in fresh}
        Params.set_param(TOLD_PARAM % kind, f"{day}:{','.join(sorted(told))}")

    @api.model
    def _retail_post_alerts(self, kind, fresh):
        Channel = self.env['discuss.channel'].with_user(SUPERUSER_ID)
        action = self.env.ref('retail_smart_sales.action_retail_sales_review', raise_if_not_found=False)
        bot = self.env.ref('base.partner_root').id
        shown, rest = fresh[:TELL_TOP], len(fresh) - TELL_TOP
        for user in self._retail_alert_recipients():
            try:
                with self.env.cr.savepoint():
                    me = self.with_context(lang=user.lang or 'ar_001')
                    _ = me.env._
                    body = Markup('').join(
                        Markup('<p>%s</p>') % me._watch_text(kind, a['subject'], a['branch'], a['amount'], a['facts'])
                        for a in shown)
                    if rest > 0:
                        body += Markup('<p>%s</p>') % _("And %(count)s more on the review board.", count=rest)
                    if action:
                        body += Markup('<p><a href="/odoo/action-%s">%s</a></p>') % (
                            action.id, _("Open the review board"))
                    chat = Channel._get_or_create_chat([user.partner_id.id], pin=False)
                    chat.message_post(body=body, author_id=bot, message_type='comment',
                                      subtype_xmlid='mail.mt_comment')
            except Exception:  # noqa: BLE001 -- one administrator's failure must not stop the others
                _logger.exception("retail: the %s alert failed for user %s", kind, user.id)

    def _review_discounts(self, cur, p, names):
        """The cashiers who gave anything up under the price of the day on their own, offers left out
        (owner, D2)."""
        page = self.env['retail.smart.sales']._page_discounts(cur, p, None, names)
        rows = next(s for s in page['sections'] if s['key'] == 'cashiers')['rows']
        return [self._alert(f"cashier:{r['drill']['params']['cashier_id']}", r['name'], r['branches'], r['lost'],
                            r['drill'], p['start'], p['end'], share=r['share'], lines=r['below'])
                for r in rows if r['lost']]

    def _review_odd(self, cur, p, names):
        """Every check that found lines in a branch. The money is the value the page shows."""
        page = self.env['retail.smart.sales']._page_odd(cur, p, None, names)
        rows = next(s for s in page['sections'] if s['key'] == 'odd')['rows']
        return [self._alert(f"{r['drill']['params']['kind']}:{_store_of(r['drill'])}", r['check'], r['name'],
                            abs(r['value'] or 0), r['drill'], p['start'], p['end'],
                            check=r['drill']['params']['kind'], lines=r['lines'])
                for r in rows]

    def _review_loss(self, cur, p, names):
        """The branches whose counted tills came out short. A shift closed on the system's own figure
        was never counted (the loss page), so it raises nothing here."""
        page = self.env['retail.smart.sales']._page_loss(cur, p, None, names)
        rows = next(s for s in page['sections'] if s['key'] == 'cash')['rows']
        return [self._alert(f"cash_short:{_store_of(r['drill'])}", r['name'], r['name'], r['short'],
                            r['drills']['short'], p['start'], p['end'], counted=r['counted'], closed=r['closed'])
                for r in rows if r['short']]

    def _review_reorder(self, cur, p, names):
        """What the reorder page lists: out and still asked for, or gone within RUNS_OUT_WITHIN days.
        Raised by the speed window, so that is the occurrence's window too."""
        rows = self.env['retail.smart.sales']._runs_out_rows(cur, p, None, names)
        start = p['complete'] - timedelta(days=SPEED_DAYS - 1)
        return [self._alert(f"{_store_of(r['drill'])}:{r['item_id']}", r['item'], r['name'], r['value_a_day'],
                            r['drill'], start, p['complete'], out=r['tone'] == 'bad', days_left=r['days_left'],
                            per_day=r['per_day'], balance=r['balance'], dept=r['dept'])
                for r in rows]

    @api.model
    def _retail_file_reviews(self, alerts, read):
        """Files `alerts` (of the kinds in `read`) on the board, by the rules in the module's
        docstring. Never moves a card, and never touches a closed card's decision."""
        Cards = self.sudo().with_context(**{SYNC: True}, mail_create_nolog=True, mail_notrack=True)
        raised = {(a['kind'], a['key']): a for a in alerts}
        top = set()
        for kind in read:
            ranked = sorted((a for a in alerts if a['kind'] == kind), key=lambda a: (-a['amount'], a['key']))
            top |= {(kind, a['key']) for a in ranked[:REVIEW_TOP]}
        found = Cards.search([('kind', 'in', list(read)), '|', '|', ('state', '!=', 'closed'),
                              ('still_open', '=', True), ('key', 'in', list({key for _kind, key in raised}))],
                             order='id')
        latest = {}
        for card in found:
            latest[(card.kind, card.key)] = card
        counts = {'opened': 0, 'refreshed': 0, 'gone': 0}
        for card in found.filtered('still_open'):
            if (card.kind, card.key) not in raised:
                card.still_open = False
                counts['gone'] += 1
            elif latest[(card.kind, card.key)] != card:
                # An older card of an alert that has a newer one: the newer one carries it now.
                card.still_open = False
        new = []
        for ident, alert in raised.items():
            card = latest.get(ident)
            seen = {'last_seen': alert['day'], 'still_open': True}
            if card and card.state != 'closed':
                card.write({**seen, 'subject': alert['subject'], 'branch': alert['branch'],
                            'amount': alert['amount'], 'facts': alert['facts'], 'drill': alert['drill']})
                counts['refreshed'] += 1
            elif card and card.still_open and alert['start'] <= (card.closed_on or fields.Datetime.now()).date():
                card.write(seen)
            elif ident in top:
                if card:
                    card.still_open = False
                new.append({'kind': ident[0], 'key': ident[1], 'subject': alert['subject'], 'branch': alert['branch'],
                            'amount': alert['amount'], 'facts': alert['facts'], 'drill': alert['drill'],
                            'first_seen': alert['day'], **seen})
        Cards.create(new)
        counts['opened'] = len(new)
        return counts
