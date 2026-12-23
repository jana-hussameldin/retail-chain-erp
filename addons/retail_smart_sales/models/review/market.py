"""Competitor products linked to ours by name, waiting for the administrator.

The comparison with competitors' prices (features/market.py) sets each of our items against the
competitor product that is the same thing. A barcode says so for certain and counts at once, without
coming here. A name and pack size only suggest it (core/market.py), and a wrong link would print a
false «we are dearer» on the owner's screen: so a suggestion counts only once the administrator
approved it here, and a rejected one never does -- the same as a product family matched by name.
Save one with every word in common on top of the one-click checks: a 100% match, approved at once
by the refresh.

ONE ROW PER SUGGESTION, KEPT UNDER ITS KEYS
A row is the competitor, its product key (what stays the same for that product from day to day) and
our item and unit. Refreshing rewrites what the row shows -- names, prices, sales -- and never its
decision; a suggestion no longer made keeps its row and its decision, marked `still_found` false.
One competitor product is approved against one of our items at most.
"""
import logging
from datetime import timedelta

from odoo import api, fields, models
from odoo.exceptions import UserError

from ..core.market import (CONFIDENT, MIN_SIMILARITY, other_brand, other_variant, pack_size, same_pack, similarity,
                           suggest, their_size, variant_numbers, words)

_logger = logging.getLogger(__name__)

# Our items that sold in this many days are the ones suggested: the comparison is sorted by our
# sales, and an item nobody buys is not worth the administrator's time.
SALES_DAYS = 30
# The links search: this many of our items, each in this many of its priced units.
SEARCH_ITEMS = 5
# The links tab of the competitor page, this many at a time.
REVIEW_PAGE = 40
# A gap this wide (as a share of their price) is unlikely between one product's two prices.
WIDE_GAP = 0.4
# Every word of the two names in common: with the one-click checks, a 100% match.
SURE = 1.0
# The newest collector run (market_run.run_id) the list was last refreshed from: the hourly cron
# does nothing until a newer one has finished.
LINKS_SYNCED_RUN = 'retail_smart_sales.links_synced_run'


class RetailSalesMarketLink(models.Model):
    _name = 'retail.sales.market.link'
    _inherit = ['mail.thread', 'retail.sales.decision']
    _description = "Smart Sales competitor product linked to ours by name"
    _order = 'state_rank, still_found desc, sales desc, competitor_name, score desc, id desc'
    _rec_name = 'their_name'
    _rec_names_search = ['their_name', 'our_name']

    competitor = fields.Char(string="Competitor code", required=True, readonly=True, help="The competitor's code in the price collector.")
    competitor_name = fields.Char(string="Competitor", readonly=True)
    product_key = fields.Char(required=True, readonly=True,
                              help="What stays the same for the competitor's product from one day to the next: "
                                   "its own id on its site, or the name and size as a sheet typed them.")
    their_name = fields.Char(string="Their product", readonly=True)
    their_size = fields.Char(string="Their size", readonly=True)
    their_price = fields.Float(string="Their price", digits=(16, 2), readonly=True)
    their_date = fields.Date(string="Seen on", readonly=True)
    item_id = fields.Integer(string="True5 item", required=True, readonly=True)
    unit_id = fields.Integer(string="True5 unit", required=True, readonly=True)
    our_name = fields.Char(string="Our item", readonly=True)
    unit_name = fields.Char(string="Unit", readonly=True)
    our_price = fields.Float(string="Our price", digits=(16, 2), readonly=True,
                             help="The chain's shelf price today, VAT in, as a customer pays it.")
    size = fields.Char(string="Same size", readonly=True, help="The pack size both names state.")
    score = fields.Float(string="Words in common", digits=(3, 2), readonly=True,
                         help="The share of the two names' words they have in common, from 0 to 1.")
    common_words = fields.Char(readonly=True)
    sales = fields.Float(string="Our sales in the last 30 days", digits=(16, 0), readonly=True,
                         help="Net sales of our item in this unit, every branch, in EGP.")
    still_found = fields.Boolean(string="Still suggested", default=True, readonly=True,
                                 help="The latest refresh still suggests this link.")
    last_seen = fields.Date(readonly=True, help="The newest sales day of the latest refresh that suggested it.")
    gap_pct = fields.Float(string="Gap", digits=(16, 3), compute='_compute_gap', store=True,
                           help="Our price less theirs, as a share of theirs: +5% is we are 5% dearer.")
    closed_by_id = fields.Many2one('retail.sales.market.link', string="Closed by", readonly=True,
                                   ondelete='set null', index='btree_not_null',
                                   help="The link of the same competitor product approved before it: undone, this "
                                        "suggestion waits again.")

    _link_unique = models.Constraint("UNIQUE (competitor, product_key, item_id, unit_id)",
                                     "This link is already on the list.")
    _one_approved = models.UniqueIndex("(competitor, product_key) WHERE state = 'approved'",
                                       "This competitor product is already linked to another of our items.")

    # ------------------------------------------------------------------ deciding

    @api.model
    def _approved_links(self):
        """{(competitor, product key, item, unit)} that count. Sudo: the page reads it for whoever opens it."""
        return {(r.competitor, r.product_key, r.item_id, r.unit_id)
                for r in self.sudo().search([('state', '=', 'approved')])}

    @api.depends('our_price', 'their_price')
    def _compute_gap(self):
        for link in self:
            link.gap_pct = (round((link.our_price - link.their_price) / link.their_price, 3)
                            if link.our_price and link.their_price else 0.0)

    @api.model
    def _barcode_count(self, prices):
        """How many of these prices carry one of our barcodes: compared at once, never on this list."""
        Sales = self.env['retail.smart.sales']
        keys = {(p.competitor_id.code, p.product_key) for p in prices if p.barcode}
        if not keys or not Sales._dsn():
            return 0
        with Sales._cursor() as cur:
            return len(keys & set(Sales._market_barcode_links(cur)))

    def action_approve(self):
        _ = self.env._
        self._check_admin()
        todo = self.filtered(lambda r: r.state != 'approved')
        keys = [(r.competitor, r.product_key) for r in todo]
        if len(set(keys)) < len(keys):
            raise UserError(_("Approve one of our items for a competitor product, not two."))
        taken = self.sudo().search([('state', '=', 'approved'), ('id', 'not in', todo.ids)]).filtered(
            lambda r: (r.competitor, r.product_key) in set(keys))
        if taken:
            raise UserError(_("%(product)s of %(competitor)s is already linked to %(item)s: reject that link first.",
                              product=taken[0].their_name, competitor=taken[0].competitor_name,
                              item=taken[0].our_name))
        super().action_approve()
        self._close_rivals(keys)

    def _close_rivals(self, keys=None):
        """The other suggestions of a competitor product now linked, the same item in another unit or
        another item: closed, so the list never offers them again. Every approved product when
        `keys` is None. Closed by OdooBot and under the link that closed them (`closed_by_id`): the
        link undone, they wait again."""
        if keys is None:
            keys = {(r.competitor, r.product_key) for r in self.sudo().search([('state', '=', 'approved')])}
        keys = set(keys)
        if not keys:
            return 0
        competitors, products = list({c for c, _k in keys}), list({k for _c, k in keys})
        approved = {(r.competitor, r.product_key): r for r in self.sudo().search([
            ('state', '=', 'approved'), ('competitor', 'in', competitors), ('product_key', 'in', products)])}
        rivals = self.sudo().search([('state', '=', 'pending'), ('competitor', 'in', competitors),
                                     ('product_key', 'in', products)]).filtered(
            lambda r: (r.competitor, r.product_key) in keys and (r.competitor, r.product_key) in approved)
        bot = self.env.ref('base.user_root')
        for link in rivals:
            link.with_user(bot).with_context(mail_notrack=True).write(
                {'state': 'rejected', 'closed_by_id': approved[link.competitor, link.product_key].id})
        return len(rivals)

    def write(self, vals):
        """A link leaving «approved» opens again the suggestions it closed (`_close_rivals`)."""
        undone = self.filtered(lambda r: r.state == 'approved') if vals.get('state', 'approved') != 'approved' \
            else self.browse()
        result = super().write(vals)
        if undone:
            closed = self.sudo().search([('closed_by_id', 'in', undone.ids), ('state', '=', 'rejected')])
            closed.with_context(mail_notrack=True).write({'state': 'pending', 'closed_by_id': False})
        return result

    def _taken_domain(self):
        """Pending rows whose competitor product is linked already: never shown or counted."""
        approved = {(a.competitor, a.product_key) for a in self.sudo().search([('state', '=', 'approved')])}
        return [r.id for r in self.sudo().search([('state', '=', 'pending')])
                if (r.competitor, r.product_key) in approved]

    @api.model
    def _review_cards(self):
        """The prices kept, those compared at once by barcode, and the links waiting and approved."""
        _ = self.env._
        Sales = self.env['retail.smart.sales']
        offers, linked = {}, 0
        if Sales._dsn():
            try:
                with Sales._cursor() as cur:
                    offers = Sales._market_offers(cur)
                    linked = len(Sales._market_barcode_links(cur, offers))
            except UserError as error:
                _logger.warning("retail: competitor figures not read for the links list: %s", error.args[0])
        competitors = len({c for c, _k in offers})
        newest = max((o['day'] for o in offers.values()), default=None)
        waiting = self.search_count([('state', '=', 'pending')])
        approved = self.search_count([('state', '=', 'approved')])
        return [
            {'label': _("Competitor prices"), 'value': len(offers), 'tone': 'main',
             'sub': _("from %(count)s competitors, the newest of %(day)s", count=competitors, day=newest)
             if newest else _("drop a price file to begin")},
            {'label': _("Linked by barcode"), 'value': linked, 'tone': 'good',
             'sub': _("compared at once, without approval")},
            {'label': _("Suggestions waiting"), 'value': waiting, 'tone': 'warn' if waiting else None,
             'sub': _("the same size and words in common")},
            {'label': _("Approved"), 'value': approved, 'tone': None,
             'sub': _("on «Prices against competitors»")},
        ]

    def action_upload(self):
        return self.env['retail.sales.market.price'].action_upload()

    # ------------------------------------------------------------------ on the competitor page

    def _confident(self):
        """Close enough, of one brand and one variant, and priced like one product: approved with the rest
        at one click. A wide gap is a carton against a piece or two products."""
        return (self.score >= CONFIDENT and not other_brand(self.our_name, self.their_name)
                and not other_variant(self.our_name, self.their_name) and abs(self.gap_pct) < WIDE_GAP)

    @api.model
    def _confident_count(self):
        taken = set(self._taken_domain())
        return len(self.sudo().search([('state', '=', 'pending'), ('score', '>=', CONFIDENT)]).filtered(
            lambda r: r.id not in taken and r._confident()))

    @api.model
    def review_rows(self, state='pending', term='', offset=0):
        """The links as the competitor page's tab shows them: ours against theirs,
        what says they are one product -- the size, the words in common, one brand -- and the decision.
        The ones close enough to approve at one click first, then the most sold."""
        _ = self.env._
        self._check_admin()
        domain = [('state', '=', state)] if state in ('pending', 'approved', 'rejected') else []
        if term and term.strip():
            domain += ['|', ('our_name', 'ilike', term.strip()), ('their_name', 'ilike', term.strip())]
        taken = self._taken_domain()
        rows = self.search(domain + ([('id', 'not in', taken)] if taken else []))
        ordered = sorted(rows, key=lambda r: (not r._confident(), other_brand(r.our_name, r.their_name),
                                              -(r.sales or 0), r.competitor_name or '', r.id))
        out = []
        for link in ordered[offset:offset + REVIEW_PAGE]:
            brands = other_brand(link.our_name, link.their_name)
            variants = other_variant(link.our_name, link.their_name)
            out.append({
                'id': link.id, 'state': link.state, 'competitor': link.competitor_name or link.competitor,
                'our_name': link.our_name, 'unit': link.unit_name, 'our_price': link.our_price,
                'their_name': ' '.join(filter(None, [link.their_name, link.their_size])), 'their_price': link.their_price,
                'their_date': link.their_date and link.their_date.isoformat(), 'size': link.size,
                'score': link.score, 'gap_pct': round(link.gap_pct * 100, 1), 'sales': link.sales,
                'confident': link._confident(), 'other_brand': brands,
                'zaki': (_("I would not link these: «%(ours)s» and «%(theirs)s» are two brands, and the page would "
                           "show a gap of %(pct)s%% that is not there.", ours=link.our_name, theirs=link.their_name,
                           pct=round(abs(link.gap_pct) * 100)) if brands
                         else _("One brand, one size and most words in common: the same product, I think. Link it.")
                         if link._confident()
                         else _("The same size, but only %(pct)s%% of the words in common: check it is the same "
                                "product before you link it.", pct=round(link.score * 100))),
                'checks': [c for c in (
                    {'ok': True, 'text': _("The same size: %(size)s", size=link.size)} if link.size else None,
                    {'ok': link.score >= CONFIDENT, 'text': _("Words in common: %(pct)s%%", pct=round(link.score * 100))},
                    {'ok': False, 'text': _("Another brand")} if brands else None,
                    {'ok': False, 'text': _("Other numbers: %(ours)s against %(theirs)s",
                                            ours=' '.join(sorted(variant_numbers(link.our_name))) or '—',
                                            theirs=' '.join(sorted(variant_numbers(link.their_name))) or '—')}
                    if variants else None,
                    {'ok': False, 'text': _("A gap of %(pct)s%%: large for one product", pct=round(abs(link.gap_pct) * 100))}
                    if abs(link.gap_pct) >= WIDE_GAP else None,
                ) if c],
            })
        counts = {s: self.search_count([('state', '=', s)] + ([('id', 'not in', taken)] if s == 'pending' and taken
                                                              else []))
                  for s in ('pending', 'approved', 'rejected')}
        return {'rows': out, 'total': len(ordered), 'offset': offset, 'page': REVIEW_PAGE, 'counts': counts,
                'confident': self._confident_count()}

    @api.model
    def approve_confident(self):
        """: every waiting link close enough and of one brand, the closest one
        for a product of theirs offered against two of ours, none for a product already linked."""
        self._check_admin()
        picked = self._pick_confident(CONFIDENT)
        picked.action_approve()
        return len(picked)

    @api.model
    def _pick_confident(self, score):
        """The waiting links of at least `score` words in common that `_confident` would approve, the
        closest one for a product of theirs offered against two of ours, none for one already linked."""
        taken = {(r.competitor, r.product_key) for r in self.sudo().search([('state', '=', 'approved')])}
        picked, keys = self.browse(), set()
        for link in self.search([('state', '=', 'pending'), ('score', '>=', score)], order='score desc, sales desc, id'):
            key = (link.competitor, link.product_key)
            if link._confident() and key not in taken and key not in keys:
                keys.add(key)
                picked |= link
        return picked

    @api.model
    def _approve_sure_links(self):
        """A 100% match approved at once: every word in common,
        on top of what one click asks -- one size, one brand, one variant and a gap like one product's.
        Returns how many."""
        picked = self.sudo()._pick_confident(SURE)
        approved = picked._approve_sure(self.env._(
            "Approved at once: one size, one brand and every word of the two names in common."))
        picked._close_rivals({(r.competitor, r.product_key) for r in picked})
        return approved

    # ------------------------------------------------------------------ looking an item up

    @api.model
    def search_product(self, term):
        """One of our items looked up by name or barcode, against every competitor: what it is linked to, else the link waiting for a
        decision, else the competitor product whose name is closest -- of the same pack size when
        both names state one -- for the administrator to link or turn down.

        {'items': [{'item_id', 'unit_id', 'name', 'code', 'dept', 'unit', 'price',
                    'rivals': [{'competitor', 'name', 'state', ...}]}]}; `state` is 'linked'
        (by barcode or approved), 'pending' (a link row waiting), 'candidate' (no row yet) or 'none'."""
        self._check_admin()
        term = (term or '').strip()
        Sales = self.env['retail.smart.sales']
        if len(term) < 2 or not Sales._dsn():
            return {'items': []}
        with Sales._cursor() as cur:
            cur.execute(f"""
                SELECT i.item_id FROM item i
                WHERE i.name ILIKE %(like)s OR EXISTS (
                    SELECT 1 FROM item_code ic WHERE ic.item_id = i.item_id AND ic.code = %(term)s)
                ORDER BY (i.name ILIKE %(start)s) DESC, length(i.name), i.item_id LIMIT {SEARCH_ITEMS}""",  # nosec B608 # SQL constants only; values are %(name)s params
                        {'like': f'%{term}%', 'start': f'{term}%', 'term': term})
            ids = [item for item, in cur.fetchall()]
            if not ids:
                return {'items': []}
            offers = Sales._market_offers(cur)
            prices = Sales._shelf_prices_today(cur, ids)
            info = Sales._items_info(cur, ids)
            units = Sales._units(cur)
            links = Sales._market_links(cur, offers) if offers else []
        rivals = sorted({c: o['competitor'] for (c, _k), o in offers.items()}.items(), key=lambda kv: kv[1])
        rows = self.sudo().search([('item_id', 'in', ids)])
        out = []
        for item in ids:
            # The item's smallest pack, the one its name's size is: a carton unit is never set against
            # a competitor's single piece.
            priced = sorted((price, key[1]) for key, (price, _at) in prices.items()
                            if len(key) == 2 and key[0] == item and price is not None)
            for _price, unit in priced[:1]:
                name = info.get(item, {}).get('name', str(item))
                out.append({
                    'item_id': item, 'unit_id': unit, 'name': name, 'code': info.get(item, {}).get('code'),
                    'dept': info.get(item, {}).get('dept') or '', 'unit': units.get(unit, ''),
                    'price': float(prices[item, unit][0]),
                    'rivals': [self._rival_for(code, label, item, unit, name, offers, links, rows)
                               for code, label in rivals],
                })
        return {'items': out}

    def _rival_for(self, code, label, item, unit, name, offers, links, rows):
        """What one competitor has for our item and unit (`search_product`)."""
        def offer_of(key):
            o = offers[code, key]
            return {'key': key, 'their_name': ' '.join(filter(None, [o['name'], o['size']])),
                    'price': float(o['price']), 'day': o['day'].isoformat(), 'area': o['area'] or ''}
        for competitor, key, i, u, how in links:
            if (competitor, i, u) == (code, item, unit) and (code, key) in offers:
                row = rows.filtered(lambda r: (r.competitor, r.product_key, r.item_id, r.unit_id, r.state)
                                    == (code, key, item, unit, 'approved'))[:1]
                return {'competitor': code, 'name': label, 'state': 'linked', 'how': how,
                        'link_id': row.id or False, **offer_of(key)}
        waiting = rows.filtered(lambda r: (r.competitor, r.item_id, r.unit_id, r.state) == (code, item, unit, 'pending')
                                and (code, r.product_key) in offers).sorted(lambda r: -r.score)[:1]
        if waiting:
            return {'competitor': code, 'name': label, 'state': 'pending', 'link_id': waiting.id,
                    'score': waiting.score, **offer_of(waiting.product_key)}
        turned_down = {r.product_key for r in rows if (r.competitor, r.item_id, r.unit_id, r.state)
                       == (code, item, unit, 'rejected')}
        taken = {k for c, k, *_r in links if c == code}
        mine, size = words(name), pack_size(name)
        best = None
        for (competitor, key), o in offers.items():
            if competitor != code or key in turned_down or key in taken:
                continue
            theirs = their_size(o['name'], o['size'])
            if size and theirs and not same_pack(size, theirs):
                continue
            if other_brand(name, o['name']) or other_variant(name, o['name']):
                continue
            score = similarity(mine, words(o['name']))
            if score >= MIN_SIMILARITY and (best is None or score > best[0]):
                best = (score, key)
        if best:
            return {'competitor': code, 'name': label, 'state': 'candidate', 'score': best[0], **offer_of(best[1])}
        return {'competitor': code, 'name': label, 'state': 'none'}

    @api.model
    def link_offer(self, competitor, product_key, item_id, unit_id, approve=True):
        """«اربط» or «مش هو» on a competitor product the search found with no row yet: the row is
        written with the decision, as if it had been suggested and decided on the list."""
        _ = self.env._
        self._check_admin()
        Sales = self.env['retail.smart.sales']
        with Sales._cursor() as cur:
            offer = Sales._market_offers(cur).get((competitor, product_key))
            if offer is None:
                raise UserError(_("This competitor price is no longer there."))
            prices = Sales._shelf_prices_today(cur, {item_id})
            info = Sales._items_info(cur, {item_id})
            units = Sales._units(cur)
        row = self.sudo().search([('competitor', '=', competitor), ('product_key', '=', product_key),
                                  ('item_id', '=', item_id), ('unit_id', '=', unit_id)])
        if not row:
            ours = prices.get((item_id, unit_id))
            size = pack_size(info.get(item_id, {}).get('name'))
            row = self.sudo().with_context(mail_create_nolog=True).create({
                'competitor': competitor, 'product_key': product_key, 'item_id': item_id, 'unit_id': unit_id,
                'competitor_name': offer['competitor'] or competitor, 'their_name': offer['name'],
                'their_size': offer['size'], 'their_price': float(offer['price']), 'their_date': offer['day'],
                'our_name': info.get(item_id, {}).get('name', str(item_id)), 'unit_name': units.get(unit_id, ''),
                'our_price': float(ours[0] or 0) if ours else 0.0, 'size': size.label() if size else False,
                'score': similarity(words(info.get(item_id, {}).get('name')), words(offer['name'])),
                'still_found': True,
            })
        row = row.with_env(self.env)
        if approve:
            row.action_approve()
        else:
            row.action_reject()
        return row.id

    # ------------------------------------------------------------------ filling the list

    # Not @api.model: the list's header button sends the ticked rows (none) as the records, and Odoo
    # 19 refuses them to a model method.
    def action_refresh_links(self):
        self._check_admin()
        return self._refreshed(self.browse()._retail_sync_market_links())

    @api.model
    def _cron_retail_sync_market_links(self):
        """Hourly: the suggestions from a collector run the list has not been refreshed from yet, the
        100% matches approved with them. market_agent collects from 02:40 on the
        branch machine and cannot call Odoo, and a daily pass at 07:55 left the night's prices
        unlinked until then; between runs this reads one number and stops."""
        Sales = self.env['retail.smart.sales']
        if not Sales._dsn():
            return
        try:
            with Sales._cursor() as cur:
                run = Sales._newest_market_run(cur)
            # Another run, not only a higher one: the collector's database made again counts from 1.
            if run is None or self.env['ir.config_parameter'].sudo().get_param(LINKS_SYNCED_RUN) == str(run):
                return
            self._retail_sync_market_links()
        except UserError as error:
            _logger.warning("retail: the competitor links were not refreshed: %s", error.args[0])

    @api.model
    def _retail_set_links_interval(self):
        """The cron is a noupdate record: a database that has it from before keeps its daily 07:55, so
        the hourly rhythm is written here, and its next call brought within the hour. After the cron
        record in the data file: on a fresh install it does not exist before it."""
        cron = self.env.ref('retail_smart_sales.cron_sync_market_links', raise_if_not_found=False)
        if cron and (cron.interval_number, cron.interval_type) != (1, 'hours'):
            soon = fields.Datetime.now() + timedelta(hours=1)
            cron.sudo().write({'interval_number': 1, 'interval_type': 'hours',
                               'nextcall': min(cron.nextcall, soon) if cron.nextcall else soon})

    @api.model
    def _retail_sync_market_links(self):
        """Puts every name suggestion for the competitor products that carry none of our barcodes on
        the list, a new one waiting. Returns the counts {'new', 'refreshed', 'gone'}, or None while
        the agent is still writing the mirror. Whoever asks -- the hourly cron, the button, a price
        file -- the collector run it read is kept, so the cron does not read the same prices again."""
        Sales = self.env['retail.smart.sales']
        counts = {'new': 0, 'refreshed': 0, 'gone': 0}
        with Sales._cursor() as cur:
            if not Sales._finished_sync(cur):
                return None
            # Read before the prices: a run finishing while they are read is read again on the next
            # pass. Kept once the pass is through: one stopped half way is tried again.
            run = Sales._newest_market_run(cur)
            offers = Sales._market_offers(cur)
            if not offers:
                self._links_synced(run)
                return counts
            last = Sales._last_days(cur)[0]
            by_barcode = Sales._market_barcode_links(cur, offers)
            theirs = {key: (o['name'], o['size'], o['price'], o['day'], o['competitor'])
                      for key, o in offers.items() if key not in by_barcode}
            sold = {}
            if last:
                cur.execute("""
                    SELECT s.item_id, s.unit_id, i.name, sum(s.sales_value - s.return_value)
                    FROM sales_day_item s JOIN item i USING (item_id)
                    WHERE s.business_day > %s AND s.business_day <= %s GROUP BY 1, 2, 3""",
                            (last - timedelta(days=SALES_DAYS), last))
                sold = {(i, u): ((name or '').strip(), float(v or 0)) for i, u, name, v in cur.fetchall()}
            # An item's name states the size of its smallest pack: only that unit, its cheapest, is
            # suggested, so a carton is never set against a competitor's single piece.
            prices = Sales._shelf_prices_today(cur, {i for i, _u in sold})
            smallest = {}
            for key, (price, _at) in prices.items():
                if len(key) == 2 and price is not None and (key[0] not in smallest or price < smallest[key[0]][0]):
                    smallest[key[0]] = (price, key[1])
            sold = {(i, u): v for (i, u), v in sold.items() if smallest.get(i, (None, u))[1] == u}
            found = suggest([(key, name) for key, (name, _v) in sold.items()],
                            [(key, name, size) for key, (name, size, *_r) in theirs.items()])
            units = Sales._units(cur)
        rows = self.sudo().with_context(mail_create_nolog=True, mail_notrack=True)
        existing = {(r.competitor, r.product_key, r.item_id, r.unit_id): r for r in rows.search([])}
        approved = {(c, k) for (c, k, _i, _u), r in existing.items() if r.state == 'approved'}
        new, seen = [], set()
        for (competitor, key), (item, unit), score, size, common in found:
            their_name, their_size, price, day, competitor_name = theirs[competitor, key]
            vals = {
                'competitor_name': competitor_name or competitor, 'their_name': their_name, 'their_size': their_size,
                'their_price': float(price), 'their_date': day, 'our_name': sold[item, unit][0],
                # A price row True5 saved without a price reads as none, not as a failed refresh.
                'unit_name': units.get(unit, ''),
                'our_price': float(prices[item, unit][0] or 0) if (item, unit) in prices else 0.0, 'size': size, 'score': score, 'common_words': common, 'sales': sold[item, unit][1],
                'still_found': True, 'last_seen': last,
            }
            link = (competitor, key, item, unit)
            seen.add(link)
            if link in existing:
                existing[link].write(vals)
                counts['refreshed'] += 1
            elif (competitor, key) not in approved:
                new.append({**vals, 'competitor': competitor, 'product_key': key, 'item_id': item, 'unit_id': unit})
        counts['gone'] = self._set_aside(rows.browse([r.id for link, r in existing.items() if link not in seen and r.still_found]))
        rows.create(new)
        # A product linked already, suggested again against another item or unit: closed (_close_rivals).
        self.browse()._close_rivals()
        counts['new'] = len(new)
        counts['approved'] = self._approve_sure_links()
        self._links_synced(run)
        return counts

    @api.model
    def _links_synced(self, run):
        if run is not None:
            self.env['ir.config_parameter'].sudo().set_param(LINKS_SYNCED_RUN, str(run))
