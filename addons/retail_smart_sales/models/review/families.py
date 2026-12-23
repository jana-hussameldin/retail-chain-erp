"""The product families, for the administrator to approve and correct.

A family links a carton to its piece so a carton opened and sold a piece at a time is not called
stagnant (core/families.py). Every family the newest backup holds is on the list: a barcode family
is the same product for certain and comes approved, a name family is a guess and counts only once
approved here; a rejected one never does.

THE ADMINISTRATOR CORRECTS IT
The pack is read from the item's name, and a name can be typed wrong: the pieces in each member can
be changed, an item added by its code or name and a member taken out. A family changed by hand is
the administrator's from then on: a refresh rewrites its sales and never its members.

TODAY'S PRICES INSIDE A FAMILY
The family opened shows every member's price today, read live from the mirror as the pages read it
(`_prices_today`): the chain's price of the unit its code is in, and under it a branch's own newer
price that differs. Each price is also put per piece, so a carton dearer than its pieces bought
loose is seen at once. A weighed member is priced by the kilo and holds no pieces.

A NAME FAMILY THE PRICE CONFIRMS IS A 100% MATCH
Every member's pieces counted, none weighed, every one priced today, and a piece in each pack within
SURE_PRICE_GAP of its price bought loose: the count is right and they are one product, and the
refresh approves it at once (review/decision.py). Any of that missing or off, it waits for him.

ONE ROW PER FAMILY, KEPT UNDER ITS ITEMS
A row is keyed by its members' True5 item ids as first found, sorted (`family_key`): the family number
changes from one sync to the next, the item ids do not. A family the newest backup no longer works
out keeps its row if it was decided or changed by hand, marked `still_found` false; an undecided one
is dropped (review/decision.py).
"""
import logging
from datetime import timedelta

from markupsafe import Markup

from odoo import Command, api, fields, models
from odoo.exceptions import UserError

from ..core.families import family_key, sold_loose

_logger = logging.getLogger(__name__)

# The days of sales shown beside each member. The stock pages add an approved family's pieces and
# packs up in pieces in each store instead (features/stock.py `_netted_stock`).
SALES_DAYS = 30
# How many items a name typed in the «add» box may match before it asks for the code.
MATCHES_SHOWN = 5
# A pack within this many percent of its pieces' price costs the same as them.
SAME_PRICE = 0.05
# A piece in a pack within this many percent of its price bought loose confirms the count: a name
# family priced so is a 100% match, approved at once.
SURE_PRICE_GAP = 15


def _money(value):
    return f"{value:,.2f}"


class RetailSalesFamily(models.Model):
    _name = 'retail.sales.family'
    _inherit = ['mail.thread', 'retail.sales.decision']
    _description = "Smart Sales product family"
    _order = 'state_rank, still_found desc, sales desc, id desc'
    _rec_names_search = ['name', 'dept', 'member_ids.code']

    key = fields.Char(required=True, readonly=True,
                      help="The members' True5 item ids as first found, sorted: the same family is found again by them.")
    name = fields.Char(string="Product", readonly=True)
    dept = fields.Char(string="Department", readonly=True)
    match = fields.Selection([('barcode', "Barcode"), ('name', "Name")], string="Matched by", readonly=True,
                             default='name')
    by_hand = fields.Boolean(string="Changed by hand", readonly=True,
                             help="An administrator changed its members or pieces: a refresh no longer rewrites them.")
    member_ids = fields.One2many('retail.sales.family.member', 'family_id', string="Items")
    # Not stored: drawn in the reader's language.
    packs = fields.Html(string="Packs", compute='_compute_packs', sanitize=False)
    pack_pieces = fields.Integer(string="Pieces in the pack", compute='_compute_pieces', store=True,
                                 help="How many of the smallest member the biggest pack holds; 0 until it is "
                                      "counted, and none for an item sold by weight.")
    uncounted = fields.Boolean(string="Pieces to count", compute='_compute_pieces', store=True,
                               help="A member whose name does not say how many pieces it holds.")
    summary = fields.Html(string="At a glance", compute='_compute_summary', sanitize=False)
    sales = fields.Float(string="Sales in the last 30 days", digits=(16, 0), readonly=True,
                         help="Net sales of all the members together, every branch, in EGP.")
    still_found = fields.Boolean(string="Still matched", default=True, readonly=True,
                                 help="The latest refresh still matches these items together.")
    last_seen = fields.Date(readonly=True, help="The newest stock day of the latest refresh that matched it.")
    add_item = fields.Char(string="Add an item", help="A True5 item's code or a part of its name: «Add the item» looks it up.")

    _key_unique = models.Constraint("UNIQUE (key)", "This family is already on the list.")

    @api.depends('member_ids.factor', 'member_ids.name', 'dept')
    def _compute_pieces(self):
        for family in self:
            counted = family.member_ids.filtered(lambda m: not m.weighed)
            family.pack_pieces = max(counted.mapped('factor') or [0])
            family.uncounted = any(not m.factor for m in counted)

    @api.depends('member_ids.factor', 'member_ids.pack', 'member_ids.weighed')
    def _compute_packs(self):
        _ = self.env._
        for family in self:
            members = family.member_ids.sorted(lambda m: (m.weighed, m.factor or 10 ** 6, m.id))
            chips = []
            for m in members:
                # The pack as the name says it, else what it holds: «قطعة», or the pieces when the
                # name says none and True5 or the administrator counted them; the kilo for an item
                # sold by weight.
                if m.weighed:
                    chip = Markup('%s') % _("Kilo")
                elif m.pack:
                    chip = Markup('%s') % m.pack + (Markup(' <b>?</b>') if not m.factor else '')
                elif m.factor == 1:
                    chip = Markup('%s') % _("Piece")
                else:
                    chip = Markup('<b>%s</b>') % (m.factor or '?')
                chips.append(Markup('<span class="o_gss_pack">%s</span>') % chip)
            family.packs = Markup('').join(chips)

    @api.depends('member_ids', 'dept', 'match', 'last_seen', 'decided_by', 'by_hand', 'sales')
    def _compute_summary(self):
        """The family at a glance, over its items: what it is, and four cards -- its packs, the piece's
        price today, what it sold and the prices to look at."""
        _ = self.env._
        matches = dict(self._fields['match']._description_selection(self.env))
        for family in self:
            members = family.member_ids.sorted(lambda m: (m.weighed, m.factor or 10 ** 6, m.id))
            chips = [(_("Department"), family.dept), (_("Matched by"), matches.get(family.match)),
                     (_("Last seen"), family.last_seen and fields.Date.to_string(family.last_seen)),
                     (_("Decided by"), family.decided_by.name)]
            chip_html = Markup('').join(Markup('<span class="o_gss_review_chip">%s<b>%s</b></span>') % (label, value)
                                        for label, value in chips if value)
            if family.by_hand:
                chip_html += Markup('<span class="o_gss_review_chip">%s</span>') % _("Changed by hand")
            base = members._base()
            priced = members.filtered('piece_price')
            cheapest = min(priced, key=lambda m: (m.piece_price, -m.factor)) if priced else members.browse()
            dearer = members.filtered(lambda m: m.vs_piece > SAME_PRICE)
            pieces = sum(m.qty * m.factor for m in members if not m.weighed)

            def card(tone, label, value, note=''):
                return Markup('<div class="o_gss_review_kpi o_gss_tone_%s"><span>%s</span><b>%s</b><small>%s</small></div>') % (
                    tone, label, value, note)
            cards = [
                card('main', _("Items in the family"), len(members), ' · '.join(m._pack_label() for m in members)),
                card('main', _("The piece's price today"),
                     _("%(price)s EGP", price=_money(base.piece_price)) if base.piece_price else '—',
                     _("Cheapest a piece: %(price)s in the %(pack)s", price=_money(cheapest.piece_price),
                       pack=cheapest._pack_label()) if cheapest and base.piece_price and cheapest != base else ''),
                card('main', _("Sales in the last 30 days"), _("%(price)s EGP", price=f"{family.sales:,.0f}"),
                     _("%(count)s pieces", count=f"{pieces:,.0f}") if pieces else ''),
                card('warn' if dearer else 'good', _("Prices to look at"), len(dearer),
                     _("The %(pack)s costs more than its pieces bought loose", pack=dearer[0]._pack_label()) if dearer
                     else _("No pack costs more than its pieces")),
            ]
            family.summary = (Markup('<div class="o_gss_review_chips o_gss_family_chips">%s</div>') % chip_html
                              + Markup('<div class="o_gss_review_cards o_gss_family_cards">%s</div>') % Markup('').join(cards))

    def _kept_by_hand(self):
        return self.by_hand

    def _undecided(self):
        # A barcode family came approved by nobody: no one decided it either.
        return self.state == 'pending' or (self.state == 'approved' and not self.decided_by)

    # ------------------------------------------------------------------ what counts

    @api.model
    def _counted(self):
        """{family id: [member dict]} of the approved families, as the administrator left them: what the
        stagnant page reads (core/model.py `_item_families`). Sudo: the pages read it for whoever opens them."""
        out = {}
        approved = self.sudo().search([('state', '=', 'approved'), '|', ('still_found', '=', True),
                                       ('by_hand', '=', True)])
        for family in approved:
            members = family.member_ids
            known = [f for f in members.mapped('factor') if f]
            if len(members) < 2 or not known:
                continue
            smallest = min(known)
            out[-family.id] = [{
                'item_id': m.item_id, 'name': m.name, 'code': m.code, 'factor': m.factor,
                'is_pack': not m.factor or m.factor > smallest, 'dept_id': None, 'unit_factor': m.unit_factor,
                'match': family.match, 'pack': m.pack,
            } for m in members]
        return out

    @api.model
    def _set_keys(self):
        """{key: state} of every family on the list, and the keys changed by hand."""
        rows = self.sudo().search([])
        return {f.key: f.state for f in rows}, set(rows.filtered('by_hand').mapped('key'))

    @api.model
    def _fingerprint(self):
        """Every decision and correction on the list, for the pages' cache key: a family approved,
        rejected, corrected or no longer found is another page."""
        rows = self.sudo().search(['|', ('state', '!=', 'pending'), ('by_hand', '=', True)], order='key')
        return [[f.key, f.state, f.still_found, [[m.item_id, m.factor] for m in f.member_ids] if f.by_hand else []]
                for f in rows]

    # ------------------------------------------------------------------ deciding and correcting

    def action_approve(self):
        _ = self.env._
        self._check_admin()
        for family in self.filtered(lambda f: f.state != 'approved'):
            if len(family.member_ids) < 2:
                raise UserError(_("%(family)s has one item left: a family is two pack sizes or more.", family=family.name))
            if family.uncounted:
                raise UserError(_("Open %(family)s and, in «Items and prices», type how many pieces each pack holds "
                                  "under «Pieces in it»; then approve it.", family=family.name))
            taken = family.member_ids.item_id_taken()
            if taken:
                raise UserError(_("%(item)s is already in the approved family %(other)s: take it out there first.",
                                  item=taken[0].name, other=taken[1].name))
        super().action_approve()

    def write(self, vals):
        mine = 'member_ids' in vals
        if mine and not self.env.context.get('gss_refreshing'):
            self._check_admin()
            vals = {**vals, 'by_hand': True}
        figures = 'member_ids' in vals and self.filtered(lambda f: f.state == 'approved')
        result = super().write(vals)
        if figures:
            self._figures_changed()
        return result

    def action_add_item(self):
        """Adds the item typed in «Add an item»: its True5 code, its id or a part of its name."""
        _ = self.env._
        self.ensure_one()
        self._check_admin()
        typed = (self.add_item or '').strip()
        if not typed:
            raise UserError(_("Type an item's code or a part of its name first."))
        Sales = self.env['retail.smart.sales']
        with Sales._cursor() as cur:
            found = self._find_items(cur, typed)
            if not found:
                raise UserError(_("No True5 item has the code or name «%(typed)s».", typed=typed))
            if len(found) > 1:
                raise UserError(_("«%(typed)s» matches %(count)s items, %(some)s: type its code.", typed=typed,
                                  count=len(found), some="، ".join(name for _i, name in found[:MATCHES_SHOWN])))
            item_id = found[0][0]
            if item_id in self.member_ids.mapped('item_id'):
                raise UserError(_("%(item)s is in this family already.", item=found[0][1]))
            line = self._member_line(cur, item_id)
        self.write({'member_ids': [Command.create(line)]})
        self.add_item = False
        return True

    @api.model
    def _find_items(self, cur, typed):
        """[(item id, name)]: the item whose code or id is `typed`, else those whose name holds it."""
        if typed.isdigit():
            cur.execute("""
                SELECT DISTINCT i.item_id, i.name FROM item i LEFT JOIN item_code ic USING (item_id)
                WHERE ic.code = %s OR i.item_id = %s ORDER BY 1""", (typed, int(typed) if len(typed) < 10 else -1))
            found = cur.fetchall()
            if found:
                return [(i, (n or '').strip()) for i, n in found]
        cur.execute("SELECT item_id, name FROM item WHERE name ILIKE %s ORDER BY name LIMIT 50",
                    (f"%{typed.replace('%', '').replace('_', '')}%",))
        return [(i, (n or '').strip()) for i, n in cur.fetchall()]

    @api.model
    def _member_line(self, cur, item_id):
        """A member's values for an item added by hand: its name, code, pack as the name says it and
        the last 30 days' sales."""
        from ..core.families import read_pack
        Sales = self.env['retail.smart.sales']
        info = Sales._items_info(cur, [item_id]).get(item_id, {})
        _product, pieces, pack = read_pack(info.get('name'))
        sold = self._sold(cur, [item_id]).get(item_id, (0, 0))
        return {'item_id': item_id, 'name': info.get('name'), 'code': info.get('code'), 'pack': pack,
                'factor': pieces or 0, 'how': 'hand', 'sales': sold[0], 'qty': sold[1]}

    @api.model
    def _sold(self, cur, ids):
        """{item: (net sales, quantity)} of the 30 days to the newest stock day."""
        snap = self.env['retail.smart.sales']._stock_day(cur)
        if not ids or not snap:
            return {}
        cur.execute("""
            SELECT item_id, sum(sales_value - return_value), sum(sold_qty - returned_qty)
            FROM sales_day_item WHERE item_id = ANY(%s) AND business_day > %s AND business_day <= %s
            GROUP BY 1""", (list(ids), snap - timedelta(days=SALES_DAYS), snap))
        return {i: (float(v or 0), float(q or 0)) for i, v, q in cur.fetchall()}

    # ------------------------------------------------------------------ filling the list

    # Not @api.model: the list's header button sends the ticked rows (none) as the records, and Odoo
    # 19 refuses them to a model method.
    def action_refresh_families(self):
        self._check_admin()
        return self._refreshed(self.browse()._retail_sync_families())

    @api.model
    def _cron_retail_sync_families(self):
        """Daily, after the review board: the families of the latest backup, on the list."""
        if not self.env['retail.smart.sales']._dsn():
            return
        try:
            self._retail_sync_families()
        except UserError as error:
            _logger.warning("retail: the product families were not refreshed: %s", error.args[0])

    @api.model
    def _retail_sync_families(self):
        """Puts every family of the newest backup on the list: a barcode family approved, a name family
        waiting. Returns the counts {'new', 'refreshed', 'gone'}, or None while the agent is still
        writing the mirror: a half-written item list would read as families gone."""
        Sales = self.env['retail.smart.sales']
        rows = self.sudo().with_context(mail_create_nolog=True, mail_notrack=True, gss_refreshing=True)
        found = {f.key: f for f in rows.search([])}
        with Sales._cursor() as cur:
            if not Sales._finished_sync(cur):
                return None
            families = list(Sales._all_item_families(cur).values())
            ids = {m['item_id'] for members in families for m in members}
            ids |= set(rows.search([]).member_ids.mapped('item_id'))
            depts = Sales._class_names(cur, 'dept')
            snap = Sales._stock_day(cur)
            sold = self._sold(cur, ids)
        counts = {'new': 0, 'refreshed': 0, 'gone': 0}
        new, seen = [], set()
        for members in families:
            key = family_key(members)
            seen.add(key)
            # The piece first, then the bigger packs: the order the screen lists them in.
            members = sorted(members, key=lambda m: (m['factor'] or 10 ** 6, m['item_id']))
            lines = [{'item_id': m['item_id'], 'name': m['name'], 'code': m['code'], 'unit_factor': m['unit_factor'],
                      'factor': m['factor'], 'pack': m['pack'], 'how': 'unit' if m['unit_factor'] > 1 else 'name',
                      'sales': sold.get(m['item_id'], (0, 0))[0], 'qty': sold.get(m['item_id'], (0, 0))[1]}
                     for m in members]
            vals = {'name': self._product_name(members), 'dept': depts.get(members[0]['dept_id'], ''),
                    'match': members[0]['match'], 'still_found': True, 'last_seen': snap}
            family = found.get(key)
            if family:
                by_item = {line.item_id: line for line in family.member_ids}
                if family.by_hand:
                    # The administrator's members stay; only what they sold moves.
                    family.write({**vals, 'member_ids': [
                        Command.update(line.id, {'sales': sold.get(item, (0, 0))[0], 'qty': sold.get(item, (0, 0))[1]})
                        for item, line in by_item.items()]})
                else:
                    family.write({**vals, 'member_ids': [Command.update(by_item[line['item_id']].id, line)
                                                         for line in lines if line['item_id'] in by_item]})
                counts['refreshed'] += 1
            else:
                new.append({**vals, 'key': key, 'member_ids': [Command.create(line) for line in lines],
                            # A barcode family is the same product for certain: it counts at once, and
                            # the list says nobody had to decide it.
                            'state': 'approved' if vals['match'] == 'barcode' else 'pending', 'decided_by': False})
        for family in rows.search([]):
            family.sales = sum(family.member_ids.mapped('sales'))
        counts['gone'] = self._set_aside(rows.browse([f.id for key, f in found.items() if key not in seen and f.still_found]))
        # A barcode family comes approved unless an item of it is in another approved family already:
        # then it waits, for the administrator to say which.
        taken = set(rows.search([('state', '=', 'approved')]).member_ids.mapped('item_id'))
        for vals in new:
            items = {command[2]['item_id'] for command in vals['member_ids']}
            if vals['state'] == 'approved' and items & taken:
                vals['state'] = 'pending'
            elif vals['state'] == 'approved':
                taken |= items
        created = rows.create(new)
        for family in created:
            family.sales = sum(family.member_ids.mapped('sales'))
        counts['new'] = len(new)
        counts['approved'] = self._approve_sure_families()
        return counts

    @api.model
    def _approve_sure_families(self):
        """The name families waiting whose count today's price confirms (module docstring), approved
        at once; one an administrator changed by hand is his to approve. Returns how many."""
        waiting = self.sudo().search([('state', '=', 'pending'), ('match', '=', 'name'), ('still_found', '=', True),
                                      ('by_hand', '=', False)])
        if not waiting:
            return 0
        waiting.member_ids.mapped('vs_piece')          # today's prices, read once for every family
        taken = set(self.sudo().search([('state', '=', 'approved')]).member_ids.mapped('item_id'))
        sure = self.browse()
        for family in waiting:
            members = family.member_ids
            items = set(members.mapped('item_id'))
            if (len(members) < 2 or family.uncounted or any(members.mapped('weighed')) or items & taken
                    or not all(members.mapped('piece_price'))
                    or any(abs(m.vs_piece) >= SURE_PRICE_GAP for m in members)):
                continue
            taken |= items
            sure |= family
        return sure._approve_sure(self.env._(
            "Approved at once: every pack says how many pieces it holds, and today's price agrees: a piece in "
            "each is within %(gap)s%% of its price bought loose.", gap=SURE_PRICE_GAP))

    @staticmethod
    def _product_name(members):
        """The family's name: its smallest member's, the piece, as the shelf calls it."""
        piece = min(members, key=lambda m: (m['factor'] or 10 ** 6, len(m['name'] or '')))
        return piece['name']


class RetailSalesFamilyMember(models.Model):
    _name = 'retail.sales.family.member'
    _description = "Smart Sales product family member"
    # The piece first, then the bigger packs: each priced against the one above.
    _order = 'family_id, factor, item_id'

    family_id = fields.Many2one('retail.sales.family', required=True, ondelete='cascade', index=True)
    item_id = fields.Integer(string="True5 item", required=True, readonly=True)
    name = fields.Char(string="Item", readonly=True)
    code = fields.Char(string="Code", readonly=True)
    pack = fields.Char(string="Pack", readonly=True, help="The pack as the item's name states it.")
    unit_factor = fields.Float(string="Unit factor", readonly=True,
                               help="How many of the smallest unit one of this item holds, as True5 has it.")
    factor = fields.Integer(string="Pieces in it",
                            help="How many of the family's smallest member this one holds; 0 until it is counted.")
    how = fields.Selection([('name', "From the name"), ('unit', "From True5's unit"), ('hand', "Set by hand")],
                           string="Where the pieces come from", readonly=True, default='name')
    is_pack = fields.Boolean(string="The bigger pack", compute='_compute_is_pack', store=True,
                             help="The bigger unit: once the family is approved, the stock pages add it up "
                                  "with the smaller one in pieces, store by store.")
    sales = fields.Float(string="Sales in the last 30 days", digits=(16, 0), readonly=True)
    qty = fields.Float(string="Quantity in the last 30 days", digits=(16, 1), readonly=True)
    pack_label = fields.Char(string="Pack", compute='_compute_weighed')
    weighed = fields.Boolean(string="Sold by weight", compute='_compute_weighed',
                             help="Its name or department says it is weighed: priced by the kilo, no pieces in it.")
    # Today's prices, read live from the mirror each time the family is opened (never stored: the
    # price changes, the family does not).
    unit_name = fields.Char(string="Unit", compute='_compute_today')
    price = fields.Float(string="Price today", digits=(16, 2), compute='_compute_today',
                         help="The chain's price today of the unit the item's code is in, in True5.")
    branch_prices = fields.Char(string="Branches at another price", compute='_compute_today',
                                help="A branch whose own price today, newer than the chain's, is another.")
    piece_price = fields.Float(string="A piece's price", digits=(16, 2), compute='_compute_today',
                               help="The price over the pieces it holds: the packs compared with one another.")
    vs_piece = fields.Float(string="Against the piece", compute='_compute_today',
                            help="How much more (or less) a piece costs in this pack than bought loose, in percent.")
    price_shown = fields.Html(string="The price today", compute='_compute_today', sanitize=False)
    vs_shown = fields.Html(string="Against the piece", compute='_compute_today', sanitize=False)
    share_shown = fields.Html(string="Share of the sales", compute='_compute_today', sanitize=False)

    @api.depends('name', 'family_id.dept', 'pack', 'factor')
    def _compute_weighed(self):
        for member in self:
            member.weighed = sold_loose(member.name, member.family_id.dept)
            member.pack_label = member._pack_label()

    def _pack_label(self):
        """What one of it is: «كرتونة 12», the kilo, a piece or the pieces in it."""
        _ = self.env._
        if self.weighed:
            return _("Kilo")
        if self.pack:
            return self.pack
        return _("Piece") if self.factor == 1 else _("%(count)s pieces", count=self.factor or '?')

    def _base(self):
        """The member the others are priced against: the smallest counted one with a price."""
        counted = self.filtered(lambda m: not m.weighed and m.factor and m.price)
        return min(counted, key=lambda m: (m.factor, m.id)) if counted else self.browse()

    @api.depends('item_id', 'factor', 'pack', 'sales', 'weighed')
    def _compute_today(self):
        _ = self.env._
        found = self._prices_found()
        for member in self:
            unit, price, branches = found.get(member.item_id, ('', 0.0, ''))
            member.unit_name = _("Kilo") if member.weighed else unit
            member.price = price
            member.branch_prices = branches
            member.piece_price = price / member.factor if price and member.factor and not member.weighed else 0.0
        for family in self.family_id:
            members = family.member_ids & self
            base = family.member_ids._base()
            total = sum(family.member_ids.mapped('sales'))
            for member in members:
                member.vs_piece = (member.piece_price / base.piece_price - 1) * 100 \
                    if base and member.piece_price and member != base else 0.0
                member.price_shown = member._price_html()
                member.vs_shown = member._vs_html(base)
                share = member.sales / total * 100 if total > 0 else 0
                member.share_shown = Markup(
                    '<span class="o_gss_share"><i style="width:%s%%"></i></span><small>%s%%</small>') % (
                    round(max(share, 0)), round(share))
        for member in self - self.family_id.member_ids:
            member.vs_piece = 0.0
            member.price_shown = member._price_html()
            member.vs_shown = member.share_shown = False

    def _price_html(self):
        _ = self.env._
        if not self.price:
            return Markup('<span class="text-muted">%s</span>') % _("No price")
        html = Markup('<b>%s</b> <small>%s</small>') % (
            _money(self.price), _("EGP / %(unit)s", unit=self._pack_label() if not self.weighed else _("Kilo")))
        if self.branch_prices:
            html += Markup('<span class="o_gss_branch_price">%s</span>') % self.branch_prices
        return html

    def _vs_html(self, base):
        _ = self.env._
        if self.weighed or not self.piece_price:
            return False
        if self == base:
            return Markup('<span class="o_gss_vs">%s</span>') % _("The piece")
        if abs(self.vs_piece) < SAME_PRICE:
            return Markup('<span class="o_gss_vs">%s</span>') % _("Same as loose")
        if self.vs_piece > 0:
            return Markup('<span class="o_gss_vs o_gss_vs_dear">▲ %s</span>') % _(
                "%(pct)s%% dearer", pct=f"{self.vs_piece:.1f}")
        return Markup('<span class="o_gss_vs o_gss_vs_cheap">▼ %s</span>') % _(
            "%(pct)s%% cheaper", pct=f"{-self.vs_piece:.1f}")

    def _prices_found(self):
        """{item: (unit name, chain price today, «branch price» of the branches at another)} of these
        members, from the mirror. Nothing when it cannot be read: the family still opens."""
        ids = {m.item_id for m in self if m.item_id}
        Sales = self.env['retail.smart.sales']
        if not ids or not Sales._dsn():
            return {}
        try:
            with Sales._cursor() as cur:
                cur.execute("""
                    SELECT item_id, unit_id FROM item_code WHERE item_id = ANY(%s) AND code_type = 0
                    ORDER BY item_id, ic_id""", (list(ids),))
                main = {}
                for item, unit in cur.fetchall():
                    main.setdefault(item, unit)
                prices = Sales._prices_today(cur, ids)
                units = Sales._units(cur)
                stores = Sales._store_names(cur) if any(len(key) == 3 for key in prices) else {}
        except Exception as error:  # noqa: BLE001 -- a price is extra: the family opens without it
            _logger.warning("retail: the family's prices were not read: %s", error)
            return {}
        out = {}
        for item in ids:
            unit = main.get(item)
            if (item, unit) not in prices:
                unit = min((key[1] for key in prices if key[0] == item and len(key) == 2 and key[1] is not None),
                           default=unit)
            chain = prices.get((item, unit))
            price = float(chain[0]) if chain and chain[0] is not None else 0.0
            others = sorted((stores.get(key[2], str(key[2])), float(p)) for key, (p, _at) in prices.items()
                            if len(key) == 3 and key[0] == item and key[1] == unit and p is not None
                            and round(float(p), 2) != round(price, 2))
            out[item] = (Sales._unit_label(units.get(unit, '')), price,
                         ' · '.join(f"{name}: {_money(p)}" for name, p in others))
        return out

    @api.depends('factor', 'family_id.member_ids.factor')
    def _compute_is_pack(self):
        for member in self:
            known = [f for f in member.family_id.member_ids.mapped('factor') if f]
            member.is_pack = not member.factor or bool(known) and member.factor > min(known)

    def write(self, vals):
        if 'factor' in vals and not self.env.context.get('gss_refreshing'):
            vals = {**vals, 'how': 'hand'}
            self.family_id._check_admin()
            self.family_id.with_context(gss_refreshing=True).write({'by_hand': True})
            approved = self.family_id.filtered(lambda f: f.state == 'approved')
            result = super().write(vals)
            if approved:
                approved._figures_changed()
            return result
        return super().write(vals)

    def item_id_taken(self):
        """(member, other family) for the first of these items already in another approved family, or."""
        others = self.search([('item_id', 'in', self.mapped('item_id')), ('family_id', 'not in', self.family_id.ids),
                              ('family_id.state', '=', 'approved')], limit=1)
        if not others:
            return ()
        mine = self.filtered(lambda m: m.item_id == others.item_id)[:1]
        return mine, others.family_id
