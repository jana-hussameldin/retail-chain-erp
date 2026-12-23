"""The drills behind the item figures: one item in every branch, its prices and its prices under the
day's, a department's or a list's items, a category's, the departments, the margin item by item and
department by department, the items of one unit, and every price True5 changed."""
from odoo import models

from ..core.sections import _column, _comma, _drill, _fmt_money, _fmt_pct, _num, _pct, _share
from ..core.sql import (DRILL_PAGE, EX_TAX, PRICE_TOLERANCE, SALE, STOCK_VALUE, STOCK_VAT, below_price, line_vat,
                        paid_at)
from .common import _money

# How far back the newest sale line of an item is looked for (_last_sales).
LAST_SALE_DAYS = 90
# A margin list on portrait paper: the item or department, its sales, cost and margin, and the cost
# missing; the VAT columns stay on the screen and in Excel.
MARGIN_PRINT = ['item', 'name', 'ex_tax', 'cost', 'margin', 'margin_pct', 'cost_missing']


class RetailSmartSalesItemDrills(models.AbstractModel):
    _inherit = 'retail.smart.sales'

    # ------------------------------------------------------------------ items

    def _drill_item(self, cur, params, names, offset):
        """One item in each branch: the price it last sold at and when, beside today's price, then
        what it sold in the period, unit by unit, at the period's average, and its balance. A branch holding it
        that sold none of it in the period is a row too -- a stagnant or a negative balance opens
        here, and the figure clicked must show. With `unit_id`, only what it sold in that unit: a
        figure of the item by the piece opened the cartons too. A balance below zero says how it came
        about on the pointer, and opens it (negative_trace)."""
        _ = self.env._
        start, end = self._dates(params)
        # The items True5 holds twice under this name, once the merge is approved: one analysis, a
        # row per item where they differ, so each figure still opens its own invoices.
        items = self._merge_group(self._number_param(params, 'item_id', int, required=True))
        item = items[0]
        stores = params.get('stores')
        only_unit = self._number_param(params, 'unit_id', int)
        args = {'start': start, 'end': end, 'items': items, 'stores': stores, 'unit': only_unit}
        cur.execute(f"""
            SELECT s.sto_id, s.item_id, s.unit_id, sum(s.sold_qty - s.returned_qty), sum(s.sales_value - s.return_value)
            FROM sales_day_item s
            WHERE s.item_id = ANY(%(items)s) AND s.business_day BETWEEN %(start)s AND %(end)s
                  {'AND s.unit_id = %(unit)s' if only_unit else ''} {self._where_store(stores, 's.sto_id')}
            GROUP BY 1, 2, 3 ORDER BY 4 DESC, 1, 2, 3""", args)  # nosec B608 # SQL constants only; values are %(name)s params
        sold = cur.fetchall()
        cur.execute(f"""
            SELECT sto_id, item_id, balance, avg_cost, last_sale_at, last_pur_at, last_sale_price
            FROM stock_item {STOCK_VAT}
            WHERE item_id = ANY(%(items)s) {self._where_store(stores)}
            ORDER BY {STOCK_VALUE} DESC, balance DESC, sto_id, item_id""", args)  # nosec B608 # SQL constants only; values are %(name)s params
        stock = {(s, i): tuple(rest) for s, i, *rest in cur.fetchall()}
        last = {it: self._last_sales(cur, it, stores, only_unit) for it in items}
        prices = self._prices_today(cur, items)
        info = self._items_info(cur, items)
        units = self._units(cur)
        traces = self._negative_traces(cur, [key for key, (b, *_r) in stock.items() if (b or 0) < 0])
        days = (end - start).days + 1
        by_store = self._margins(cur, start, end, stores, group='l.sto_id', item_ids=items)

        def row(sto, it, unit, q, v):
            b, c, true5_at, lp, true5_price = stock.get((sto, it), (None,) * 5)
            # The newest sale line of the unit, or of any unit for a branch that only holds it. With
            # none in the mirror (sold before its months), True5's own last price of the store item.
            line = last[it].get((sto, unit))
            u = unit if unit is not None else (line or {}).get('unit')
            # A price row True5 saved without a price is no price.
            price = next((x for x in (prices.get((it, u, sto)), prices.get((it, u))) if x and x[0] is not None), None)
            chain = prices.get((it, u))
            chain = chain if chain and chain[0] is not None else None
            two = bool(price and chain and price is not chain and round(float(price[0]), 2) != round(float(chain[0]), 2))
            unit_name = self._unit_label(units.get(u, '')) if u is not None else ''
            # The price its till rang up last, against today's (both before tax): an old price left
            # on a till reads red, today's green.
            status = None
            if line and line.get('till') is not None and price:
                old = float(line['till']) < float(price[0]) - PRICE_TOLERANCE
                status = {'text': _("%(price)s old", price=_money(line['till'])) if old
                          else _("%(price)s ✓", price=_money(price[0])), 'tone': 'bad' if old else 'good',
                          'price': _num(line['till'] if old else price[0]),
                          'state': _("Old price") if old else _("Today's price")}
            out = {
                'branch': names.get(sto, sto), 'unit': unit_name,
                'margin_pct': self._margin_pct(by_store.get(sto)) if q else None,
                'per_day': _num((q or 0) / days, 1) if q else None,
                'price_status': status['text'] if status else None,
                'tags': {'price_status': status['tone']} if status else {},
                # The same in Excel as a figure and a word.
                'till_price': status['price'] if status else None,
                'till_state': status['state'] if status else None,
                'item': info.get(it, {}).get('name'), 'item_code': info.get(it, {}).get('code'),
                'last_price': _num(line['paid'] if line else true5_price),
                'last_sold_at': (line['at'].strftime('%Y-%m-%d %H:%M') if line else
                                 true5_at.strftime('%Y-%m-%d') if true5_at and true5_price is not None else None),
                'price_today': _num(price[0]) if price else None,
                'qty': _num(q, 1 if unit_name == self._unit_label('وزن') else 3), 'net': _num(v),
                'avg_price': _num(v / q) if q else None,
                'balance': _num(b, 3), 'avg_cost': _num(c), 'last_purchase': lp.strftime('%Y-%m-%d') if lp else None,
                # The balance, its cost and today's price are True5's own, not in any invoice; the last
                # price opens the receipt it was paid on.
                'drills': {'balance': None, 'avg_cost': None, 'price_today': None, 'last_sold_at': None, 'item': None,
                           'margin_pct': None, 'per_day': None, 'price_status': None,
                           'last_price': _drill('invoice', month=line['month'], sth_id=line['sth_id'])
                           if line else None},
                'titles': {} if line or true5_price is None else {
                    'last_price': _("True5's own last price of the item in this store: the mirror holds no sale "
                                    "of it here.")},
            }
            if two:
                out['pills'] = {'price_today': _("Two prices")}
            self._explain_negative(out, traces.get((sto, it)), sto, it)
            return out

        rows = []
        for sto, it, unit, q, v in sold:
            # Its sales and its returns, of this unit: the lines add up to the row's net.
            rows.append({**row(sto, it, unit, q, v),
                         'drill': _drill('invoices', start=start, end=end, stores=[sto], item_id=it, unit_id=unit)})
        selling = {(sto, it) for sto, it, *_rest in sold}
        for (sto, it), (b, *_rest) in stock.items():
            if (sto, it) not in selling and b:
                rows.append({**row(sto, it, None, 0, 0), 'drill': None})
        name = info.get(item, {}).get('name') or item
        if only_unit:
            name = f"{name} ({units.get(only_unit, only_unit)})"
        title = (_("%(item)s in every branch: %(count)s items of this name, merged", item=name, count=len(items))
                 if len(items) > 1 else _("%(item)s in every branch", item=name))
        columns = [_column('branch', _("Branch"), 'text'), _column('unit', _("Unit"), 'text'),
                   _column('last_price', _("Last sale price"), 'money'),
                   _column('last_sold_at', _("Last sold on"), 'text'),
                   _column('price_today', _("Price today"), 'money'),
                   _column('price_status', _("Till price"), 'tag'),
                   _column('qty', _("Quantity in the period"), 'num'), _column('per_day', _("A day"), 'num'),
                   _column('net', _("Net sales in the period"), 'money'),
                   _column('margin_pct', _("Margin"), 'pct'),
                   _column('avg_price', _("Average sale price in the period"), 'money'),
                   _column('balance', _("Balance (quantity)"), 'num'),
                   _column('avg_cost', _("Average cost with VAT"), 'money'),
                   _column('last_purchase', _("Last purchase"), 'text')]
        if len(items) > 1:
            # Which of the merged items each row is: they keep their own codes and invoices.
            columns.insert(1, _column('item', _("Item"), 'text'))
        result = {'title': title, 'columns': columns, 'rows': rows, 'total': len(rows), 'offset': 0,
                  'excel': {'price_status': [('till_price', None, 'money'), ('till_state', _("Till price is"), 'text')]},
                  'print': ['branch', 'item', 'unit', 'price_today', 'price_status', 'qty', 'net', 'margin_pct',
                            'balance']}
        result['facts'] = self._item_facts(cur, items, self._drill_period(cur, params, start, end), stores, names,
                                           [(sto, unit, q, v) for sto, _it, unit, q, v in sold],
                                           list(stock.values()), prices, units, only_unit)
        # The drill screen: Zaki's strip on this item, then its cards, the branches as bars with
        # their margin, and the price over the period.
        result['alerts'] = self._item_alerts(cur, items, start, end, stores, names, result['facts'])
        result['bars'] = self._branch_bars(sold, by_store, names, start, end, items)
        result['price_track'] = self._price_track(cur, item, start, end, stores, names, prices,
                                                  max(((u, q) for _s, _i, u, q, _v in sold), key=lambda x: x[1] or 0,
                                                      default=(None, 0))[0])
        # Family section: other items in the same product family, with their sales and stock.
        result['family'] = self._item_family_section(cur, item, start, end, stores, names)
        return result

    @staticmethod
    def _unit_label(name):
        """A unit as the screen says it: True5's «وزن» (and a «كيلو» typed by hand) is the kilo."""
        name = (name or '').strip()
        return 'كجم' if name in ('وزن', 'كيلو', 'كجم') else name

    def _item_facts(self, cur, items, p, stores, names, sold, stock, prices, units, only_unit=None):
        """The item at a glance, above its branches: today's price of the unit it sells most in, and both
        when the branches charge two; the period's sales against the days its page compared them with
        (`p`, `_drill_period`); the quantity and a day of it; the profit without VAT; the average price
        paid before tax against today's; the branch that sold it most; its balance, a quantity only.
        `items` are the merged items, the one they are shown as first; `only_unit` the unit the drill
        was opened for."""
        _ = self.env._
        start, end = p['start'], p['end']
        item = items[0]
        by_unit, by_store = {}, {}
        for sto, unit, q, v in sold:
            by_unit[unit] = by_unit.get(unit, 0) + float(q or 0)
            by_store[sto] = by_store.get(sto, 0) + float(v or 0)
        unit = max(by_unit, key=by_unit.get) if by_unit else min(
            (key[1] for key in prices if len(key) == 2 and key[0] == item), default=None)
        today = sorted({round(float(price), 2) for key, (price, _at) in prices.items()
                        if key[0] == item and key[1] == unit and price is not None})
        chain = prices.get((item, unit))
        margin = self._margin_total(self._margins(cur, start, end, stores, group='l.item_id', item_ids=items))
        best = max(by_store, key=by_store.get) if by_store else None
        balance = sum(float(b or 0) for b, *_rest in stock)
        purchases = [lp for _b, _c, _s, lp, _p in stock if lp]
        unit_name = self._unit_label(units.get(unit, '')) if unit is not None else ''
        kilo = unit_name == self._unit_label('وزن')
        days = p['days']
        net = sum(by_store.values())
        # Against the days its page compared them with, in the unit it was opened for, over the
        # branches already selling when those days began, as the pages' movers read an item: the
        # same days a month back, every unit and every branch made a week's or a new branch's sales
        # read as growth the page never showed. None on a day still being sold.
        cur.execute(f"""
            SELECT sto_id, coalesce(sum(sales_value - return_value), 0) FROM sales_day_item
            WHERE item_id = ANY(%(items)s) AND business_day BETWEEN %(a)s AND %(b)s
                  {'AND unit_id = %(unit)s' if only_unit else ''} {self._where_store(stores)}
            GROUP BY 1""", {'items': items, 'a': p['prev_start'], 'b': p['prev_end'], 'unit': only_unit,  # nosec B608 # SQL constants only; values are %(name)s params
                            'stores': stores})
        before = {sto: float(value or 0) for sto, value in cur.fetchall()}
        same = self._comparable(cur, p['prev_start'])
        net_before = sum(value for sto, value in before.items() if sto in same)
        growth = (_pct(sum(value for sto, value in by_store.items() if sto in same), net_before)
                  if net_before > 0 and not p['partial'] else None)
        cur.execute(f"""
            SELECT coalesce(sum({EX_TAX}), 0), coalesce(sum(l.qty), 0) FROM invoice_line l
            WHERE l.item_id = ANY(%(items)s) AND l.unit_id = %(unit)s AND l.doc_type = {SALE} AND l.qty > 0
                  AND l.business_day BETWEEN %(start)s AND %(end)s {self._where_store(stores, 'l.sto_id')}""",  # nosec B608 # SQL constants only; values are %(name)s params
                    {'items': items, 'unit': unit, 'start': start, 'end': end, 'stores': stores})
        ex_tax, qty_sold = cur.fetchone()
        avg = float(ex_tax) / float(qty_sold) if qty_sold else None
        price_now = float(chain[0]) if chain and chain[0] is not None else (today[0] if today else None)
        if p['partial']:
            net_sub = _("%(day)s is not over: not compared", day=p['last'])
        elif growth is not None:
            net_sub = _("%(arrow)s %(pct)s %(vs)s", arrow='▲' if growth >= 0 else '▼', pct=_fmt_pct(abs(growth)),
                        vs=self._compared(p)['vs'])
        else:
            net_sub = (_("nothing sold %(compared)s", compared=self._compared(p)['noun'])
                       if sum(before.values()) <= 0 else None)
        qty = by_unit.get(unit) or 0
        return [
            {'key': 'price_today', 'label': _("Price today"), 'value': _num(price_now), 'kind': 'money',
             'sub': unit_name,
             'flag': _("Two prices: %(low)s to %(high)s", low=_money(today[0]), high=_money(today[-1]))
             if len(today) > 1 else None},
            {'key': 'net', 'label': _("Net sales in the period"), 'value': _num(net, 0), 'kind': 'amount',
             'sub': net_sub, 'tone': None if growth is None else 'good' if growth >= 0 else 'bad'},
            {'key': 'qty', 'label': _("Quantity"), 'value': _num(qty, 1 if kilo else 3), 'kind': 'num',
             'sub': _("%(qty)s %(unit)s a day", qty=f'{qty / days:,.1f}', unit=unit_name) if qty else unit_name},
            # The profit and the balance are the cost's: the marketing group gets the card without them. An item sold
            # below its cost makes less than nothing: signed, never money below zero.
            {'key': 'margin', 'label': _("Profit without VAT"), 'value': _num(margin['margin'], 0) if margin['ex_tax'] else None,
             'kind': 'signed_amount',
             'sub': _("margin %(pct)s", pct=_fmt_pct(self._margin_pct(margin))) if margin['ex_tax'] else None},
            {'key': 'avg_price', 'label': _("Average price paid before tax"), 'value': _num(avg), 'kind': 'money',
             'sub': _("%(gap)s under today's price", gap=_money(price_now - avg))
             if avg is not None and price_now and price_now - avg >= PRICE_TOLERANCE else None,
             'tone': 'bad' if avg is not None and price_now and price_now - avg >= PRICE_TOLERANCE else None},
            {'key': 'best_branch', 'label': _("Best branch"), 'value': names.get(best, best) if best else None, 'kind': 'text',
             'sub': _("%(value)s EGP · %(share)s", value=_fmt_money(by_store[best]),
                      share=_fmt_pct(_share(by_store[best], net))) if best else None},
            # A quantity, never money: amber below zero, it says why and opens the item's balances
            # below zero, the stock team's list.
            {'key': 'balance', 'label': _("Balance · a quantity, not money"), 'value': _num(balance, 1 if kilo else 3),
             'kind': 'num', 'tone': 'warn' if balance < 0 else None,
             'sub': (_("%(unit)s below zero: sold before its receipt was typed in", unit=unit_name or _("units"))
                     if balance < 0 else
                     _("Last purchase %(day)s", day=max(purchases).strftime('%Y-%m-%d')) if purchases else unit_name),
             'drill': _drill('stock_items', filter='any', item_ids=items, stores=stores, start=start, end=end)
             if balance < 0 else None},
        ]

    def _item_alerts(self, cur, items, start, end, stores, names, facts):
        """Zaki's strip over an item: red for money given away, amber for data that
        is missing, green for good news; each the screen's own figure, opening its rows."""
        _ = self.env._
        alerts = []
        old = self._old_prices(cur, end, stores, item_ids=items)
        for (item, unit), e in old.items():
            olds = sorted({o for o, _q in e['branches'].values()})
            short = sum((e['new'] - o) * q for o, q in e['branches'].values())
            alerts.append({
                'key': f"old_price:{item}:{unit}:{end}", 'tone': 'bad', 'amount': short,
                'title': _("An old price in %(count)s branches", count=len(e['branches'])),
                'text': _("%(branches)s last sold it at %(old)s while today's price, since %(since)s, is %(new)s: "
                          "%(gap)s less a unit.", branches=_comma(self.env).join(names.get(s, str(s)) for s in e['branches']),
                          old=" / ".join(_money(o) for o in olds), since=e['since'], new=_money(e['new']),
                          gap=_money(e['new'] - max(olds))),
                'drill': _drill('lines', kind='all', item_id=item, unit_id=unit, start=e['since'], end=end,
                                stores=sorted(e['branches'])),
            })
        facts = {f['key']: f for f in facts}
        balance = facts.get('balance')
        if balance and (balance['value'] or 0) < 0:
            alerts.append({
                'key': f"negative:{items[0]}:{end}", 'tone': 'warn', 'amount': 0,
                'title': _("A receipt not typed in"),
                'text': _("It sells with a balance below zero (%(qty)s): sold before its receipt was typed in. A "
                          "quantity, never money.", qty=f"{balance['value']:,.1f}"),
                'drill': balance.get('drill'),
            })
        net = facts.get('net')
        if net and net.get('tone') == 'good':
            alerts.append({'key': f"up:{items[0]}:{end}", 'tone': 'good', 'amount': 0,
                           'title': _("Selling more"), 'text': net['sub'], 'drill': None})
        return alerts

    def _branch_bars(self, sold, margins, names, start, end, items):
        """The item's net in each branch as bars, with its margin beside each (green, red under
        zero): the branch rows' own figures, each opening the branch's invoices of it."""
        net = {}
        for sto, _it, _unit, _q, v in sold:
            net[sto] = net.get(sto, 0) + float(v or 0)
        top = max(net.values(), default=0) or 1
        return [{'label': names.get(sto, str(sto)), 'value': _num(v, 0), 'share': round(max(v, 0) / top * 100, 1),
                 'margin': self._margin_pct(margins.get(sto)),
                 'drill': _drill('invoices', start=start, end=end, stores=[sto], item_id=items[0])}
                for sto, v in sorted(net.items(), key=lambda kv: -kv[1])]

    def _price_track(self, cur, item, start, end, stores, names, prices, unit):
        """The chain's price of the item's main unit over the period, each change with its day, and the
        branches whose till still rings up an older one (`_old_prices`)."""
        _ = self.env._
        if unit is None:
            return None
        cur.execute("""
            SELECT DISTINCT ON (price_date::date) price_date::date, price FROM item_price
            WHERE item_id = %s AND unit_id = %s AND (sto_id IS NULL OR sto_id = 0) AND price_date IS NOT NULL
                  AND price_date::date <= %s
            ORDER BY price_date::date, price_date DESC, cip_id DESC""", (item, unit, end))
        history = [(d, float(p)) for d, p in cur.fetchall() if p is not None]
        kept = [h for h in history if h[0] >= start]
        before = [h for h in history if h[0] < start][-1:]
        points = [{'day': d.isoformat(), 'price': p} for d, p in before + kept]
        old = self._old_prices(cur, end, stores, item_ids=[item]).get((item, unit))
        return {'points': points, 'start': start.isoformat(), 'end': end.isoformat(),
                'old': [{'branch': names.get(sto, str(sto)), 'price': o} for sto, (o, _q) in (old or {}).get(
                    'branches', {}).items()],
                'note': (_("changed to %(price)s on %(day)s", price=_money(kept[-1][1]), day=kept[-1][0])
                         if kept else _("one price all the period"))}

    def _item_family_section(self, cur, item_id, start, end, stores, names):
        """A section listing the other items in this item's product family, or None."""
        _ = self.env._
        fid, members = self._family_of(cur, item_id)
        if not members or len(members) < 2:
            return None
        all_ids = [m['item_id'] for m in members]
        # Sales in the period and stock for each family member, in the branches the item was opened
        # for: each row opens the member over those same branches.
        args = {'ids': all_ids, 'start': start, 'end': end, 'stores': stores}
        cur.execute(f"""
            SELECT item_id, sum(sales_value - return_value), sum(sold_qty - returned_qty)
            FROM sales_day_item
            WHERE item_id = ANY(%(ids)s) AND business_day BETWEEN %(start)s AND %(end)s {self._where_store(stores)}
            GROUP BY 1""", args)  # nosec B608 # SQL constants only; values are %(name)s params
        sales = {iid: (float(v or 0), float(q or 0)) for iid, v, q in cur.fetchall()}
        cur.execute(f"""
            SELECT item_id, sum(balance), sum({STOCK_VALUE})
            FROM stock_item {STOCK_VAT} WHERE item_id = ANY(%(ids)s) {self._where_store(stores)} GROUP BY 1""", args)  # nosec B608 # SQL constants only; values are %(name)s params
        stock = {iid: (float(b or 0), float(v or 0)) for iid, b, v in cur.fetchall()}
        info = self._items_info(cur, all_ids)
        rows = []
        for m in members:
            iid = m['item_id']
            sale_value, sale_qty = sales.get(iid, (0, 0))
            balance, stock_value = stock.get(iid, (0, 0))
            rows.append({
                'item': info.get(iid, {}).get('name') or str(iid),
                'item_code': info.get(iid, {}).get('code'),
                'is_pack': m['is_pack'],
                'role': _("Pack") if m['is_pack'] else _("Piece"),
                'factor': m['factor'],
                'sales': _num(sale_value, 0), 'qty': _num(sale_qty, 3),
                'balance': _num(balance, 3), 'stock_value': _num(stock_value, 0),
                'current': iid == item_id,
                'drill': _drill('item', item_id=iid, start=start, end=end, stores=stores),
            })
        return {
            'title': _("Product family"),
            'columns': [
                _column('item', _("Item"), 'text'), _column('role', _("Pack/Piece"), 'text'),
                _column('factor', _("Factor"), 'int'), _column('sales', _("Sales"), 'amount'),
                _column('qty', _("Quantity"), 'num'), _column('balance', _("Balance"), 'num'),
                _column('stock_value', _("Stock at cost"), 'amount'),
            ],
            'rows': rows,
        }

    def _last_sales(self, cur, item, stores, unit=None):
        """{(sto_id, unit_id): the item's newest sale line there, and (sto_id, None): the newest in
        any unit}: what the customer last paid a unit, after the discounts and with VAT -- the same
        terms as the period's average (net ÷ quantity) -- with the moment and the receipt.

        Read from the sale lines and not from True5's stock_item.last_sale_price: that is one figure
        per store and item with no unit, so a carton and a piece would share it, and nothing says
        whether True5 writes it before or after the discount and the tax. A line says all three and
        opens its receipt. A line of no quantity, or below zero, has no price a unit. Only the last
        LAST_SALE_DAYS of the mirror are read: a popular item has a line there in every branch, and
        reading all its months could pass the statement timeout; an item not sold since shows True5's
        own last price, said so."""
        cur.execute(f"""
            SELECT DISTINCT ON (l.sto_id, l.unit_id) l.sto_id, l.unit_id, l.net_value / l.qty, i.sold_at,
                   l.month, l.sth_id, l.price
            FROM invoice_line l JOIN invoice i ON i.month = l.month AND i.sth_id = l.sth_id
            WHERE l.item_id = %(item)s AND l.doc_type = {SALE} AND l.qty > 0
                  AND l.business_day >= %(last)s::date - {LAST_SALE_DAYS}
                  {'AND l.unit_id = %(unit)s' if unit else ''} {self._where_store(stores, 'l.sto_id')}
            ORDER BY l.sto_id, l.unit_id, i.sold_at DESC, l.month DESC, l.sth_id DESC, l.line_no DESC""",  # nosec B608 # SQL constants only; values are %(name)s params
                    # The window ends at the mirror's last day up to today: a shift filed under a
                    # day that has not happened would leave it empty (_mirror_last).
                    {'item': item, 'stores': stores, 'unit': unit, 'last': self._mirror_last(cur)})
        out = {}
        for sto, unit_id, paid, at, month, sth, till in cur.fetchall():
            line = {'unit': unit_id, 'paid': paid, 'at': at, 'month': month, 'sth_id': sth, 'till': till}
            out[(sto, unit_id)] = line
            if (sto, None) not in out or at > out[(sto, None)]['at']:
                out[(sto, None)] = line
        return out

    def _drill_item_prices(self, cur, params, names, offset):
        _ = self.env._
        start, end = self._dates(params)
        stores = params.get('stores')
        item = self._number_param(params, 'item_id', int, required=True)
        unit = self._number_param(params, 'unit_id', int, required=True)
        args = {'start': start, 'end': end, 'stores': stores, 'item': item, 'unit': unit, 'tol': PRICE_TOLERANCE}
        below = f"WHERE {below_price()}" if params.get('only_below') else ''
        cur.execute(f"""
            WITH {self._day_priced(stores, 'AND l.item_id = %(item)s AND l.unit_id = %(unit)s')}
            SELECT {paid_at()}, max(list_price), count(*), sum(qty), sum(net_value),
                   count(DISTINCT cashier_id), count(DISTINCT sto_id), min(business_day), max(business_day),
                   max(sold_at)
            FROM priced {below}
            GROUP BY 1 ORDER BY 10 DESC, 3 DESC""", args)  # nosec B608 # SQL constants only; values are %(name)s params
        found = cur.fetchall()
        info = self._items_info(cur, [item]).get(item, {})
        kind = 'below_price' if params.get('only_below') else 'all'
        rows = [{
            'paid': _num(paid), 'list_price': _num(list_price), 'lines': lines, 'qty': _num(qty, 3),
            'net': _num(net), 'cashiers': cashiers, 'branches': branches,
            'first': first.isoformat(), 'last': last.isoformat(),
            'drill': _drill('lines', kind=kind, item_id=item, unit_id=unit, price=float(paid), stores=stores,
                            start=start, end=end),
        } for paid, list_price, lines, qty, net, cashiers, branches, first, last, _at in found]
        name = info.get('name') or item
        # The newest price first: the price it was last sold at leads, and the title says it.
        if found:
            title = _("%(item)s: last sold at %(price)s on %(day)s; every price it sold at", item=name,
                      price=_money(found[0][0]), day=found[0][9].strftime('%Y-%m-%d %H:%M'))
        else:
            title = _("%(item)s: every price it sold at", item=name)
        return {'title': title,
                'columns': [_column('paid', _("Sold at"), 'money'),
                            _column('list_price', _("Price of the day"), 'money'),
                            _column('lines', _("Lines"), 'int'), _column('qty', _("Quantity"), 'num'),
                            _column('net', _("Net sales"), 'money'), _column('cashiers', _("Cashiers"), 'int'),
                            _column('branches', _("Branches"), 'int'), _column('first', _("From"), 'date'),
                            _column('last', _("To"), 'date')],
                'rows': rows, 'total': len(rows), 'offset': 0}

    def _drill_price_changes(self, cur, params, names, offset):
        """Every price True5 changed in the period, the newest first, a page at a time: what the
        «Prices changed» card counts, past the newest PRICE_CHANGES its table shows
        (features/changes.py `_price_changes`)."""
        _ = self.env._
        start, end = self._dates(params)
        stores = params.get('stores')
        total, found = self._price_changes(cur, start, end, stores, DRILL_PAGE, offset)
        rows = self._price_change_rows(cur, found, names, stores, {'start': start, 'end': end})
        return {'title': _("%(count)s prices True5 changed, %(start)s to %(end)s, in %(where)s", count=f'{total:,}',
                           start=start, end=end, where=self._where_label(stores, names)),
                'columns': self._price_change_columns(), 'rows': rows, 'total': total, 'offset': offset,
                'page': DRILL_PAGE}

    def _drill_dept_items(self, cur, params, names, offset):
        _ = self.env._
        start, end = self._dates(params)
        stores = params.get('stores')
        dept = self._number_param(params, 'dept_id', int)
        item_ids = self._ids_param(params, 'item_ids')
        by_demand = params.get('order') == 'demand'
        args = {'start': start, 'end': end, 'stores': stores, 'dept': dept, 'ids': item_ids,
                'unit': self._number_param(params, 'unit_id', int), 'limit': DRILL_PAGE, 'offset': offset}
        # A list of items (a brand, our products), a department, or both: our products of one
        # department. A unit narrows any of them to the cell of the quantities table it opened from.
        conditions = []
        if item_ids is not None:
            conditions.append("s.item_id = ANY(%(ids)s)")
        if item_ids is None or 'dept_id' in params:
            conditions.append("i.dept_id = %(dept)s" if dept is not None else "i.dept_id IS NULL")
        if args['unit'] is not None:
            conditions.append("s.unit_id = %(unit)s")
        which = ' AND '.join(conditions)
        cur.execute(f"""
            SELECT count(*), coalesce(sum(v), 0) FROM (
                SELECT s.item_id, s.unit_id, sum(s.sales_value - s.return_value) AS v
                FROM sales_day_item s JOIN item i ON i.item_id = s.item_id
                WHERE {which} AND s.business_day BETWEEN %(start)s AND %(end)s {self._where_store(stores, 's.sto_id')}
                GROUP BY 1, 2) x""", args)  # nosec B608 # SQL constants only; values are %(name)s params
        total, value = cur.fetchone()
        demand = f"""
            LEFT JOIN (
                SELECT l.item_id, l.unit_id, count(DISTINCT (l.month, l.sth_id)) AS n FROM invoice_line l
                WHERE l.doc_type = {SALE} AND l.business_day BETWEEN %(start)s AND %(end)s
                      AND l.item_id IN (SELECT item_id FROM sold) {self._where_store(stores, 'l.sto_id')}
                GROUP BY 1, 2) d ON d.item_id = x.item_id AND d.unit_id = x.unit_id""" if by_demand else ''
        cur.execute(f"""
            WITH sold AS (
                SELECT s.item_id, s.unit_id, sum(s.sold_qty - s.returned_qty) AS q,
                       sum(s.sales_value - s.return_value) AS v
                FROM sales_day_item s JOIN item i ON i.item_id = s.item_id
                WHERE {which} AND s.business_day BETWEEN %(start)s AND %(end)s
                      {self._where_store(stores, 's.sto_id')}
                GROUP BY 1, 2)
            SELECT x.item_id, i.name, x.unit_id, x.q, x.v, {'coalesce(d.n, 0)' if by_demand else 'NULL'}
            FROM sold x JOIN item i ON i.item_id = x.item_id {demand}
            ORDER BY {'coalesce(d.n, 0) DESC, ' if by_demand else ''}x.v DESC, x.item_id, x.unit_id
            LIMIT %(limit)s OFFSET %(offset)s""", args)  # nosec B608 # SQL constants only; values are %(name)s params
        found = cur.fetchall()
        units = self._units(cur)
        info = self._items_info(cur, {r[0] for r in found})
        # A row is the item in one unit, and opens that unit; its invoices open those invoices.
        rows = [{'item': (n or '').strip(), 'item_code': info.get(i, {}).get('code'),
                 'unit': units.get(u, ''), 'qty': _num(q, 3), 'net': _num(v),
                 'avg_price': _num(v / q) if q else None, 'invoices': invoices,
                 'drills': {'invoices': _drill('invoices', item_id=i, unit_id=u, doc_type=SALE, start=start, end=end,
                                               stores=stores)} if by_demand else {},
                 'drill': _drill('item', item_id=i, unit_id=u, start=start, end=end, stores=stores)}
                for i, n, u, q, v, invoices in found]
        if params.get('title'):
            what = params['title']
        else:
            what = self._class_names(cur, 'dept').get(dept) or _("No department")
        columns = [_column('item', _("Item"), 'text'), _column('unit', _("Unit"), 'text'),
                   _column('qty', _("Quantity"), 'num'), _column('net', _("Net sales"), 'money'),
                   _column('avg_price', _("Average sale price in the period"), 'money')]
        if by_demand:
            columns.insert(2, _column('invoices', _("Invoices"), 'int'))
        return {'title': _("%(dept)s in %(where)s: %(value)s", dept=what, where=self._where_label(stores, names),
                           value=_money(value)),
                'columns': columns, 'rows': rows, 'total': total, 'offset': offset, 'page': DRILL_PAGE}

    def _drill_depts(self, cur, params, names, offset):
        _ = self.env._
        start, end = self._dates(params)
        stores = params.get('stores')
        sector = params.get('sector_id')
        args = {'start': start, 'end': end, 'stores': stores, 'sector': sector}
        which = ''
        if 'sector_id' in params:
            which = "AND i.sector_id = %(sector)s" if sector is not None else "AND i.sector_id IS NULL"
        cur.execute(f"""
            SELECT i.dept_id, sum(s.sales_value - s.return_value)
            FROM sales_day_item s JOIN item i ON i.item_id = s.item_id
            WHERE s.business_day BETWEEN %(start)s AND %(end)s {which} {self._where_store(stores, 's.sto_id')}
            GROUP BY 1 ORDER BY 2 DESC""", args)  # nosec B608 # SQL constants only; values are %(name)s params
        found = cur.fetchall()
        margin = self._margins(cur, start, end, stores, group='i.dept_id', join='JOIN item i ON i.item_id = l.item_id')
        depts = self._class_names(cur, 'dept')
        total = sum(v or 0 for _d, v in found)
        rows = [{
            'name': depts.get(d) or _("No department"), 'net': _num(v), 'share': _share(v, total),
            'margin_pct': self._margin_pct(margin.get(d)),
            'drill': _drill('dept_items', dept_id=d, start=start, end=end, stores=stores),
        } for d, v in found]
        title = self._class_names(cur, 'sector').get(sector) if 'sector_id' in params else None
        return {'title': _("%(what)s in %(where)s: %(value)s", what=title or _("Departments"),
                           where=self._where_label(stores, names), value=_money(total)),
                'columns': [_column('name', _("Department"), 'text'), _column('net', _("Net sales"), 'money'),
                            _column('share', _("Share"), 'pct'), _column('margin_pct', _("Margin"), 'pct')],
                'rows': rows, 'total': len(rows), 'offset': 0}

    def _drill_margin_items(self, cur, params, names, offset):
        """The recorded margin of a department's items, of `item_ids` under `title` (our products),
        or of the items of one VAT rate (`vat`, in percent), item by item, without VAT and with it.
        An item missing from the item list stays in, under no department, as the departments
        drill counts it."""
        _ = self.env._
        start, end = self._dates(params)
        stores = params.get('stores')
        dept = self._number_param(params, 'dept_id', int)
        item_ids = self._ids_param(params, 'item_ids')
        vat = params.get('vat')
        args = {'start': start, 'end': end, 'stores': stores, 'dept': dept, 'ids': item_ids,
                'vat': self._number_param(params, 'vat')}
        if vat is not None:
            which = f"AND round({line_vat()} * 100, 2) = %(vat)s"
        elif item_ids is not None:
            which = "AND l.item_id = ANY(%(ids)s)"
        else:
            which = "AND i.dept_id = %(dept)s" if dept is not None else "AND i.dept_id IS NULL"
        found = self._margins(cur, start, end, stores, group='l.item_id',
                              join='LEFT JOIN item i ON i.item_id = l.item_id', where=which, args=args)
        info = self._items_info(cur, set(found))
        rates = self._vat_rates(cur, set(found))

        def lines(i, kind):
            # Of one VAT rate, the item's lines of that rate: an item with no tax class takes the
            # rate each line carried.
            rate = {'vat': args['vat']} if vat is not None else {}
            return _drill('lines', kind=kind, item_id=i, stores=stores, start=start, end=end, **rate)

        # Its sales before tax, cost and margin open the item's sale lines with a real cost, which
        # add up to them; its missing cost opens the lines without one, by their sales before tax.
        rows = [{
            'item': (info.get(i, {}).get('name') or '').strip(), 'item_code': info.get(i, {}).get('code'),
            'ex_tax': _num(m['ex_tax']), 'cost': _num(m['cost']),
            'margin': _num(m['margin']), 'margin_pct': self._margin_pct(m),
            'cost_missing': _num(m['cost_missing']), 'bad': m['bad'], 'tone': 'bad' if m['bad'] else None,
            'vat_rate': _num(rates[i] * 100, 0) if rates.get(i) is not None else None,
            'sales_vat': _num(m['sales_vat']), 'cost_vat': _num(m['cost_vat']),
            'sold_ex': _num(m['sold_ex']), 'returned_ex': _num(m['returned_ex']),
            'badges': {} if rates.get(i) is not None else {'vat_rate': _("No tax class")},
            'drills': {'ex_tax': lines(i, 'margin'), 'cost': lines(i, 'margin'), 'margin': lines(i, 'margin'),
                       'sales_vat': lines(i, 'margin'), 'cost_vat': lines(i, 'margin'),
                       'sold_ex': None, 'returned_ex': None,
                       'cost_missing': lines(i, 'bad_cost'), 'bad': lines(i, 'bad_cost'), 'vat_rate': None},
            'drill': lines(i, 'bad_cost') if m['bad'] else _drill('item', item_id=i, start=start, end=end,
                                                                  stores=stores),
        } for i, m in sorted(found.items(), key=lambda kv: (-(kv[1]['ex_tax'] + kv[1]['cost_missing']), kv[0]))]
        margin = self._margin_total(found)['margin']
        if params.get('title'):
            dept_name = params['title']
        elif vat is not None:
            dept_name = _("VAT %(rate)s", rate=f"{float(args['vat']):g}%")
        else:
            dept_name = self._class_names(cur, 'dept').get(dept) or _("No department")
        return {'title': _("%(dept)s: margin %(value)s", dept=dept_name, value=_money(margin)),
                'sub': _("without VAT: sold less returned is the sales the margin reads; the VAT rate is the "
                         "item's True5 tax class, and the last two columns are the same with VAT"),
                'columns': [_column('item', _("Item"), 'text'),
                            _column('sold_ex', _("Sold before tax"), 'money'),
                            _column('returned_ex', _("Returned before tax"), 'money'),
                            _column('ex_tax', _("Sales before tax with a real cost"), 'money'),
                            # A sale below its cost takes it below zero: signed.
                            _column('cost', _("Cost without VAT"), 'money'),
                            _column('margin', _("Margin"), 'signed_money'),
                            _column('margin_pct', _("Margin %"), 'pct'),
                            _column('cost_missing', _("Missing cost"), 'money'),
                            _column('bad', _("Lines with a missing cost"), 'int'),
                            _column('vat_rate', _("VAT %"), 'pct'),
                            _column('sales_vat', _("Sales with VAT"), 'money'),
                            _column('cost_vat', _("Cost with VAT"), 'money')],
                'rows': rows, 'total': len(rows), 'offset': 0, 'print': MARGIN_PRINT}

    def _drill_unit_items(self, cur, params, names, offset):
        _ = self.env._
        start, end = self._dates(params)
        stores = params.get('stores')
        unit = self._number_param(params, 'unit_id', int, required=True)
        args = {'start': start, 'end': end, 'stores': stores, 'unit': unit, 'limit': DRILL_PAGE, 'offset': offset}
        base = f"""FROM sales_day_item s JOIN item i ON i.item_id = s.item_id
            WHERE s.unit_id = %(unit)s AND s.business_day BETWEEN %(start)s AND %(end)s
                  {self._where_store(stores, 's.sto_id')}"""
        cur.execute(f"SELECT count(DISTINCT s.item_id), coalesce(sum(s.sold_qty - s.returned_qty), 0) {base}", args)
        total, qty = cur.fetchone()
        # Thousands of items sold 1 or 2: the item settles the ties, or each page would sort them
        # its own way and show some twice and others never.
        cur.execute(f"""
            SELECT s.item_id, i.name, sum(s.sold_qty - s.returned_qty), sum(s.sales_value - s.return_value)
            {base} GROUP BY 1, 2 ORDER BY 3 DESC, 1 LIMIT %(limit)s OFFSET %(offset)s""", args)
        found = cur.fetchall()
        info = self._items_info(cur, {r[0] for r in found})
        unit_name = self._unit_label(self._units(cur).get(unit, str(unit)))
        kilo = unit_name == self._unit_label('وزن')
        rows = [{'item': (n or '').strip(), 'item_code': info.get(i, {}).get('code'),
                 'qty': _num(q, 1 if kilo else 3), 'net': _num(v), 'avg_price': _num(v / q) if q else None,
                 'drill': _drill('item', item_id=i, unit_id=unit, start=start, end=end, stores=stores)}
                for i, n, q, v in found]
        return {'title': _("%(unit)s in %(where)s: %(qty)s", unit=unit_name, where=self._where_label(stores, names),
                           qty=f'{float(qty):,.1f}'),
                'columns': [_column('item', _("Item"), 'text'), _column('qty', _("Quantity"), 'num'),
                            _column('net', _("Net sales"), 'money'),
                            _column('avg_price', _("Average sale price in the period"), 'money')],
                'rows': rows, 'total': total, 'offset': offset, 'page': DRILL_PAGE}

    # ------------------------------------------------------------------ our products

    def _drill_item_points(self, cur, params, names, offset):
        """One item's prices under the price of their day that were offers (`offer` true) or a
        cashier's discounts (false), by the one test of owner decision D2: they add up to one row of
        our products', and each opens its lines."""
        _ = self.env._
        start, end = self._dates(params)
        stores = params.get('stores')
        item = self._number_param(params, 'item_id', int, required=True)
        unit = self._number_param(params, 'unit_id', int, required=True)
        offer = self._flag_param(params, 'offer')
        args = {'start': start, 'end': end, 'stores': stores, 'item': item, 'unit': unit, 'offer': offer,
                'tol': PRICE_TOLERANCE}
        cur.execute(f"""
            WITH {self._day_priced(stores, 'AND l.item_id = %(item)s AND l.unit_id = %(unit)s', points=True)}
            SELECT {paid_at()}, max(list_price), count(*), sum(qty), sum((list_price - paid) * qty),
                   count(DISTINCT cashier_id), count(DISTINCT sto_id), min(business_day), max(business_day)
            FROM classified WHERE offer = %(offer)s
            GROUP BY 1 ORDER BY 5 DESC""", args)  # nosec B608 # SQL constants only; values are %(name)s params
        found = cur.fetchall()
        info = self._items_info(cur, [item]).get(item, {})
        rows = [{
            'paid': _num(paid), 'list_price': _num(list_price), 'lines': lines, 'qty': _num(qty, 3),
            'lost': _num(lost), 'cashiers': cashiers, 'branches': branches,
            'first': first.isoformat(), 'last': last.isoformat(),
            'drill': _drill('lines', kind='below_price', item_id=item, unit_id=unit, price=float(paid), stores=stores,
                            start=start, end=end),
        } for paid, list_price, lines, qty, lost, cashiers, branches, first, last in found]
        return {'title': _("%(item)s, %(what)s: %(value)s in discounts", item=info.get('name') or item,
                           what=_("offers") if offer else _("cashiers' discounts"),
                           value=_money(sum(row[4] for row in found))),
                'columns': [_column('paid', _("Sold at"), 'money'),
                            _column('list_price', _("Price of the day"), 'money'),
                            _column('lines', _("Lines"), 'int'), _column('qty', _("Quantity"), 'num'),
                            _column('lost', _("Discount value"), 'money'), _column('cashiers', _("Cashiers"), 'int'),
                            _column('branches', _("Branches"), 'int'), _column('first', _("From"), 'date'),
                            _column('last', _("To"), 'date')],
                'rows': rows, 'total': len(rows), 'offset': 0}

    def _drill_category_items(self, cur, params, names, offset):
        """The items of one True5 category, listed as a department's are: our share of a category
        opens what the whole category sold."""
        category = self._number_param(params, 'category_id', int, required=True)
        cur.execute("SELECT item_id FROM item WHERE category_id = %s", (category,))
        ids = [row[0] for row in cur.fetchall()] or [-1]
        title = self._class_names(cur, 'category').get(category) or str(category)
        return self._drill_dept_items(cur, {**params, 'item_ids': ids, 'title': title}, names, offset)

    # ------------------------------------------------------------------ margin by department

    def _drill_margin_depts(self, cur, params, names, offset):
        """A branch's margin by department, counted as the profit page counts it (`_margins`): the
        rows add up to the branch's sales before tax, recorded cost and margin, and each opens its
        items. An item missing from the item list stays in, under no department."""
        _ = self.env._
        start, end = self._dates(params)
        stores = params.get('stores')
        found = self._margins(cur, start, end, stores, group='i.dept_id',
                              join='LEFT JOIN item i ON i.item_id = l.item_id')
        depts = self._class_names(cur, 'dept')
        rows = [{
            'name': depts.get(d) or _("No department"), 'ex_tax': _num(m['ex_tax']), 'cost': _num(m['cost']),
            'margin': _num(m['margin']), 'margin_pct': self._margin_pct(m), 'cost_missing': _num(m['cost_missing']),
            'bad': m['bad'], 'tone': 'bad' if m['ex_tax'] and m['cost'] > m['ex_tax'] else None,
            'sales_vat': _num(m['sales_vat']), 'cost_vat': _num(m['cost_vat']),
            'sold_ex': _num(m['sold_ex']), 'returned_ex': _num(m['returned_ex']),
            'drill': _drill('margin_items', dept_id=d, stores=stores, start=start, end=end),
        } for d, m in sorted(found.items(), key=lambda kv: -kv[1]['ex_tax'])]
        margin = self._margin_total(found)['margin']
        return {'title': _("%(what)s in %(where)s: margin %(value)s", what=_("Departments"),
                           where=self._where_label(stores, names), value=_money(margin)),
                'sub': _("without VAT: sold less returned is the sales the margin reads; the last two columns "
                         "are the same with VAT"),
                'columns': [_column('name', _("Department"), 'text'),
                            _column('sold_ex', _("Sold before tax"), 'money'),
                            _column('returned_ex', _("Returned before tax"), 'money'),
                            _column('ex_tax', _("Sales before tax with a real cost"), 'money'),
                            # A sale below its cost takes it below zero: signed.
                            _column('cost', _("Cost without VAT"), 'money'),
                            _column('margin', _("Margin"), 'signed_money'),
                            _column('margin_pct', _("Margin %"), 'pct'),
                            _column('cost_missing', _("Missing cost"), 'money'),
                            _column('bad', _("Lines with a missing cost"), 'int'),
                            _column('sales_vat', _("Sales with VAT"), 'money'),
                            _column('cost_vat', _("Cost with VAT"), 'money')],
                'rows': rows, 'total': len(rows), 'offset': 0, 'print': MARGIN_PRINT}
