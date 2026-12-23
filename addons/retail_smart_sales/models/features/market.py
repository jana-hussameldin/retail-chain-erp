"""Competitor price comparison, in the Sales menu.

The prices come from the files dropped in Odoo -- any competitor, named by hand -- and from the market_* tables of retail_sales where the
collector on the branch machine (market_agent/) ran: El Fergany, Carrefour, Metro, Kheir Zaman and
Seoudi, each read for one branch or area, said beside its prices.

WHAT IS COMPARED
Each of our items linked to a competitor product (core/market.py: by barcode at once, by name and
size once the administrator approved it) is set against that product's newest price. Ours is
today's price in True5: the chain's (`_prices_today`), and in a second table each branch's own where
it has one. The gap is ours less theirs, in pounds and as a share of theirs, so +10% reads «we are
10% dearer». A competitor price seen more than STALE_DAYS before the backup's newest day is shown
with its date, marked stale, and left out of every gap and card: a week-old shelf price is not
today's. So is every price read from a site that turned the collector away on its newest run, with the site's reason: the collector does not
retry or work round a block, so what it read before may already be out of date. A price the
competitor shows struck through before an offer is kept beside it: the price paid is then an offer.

THE PAGE, TOP TO BOTTOM
Zaki says first what the page is (`intro`), with the three steps -- the prices came, link them,
compare -- and how many of our best sellers are linked. Then an item at a time: are we cheaper than
every competitor, dearer than one of them, or level (`_market_items`); a card per competitor; the
risk (best sellers where a competitor is cheaper) and the opportunity (items we sell well under
every competitor, where the price could rise and stay the cheapest); the dearer and the cheaper items
as cards, a department at a time; and the tables underneath. Every count opens the rows it counted.

WHERE A PRICE COMES FROM IS SAID BESIDE IT
A delivery app's price often runs above the shelf price, so each row says what kind of price it is
-- the chain's own site, a delivery app, a staff shelf check or a file -- and for which branch or area.
"""
import re
from datetime import timedelta

from odoo import fields, models

from ..advice.engine import _kpi_of, _note
from ..core.market import BARCODE_SQL, STALE_DAYS
from ..core.sections import _column, _drill, _fmt_pct, _kpi, _notes, _num, _table

# Within a piastre is the same price.
SAME_PRICE = 0.005
# A price read from a site goes stale at once when the site blocked the collector's newest run.
FROM_A_SITE = ('site', 'app')
# The risk: of the items compared, the best sellers watched for a competitor being cheaper.
RISK_TOP = 50
# The opportunity: cheaper than every competitor by at least this share of the cheapest one's price;
# the price could rise to UNDERCUT under that competitor's and still be the cheapest.
OPPORTUNITY_PCT = 5.0
UNDERCUT = 0.50
# How many items the risk and opportunity boxes name; each opens them all.
NAMED = 5
# A department's items, this many cards a page.
DEPT_PAGE = 24
# The search on the page: this many of our items found.
SEARCH_CARDS = 60
# An item card opened: what it sold in this many days, against the as many before.
SALES_WINDOW = 30
# Zaki calls an item's sales falling from this share down.
DROP_PCT = 10
# The item-level filters of the market_prices drill (`_market_items_picked`).
ITEM_FILTERS = ('items_cheaper', 'items_dearer', 'items_same', 'risk', 'opportunity')
# The collector's runs the nights table shows.
NIGHTS = 14


class RetailSmartSalesMarket(models.AbstractModel):
    _inherit = 'retail.smart.sales'

    # ------------------------------------------------------------------ the links

    @staticmethod
    def _market_columns(cur, table):
        """The columns `table` has in the mirror. In production the market_* tables are foreign
        tables (market_agent/schema.sql), made from retail_market's columns when they were last
        linked: a column the agent added since is read once they are linked again."""
        cur.execute("SELECT column_name FROM information_schema.columns WHERE table_name = %s", (table,))
        return {name for (name,) in cur.fetchall()}

    def _market_offers(self, cur):
        """{(competitor, product key): offer}: each competitor product's newest price, from the files
        dropped in Odoo (review/prices.py) and from the collector's tables where it ran. Each offer
        {'day', 'price', 'name', 'size', 'source', 'barcode', 'competitor', 'regular', 'area'}:
        `regular` the price before the competitor's discount, `area` the branch it is for."""
        offers = {}
        if self._mirror_has(cur, 'market_price'):
            regular = 'p.regular_price' if 'regular_price' in self._market_columns(cur, 'market_price') else 'NULL'
            area = 'c.area' if 'area' in self._market_columns(cur, 'market_competitor') else 'NULL'
            cur.execute(f"""
                SELECT DISTINCT ON (p.competitor_id, p.product_key) p.competitor_id, p.product_key, p.observed_on,
                       p.price, d.name, d.size_text, p.source, d.barcode, c.name, {regular}, {area}
                FROM market_price p JOIN market_product d USING (competitor_id, product_key)
                LEFT JOIN market_competitor c USING (competitor_id)
                ORDER BY p.competitor_id, p.product_key, p.observed_on DESC""")  # nosec B608 # SQL constants only; values are %(name)s params
            rows = {(c, k): rest for c, k, *rest in cur.fetchall()}
        else:
            rows = {}
        for key, rest in self.env['retail.sales.market.price']._newest().items():
            if key not in rows or rest[0] >= rows[key][0]:
                rows[key] = rest
        for key, (day, price, name, size, source, barcode, who, regular, area) in rows.items():
            offers[key] = {'day': day, 'price': price, 'name': name, 'size': size, 'source': source,
                           'barcode': barcode, 'competitor': who or key[0], 'regular': regular, 'area': area}
        return offers

    def _market_barcode_links(self, cur, offers=None):
        """{(competitor, product key): {(item, unit)}}: the competitor products that carry one of our
        barcodes. A True5 code names its unit; one that does not is the item's cheapest unit at today's
        chain price, its single piece, never a carton that happens to be numbered first, nor one an old or a branch's own price once made the cheapest."""
        if not self._mirror_has(cur, 'item_code'):
            return {}
        offers = self._market_offers(cur) if offers is None else offers
        by_code = {}
        for key, offer in offers.items():
            if offer['barcode']:
                by_code.setdefault(offer['barcode'].zfill(14), []).append(key)
        if not by_code:
            return {}
        cur.execute(f"""
            SELECT lpad(ic.code, 14, '0'), ic.item_id,
                   coalesce(ic.unit_id, (
                       SELECT t.unit_id FROM (
                           SELECT DISTINCT ON (ip.unit_id) ip.unit_id, ip.price FROM item_price ip
                           WHERE ip.item_id = ic.item_id AND (ip.sto_id IS NULL OR ip.sto_id = 0)
                                 AND ip.price IS NOT NULL AND ip.price_date IS NOT NULL
                           ORDER BY ip.unit_id, ip.price_date DESC, ip.cip_id DESC) t
                       ORDER BY t.price, t.unit_id LIMIT 1))
            FROM item_code ic WHERE {BARCODE_SQL} AND lpad(ic.code, 14, '0') = ANY(%s)""", (list(by_code),))  # nosec B608 # SQL constants only; values are %(name)s params
        links = {}
        for code, item, unit in cur.fetchall():
            if unit is not None:
                for key in by_code[code]:
                    links.setdefault(key, set()).add((item, unit))
        return links

    def _market_links(self, cur, offers=None):
        """[(competitor, product key, item, unit, how)]: every barcode link, and the name links the
        administrator approved."""
        found = {(c, k, i, u): 'barcode' for (c, k), pairs in self._market_barcode_links(cur, offers).items()
                 for i, u in pairs}
        for link in self.env['retail.sales.market.link']._approved_links():
            found.setdefault(link, 'name')
        return [(*key, how) for key, how in found.items()]

    def _market_empty_reason(self, cur, offers=None):
        """Why no price is compared, said so a person knows what to do next."""
        _ = self.env._
        offers = self._market_offers(cur) if offers is None else offers
        if offers:
            return _("%(count)s competitor products have prices, but none is linked to our items yet: none "
                     "carries one of our barcodes, and the links suggested by name wait for the administrator under "
                     "«Their products and ours».", count=len(offers))
        return _("No competitor price yet: drop a competitor's price file with «+ Add a competitor», any xlsx, "
                 "xls, csv or pdf, in Arabic or English.")

    # ------------------------------------------------------------------ the comparison

    @staticmethod
    def _market_choice(filters):
        """The department and the competitor the page is narrowed to: {'market_dept': True5 department, 'market_rival':
        competitor code}, each only when chosen, so the whole page is unchanged without them."""
        out = {}
        try:
            dept = int(filters.get('market_dept') or 0)
        except (TypeError, ValueError):
            dept = 0
        if dept > 0:
            out['market_dept'] = dept
        rival = filters.get('market_rival')
        if rival and isinstance(rival, str):
            out['market_rival'] = rival
        # An item looked up by name or barcode, across every department.
        term = filters.get('market_search')
        if isinstance(term, str) and len(term.strip()) >= 2:
            out['market_search'] = term.strip()[:60]
        return out

    @staticmethod
    def _market_dept_items(cur, dept):
        cur.execute("SELECT item_id FROM item WHERE dept_id = %s", (dept,))
        return {item for item, in cur.fetchall()}

    def _market_compare(self, cur, last, stores=None, start=None, end=None, item=None, dept=None, rival=None):
        """{'reason', 'chain', 'branches', 'competitors', 'areas'}: one row per linked item, unit and
        competitor against the chain's price, and one per branch with its own price; `reason` when there
        is nothing to compare (`_market_empty_reason`). `start`..`end` reads our sales, the rows' order.
        `dept` and `rival` narrow it to one department of ours and one competitor (`_market_choice`)."""
        _ = self.env._
        out = {'reason': None, 'chain': [], 'branches': [], 'competitors': {}, 'blocked': {}, 'areas': {}}
        offers = self._market_offers(cur)
        # Every competitor with a price, linked or not: the page's choice of competitor, and the day of
        # its newest price.
        out['offered'] = {c: offer['competitor'] for (c, _k), offer in offers.items()}
        out['newest'] = {}
        for (c, _k), offer in offers.items():
            out['newest'][c] = max(out['newest'].get(c, offer['day']), offer['day'])
        out['rival'] = rival
        links = self._market_links(cur, offers) if offers else []
        if item:
            links = [link for link in links if (link[2], link[3]) == item]
        if rival:
            links = [link for link in links if link[0] == rival]
        if dept:
            mine = self._market_dept_items(cur, dept)
            links = [link for link in links if link[2] in mine]
        if not links:
            out['reason'] = (_("No competitor price is linked to this item.") if item
                             else _("No item of this department has a competitor price linked yet.") if dept
                             else _("None of our items is linked to this competitor's prices yet.") if rival
                             else self._market_empty_reason(cur, offers))
            return out
        out['competitors'] = {c: offer['competitor'] for (c, _k), offer in offers.items()}
        out['areas'] = {c: offer['area'] for (c, _k), offer in offers.items() if offer['area']}
        out['blocked'] = self._market_blocked(cur)
        sources = self._market_sources()
        ids = {i for _c, _k, i, _u, _h in links}
        prices = self._shelf_prices_today(cur, ids)
        info = self._items_info(cur, ids)
        units = self._units(cur)
        sales, qty = {}, {}
        if start:
            cur.execute(f"""
                SELECT item_id, unit_id, sum(sales_value - return_value), sum(sold_qty - returned_qty)
                FROM sales_day_item
                WHERE business_day BETWEEN %(start)s AND %(end)s AND item_id = ANY(%(ids)s) {self._where_store(stores)}
                GROUP BY 1, 2""", {'start': start, 'end': end, 'ids': list(ids), 'stores': stores})  # nosec B608 # SQL constants only; values are %(name)s params
            for i, u, value, quantity in cur.fetchall():
                sales[i, u], qty[i, u] = value or 0, quantity or 0
        branch_prices = {}
        for key, (price, _at) in prices.items():
            if len(key) == 3 and (stores is None or key[2] in stores):
                branch_prices.setdefault(key[:2], []).append((key[2], price))
        stale_before = last.toordinal() - STALE_DAYS

        def compared(ours, theirs, day, blocked, on_offer):
            stale = day.toordinal() < stale_before or blocked is not None
            if ours is None or stale:
                verdict = (_("Stale: the site turned the collector away") if blocked is not None
                           else _("Stale") if stale else _("No price of ours"))
                return {'gap': None, 'gap_pct': None, 'stale': stale, 'verdict': verdict,
                        'titles': {'verdict': blocked} if blocked else {}}
            if on_offer:
                # A price for now: shown among the competitors' offers, never set against ours.
                return {'gap': None, 'gap_pct': None, 'stale': False, 'on_offer': True,
                        'verdict': _("On offer: not compared")}
            gap = float(ours) - float(theirs)
            verdict = (_("Same price") if abs(gap) < SAME_PRICE else _("We are dearer") if gap > 0
                       else _("We are cheaper"))
            return {'gap': _num(gap), 'gap_pct': round(gap / float(theirs) * 100, 1), 'stale': False,
                    'verdict': verdict, 'dearer': gap >= SAME_PRICE}

        for competitor, key, i, u, how in links:
            offer = offers.get((competitor, key))
            if offer is None:
                continue
            blocked = out['blocked'].get(competitor) if offer['source'] in FROM_A_SITE else None
            chain = prices.get((i, u))
            regular = offer['regular'] if offer['regular'] and offer['regular'] > offer['price'] else None
            base = {
                'item_id': i, 'unit_id': u, 'competitor_id': competitor,
                'item': info.get(i, {}).get('name', str(i)), 'item_code': info.get(i, {}).get('code'),
                'dept': info.get(i, {}).get('dept') or '',
                'unit': units.get(u, ''), 'competitor': out['competitors'].get(competitor, competitor),
                'their_item': ' '.join(filter(None, [offer['name'], offer['size']])), 'price': _num(offer['price']),
                'regular_price': _num(regular) if regular else None, 'area': offer['area'] or '',
                'seen_on': offer['day'].isoformat(), 'sales': _num(sales.get((i, u), 0)),
                'qty': _num(qty.get((i, u), 0)),
                'match': _("Barcode") if how == 'barcode' else _("Approved by name"),
                'source': sources.get(offer['source'], offer['source']),
            }
            out['chain'].append({**base, 'price_today': _num(chain[0]) if chain else None,
                                 **compared(chain[0] if chain else None, offer['price'], offer['day'], blocked,
                                            bool(regular))})
            for sto, own in branch_prices.get((i, u), ()):
                out['branches'].append({**base, 'sto_id': sto, 'price_today': _num(own),
                                        'list_price': _num(chain[0]) if chain else None,
                                        **compared(own, offer['price'], offer['day'], blocked, bool(regular))})
        order = lambda r: (-(r['sales'] or 0), r['item'], r['unit_id'], r['competitor'], r.get('sto_id', 0))  # noqa: E731
        out['chain'].sort(key=order)
        out['branches'].sort(key=order)
        return out

    def _market_sources(self):
        _ = self.env._
        return {'site': _("Chain's own site"), 'app': _("Delivery app"), 'staff': _("Staff check"), 'file': _("File")}

    def _market_statuses(self):
        """What the collector did with each site on a run (market_run_source.status), in words."""
        _ = self.env._
        return {
            'ok': _("Read"), 'stopped': _("Read, stopped early"), 'blocked': _("Turned the collector away"),
            'disabled': _("Off"), 'forbidden_by_terms': _("Forbidden by its terms"),
            'terms_unconfirmed': _("Terms not confirmed"), 'no_contact': _("No contact set"),
            'no_address': _("No address"), 'not_built': _("Not built yet"),
            'robots_unreadable': _("robots.txt unreadable"), 'budget_spent': _("Day's pages used"),
            'failed': _("Failed"), 'unknown': _("Unknown"),
        }

    @staticmethod
    def _market_site_runs(cur):
        """{competitor: (status, message, day)}: what the collector's newest run did with its site."""
        cur.execute("""
            SELECT DISTINCT ON (s.competitor_id) s.competitor_id, s.status, s.message, r.started_at::date
            FROM market_run_source s JOIN market_run r USING (run_id)
            WHERE s.source = 'site' AND s.competitor_id IS NOT NULL
            ORDER BY s.competitor_id, s.run_id DESC""")
        return {c: (status, message, day) for c, status, message, day in cur.fetchall()}

    def _market_blocked(self, cur):
        """{competitor: the site's reason} for the sites that turned the newest run away."""
        if not self._mirror_has(cur, 'market_run_source'):
            return {}
        return {c: message or '' for c, (status, message, _day) in self._market_site_runs(cur).items()
                if status == 'blocked'}

    @staticmethod
    def _market_picked(rows, kind, competitor=None):
        """The rows a card counts: 'dearer', 'cheaper', 'stale', 'offer' (a current price on offer),
        'current' (compared, not stale) or 'all'."""
        if competitor:
            rows = [r for r in rows if r['competitor_id'] == competitor]
        if kind == 'all':
            return rows
        if kind == 'stale':
            return [r for r in rows if r['stale']]
        if kind == 'offer':
            return [r for r in rows if r.get('on_offer')]
        rows = [r for r in rows if r['gap'] is not None]
        if kind == 'dearer':
            return [r for r in rows if r.get('dearer')]
        if kind == 'cheaper':
            return [r for r in rows if r['gap'] <= -SAME_PRICE]
        if kind == 'same':
            return [r for r in rows if abs(r['gap']) < SAME_PRICE]
        return rows

    def _market_row_tone(self, row):
        return 'warn' if row['stale'] or row.get('on_offer') else 'bad' if row.get('dearer') else 'good' if row['gap'] and row['gap'] < 0 \
            else None

    # ------------------------------------------------------------------ an item at a time

    def _market_items(self, found):
        """One row an item and unit compared with at least one competitor's current price: our
        chain price against the cheapest competitor's, and the verdict -- 'cheaper' (under every
        competitor), 'dearer' (some competitor is cheaper) or 'same'. `rank` is ours among the
        stores with a price, 1 the cheapest; `room` how far the price could rise and stay UNDERCUT
        under the cheapest competitor, `gain` that on the period's quantity."""
        _ = self.env._
        by_item = {}
        for r in found['chain']:
            if r['gap'] is not None:
                by_item.setdefault((r['item_id'], r['unit_id']), []).append(r)
        names = {'cheaper': _("We are cheaper"), 'dearer': _("We are dearer"), 'same': _("Same price")}
        today = fields.Date.context_today(self)
        items = []
        for (item, unit), current in by_item.items():
            first = current[0]
            ours = first['price_today']
            best = min(current, key=lambda r: (r['price'], r['competitor']))
            gap = ours - best['price']
            verdict = 'cheaper' if gap <= -SAME_PRICE else 'dearer' if gap >= SAME_PRICE else 'same'
            room = _num(best['price'] - UNDERCUT - ours) if verdict == 'cheaper' else 0
            room = room if room > 0 else 0
            items.append({
                'item_id': item, 'unit_id': unit, 'item': first['item'], 'item_code': first['item_code'],
                'dept': first['dept'], 'unit': first['unit'], 'sales': first['sales'], 'qty': first['qty'],
                'price_today': ours, 'cheapest_store': best['competitor'], 'cheapest': best['price'],
                'their_was': best['regular_price'], 'area': best['area'], 'seen_on': best['seen_on'],
                'source': best['source'], 'gap': _num(gap), 'gap_pct': round(gap / best['price'] * 100, 1),
                'rank': 1 + sum(1 for r in current if r['price'] < ours - SAME_PRICE),
                'stores': len(current) + 1, 'verdict': verdict, 'verdict_text': names[verdict],
                'offer': _("On offer") if any(r['regular_price'] for r in current) else '',
                'room': room, 'gain': _num(room * (first['qty'] or 0)),
                'gap_word': self._market_gap_word(gap),
                'beats_word': self._market_beats_word(sum(1 for r in current if r['price'] > ours + SAME_PRICE),
                                                      len(current)),
                'age_word': self._market_age_word(best['seen_on'], today),
            })
        items.sort(key=lambda r: (-(r['sales'] or 0), r['item'], r['unit_id']))
        return items

    def _market_gap_word(self, gap):
        """The gap in pounds as the owner reads it: cheaper or
        dearer by so much, never a figure below zero."""
        _ = self.env._
        if gap is None:
            return ''
        if abs(gap) < SAME_PRICE:
            return _("Same price")
        money = f'{abs(gap):,.2f}'
        return _("Cheaper by %(gap)s EGP", gap=money) if gap < 0 else _("Dearer by %(gap)s EGP", gap=money)

    def _market_beats_word(self, beats, of):
        """How many of the competitors with a current price sell it dearer than we do."""
        _ = self.env._
        if of == 1:
            return _("Cheaper than the only competitor") if beats else _("Not cheaper than the only competitor")
        if beats == of:
            return _("Cheaper than all %(of)s competitors", of=of)
        if not beats:
            return _("Cheaper than none of %(of)s competitors", of=of)
        return _("Cheaper than %(beats)s of %(of)s competitors", beats=beats, of=of)

    def _market_age_word(self, seen_on, today):
        """How old the competitor's price is, in words: a price is compared up to STALE_DAYS old."""
        _ = self.env._
        if not seen_on:
            return ''
        days = (today - fields.Date.to_date(seen_on)).days
        if days <= 0:
            return _("Price seen today")
        if days == 1:
            return _("Price seen yesterday")
        if days == 2:
            return _("Price seen two days ago")
        return _("Price seen %(days)s days ago", days=days)

    @staticmethod
    def _market_items_picked(items, kind):
        """The items a card counts (ITEM_FILTERS). The risk: of the RISK_TOP best sellers compared,
        those some competitor sells cheaper. The opportunity: sold in the period, under every
        competitor by OPPORTUNITY_PCT or more, the biggest gain first."""
        if kind == 'items_cheaper':
            return [r for r in items if r['verdict'] == 'cheaper']
        if kind == 'items_dearer':
            return [r for r in items if r['verdict'] == 'dearer']
        if kind == 'items_same':
            return [r for r in items if r['verdict'] == 'same']
        if kind == 'risk':
            sold = [r for r in items if (r['sales'] or 0) > 0][:RISK_TOP]
            return [r for r in sold if r['verdict'] == 'dearer']
        if kind == 'opportunity':
            found = [r for r in items if r['verdict'] == 'cheaper' and r['room'] > 0 and (r['qty'] or 0) > 0
                     and -r['gap_pct'] >= OPPORTUNITY_PCT]
            return sorted(found, key=lambda r: (-r['gain'], r['item']))
        return items

    def _market_item_columns(self):
        _ = self.env._
        return [
            _column('item', _("Item"), 'wrap'), _column('dept', _("Department"), 'text'),
            _column('unit', _("Unit"), 'text'), _column('sales', _("Our sales EGP"), 'amount'),
            _column('qty', _("Pieces sold"), 'num'),
            _column('price_today', _("Our price"), 'money'), _column('cheapest_store', _("Cheapest competitor"), 'text'),
            _column('cheapest', _("Cheapest competitor's price"), 'money'),
            _column('their_was', _("Before their discount"), 'money'),
            _column('gap_word', _("Price difference"), 'text'),
            _column('gap', _("Gap EGP"), 'signed_money'), _column('gap_pct', _("Gap %"), 'delta'),
            _column('rank', _("Our rank"), 'int'), _column('area', _("Their branch"), 'text'),
            _column('seen_on', _("Seen on"), 'date'), _column('source', _("Price from"), 'text'),
        ]

    # ------------------------------------------------------------------ the page

    def _page_market(self, cur, p, stores, names):
        """The page as the owner approved it, in four tabs (core/model.py TABS): the
        comparison, the links to our items, the competitors' offers and the tables underneath."""
        _ = self.env._
        dept, rival, term = p.get('market_dept'), p.get('market_rival'), p.get('market_search')
        found = self._market_compare(cur, p['last'], stores, p['start'], p['end'], dept=dept, rival=rival)
        choices = self._market_filters(cur, found, dept, rival, term)
        # What the page is narrowed to travels with every list it opens, so a card and its rows agree.
        narrowed = {key: value for key, value in (('dept_id', dept), ('rival', rival)) if value}

        def drill(kind, competitor=None, **more):
            if kind in ITEM_FILTERS:
                # What an item card counts hangs on the period's sales (the risk, the opportunity).
                more = {'start': p['start'], 'end': p['end'], 'stores': stores, **more}
            return _drill('market_prices', filter=kind, competitor=competitor, **narrowed, **more)

        Links = self.env['retail.sales.market.link'].sudo()
        waiting = Links.search_count([('state', '=', 'pending')])
        pulled = self._market_pulled(cur, found)
        common = {
            'market_filters': choices, 'market_pulled': pulled,
            'market_waiting': {'pending': waiting, 'confident': Links._confident_count() if waiting else 0},
        }
        cards = self._market_item_cards(cur, p, stores, found, choices, drill)
        links = {'key': 'links', 'kind': 'links', 'title': _("Their products and ours"), 'span': 12, 'sub': _(
            "a product of theirs counts only once it is linked to one of ours: by its barcode at once, by its name "
            "and size once you approve it")}
        price_columns = [
            _column('price_today', _("Our price"), 'money'), _column('price', _("Their price"), 'money'),
            _column('regular_price', _("Before their discount"), 'money'),
            _column('seen_on', _("Seen on"), 'date'), _column('gap', _("Gap EGP"), 'signed_money'),
            _column('gap_pct', _("Gap %"), 'delta'), _column('verdict', _("Verdict"), 'text'),
            _column('source', _("Price from"), 'text'),
        ]
        if found['reason']:
            sections = [cards, links, _table('prices', _("Our price against each competitor"), [
                _column('item', _("Item"), 'wrap'), _column('competitor', _("Competitor"), 'text'), *price_columns,
            ], [], empty=found['reason'])]
            if self._mirror_has(cur, 'market_run_source'):
                cur.execute("SELECT competitor_id, name FROM market_competitor")
                names_of = dict(cur.fetchall())
                sections += [self._market_collection(cur, names_of), self._market_nights(cur, names_of)]
            return {'kpis': [], 'sections': sections, 'intro': self._market_intro(found, [], waiting), **common,
                    'tab_badges': {'links': waiting}}

        def row(r, stores_of_row):
            period = {'start': p['start'], 'end': p['end'], 'stores': stores_of_row}
            return {**r, 'tone': self._market_row_tone(r),
                    'badges': {'gap': _("stale"), 'gap_pct': _("stale")} if r['stale'] else {},
                    'drill': drill('all', item_id=r['item_id'], unit_id=r['unit_id'], stores=stores_of_row),
                    'drills': {'sales': _drill('item', item_id=r['item_id'], unit_id=r['unit_id'], **period),
                               'regular_price': None}}

        chain = found['chain']
        items = self._market_items(found)
        kpis = [{**kpi, 'tab': 'compare', 'ai': True} for kpi in self._market_summary(chain, items, drill, p)]
        offers = self._market_offer_cards(found, drill)
        item_columns = [_column('item', _("Item"), 'wrap'), _column('unit', _("Unit"), 'text'),
                        _column('competitor', _("Competitor"), 'text'), _column('their_item', _("Their product"), 'wrap')]
        sections = [
            self._market_rivals(found, chain, drill, pulled),
            self._market_watch('risk', items, p, stores, drill),
            self._market_watch('opportunity', items, p, stores, drill),
            cards, offers, links,
            self._market_stores(found, p, stores),
            _table('prices', _("Our price against each competitor"), [
                *item_columns, _column('sales', _("Our sales"), 'amount'), *price_columns,
                _column('area', _("Their branch"), 'text'), _column('match', _("Linked by"), 'text'),
            ], [row(r, stores) for r in chain], sub=_(
                "the chain's price today against the competitor's newest, the gap as a share of theirs; most sold "
                "first; click a row for every branch's own price")),
        ]
        if found['branches']:
            sections.append(_table('branches', _("Branches with a price of their own"), [
                _column('branch', _("Branch"), 'text'), *item_columns,
                _column('list_price', _("Chain price"), 'money'), *price_columns,
            ], [{**row(r, [r['sto_id']]), 'branch': names.get(r['sto_id'], str(r['sto_id']))}
                for r in found['branches']],
                sub=_("where a branch charges its own price, that price against the competitor's")))
        if self._mirror_has(cur, 'market_run_source'):
            sections += [self._market_collection(cur, found['competitors']),
                         self._market_nights(cur, found['competitors'], chain)]
        blocked = {found['competitors'].get(c, c): reason for c, reason in found['blocked'].items()}
        return {'kpis': kpis, 'sections': sections, 'blocked': blocked, **common,
                'intro': self._market_intro(found, items, waiting),
                'tab_badges': {'links': waiting, 'market_offers': len(offers['rows'])},
                'market_offer_count': (len(offers['rows']), drill('offer')),
                'market_items': {kind: len(self._market_items_picked(items, kind)) for kind in ITEM_FILTERS},
                'market_watch': {kind: (self._market_items_picked(items, kind)[:1], drill(kind))
                                 for kind in ('risk', 'opportunity')}}

    def _market_filters(self, cur, found, dept, rival, term=None):
        """What the page's choices offer: every department of ours that has an item, and every
        competitor with a price, and what is chosen."""
        cur.execute("""
            SELECT c.class_id, c.name FROM item_class c
            WHERE c.level = 'dept' AND EXISTS (SELECT 1 FROM item i WHERE i.dept_id = c.class_id)""")
        depts = sorted(({'id': d, 'name': (name or '').strip() or str(d)} for d, name in cur.fetchall()),
                       key=lambda d: d['name'])
        rivals = sorted(({'id': c, 'name': name or c} for c, name in found['offered'].items()),
                        key=lambda c: c['name'])
        return {'depts': depts, 'rivals': rivals, 'dept': dept, 'rival': rival, 'search': term or ''}

    def _market_pulled(self, cur, found):
        """When each competitor's prices were last pulled: the collector's newest run that read its site, in Cairo's time; for one added by
        hand, the day of its newest sheet."""
        runs = {}
        if self._mirror_has(cur, 'market_run_source'):
            cur.execute("""
                SELECT DISTINCT ON (s.competitor_id) s.competitor_id,
                       to_char(coalesce(r.finished_at, r.started_at) AT TIME ZONE 'Africa/Cairo', 'YYYY-MM-DD HH24:MI')
                FROM market_run_source s JOIN market_run r USING (run_id)
                WHERE s.source = 'site' AND s.status IN ('ok', 'stopped') AND s.competitor_id IS NOT NULL
                ORDER BY s.competitor_id, s.run_id DESC""")
            runs = dict(cur.fetchall())
        names = found['offered']
        return [{'competitor': c, 'name': names[c],
                 'at': runs.get(c) or (found['newest'][c].isoformat() if c in found['newest'] else None)}
                for c in sorted(names, key=lambda c: names[c])]

    def _market_item_cards(self, cur, p, stores, found, choices, drill):
        """Our items as cards: every item of the chosen
        department, or the items the search found, or else every item compared. Our price today large,
        under it each competitor's newest price -- red where it is under ours, «stale» where it is too
        old to compare, empty where it has none -- who is cheapest, and, opened, what the item sold in
        the last SALES_WINDOW days against the SALES_WINDOW before and its rank in its department. Zaki
        reads the card when the pointer rests on it (`zaki`).

        One card an item and unit linked to a competitor, else one for the item's first priced unit.
        The prices are not sums: no figure on the card opens a list; the card opens the item at every
        competitor's price, or, with none, what was sold of it. Chips show the cards where we are
        dearer (the page opens on them), cheaper, level, old or with no price."""
        _ = self.env._
        dept, term = choices['dept'], choices['search']
        seen = {}
        for r in found['chain']:
            seen.setdefault((r['item_id'], r['unit_id']), []).append(r)
        if dept:
            ids = self._market_dept_items(cur, dept)
            title = _("Every item of %(dept)s", dept=next((d['name'] for d in choices['depts'] if d['id'] == dept), dept))
        elif term:
            cur.execute(f"""
                SELECT i.item_id FROM item i
                WHERE i.name ILIKE %(like)s OR EXISTS (
                    SELECT 1 FROM item_code ic WHERE ic.item_id = i.item_id AND ic.code = %(term)s)
                ORDER BY (i.name ILIKE %(start)s) DESC, length(i.name), i.item_id LIMIT {SEARCH_CARDS}""",  # nosec B608 # SQL constants only; values are %(name)s params
                        {'like': f'%{term}%', 'start': f'{term}%', 'term': term})
            ids = {item for item, in cur.fetchall()}
            title = _("Items found for «%(term)s»", term=term)
        else:
            ids = {i for i, _u in seen}
            title = _("Every item compared")
        prices = self._shelf_prices_today(cur, ids)
        info = self._items_info(cur, ids)
        units = self._units(cur)
        labels = dict(found['offered'])
        shops = [choices['rival']] if choices['rival'] else sorted(
            {r['competitor_id'] for r in found['chain']} or set(labels), key=lambda c: labels.get(c, c))
        pairs = {pair for pair in seen if pair[0] in ids}
        if dept or term:
            linked = {i for i, _u in pairs}
            first_unit = {}
            for key, (price, _at) in prices.items():
                if len(key) == 2 and price is not None and key[0] not in linked:
                    first_unit[key[0]] = min(first_unit.get(key[0], key[1]), key[1])
            pairs |= set(first_unit.items())
        sold = self._market_card_sales(cur, p['last'], stores, ids)
        period = {'start': p['start'], 'end': p['end'], 'stores': stores}
        sides = {'dearer': _("We are dearer"), 'cheaper': _("We are cheaper"), 'same': _("Same price"),
                 'stale': _("Old prices"), 'none': _("No competitor price")}
        rows = []
        for i, u in pairs:
            rows_of = seen.get((i, u), [])
            chain = prices.get((i, u))
            ours = _num(chain[0]) if chain and chain[0] is not None else None
            current = [r for r in rows_of if r['gap'] is not None]
            sales = sold.get((i, u), {})
            row = {'item_id': i, 'unit_id': u, 'item': info.get(i, {}).get('name', str(i)),
                   'item_code': info.get(i, {}).get('code'), 'unit': units.get(u, ''),
                   'dept': info.get(i, {}).get('dept') or '', 'price_today': ours, 'badges': {}, 'tones': {},
                   'tone': None, 'gap_pct': None, 'sales30': sales.get('sales'), 'qty30': sales.get('qty'),
                   'change_pct': sales.get('change'), 'rank_text': sales.get('rank') and _(
                       "%(rank)s of %(count)s", rank=sales['rank'], count=sales['of'])}
            for code in shops:
                theirs = next((r for r in rows_of if r['competitor_id'] == code), None)
                key = f'shop_{code}'
                row[key] = None
                if theirs is None:
                    continue
                if theirs['stale']:
                    row['badges'][key] = _("stale")
                    continue
                if theirs.get('on_offer'):
                    row['badges'][key] = _("on offer")
                    continue
                row[key] = theirs['price']
                if ours is not None and theirs['price'] < ours - SAME_PRICE:
                    row['tones'][key] = 'bad'
            if current and ours is not None:
                best = min(current, key=lambda r: (r['price'], r['competitor']))
                gap = ours - best['price']
                row['gap_pct'] = round(gap / best['price'] * 100, 1)
                if gap >= SAME_PRICE:
                    side, row['tone'] = 'dearer', 'bad'
                    row['verdict'] = _("%(store)s is cheaper by %(gap)s EGP", store=best['competitor'],
                                       gap=f'{gap:,.2f}')
                elif gap <= -SAME_PRICE:
                    side, row['tone'] = 'cheaper', 'good'
                    row['verdict'] = _("We are the cheapest, by %(gap)s EGP", gap=f'{-gap:,.2f}')
                else:
                    side = 'same'
                    row['verdict'] = _("The same price as %(store)s", store=best['competitor'])
                row['zaki'] = self._market_card_zaki(side, gap, best, row)
            elif any(r['stale'] for r in rows_of):
                side, row['tone'] = 'stale', 'warn'
                row['verdict'] = _("Its competitor prices are too old to compare")
                row['zaki'] = _("Its competitor prices are more than %(days)s days old: I do not compare them.",
                                days=STALE_DAYS)
            else:
                side = 'none'
                row['verdict'] = (_("Only an offer at a competitor: not compared") if rows_of
                                  else _("No competitor price yet: look it up in «Their products and ours»"))
                row['zaki'] = (_("A competitor has it on offer only: a price for now, so I do not compare it.")
                               if rows_of else _("No competitor price is linked to it yet. Look it up under «Their "
                                                 "products and ours»: if one of theirs is the same, link it."))
            row['side'], row['side_label'] = side, sides[side]
            row['drill'] = (drill('all', item_id=i, unit_id=u) if rows_of
                            else _drill('item', item_id=i, unit_id=u, **period))
            rows.append(row)
        # The biggest gap first, either way; then the items with only old prices, then those with none.
        rows.sort(key=lambda r: (r['gap_pct'] is None, -abs(r['gap_pct'] or 0),
                                 r['side'] != 'stale', r['item'], r['unit_id']))
        columns = [_column('item', _("Item"), 'wrap'), _column('unit', _("Unit"), 'text'),
                   _column('price_today', _("Our price"), 'money'),
                   *(_column(f'shop_{code}', labels.get(code, code), 'money') for code in shops),
                   _column('verdict', _("Cheapest"), 'text')]
        for row in rows:
            row['drills'] = dict.fromkeys(key for key, _l, _k in columns)
        counts = {side: sum(1 for r in rows if r['side'] == side) for side in sides}
        compared = counts['dearer'] + counts['cheaper'] + counts['same']
        section = _table('market_items', title, columns, rows, sub=_(
            "%(count)s items, %(compared)s of them with a competitor price to compare; the biggest gap first; red "
            "where a competitor sells it cheaper; click a card for its sales", count=len(rows), compared=compared),
            empty=_("Pick a department above to see every item of it, or look an item up by name or barcode.")
            if not (dept or term) else _("No item found."))
        section['filter_by'] = 'side_label'
        section['filter_values'] = [{'value': sides[side], 'count': counts[side]} for side in sides if counts[side]]
        # The page opens on where we are dearer.
        section['filter_default'] = sides['dearer'] if counts['dearer'] else None
        section['cards'] = {
            'title': 'item', 'tags': ['item_code', 'unit'] + ([] if dept else ['dept']),
            'big': [_column('price_today', _("Our price"), 'money')],
            'facts': [column for column in columns if column[0].startswith('shop_')],
            'note': 'verdict', 'page_size': DEPT_PAGE, 'search': True, 'zaki': True,
            'more_title': _("Its sales, the last %(days)s days", days=SALES_WINDOW),
            'more': [_column('sales30', _("Sales"), 'amount'),
                     _column('change_pct', _("Against the %(days)s days before", days=SALES_WINDOW), 'delta'),
                     _column('rank_text', _("Its rank in the department"), 'text'),
                     _column('qty30', _("Quantity sold"), 'num')],
        }
        return section

    def _market_card_sales(self, cur, last, stores, ids):
        """{(item, unit): {'sales', 'qty', 'change', 'rank', 'of'}}: what each item sold in the last
        SALES_WINDOW days to `last`, the change against the SALES_WINDOW days before as a share of
        those, and its rank by those sales among its department's items, 1 the best seller."""
        if not ids:
            return {}
        mid = last - timedelta(days=SALES_WINDOW)
        params = {'ids': list(ids), 'last': last, 'mid': mid, 'start': mid - timedelta(days=SALES_WINDOW),
                  'stores': stores}
        cur.execute(f"""
            SELECT item_id, unit_id,
                   sum(CASE WHEN business_day > %(mid)s THEN sales_value - return_value ELSE 0 END),
                   sum(CASE WHEN business_day > %(mid)s THEN sold_qty - returned_qty ELSE 0 END),
                   sum(CASE WHEN business_day <= %(mid)s THEN sales_value - return_value ELSE 0 END)
            FROM sales_day_item
            WHERE business_day > %(start)s AND business_day <= %(last)s AND item_id = ANY(%(ids)s)
                  {self._where_store(stores)}
            GROUP BY 1, 2""", params)  # nosec B608 # SQL constants only; values are %(name)s params
        out = {}
        for i, u, sales, qty, before in cur.fetchall():
            sales, before = float(sales or 0), float(before or 0)
            out[i, u] = {'sales': _num(sales), 'qty': _num(qty or 0, 3),
                         'change': round((sales - before) / before * 100, 1) if before > 0 else None}
        cur.execute("SELECT item_id, dept_id FROM item WHERE item_id = ANY(%s)", (list(ids),))
        dept_of = dict(cur.fetchall())
        depts = sorted({d for d in dept_of.values() if d is not None})
        if depts:
            cur.execute("SELECT dept_id, count(*) FROM item WHERE dept_id = ANY(%s) GROUP BY 1", (depts,))
            size = dict(cur.fetchall())
            cur.execute(f"""
                SELECT i.dept_id, s.item_id, sum(s.sales_value - s.return_value)
                FROM sales_day_item s JOIN item i USING (item_id)
                WHERE s.business_day > %(mid)s AND s.business_day <= %(last)s AND i.dept_id = ANY(%(depts)s)
                      {self._where_store(stores)}
                GROUP BY 1, 2""", {**params, 'depts': depts})  # nosec B608 # SQL constants only; values are %(name)s params
            by_dept = {}
            for d, i, sales in cur.fetchall():
                by_dept.setdefault(d, {})[i] = float(sales or 0)
            for (i, u), figures in out.items():
                d = dept_of.get(i)
                mine = by_dept.get(d, {}).get(i, 0)
                if d is not None and mine > 0:
                    figures['rank'] = 1 + sum(1 for value in by_dept[d].values() if value > mine)
                    figures['of'] = size.get(d, 0)
        return out

    def _market_card_zaki(self, side, gap, best, row):
        """What Zaki says of an item card: the card's own figures, a suggestion and never a change."""
        _ = self.env._
        change = row['change_pct']
        store, money = best['competitor'], f'{abs(gap):,.2f}'
        if side == 'dearer':
            if change is not None and change <= -DROP_PCT:
                return _("Its sales fell %(change)s%% against the %(days)s days before, and %(store)s sells it "
                         "%(gap)s EGP cheaper: shoppers may be buying it there. At %(price)s EGP we would match "
                         "it.", change=abs(change), days=SALES_WINDOW, store=store, gap=money, price=f"{best['price']:,.2f}")
            if change is not None and change >= 0:
                return _("It sells well (%(change)s%% against the %(days)s days before) though %(store)s is "
                         "%(gap)s EGP cheaper: shoppers do not seem to mind. No need to lower it now.",
                         change=f'+{change}', days=SALES_WINDOW, store=store, gap=money)
            return _("%(store)s sells it %(gap)s EGP cheaper (%(pct)s%%). At %(price)s EGP we would match it.",
                     store=store, gap=money, pct=row['gap_pct'], price=f"{best['price']:,.2f}")
        if side == 'cheaper':
            room = best['price'] - UNDERCUT - row['price_today']
            if room > 0:
                return _("We are the cheapest, by %(gap)s EGP. It could rise %(room)s EGP and stay under "
                         "%(store)s.", gap=money, room=f'{room:,.2f}', store=store)
            return _("We are the cheapest, by %(gap)s EGP: one to tell shoppers about.", gap=money)
        return _("The same price as %(store)s.", store=store)

    def _market_offer_cards(self, found, drill):
        """The competitors' offers on their own: a price struck through before it, for now, so never set against ours; the biggest
        discount first. Each opens the item at every competitor's price."""
        _ = self.env._
        rows = []
        for r in self._market_picked(found['chain'], 'offer'):
            regular = r['regular_price']
            rows.append({**r, 'discount_pct': round((regular - r['price']) / regular * 100, 1), 'tone': 'warn',
                         'drill': drill('all', item_id=r['item_id'], unit_id=r['unit_id'])})
        rows.sort(key=lambda r: (-r['discount_pct'], r['item'], r['competitor']))
        columns = [_column('item', _("Item"), 'wrap'), _column('competitor', _("Competitor"), 'text'),
                   _column('price', _("Offer price"), 'money'), _column('regular_price', _("Before the offer"), 'money'),
                   _column('price_today', _("Our price"), 'money'), _column('discount_pct', _("Their discount"), 'pct'),
                   _column('seen_on', _("Seen on"), 'date'), _column('area', _("Their branch"), 'text')]
        for row in rows:
            row['drills'] = dict.fromkeys(key for key, _l, _k in columns)
        section = _table('market_offers', _("Competitors' offers"), columns, rows, sub=_(
            "prices for now, struck-through price before them: shown here and not set against ours, so no decision "
            "is taken on an offer; the biggest discount first"), empty=_("No competitor has an offer on our items now."))
        section['cards'] = {
            'title': 'item', 'tags': ['competitor', 'area'], 'price': {'now': 'price', 'was': 'regular_price'},
            'big': [_column('price_today', _("Our price"), 'money'), _column('discount_pct', _("Their discount"), 'pct')],
            'facts': [_column('seen_on', _("Seen on"), 'date'), _column('unit', _("Unit"), 'text')],
            'badge': _("Offer"), 'search': True, 'page_size': DEPT_PAGE,
        }
        return section

    def _market_intro(self, found, items, waiting):
        """Zaki's words when the page opens: what the page is, and the three steps with how far the linking is."""
        _ = self.env._
        competitors = sorted({c for c in found['offered'].values()})
        sold = [r for r in items if (r['sales'] or 0) > 0]
        text = _(
            "These are the competitors' prices against ours. Every night the collector reads their sites, each for "
            "one branch or area, and any competitor you add with a sheet of your own counts too. Each of their "
            "products is linked to one of our items by its barcode, or by its name and size once you approve it, "
            "and set against the chain's price today. Green means we are cheaper, red that we are dearer. Their "
            "offers have a tab of their own and are not compared, and a price older than %(days)s days is not "
            "compared either. Rest on any card and I will read it for you.", days=STALE_DAYS)
        return {
            'title': _("Hello, I am Zaki. These are the competitors' prices against ours."),
            'text': text,
            'steps': [
                {'label': _("The prices came"), 'sub': _("%(count)s competitors", count=len(competitors)),
                 'state': 'done' if competitors else 'todo'},
                {'label': _("Link them to our items"), 'sub': _("%(count)s suggestions waiting for you", count=waiting),
                 'state': 'now' if waiting else 'done', 'tab': 'links'},
                {'label': _("Compare and act"), 'sub': _("this page"), 'state': 'now' if not waiting else 'todo',
                 'tab': 'compare'},
            ],
            'progress': {'label': _("%(linked)s of our items sold in the period are compared", linked=len(sold)),
                         'linked': len(sold)},
        }

    def _market_summary(self, chain, items, drill, p):
        """The page's first row of cards: an item at a time, cheaper, dearer or level, and the old
        prices. The offers are in a tab of their own."""
        _ = self.env._
        band = _("Summary")
        compared = len(items)
        cheaper = self._market_items_picked(items, 'items_cheaper')
        dearer = self._market_items_picked(items, 'items_dearer')
        same = self._market_items_picked(items, 'items_same')
        average = round(sum(r['gap_pct'] for r in dearer) / len(dearer), 1) if dearer else None
        stale = self._market_picked(chain, 'stale')
        share = round(len(cheaper) / compared * 100) if compared else 0
        return [
            {**_kpi('items_cheaper', _("We are cheaper on"), len(cheaper), kind='int', drill=drill('items_cheaper'),
                    sub=_("items, of %(count)s compared · %(share)s%%", count=compared, share=share),
                    tone='good' if cheaper else None,
                    hint=_("Our items whose chain price today is under every competitor's current price.")),
             'band': band},
            {**_kpi('items_dearer', _("We are dearer on"), len(dearer), kind='int', drill=drill('items_dearer'),
                    sub=_("items, by %(pct)s on average than the cheapest", pct=_fmt_pct(average, signed=True))
                    if dearer else _("items"), tone='bad' if dearer else None,
                    hint=_("Our items that at least one competitor sells cheaper today; the average is how much "
                           "dearer than the cheapest of them, as a share of its price.")),
             'band': band},
            {**_kpi('items_same', _("Same price"), len(same), kind='int', drill=drill('items_same'),
                    sub=_("items, not cheaper anywhere and no competitor under us")), 'band': band},
            {**_kpi('stale', _("Stale prices"), len(stale), kind='int', drill=drill('stale'),
                    tone='warn' if stale else None,
                    sub=_("seen more than %(days)s days before %(day)s: not compared", days=STALE_DAYS, day=p['last'])),
             'band': band},
        ]

    def _market_rivals(self, found, chain, drill, pulled):
        """A card per competitor: how much cheaper or dearer than us on
        average over the items compared with it, on how many we are cheaper and dearer, when its prices
        were pulled; and, last, adding a competitor by hand with a sheet. Each count opens the prices it counted."""
        _ = self.env._
        names, areas = found['offered'], found['areas']
        at = {row['competitor']: row['at'] for row in pulled}
        shown = sorted({r['competitor_id'] for r in chain} | ({found['rival']} if found.get('rival') else set()),
                       key=lambda c: names.get(c, c))
        rows = []
        for competitor in shown:
            current = self._market_picked(chain, 'current', competitor)
            average = round(sum(r['gap_pct'] for r in current) / len(current), 1) if current else None
            if average is None:
                headline = _("Nothing compared yet")
            elif average > 0:
                headline = _("Cheaper than us by %(pct)s", pct=_fmt_pct(average))
            elif average < 0:
                headline = _("Dearer than us by %(pct)s", pct=_fmt_pct(-average))
            else:
                headline = _("The same as us")
            cheaper = len(self._market_picked(chain, 'cheaper', competitor))
            dearer = len(self._market_picked(chain, 'dearer', competitor))
            rows.append({
                'competitor': competitor, 'name': names.get(competitor, competitor), 'area': areas.get(competitor) or '',
                'pulled': at.get(competitor), 'average': average, 'headline': headline,
                'zaki': _("Of the %(compared)s items compared with %(name)s, we are cheaper on %(cheaper)s and dearer on "
                          "%(dearer)s: %(headline)s on average. Click a count for its items.", compared=len(current),
                          name=names.get(competitor, competitor), cheaper=cheaper, dearer=dearer,
                          headline=headline.lower()) if current else _(
                    "Nothing of %(name)s is compared yet: link its products to ours under «Their products and ours».",
                    name=names.get(competitor, competitor)),
                'tone': 'bad' if average and average > 0 else 'good' if average and average < 0 else None,
                'cheaper': cheaper, 'dearer': dearer,
                'same': len(self._market_picked(chain, 'same', competitor)), 'compared': len(current),
                'drills': {'cheaper': drill('cheaper', competitor), 'dearer': drill('dearer', competitor),
                           # The card itself opens its every price against ours.
                           'all': drill('all', competitor)},
            })
        return {'key': 'rivals', 'kind': 'rivals', 'title': _("Each competitor"), 'span': 12, 'rows': rows,
                'sub': _("on average over the items compared with it, and on how many we are cheaper or dearer"),
                'add': {'label': _("+ Add a competitor"),
                        'sub': _("its name and a sheet of its prices: xlsx, xls, csv or pdf"),
                        'action': 'retail_smart_sales.action_retail_sales_market_upload'}}

    def _market_watch(self, kind, items, p, stores, drill):
        """The risk or the opportunity as a box of sentences: the first NAMED items, each opening the
        item at every competitor's price, and the box's own count opening them all."""
        _ = self.env._
        picked = self._market_items_picked(items, kind)
        notes = []
        for r in picked[:NAMED]:
            if kind == 'risk':
                text = _("%(item)s: %(gap)s EGP dearer than %(store)s (%(pct)s)", item=r['item'], gap=r['gap'],
                         store=r['cheapest_store'], pct=_fmt_pct(r['gap_pct'], signed=True))
            else:
                text = _("%(item)s: %(gap)s EGP under every competitor; it could rise %(room)s EGP and stay the "
                         "cheapest, about %(gain)s EGP on the period's quantity", item=r['item'], gap=-r['gap'],
                         room=r['room'], gain=r['gain'])
            notes.append({'tone': 'bad' if kind == 'risk' else 'good', 'area': None, 'text': text,
                          'impact': 0, 'page': None,
                          'drill': drill('all', item_id=r['item_id'], unit_id=r['unit_id'], stores=stores)})
        if len(picked) > NAMED:
            notes.append({'tone': 'info', 'area': None, 'text': _("All %(count)s", count=len(picked)), 'impact': 0,
                          'page': None, 'drill': drill(kind)})
        if kind == 'risk':
            title = _("Risk: %(count)s of our best sellers are cheaper elsewhere", count=len(picked))
            sub = _("of the %(top)s items compared that sold most in the period, those a competitor sells cheaper",
                    top=RISK_TOP)
            empty = _("None of our best sellers is cheaper at a competitor.")
        else:
            gain = _num(sum(r['gain'] for r in picked))
            title = _("Opportunity: %(count)s items could rise and stay the cheapest, about %(gain)s EGP",
                      count=len(picked), gain=gain)
            sub = _("under every competitor by %(pct)s%% or more; the price could rise to %(under)s EGP under the "
                    "cheapest of them; the gain on the quantity sold in the period", pct=OPPORTUNITY_PCT, under=UNDERCUT)
            empty = _("No item is far enough under every competitor.")
        return _notes(kind, title, notes or [{'tone': 'info', 'area': None, 'text': empty, 'impact': 0,
                                              'page': None, 'drill': None}], sub=sub, span=6)

    def _market_stores(self, found, p, stores):
        """One row an item, one column a store: Retail Chain at the chain's price
        today, then every competitor with a current price on the page, none named in the code. Then
        the cheapest and the dearest store, the spread between them, and where we stand: our rank
        among the stores with a price (1 = cheapest) and our gap to the cheapest.

        A store with no current price for the item has an empty cell saying stale or none, never 0,
        and is left out of the cheapest, the dearest, the spread and the rank. The prices are not
        sums of anything: their cells open nothing (drills None), the row opens the item at every
        price, the sales open what was sold."""
        _ = self.env._
        ours = ('retail', _("Retail Chain"))
        names = found['competitors']
        current = sorted({r['competitor_id'] for r in found['chain']},
                         key=lambda c: names.get(c, c))
        shops = [ours] + [(c, names.get(c, c)) for c in current]
        by_item = {}
        for r in found['chain']:
            by_item.setdefault((r['item_id'], r['unit_id']), []).append(r)
        rows = []
        for (item, unit), seen in by_item.items():
            first = seen[0]
            price = {'retail': first['price_today']}
            missing = {}
            for r in seen:
                if r['stale']:
                    missing.setdefault(r['competitor_id'], _("stale"))
                else:
                    price[r['competitor_id']] = r['price']
            priced = sorted(((value, code) for code, value in price.items() if value is not None),
                            key=lambda t: (t[0], t[1] != 'retail'))
            label = dict(shops)
            row = {
                'item': first['item'], 'item_code': first['item_code'], 'unit': first['unit'], 'sales': first['sales'],
                **{f'shop_{code}': price.get(code) for code, _n in shops},
                'badges': {f'shop_{code}': missing.get(code, _("none")) for code, _n in shops
                           if price.get(code) is None},
                **dict.fromkeys(('cheapest_store', 'cheapest', 'dearest_store', 'dearest', 'spread', 'spread_pct',
                                 'rank', 'our_gap', 'our_gap_pct')),
                'tones': {}, 'tone': None,
                'drill': _drill('market_prices', filter='all', competitor=None, item_id=item, unit_id=unit,
                                stores=stores),
            }
            if priced:
                (low, low_code), (high, high_code) = priced[0], priced[-1]
                row.update({'cheapest_store': label[low_code], 'cheapest': low,
                            'dearest_store': label[high_code], 'dearest': high})
                if len(priced) > 1 and high > low:
                    row['spread'] = _num(high - low)
                    row['spread_pct'] = round((high - low) / low * 100, 1)
                    row['tones'] = {f'shop_{low_code}': 'good', f'shop_{high_code}': 'bad'}
            mine = price.get('retail')
            if mine is not None and priced:
                row['rank'] = 1 + sum(1 for value, _c in priced if value < mine)
                row['our_gap'] = _num(mine - priced[0][0])
                row['our_gap_pct'] = round((mine - priced[0][0]) / priced[0][0] * 100, 1)
                row['tone'] = 'bad' if row['rank'] > 1 else 'good' if len(priced) > 1 else None
            row['drills'] = {key: None for key in (*(f'shop_{c}' for c, _n in shops), 'cheapest', 'dearest', 'spread',
                                                   'rank', 'our_gap')}
            row['drills']['sales'] = _drill('item', item_id=item, unit_id=unit, start=p['start'], end=p['end'],
                                            stores=stores)
            rows.append(row)
        rows.sort(key=lambda r: (-(r['sales'] or 0), r['item']))
        columns = [
            _column('item', _("Item"), 'wrap'), _column('unit', _("Unit"), 'text'),
            _column('sales', _("Our sales"), 'amount'),
            *(_column(f'shop_{code}', name, 'money') for code, name in shops),
            _column('cheapest_store', _("Cheapest at"), 'text'), _column('cheapest', _("Cheapest price"), 'money'),
            _column('dearest_store', _("Dearest at"), 'text'), _column('dearest', _("Dearest price"), 'money'),
            _column('spread', _("Spread EGP"), 'money'), _column('spread_pct', _("Spread %"), 'pct'),
            _column('rank', _("Our rank"), 'int'), _column('our_gap', _("Above the cheapest EGP"), 'money'),
            _column('our_gap_pct', _("Above the cheapest %"), 'pct'),
        ]
        section = _table('stores', _("Every store's price, item by item"), columns, rows, sub=_(
            "Retail Chain at the chain's price today against each store's newest price not older than %(days)s days; "
            "green the cheapest, red the dearest; our rank among the stores with a price, 1 the cheapest; most sold "
            "first; click a row for each branch's own price", days=STALE_DAYS))
        # Paper is narrower than the screen: the stores, then who is cheapest and dearest and where we stand.
        section['print'] = ['item', *(f'shop_{code}' for code, _n in shops), 'cheapest_store', 'dearest_store',
                            'spread_pct', 'rank']
        return section

    def _market_collection(self, cur, competitors):
        """Each competitor's site as the collector's newest run found it: read, off, forbidden by
        its terms, or blocked and why. What the collector read is not in any invoice: it opens nothing."""
        _ = self.env._
        statuses = self._market_statuses()
        cur.execute("SELECT competitor_id, kind FROM market_competitor")
        kinds = dict(cur.fetchall())
        rows = [{'competitor': competitors.get(c, c),
                 'kind': _("Delivery app") if kinds.get(c) == 'delivery_app' else _("Chain"),
                 'status': statuses.get(status, status), 'day': day.isoformat(), 'message': message or '',
                 'tone': 'bad' if status in ('blocked', 'failed', 'robots_unreadable') else None}
                for c, (status, message, day) in sorted(self._market_site_runs(cur).items(),
                                                        key=lambda kv: competitors.get(kv[0], kv[0]))]
        return _table('collection', _("Each competitor's site on the collector's newest run"), [
            _column('competitor', _("Competitor"), 'text'), _column('kind', _("Kind"), 'text'),
            _column('status', _("Site"), 'text'), _column('day', _("Run of"), 'date'),
            _column('message', _("Why"), 'wrap'),
        ], rows, sub=_("a site is read only once its terms allow it or its owner's permission is recorded; one "
                       "that turns the collector away is left alone for the day"))

    def _market_reason(self, status, message):
        """Why a night's run did not finish, in words a manager can act on: the
        cell printed the collector's own text --. The cause is read
        out of it, and the pages that answered and those that returned an error are counted; the
        text itself stays on the run, in the sales database, for whoever fixes the collector."""
        _ = self.env._
        text = message or ''
        lowered = text.lower()
        if status == 'robots_unreadable':
            why = _("the site's rules for robots could not be read, so it was left alone")
        elif status == 'blocked' or re.search(r'\b(403|429|captcha|challenge)\b', lowered):
            why = _("the site turned the collector away")
        elif 'timeout' in lowered or 'timed out' in lowered:
            why = _("the site stopped answering")
        elif 'connection' in lowered or 'name or service' in lowered or 'resolve' in lowered:
            why = _("the site could not be reached")
        else:
            why = _("the collector met an error it does not know")
        answered = sum(int(n) for n in re.findall(r'(\d+) ok\b', text))
        errors = sum(int(n) for n in re.findall(r'(\d+) http_\d+', text))
        if answered or errors:
            return _("Stopped early: %(why)s. %(answered)s pages answered, %(errors)s returned an "
                     "error.", why=why, answered=answered, errors=errors)
        return _("Stopped: %(why)s.", why=why)

    def _market_nights(self, cur, competitors, chain=()):
        """What the collector pulled from each site, night by night: the pages it read, the prices it
        found and the new ones, the pages that gave no price, and anything that went wrong. The two
        last columns are today's: how many of the site's products are linked to ours, and compared."""
        _ = self.env._
        statuses = self._market_statuses()
        cur.execute("""
            SELECT s.run_id, to_char(coalesce(r.finished_at, r.started_at) AT TIME ZONE 'Africa/Cairo',
                                     'YYYY-MM-DD HH24:MI'),
                   s.competitor_id, s.status, coalesce(s.pages, 0), coalesce(s.prices_read, 0),
                   coalesce(s.prices_new, 0), coalesce(s.message, '')
            FROM market_run_source s JOIN market_run r USING (run_id)
            WHERE s.source = 'site' AND s.competitor_id IS NOT NULL AND s.status <> 'disabled'
              AND s.run_id IN (SELECT run_id FROM market_run ORDER BY run_id DESC LIMIT %s)
            ORDER BY s.run_id DESC, s.competitor_id""", (NIGHTS,))
        found = cur.fetchall()
        # Linked by name (approved) and by barcode alike.
        linked = {}
        for link in self.env['retail.sales.market.link'].sudo().search([('state', '=', 'approved')]):
            linked[link.competitor] = linked.get(link.competitor, 0) + 1
        for competitor, _key in self._market_barcode_links(cur):
            linked[competitor] = linked.get(competitor, 0) + 1
        compared = {}
        for row in chain:
            compared[row['competitor_id']] = compared.get(row['competitor_id'], 0) + 1
        rows = []
        for _run, night, code, status, pages, read, new, message in found:
            no_price = sum(int(n) for n in re.findall(r'(\d+) no_price', message))
            failed = status in ('blocked', 'failed', 'stopped', 'robots_unreadable')
            rows.append({
                'night': night, 'competitor': competitors.get(code, code), 'status': statuses.get(status, status),
                'pages': pages, 'prices': read, 'new': new, 'no_price': no_price,
                'linked': linked.get(code, 0), 'compared': compared.get(code, 0),
                'message': self._market_reason(status, message) if failed else '',
                'tone': 'bad' if failed else 'warn' if pages and no_price * 2 > pages else None})
        return _table('nights', _("What the collector pulled, night by night"), [
            _column('night', _("Night"), 'text'), _column('competitor', _("Competitor"), 'text'),
            _column('status', _("Site"), 'text'), _column('pages', _("Pages read"), 'int'),
            _column('prices', _("Prices found"), 'int'), _column('new', _("New prices"), 'int'),
            _column('no_price', _("Pages with no price"), 'int'), _column('linked', _("Linked to ours"), 'int'),
            _column('compared', _("Compared"), 'int'), _column('message', _("What went wrong"), 'wrap'),
        ], rows, sub=_("the last %(count)s runs; red where the site stopped the collector, orange where most "
                       "pages gave no price. Linked and compared are as they stand today.", count=NIGHTS),
            empty=_("The collector has not read a site yet."))

    # ------------------------------------------------------------------ Zaki

    def _advise_market(self, data):
        """Zaki's suggestions on the page: only ever
        suggestions -- no price changes by itself. Each opens what it speaks of."""
        _ = self.env._
        notes = []
        counts = data.get('market_items') or {}
        watch = data.get('market_watch') or {}
        picks, risk_drill = watch.get('risk') or ([], None)
        risk = picks[0] if picks else None
        if counts.get('risk') and risk:
            notes.append(_note('bad', _("Competitors"), _(
                "%(count)s of our best sellers are cheaper at a competitor. The biggest: %(item)s, %(gap)s EGP dearer "
                "than %(store)s; at %(price)s EGP we would match it.", count=counts['risk'], item=risk['item'],
                gap=risk['gap'], store=risk['cheapest_store'], price=risk['cheapest']),
                impact=risk['sales'], drill=risk_drill))
        picks, chance_drill = watch.get('opportunity') or ([], None)
        chance = picks[0] if picks else None
        if counts.get('opportunity') and chance:
            notes.append(_note('good', _("Competitors"), _(
                "We are under every competitor on %(item)s by %(gap)s EGP: it could rise %(room)s EGP and stay the "
                "cheapest, about %(gain)s EGP more on the period's quantity. %(count)s items are like it.",
                item=chance['item'], gap=-chance['gap'], room=chance['room'], gain=chance['gain'],
                count=counts['opportunity']), impact=chance['gain'], drill=chance_drill))
        rivals = next((s for s in data['sections'] if s['key'] == 'rivals'), None)
        for rival in rivals['rows'] if rivals else ():
            if rival['dearer']:
                notes.append(_note('warn', _("Competitors"), _(
                    "We are dearer than %(name)s on %(count)s items, of %(compared)s compared.", name=rival['name'],
                    count=rival['dearer'], compared=rival['compared']), drill=rival['drills']['dearer']))
        offers, offers_drill = data.get('market_offer_count') or (0, None)
        if offers:
            notes.append(_note('info', _("Competitors"), _(
                "%(count)s competitor prices are offers for now, their price before the discount shown struck "
                "through: they are under «Competitors' offers», not compared, and no reason to change ours for "
                "good.", count=offers), drill=offers_drill))
        for name, reason in sorted((data.get('blocked') or {}).items()):
            notes.append(_note('warn', _("Competitors"), _(
                "%(name)s turned the price collector away on its last run (%(reason)s): its prices are shown as "
                "stale.", name=name, reason=reason)))
        stale = _kpi_of(data, 'stale')
        if stale and stale['value']:
            notes.append(_note('info', _("Competitors"), _(
                "%(count)s competitor prices are more than %(days)s days old: shown with their date, not compared. "
                "A competitor added by hand needs a new sheet.", count=stale['value'], days=STALE_DAYS),
                drill=stale['drill']))
        waiting = self.env['retail.sales.market.link'].sudo().search_count([('state', '=', 'pending')])
        if waiting:
            notes.append(_note('info', _("Competitors"), _(
                "%(count)s links of competitor products to our items wait for your approval under «Their products and ours».",
                count=waiting)))
        return notes
