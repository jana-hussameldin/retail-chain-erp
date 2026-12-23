"""Our products: the brands we make (Reva, Kheir El Reef) as a maker sees them in its own shops.

What each brand sold and its share of the True5 categories it competes on, the branches selling least
of them for their size, the products some branches never sell, today's price against what they really
sold at, the lines sold under the price of their day, ours running out and ours sitting unsold. The
advisor's rules for this page (`_advise_own`, below) read these figures and nothing else.

A brand's growth, like the owner card's, counts only the branches already selling when the days
compared began (`_comparable`): a new branch would read as the brand growing. Its sales count them all.
"""
from odoo import models

from ..advice.engine import WARN_BAD_COST, _kpi_of, _note, _rows_of
from ..core.sections import _column, _comma, _drill, _fmt_money, _fmt_pct, _kpi, _matrix, _num, _pct, _share, _table
from ..core.sql import OFFER_BRANCHES, OFFER_CASHIERS, PRICE_TOLERANCE, RUNS_OUT_WITHIN, STOCK_VALUE, STOCK_VAT

# Our stock not sold for this many days is money the factory has made and the shop is sitting on.
IDLE_DAYS = 60
# A brand's share of its category moving this many points either way is worth saying.
SHARE_MOVE = 1.0
# Our products laid out branch by branch, and each way of the movers.
OWN_MATRIX = 25
OWN_MOVERS = 10


def _like(word):
    """A keyword as an ILIKE pattern that matches the word itself, % and _ included."""
    return '%' + word.replace('\\', '\\\\').replace('%', '\\%').replace('_', '\\_') + '%'


class RetailSmartSalesOwn(models.AbstractModel):
    _inherit = 'retail.smart.sales'

    def _brand_items(self, cur):
        """Every brand with the items its keywords find. An item whose name matches two brands
        counts once, under the first brand in order, so the brands add up to «our products»."""
        out, taken = [], set()
        for brand in self.env['retail.sales.brand'].active_brands():
            cur.execute("SELECT item_id FROM item WHERE name ILIKE ANY(%s) ORDER BY item_id",
                        ([_like(word) for word in brand['keywords']],))
            ids = [r[0] for r in cur.fetchall() if r[0] not in taken]
            taken.update(ids)
            out.append((brand, ids))
        return out

    def _page_own(self, cur, p, stores, names):
        _ = self.env._
        brands = self._brand_items(cur)
        all_ids = sorted({i for _b, ids in brands for i in ids})
        period = {'start': p['start'], 'end': p['end']}
        sees_cost = self._sees_cost()
        args = {'start': p['start'], 'end': p['end'], 'stores': stores, 'ids': all_ids or [-1],
                'pstart': p['prev_start'], 'pend': p['prev_end'], 'tol': PRICE_TOLERANCE,
                'snap': self._stock_day(cur) or p['last']}
        cur.execute(f"""
            SELECT s.item_id, s.unit_id, s.sto_id, sum(s.sold_qty - s.returned_qty), sum(s.sales_value - s.return_value)
            FROM sales_day_item s
            WHERE s.business_day BETWEEN %(start)s AND %(end)s AND s.item_id = ANY(%(ids)s)
                  {self._where_store(stores, 's.sto_id')}
            GROUP BY 1, 2, 3""", args)  # nosec B608 # SQL constants only; values are %(name)s params
        sold = cur.fetchall()
        cur.execute(f"""
            SELECT s.item_id, s.sto_id, sum(s.sales_value - s.return_value) FROM sales_day_item s
            WHERE s.business_day BETWEEN %(pstart)s AND %(pend)s AND s.item_id = ANY(%(ids)s)
                  {self._where_store(stores, 's.sto_id')}
            GROUP BY 1, 2""", args)  # nosec B608 # SQL constants only; values are %(name)s params
        sold_prev = cur.fetchall()
        margin = self._margins(cur, p['start'], p['end'], stores, group='l.item_id', item_ids=all_ids)
        chain_margin = self._margins(cur, p['start'], p['end'], stores)
        cur.execute(f"""
            SELECT item_id, sum(balance) FROM stock_item WHERE item_id = ANY(%(ids)s)
                  {self._where_store(stores)} GROUP BY 1""", args)  # nosec B608 # SQL constants only; values are %(name)s params
        balance = dict(cur.fetchall())
        cur.execute(f"""
            SELECT count(*), coalesce(sum({STOCK_VALUE}), 0)
            FROM {self._netted_stock(cur, received_days=IDLE_DAYS)} stock_item {STOCK_VAT}
            WHERE {self._idle_where(IDLE_DAYS)} AND items && %(ids)s::int[] {self._where_store(stores)}""", args)  # nosec B608 # SQL constants only; values are %(name)s params
        idle_items, idle_value = cur.fetchone()
        totals = self._store_totals(cur, p['start'], p['end'], stores)
        store_net = {s: v['net'] or 0 for s, v in totals.items()}
        chain_net = sum(store_net.values())
        selling = sorted((s for s, net in store_net.items() if net > 0), key=lambda s: names.get(s, str(s)))
        prices = self._prices_today(cur, all_ids)
        info = self._items_info(cur, all_ids)
        units = self._units(cur)
        comparable = self._comparable(cur, p['prev_start'])
        # A day still being sold set against a whole one is no growth (the owner card says the same).
        compare = not p['partial']
        growth_hint = _("Growth counts only the branches already selling when the days compared began: a new "
                        "branch does not make our products look bigger.")
        # Under the price of the day it was sold on, the one comparison that is fair across a price
        # change: today's price would paint red every product whose price rose in the period.
        price_rows = self._own_prices(cur, stores, args, info, units, period)
        under_price = {(r['item_id'], r['unit_id']) for r in price_rows}
        by_a_cashier = {(r['item_id'], r['unit_id']) for r in price_rows if r['tone'] == 'warn'}

        sold_in = {}
        for i, u, sto, q, v in sold:
            if q > 0:
                sold_in.setdefault(i, set()).add(sto)
        kpis, products, per_branch = [], [], {}
        for brand, ids in brands:
            idset = set(ids)
            rows = [r for r in sold if r[0] in idset]
            b_net = sum(r[4] for r in rows)
            b_same = sum(r[4] for r in rows if r[2] in comparable)
            b_prev = sum(r[2] for r in sold_prev if r[0] in idset and r[1] in comparable)
            b_margin = self._margin_pct(self._margin_total({i: m for i, m in margin.items() if i in idset}))
            stores_net = {}
            for i, u, sto, q, v in rows:
                stores_net[sto] = stores_net.get(sto, 0) + v
                branch = per_branch.setdefault(sto, {'net': 0, 'brands': {}})
                branch['net'] += v
                branch['brands'][brand['id']] = branch['brands'].get(brand['id'], 0) + v
            top = max(stores_net, key=stores_net.get) if stores_net else None
            kpis.append(_kpi(f"brand_{brand['id']}", brand['name'], _num(b_net),
                             delta=_pct(b_same, b_prev) if compare else None,
                             # Marketing reads this page without the margin (core/access.py).
                             sub=_("%(share)s of chain sales · margin %(margin)s · %(branch)s",
                                   share=_fmt_pct(_share(b_net, chain_net)),
                                   margin=_fmt_pct(b_margin),
                                   branch=names.get(top, '—') if top is not None else '—') if sees_cost else
                             _("%(share)s of chain sales · %(branch)s", share=_fmt_pct(_share(b_net, chain_net)),
                               branch=names.get(top, '—') if top is not None else '—'),
                             drill=_drill('dept_items', item_ids=ids or [-1], title=brand['name'],
                                          stores=stores, **period), hint=growth_hint))
            products += self._own_products(
                brand, rows, sold_in, selling, margin, balance, prices, info, units, names,
                under_price, by_a_cashier, stores, period)

        prev_store = {}
        for i, sto, v in sold_prev:
            prev_store[sto] = prev_store.get(sto, 0) + v
        own_net = sum(v['net'] for v in per_branch.values())
        own_same = sum(v['net'] for s, v in per_branch.items() if s in comparable)
        own_prev = sum(v for s, v in prev_store.items() if s in comparable)
        own_share = _share(own_net, chain_net)
        own_margin = self._margin_pct(self._margin_total(margin))
        chain_pct = self._margin_pct(self._margin_total(chain_margin))
        kpis.insert(0, _kpi('own', _("Our products"), _num(own_net),
                            delta=_pct(own_same, own_prev) if compare else None,
                            sub=_("%(share)s of chain sales", share=_fmt_pct(own_share)),
                            drill=_drill('dept_items', item_ids=all_ids or [-1], title=_("Our products"),
                                         stores=stores, **period), hint=growth_hint))
        kpis.append(_kpi('margin', _("Our margin"), own_margin, kind='pct',
                         sub=_("the chain: %(margin)s", margin=_fmt_pct(chain_pct)), page='profit',
                         hint=_("(Our products' sales before tax − each line's own cost) ÷ the same sales before "
                                "tax, on the lines with a real cost, against the same for everything the chain "
                                "sells.")))
        kpis.append(_kpi('idle', _("Not sold for %(days)s days", days=IDLE_DAYS), _num(idle_value),
                         sub=_("%(count)s store items, at cost", count=idle_items),
                         tone='warn' if idle_value else None,
                         drill=_drill('stock_items', filter='idle', days=IDLE_DAYS, item_ids=all_ids or [-1],
                                      snap=args['snap'], stores=stores, **period)))

        branch_rows = self._own_branch_rows(selling, per_branch, prev_store, store_net, comparable,
                                            own_net, chain_net, compare, brands, all_ids, names, period)

        # The branch that sold most of ours, on top where the owner looks first, with its share of
        # all we sold.
        top = branch_rows[0] if branch_rows and branch_rows[0]['net'] else None
        if top:
            kpis.insert(1, _kpi('top_branch', _("Top branch for ours"), top['name'], kind='text',
                                sub=_("%(value)s EGP · %(share)s of ours", value=_fmt_money(top['net']),
                                      share=_fmt_pct(_share(top['net'], own_net))),
                                drill=top['drill'], tone='good'))
        matrix = self._own_matrix(sold, info, selling, names, stores, period, own_net)
        movers = self._own_movers(cur, p, stores, all_ids)
        discounts = self._discount_table(self._discount_runs(cur, p, stores, item_ids=all_ids or [-1]),
                                         'own_discounts', _("Our discounts and what they did"))

        brand_columns = [_column(f"brand_{b['id']}", b['name'], 'amount') for b, _ids in brands]
        # How much of the chain's margin rests on a cost that cannot be right: Zaki reads ours against
        # the chain's only when that share is small.
        chain_bad = _share(sum(m['bad'] for m in chain_margin.values()),
                           sum(m['lines'] for m in chain_margin.values()))
        return {'kpis': kpis, 'facts': {'own_share': own_share, 'chain_margin': chain_pct, 'chain_bad': chain_bad},
                'sections': [
            _table('branches', _("Our products in every branch"), [
                _column('name', _("Branch"), 'text'), _column('net', _("Net sales"), 'amount'),
                _column('share_of_branch', _("Of the branch"), 'pct'),
                _column('growth', self._compared(p)['vs'], 'delta'),
                _column('opportunity', _("At the chain's share"), 'amount')] + brand_columns,
                branch_rows, span=6,
                sub=_("the branch selling most of them in green, the least in red; at the chain's share: what "
                      "the branch would sell more if ours were the same share of its sales as of the chain's")),
            _table('shares', _("Our share of the categories we sell in"), [
                _column('brand', _("Brand"), 'badge'), _column('category', _("Category"), 'text'),
                _column('ours', _("Ours"), 'amount'), _column('category_sales', _("The category"), 'amount'),
                _column('share', _("Our share"), 'pct'), _column('share_prev', self._compared(p)['title'], 'pct'),
            ], self._own_shares(cur, p, stores, brands, sold, sold_prev), span=6,
                sub=_("the True5 category, the shelf the others are on; green: our share grew by %(points)s points "
                      "or more, red: it fell as much; a category where only ours sold is left out",
                      points=SHARE_MOVE)),
            self._dept_units(cur, p, stores, _("Our products in each department"), item_ids=all_ids or [-1],
                             key='own_units', what=_("Our products")),
            matrix, movers,
            dict(_table('products', _("Every product: the price on the system today and what it really sold at"), [
                _column('brand', _("Brand"), 'badge'), _column('name', _("Product"), 'text'),
                _column('price_today', _("Price today"), 'money'), _column('avg_price', _("Sold at"), 'money'),
                _column('gap', _("Gap"), 'signed_money'), _column('qty', _("Quantity"), 'num'),
                _column('net', _("Net sales"), 'amount'), _column('margin_pct', _("Margin"), 'pct'),
                _column('top_branch', _("Top branch"), 'text'),
                _column('missing', _("Branches not selling it"), 'int'), _column('balance', _("Balance"), 'num'),
            ], products, sub=_("sold at = net sales ÷ quantity, discounts included; red: sold under the price of "
                               "its day by a cashier, not as an offer; «Two prices»: the branches charge it at "
                               "more than one price today")), filter_by='brand'),
            _table('running_out', _("Ours running out"), [
                _column('name', _("Branch"), 'text'), _column('item', _("Product"), 'text'),
                _column('balance', _("Balance"), 'num'), _column('per_day', _("Sold a day"), 'num'),
                _column('days_left', _("Days left"), 'num'), _column('value_a_day', _("Sales a day"), 'amount'),
            ], self._runs_out_rows(cur, p, stores, names, item_ids=all_ids or [-1]), span=6,
                sub=_("red: nothing left while customers still ask for it")),
            _table('prices', _("Sold under the price of the day"), [
                _column('name', _("Product"), 'text'), _column('unit', _("Unit"), 'text'),
                _column('below', _("Lines under the price"), 'int'), _column('of_lines', _("Of its lines"), 'pct'),
                _column('lost', _("Discount value"), 'amount'), _column('cashiers', _("Cashiers"), 'int'),
                _column('branches', _("Branches"), 'int'), _column('verdict', _("Offer or discount"), 'text'),
            ], price_rows, span=6,
                sub=_("against the price True5 had for that day; %(cashiers)s cashiers or %(branches)s branches at "
                      "the same price read as an offer", cashiers=OFFER_CASHIERS, branches=OFFER_BRANCHES)),
            discounts,
            self._branch_prices(cur, p, stores, names, key='own_branch_prices', item_ids=all_ids or [-1]),
        ]}

    def _own_products(self, brand, rows, sold_in, selling, margin, balance, prices, info, units,
                      names, under_price, by_a_cashier, stores, period):
        """One brand's products on the page, best sellers first: each at today's price and the
        period's average, where it sells most, and the branches that sell none of it."""
        _ = self.env._
        by_item = {}
        for i, u, sto, q, v in rows:
            cell = by_item.setdefault((i, u), {'qty': 0, 'net': 0, 'stores': {}})
            cell['qty'] += q
            cell['net'] += v
            cell['stores'][sto] = cell['stores'].get(sto, 0) + q
        products = []
        for (i, u), cell in sorted(by_item.items(), key=lambda kv: -kv[1]['net']):
            if cell['qty'] <= 0:
                continue
            price = prices.get((i, u))
            today = {round(float(pr), 2) for key, (pr, _at) in prices.items()
                     if key[0] == i and key[1] == u and pr is not None}
            avg = cell['net'] / cell['qty']
            top_sto = max(cell['stores'], key=cell['stores'].get)
            m = margin.get(i, {})
            missing = [s for s in selling if s not in sold_in.get(i, ())]
            products.append({
                'brand': brand['name'], 'item_id': i, 'unit_id': u, 'name': info.get(i, {}).get('name'),
                'unit': units.get(u, ''), 'price_today': _num(price[0]) if price else None,
                'avg_price': _num(avg), 'gap': _num(avg - price[0]) if price else None,
                'below': (i, u) in under_price,
                'qty': _num(cell['qty']), 'net': _num(cell['net'], 0),
                'margin_pct': self._margin_pct(m),
                'top_branch': names.get(top_sto), 'top_share': _share(cell['stores'][top_sto], cell['qty']),
                'sold_in': len(sold_in.get(i, ())), 'missing': len(missing),
                'missing_names': [names.get(s, str(s)) for s in missing],
                'balance': _num(balance.get(i), 0), 'tone': 'bad' if (i, u) in by_a_cashier else None,
                'pills': {'price_today': _("Two prices")} if len(today) > 1 else {},
                'drill': _drill('item', item_id=i, unit_id=u, stores=stores, **period),
            })
        return products

    def _own_branch_rows(self, selling, per_branch, prev_store, store_net, comparable, own_net,
                         chain_net, compare, brands, all_ids, names, period):
        """Every selling branch with what it sold of ours, most first: its share of its own sales,
        its growth, and what it would sell at the chain's share."""
        _ = self.env._
        branch_rows = []
        for sto in selling:
            v = per_branch.get(sto, {'net': 0, 'brands': {}})
            new = sto not in comparable
            # From the ratios themselves: the two shares on screen are rounded to the hundredth of a
            # point, which on a branch selling millions moves the figure by hundreds of pounds.
            gap = own_net / chain_net - v['net'] / store_net[sto] if chain_net > 0 else 0
            branch_rows.append({
                'name': names.get(sto, str(sto)), 'net': _num(v['net'], 0),
                'share_of_branch': _share(v['net'], store_net[sto]),
                'growth': _pct(v['net'], prev_store.get(sto)) if compare and not new and prev_store.get(sto) else None,
                'badges': {'growth': _("New")} if new else {},
                # What the branch would sell of ours at the chain's share of its sales.
                'opportunity': _num(gap * store_net[sto], 0) if gap > 0 else None,
                **{f"brand_{b['id']}": _num(v['brands'].get(b['id'], 0), 0) for b, _ids in brands},
                # Each brand's figure opens that brand's products in the branch; a growth or an
                # estimate has no rows of its own.
                'drills': {'growth': None, 'opportunity': None,
                           **{f"brand_{b['id']}": _drill('dept_items', item_ids=ids or [-1], title=b['name'],
                                                         stores=[sto], **period) for b, ids in brands}},
                'drill': _drill('dept_items', item_ids=all_ids or [-1], title=_("Our products"), stores=[sto],
                                **period),
            })
        branch_rows.sort(key=lambda r: -(r['net'] or 0))
        if len(branch_rows) > 1:
            branch_rows[0]['tone'] = 'good'
            branch_rows[-1]['tone'] = 'bad'
        return branch_rows

    def _own_matrix(self, sold, info, selling, names, stores, period, own_net):
        """Each of our products in each branch, in pounds: where a product
        sells and where it does not, side by side. Pounds and not quantities, so a carton and a
        piece of two products can share one heat scale."""
        _ = self.env._
        by_item, item_net = {}, {}
        for i, _u, sto, _q, v in sold:
            by_item.setdefault(i, {})[sto] = by_item.get(i, {}).get(sto, 0) + v
            item_net[i] = item_net.get(i, 0) + v
        top = sorted((i for i in item_net if item_net[i] > 0), key=lambda i: -item_net[i])[:OWN_MATRIX]
        rows = [{
            'label': info.get(i, {}).get('name') or str(i),
            'cells': [_num(by_item[i].get(s, 0), 0) for s in selling],
            'cell_drills': [_drill('item', item_id=i, stores=[s], **period) for s in selling],
            'drill': _drill('item', item_id=i, stores=stores, **period),
            'total': _num(item_net[i], 0), 'share': _share(item_net[i], own_net),
            'branches': sum(1 for s in selling if by_item[i].get(s, 0) > 0),
        } for i in top]
        return _matrix('own_matrix', _("Each of our products in each branch"), _("Product"),
                       [{'key': s, 'label': names.get(s, str(s))} for s in selling], rows,
                       sub=_("net sales in pounds; an empty cell is a branch not selling it; the first %(count)s "
                             "products by sales", count=OWN_MATRIX),
                       extra=[_column('total', _("All"), 'amount'), _column('share', _("Of ours"), 'pct'),
                              _column('branches', _("Branches selling it"), 'int')])

    def _own_movers(self, cur, p, stores, all_ids):
        """Our products that sell more or less than on the days compared, same branches, the
        biggest change in pounds each way."""
        _ = self.env._
        if p['partial']:
            return _table('own_movers', _("Ours selling more and less"), [], [],
                          empty=_("%(day)s is not over: not compared", day=p['last']))
        m = self._movers(cur, p, stores, item_ids=all_ids or [-1])
        up = sorted((r for r in m['items'] if r[6] > 0), key=lambda r: -r[6])[:OWN_MOVERS]
        down = sorted((r for r in m['items'] if r[6] < 0), key=lambda r: r[6])[:OWN_MOVERS]
        return _table('own_movers', _("Ours selling more and less"), m['columns'],
                      [m['row'](*r) for r in up + down[::-1]], span=6, sub=m['sub'])

    def _advise_own(self, data):
        """Our products: each brand's growth over the same branches and its share of its True5
        category, the branch selling least of them for its size, products some branches never sell,
        ours running out, ours sitting unsold, ours sold under the day's price as a cashier's own
        discount, and our margin against the chain's."""
        _ = self.env._
        notes = []
        for kpi in data['kpis']:
            if kpi['key'].startswith('brand_') and kpi['value'] and kpi['delta'] is not None \
                    and not data.get('partial'):
                change = kpi['value'] - kpi['value'] / (1 + kpi['delta'] / 100) if kpi['delta'] != -100 else 0
                notes.append(_note('good' if kpi['delta'] >= 0 else 'warn', _("Our products"),
                                   _("%(brand)s sold %(value)s EGP, %(growth)s %(vs)s, same branches.",
                                     brand=kpi['label'], value=_fmt_money(kpi['value']), vs=data.get('vs_compared') or _("vs the days compared"),
                                     growth=_fmt_pct(kpi['delta'], True)),
                                   change, drill=kpi['drill']))
        for row in _rows_of(data, 'shares'):
            if row['tone'] in ('good', 'bad'):
                notes.append(_note(
                    row['tone'], _("Our products"),
                    _("%(brand)s is %(share)s of %(category)s, against %(before)s on %(compared)s.",
                      compared=data.get('compared') or _("the days compared"), brand=row['brand'], share=_fmt_pct(row['share']), category=row['category'],
                      before=_fmt_pct(row['share_prev'])),
                    abs((row['share'] or 0) - (row['share_prev'] or 0)) / 100 * (row['category_sales'] or 0),
                    drill=row['drill']))
        gap = max(_rows_of(data, 'branches'), key=lambda r: r['opportunity'] or 0, default=None)
        own = _kpi_of(data, 'own')
        if gap and gap['opportunity']:
            notes.append(_note(
                'warn', _("Our products"),
                _("Our products are %(share)s of %(branch)s's sales, against %(chain)s for the chain: at the chain's "
                  "share it would sell %(value)s EGP more.", share=_fmt_pct(gap['share_of_branch']),
                  branch=gap['name'], chain=_fmt_pct(data['facts']['own_share']),
                  value=_fmt_money(gap['opportunity'])),
                gap['opportunity'], drill=gap['drill']))
        missing = [r for r in _rows_of(data, 'products') if r['missing']]
        if missing:
            top = max(missing, key=lambda r: r['net'] or 0)
            notes.append(_note(
                'warn', _("Our products"),
                _("%(item)s sold in %(sold)s branches and not at all in: %(missing)s.", item=top['name'],
                  sold=top['sold_in'], missing=_comma(self.env).join(top['missing_names'])),
                (top['net'] or 0) / max(top['sold_in'], 1) * top['missing'], drill=top['drill']))
        # A row is one product in one branch: the products are counted once, the rows as what they
        # are. The notes open the page, whose table lists them; the first row alone is not the sum.
        running = _rows_of(data, 'running_out')
        out = [r for r in running if r['tone'] == 'bad']
        soon = [r for r in running if r['tone'] == 'warn']
        if out:
            lost = sum(r['value_a_day'] or 0 for r in out)
            notes.append(_note('bad', _("Our products"),
                               _("%(count)s of our products are out where customers still ask for them, in "
                                 "%(places)s item × branch: about %(value)s EGP of sales a day until they are back.",
                                 count=len({r['item_id'] for r in out}), places=len(out), value=_fmt_money(lost)),
                               lost * RUNS_OUT_WITHIN))
        if soon:
            notes.append(_note('warn', _("Our products"),
                               _("%(count)s of our products run out within %(days)s days, in %(places)s item × "
                                 "branch.", count=len({r['item_id'] for r in soon}), places=len(soon),
                                 days=RUNS_OUT_WITHIN)))
        idle = _kpi_of(data, 'idle')
        if idle and idle['value']:
            notes.append(_note('warn', _("Our products"),
                               _("%(value)s EGP of our stock has not sold for %(days)s days or more.",
                                 value=_fmt_money(idle['value']), days=IDLE_DAYS),
                               idle['value'], drill=idle['drill']))
        # «Our products» opens every one of our items in the branches and days on screen: a note
        # summing them all opens the same, never one product's row.
        ours = own['drill']['params']
        scope = {'item_ids': ours['item_ids'], 'stores': ours['stores'], 'start': ours['start'], 'end': ours['end']}
        discounts = [r for r in _rows_of(data, 'prices') if r['tone'] == 'warn']
        if discounts:
            lost = sum(r['lost'] or 0 for r in discounts)
            notes.append(_note('bad', _("Our products"),
                               _("%(lines)s lines of our products were sold under the price of the day as a "
                                 "cashier's own discount, not an offer: %(value)s EGP in discounts.",
                                 lines=sum(r['below'] for r in discounts), value=_fmt_money(lost)),
                               lost, drill=_drill('offer_lines', offer=False, **scope)))
        margin = _kpi_of(data, 'margin')
        chain = data['facts'].get('chain_margin')
        if own['value'] and margin and margin['value'] is not None and chain is not None:
            # The chain's margin rests on its recorded costs: while many of them are wrong (the
            # profit page's note) it is nothing to measure ours against, only to read beside it.
            bad = data['facts'].get('chain_bad')
            if bad is None or bad >= WARN_BAD_COST:
                tone = 'info'
            else:
                tone = 'good' if margin['value'] >= chain else 'warn'
            notes.append(_note(tone, _("Our products"),
                               _("Our products' recorded margin is %(ours)s, against %(chain)s for the chain.",
                                 ours=_fmt_pct(margin['value']), chain=_fmt_pct(chain)),
                               drill=_drill('margin_items', title=own['label'], **scope)))
        return notes

    def _own_shares(self, cur, p, stores, brands, sold, sold_prev):
        """Each brand on each True5 category its products are filed under: our sales, the category's,
        and our share of it now and on the days compared. The category is the shelf the others stand
        on -- frozen potatoes, not frozen vegetables and fruit (owner, D4). A category where nothing
        but ours sold, in either window, has nothing to compare with and is left out."""
        ids = sorted({i for _b, brand_ids in brands for i in brand_ids})
        if not ids:
            return []
        cur.execute("SELECT item_id, category_id FROM item WHERE item_id = ANY(%s)", (ids,))
        category_of = dict(cur.fetchall())
        categories = sorted({c for c in category_of.values() if c is not None})
        if not categories:
            return []
        cur.execute(f"""
            SELECT i.category_id,
                   coalesce(sum(s.sales_value - s.return_value)
                            FILTER (WHERE s.business_day BETWEEN %(start)s AND %(end)s), 0),
                   coalesce(sum(s.sales_value - s.return_value)
                            FILTER (WHERE s.business_day BETWEEN %(pstart)s AND %(pend)s), 0),
                   count(*) FILTER (WHERE s.sold_qty > 0 AND s.item_id <> ALL(%(ours)s))
            FROM sales_day_item s JOIN item i ON i.item_id = s.item_id
            WHERE i.category_id = ANY(%(categories)s) {self._where_store(stores, 's.sto_id')}
                  AND (s.business_day BETWEEN %(start)s AND %(end)s
                       OR s.business_day BETWEEN %(pstart)s AND %(pend)s)
            GROUP BY 1""", {'start': p['start'], 'end': p['end'], 'pstart': p['prev_start'],  # nosec B608 # SQL constants only; values are %(name)s params
                            'pend': p['prev_end'], 'stores': stores, 'categories': categories, 'ours': ids})
        category_sales = {c: (now, before) for c, now, before, others in cur.fetchall() if others}
        category_names = self._class_names(cur, 'category')
        now_of, before_of = {}, {}
        for i, _u, _sto, _q, v in sold:
            now_of[i] = now_of.get(i, 0) + v
        for i, _sto, v in sold_prev:
            before_of[i] = before_of.get(i, 0) + v
        period = {'start': p['start'], 'end': p['end']}
        rows = []
        for brand, brand_ids in brands:
            groups = {}
            for i in brand_ids:
                if category_of.get(i) in category_sales:
                    groups.setdefault(category_of[i], []).append(i)
            for category, items in groups.items():
                now = sum(now_of.get(i, 0) for i in items)
                before = sum(before_of.get(i, 0) for i in items)
                if not now and not before:
                    continue
                category_now, category_before = category_sales[category]
                share, share_prev = _share(now, category_now), _share(before, category_before)
                moved = share is not None and share_prev is not None and abs(share - share_prev) >= SHARE_MOVE
                name = category_names.get(category) or str(category)
                ours = _drill('dept_items', item_ids=items, title=f"{brand['name']} · {name}", stores=stores,
                              **period)
                rows.append({
                    'brand': brand['name'], 'category': name, 'ours': _num(now, 0),
                    'category_sales': _num(category_now, 0), 'share': share, 'share_prev': share_prev,
                    'tone': ('good' if share > share_prev else 'bad') if moved else None,
                    'drills': {'ours': ours,
                               'category_sales': _drill('category_items', category_id=category, stores=stores,
                                                        **period),
                               'share': None, 'share_prev': None},
                    'drill': ours,
                })
        return sorted(rows, key=lambda r: -(r['ours'] or 0))

    def _own_prices(self, cur, stores, args, info, units, period):
        """Our products sold under the price of their day, by the one test of owner decision D2 that
        the discounts page uses: per price point, an offer when OFFER_CASHIERS cashiers or
        OFFER_BRANCHES branches rang it up, else a cashier's discount. A product can have both -- an
        offer in every branch and one cashier's private price on another day -- so each part is a
        row of its own, and only the cashiers' part is ever called a discount."""
        _ = self.env._
        cur.execute(f"""
            WITH {self._day_priced(stores, 'AND l.item_id = ANY(%(ids)s)', points=True)}
            SELECT item_id, unit_id, offer, count(*), coalesce(sum((list_price - paid) * qty), 0),
                   count(DISTINCT cashier_id), count(DISTINCT sto_id),
                   sum(count(*)) OVER (PARTITION BY item_id, unit_id)
            FROM classified GROUP BY 1, 2, 3""", args)  # nosec B608 # SQL constants only; values are %(name)s params
        rows = []
        for i, u, offer, below, lost, cashiers, branches, lines in sorted(cur.fetchall(), key=lambda r: -r[4]):
            if offer is None:
                continue
            drill = _drill('item_points', item_id=i, unit_id=u, offer=offer, stores=stores, **period)
            rows.append({
                'item_id': i, 'unit_id': u, 'name': info.get(i, {}).get('name'), 'unit': units.get(u, ''),
                'below': below, 'of_lines': _share(below, lines), 'lost': _num(lost, 0), 'cashiers': cashiers,
                'branches': branches, 'verdict': self._discount_kind(offer, branches),
                'tone': None if offer else 'warn', 'drills': {'below': drill}, 'drill': drill,
            })
        return rows
