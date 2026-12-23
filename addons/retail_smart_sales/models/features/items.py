"""The Items menu: best sellers and demand, what one branch sells more than the others, baskets,
what sells more and less than before, and what each offer did to its sales."""
from datetime import timedelta

from odoo import models

from ..advice.engine import _note, _rows_of
from ..core.sections import _column, _comma, _drill, _fmt_money, _fmt_pct, _kpi, _num, _pct, _share, _table
from ..core.sql import OFFER_BRANCHES, OFFER_CASHIERS, PRICE_TOLERANCE, RETURN, SALE, at_price, below_price, paid_at

# The items the spread and the basket look at: past these the counts are too small to mean much,
# and the queries stay inside the statement timeout on a month of lines.
SPREAD_ITEMS = 60
BASKET_ITEMS = 40
# A branch selling an item at 1.8 times (or 0.55 of) its share of the chain's sales is worth a look.
SPREAD_HIGH, SPREAD_LOW = 1.8, 0.55
BASKET_LIFT = 2.0
# The movers page lists this many items each way.
MOVERS = 15
# An offer's sales are set against this many days before it began, a day against a day.
OFFER_BEFORE = 14
# A lift is read only against a real base: the item sold on at least half the OFFER_BEFORE days
# before. One piece in the fortnight before turned a quiet offer into +4,175%.
LIFT_MIN_DAYS = 7
OFFERS = 40
# An offer that lifted its item's daily sales by this much or more paid for itself in customers.
OFFER_LIFT_GOOD = 30.0
# A discount's run: the days its price was rung up on, followed while no more than RUN_GAP days pass
# without one, and looked for no further back than RUN_LOOKBACK days before the period.
RUN_GAP = 7
RUN_LOOKBACK = 90
# The items, by their sales in the period, whose price is told apart branch by branch.
BRANCH_PRICE_ITEMS = 50


class RetailSmartSalesItems(models.AbstractModel):
    _inherit = 'retail.smart.sales'

    def _item_drill(self, p, stores, item_id, unit_id=None):
        unit = {'unit_id': unit_id} if unit_id else {}
        return _drill('item', item_id=item_id, start=p['start'], end=p['end'], stores=stores, **unit)

    # ------------------------------------------------------------------ value and demand

    def _page_items(self, cur, p, stores, names):
        _ = self.env._
        # The bags, delivery fees and services the administrator excluded (settings/excluded_item.py)
        # are rung up on most invoices: they are left out of the items most asked for and the lines
        # an invoice here, and of the basket's pairs, nowhere else. The best sellers by value, the
        # departments and every money figure still count them.
        excluded, listed = self._excluded_items(), len(self.env['retail.sales.excluded.item']._item_ids())
        args = {'start': p['start'], 'end': p['end'], 'stores': stores, 'excluded': excluded}
        cur.execute(f"""
            SELECT s.item_id, s.unit_id, sum(s.sold_qty - s.returned_qty), sum(s.sales_value - s.return_value)
            FROM sales_day_item s
            WHERE s.business_day BETWEEN %(start)s AND %(end)s {self._where_store(stores, 's.sto_id')}
            GROUP BY 1, 2 ORDER BY 4 DESC LIMIT 25""", args)  # nosec B608 # SQL constants only; values are %(name)s params
        by_value = cur.fetchall()
        # Counted by the sale invoices that carry it, but worth what was sold less what came back:
        # the same net sales as the best sellers beside it and the drill it opens.
        demand = f"""
            count(DISTINCT (l.month, l.sth_id)) FILTER (WHERE l.doc_type = {SALE}) AS n,
            sum(CASE WHEN l.doc_type = {SALE} THEN l.net_value ELSE -l.net_value END)"""
        lines_of = f"""
            WHERE l.business_day BETWEEN %(start)s AND %(end)s AND l.doc_type IN ({SALE}, {RETURN})
                  {self._where_store(stores, 'l.sto_id')}"""
        # Only returned in the period is not asked for.
        cur.execute(f"""
            SELECT l.item_id, {demand} FROM invoice_line l {lines_of} AND l.item_id <> ALL(%(excluded)s)
            GROUP BY 1 HAVING bool_or(l.doc_type = {SALE}) ORDER BY n DESC LIMIT 25""", args)  # nosec B608 # SQL constants only; values are %(name)s params
        by_demand = cur.fetchall()
        cur.execute(f"""
            SELECT i.dept_id, {demand} FROM invoice_line l JOIN item i ON i.item_id = l.item_id {lines_of}
            GROUP BY 1 HAVING bool_or(l.doc_type = {SALE}) ORDER BY n DESC LIMIT 20""", args)  # nosec B608 # SQL constants only; values are %(name)s params
        dept_demand = cur.fetchall()
        # Every sale invoice for the card, and the lines an invoice over the invoices that carry goods:
        # a bag on its own is no basket.
        cur.execute(f"""
            SELECT count(*), coalesce(sum(goods), 0), count(*) FILTER (WHERE goods > 0) FROM (
                SELECT count(*) FILTER (WHERE item_id <> ALL(%(excluded)s)) AS goods FROM invoice_line
                WHERE business_day BETWEEN %(start)s AND %(end)s AND doc_type = {SALE} {self._where_store(stores)}
                GROUP BY month, sth_id) x""", args)  # nosec B608 # SQL constants only; values are %(name)s params
        invoices, lines, with_goods = cur.fetchone()
        cur.execute(f"""
            SELECT count(DISTINCT item_id) FROM sales_day_item
            WHERE business_day BETWEEN %(start)s AND %(end)s AND sold_qty > 0 {self._where_store(stores)}""", args)  # nosec B608 # SQL constants only; values are %(name)s params
        distinct_items = cur.fetchone()[0]
        info = self._items_info(cur, {r[0] for r in by_value} | {r[0] for r in by_demand})
        units = self._units(cur)
        depts = self._class_names(cur, 'dept')

        period = {'start': p['start'], 'end': p['end'], 'stores': stores}
        # A row of one unit opens that unit, not the item's cartons with its pieces; a count of
        # invoices opens those invoices, not the item or the department's items, whose own counts
        # add up to more when one invoice carries two of them.
        value_rows = [{'name': info.get(i, {}).get('name'), 'item_code': info.get(i, {}).get('code'),
                       'dept': info.get(i, {}).get('dept'),
                       'qty': _num(q), 'qty_unit': units.get(u, ''), 'net': _num(v, 0),
                       'drill': self._item_drill(p, stores, i, u)} for i, u, q, v in by_value]
        demand_rows = [{'name': info.get(i, {}).get('name'), 'item_code': info.get(i, {}).get('code'),
                        'dept': info.get(i, {}).get('dept'),
                        'invoices': n, 'share': _share(n, invoices), 'net': _num(v, 0),
                        'drills': {'invoices': _drill('invoices', item_id=i, doc_type=SALE, **period)},
                        'drill': self._item_drill(p, stores, i)} for i, n, v in by_demand]
        dept_rows = [{'name': depts.get(d) or _("No department"), 'invoices': n, 'share': _share(n, invoices),
                      'net': _num(v, 0),
                      'drills': {'invoices': _drill('invoices', dept_id=d, doc_type=SALE, **period)},
                      'drill': _drill('dept_items', dept_id=d, order='demand', **period)} for d, n, v in dept_demand]
        return {'kpis': [
            _kpi('invoices', _("Invoices"), invoices, kind='int',
                 drill=_drill('invoices', start=p['start'], end=p['end'], stores=stores, doc_type=SALE)),
            _kpi('items', _("Items sold"), distinct_items, kind='int'),
            _kpi('lines', _("Lines an invoice"), _num(lines / with_goods, 1) if with_goods else None, kind='num',
                 sub=_("%(count)s excluded items left out", count=listed) if listed else None),
        ], 'sections': [
            _table('by_value', _("Best sellers by value"), [
                _column('name', _("Item"), 'text'), _column('dept', _("Department"), 'text'),
                _column('qty', _("Quantity"), 'qty'), _column('net', _("Net sales"), 'amount'),
            ], value_rows, span=6),
            _table('by_demand', _("Most asked for"), [
                _column('name', _("Item"), 'text'), _column('dept', _("Department"), 'text'),
                _column('invoices', _("Invoices"), 'int'), _column('share', _("Of all invoices"), 'pct'),
                _column('net', _("Net sales"), 'amount'),
            ], demand_rows, span=6, sub=_(
                "invoices that carry the item; %(count)s excluded items (Smart Sales settings) left out",
                count=listed) if listed else _("invoices that carry the item")),
            _table('dept_demand', _("Departments most asked for"), [
                _column('name', _("Department"), 'text'), _column('invoices', _("Invoices"), 'int'),
                _column('share', _("Of all invoices"), 'pct'), _column('net', _("Net sales"), 'amount'),
            ], dept_rows, sub=_("click a department for the items most asked for in it"), span=6),
            self._branch_prices(cur, p, stores, names),
        ]}

    def _branch_prices(self, cur, p, stores, names, key='branch_prices', item_ids=None):
        """The items rung up at a different price in different branches. A branch's price is the one on its newest sale
        line of the period, before any discount: the price on its shelf now, not an offer's."""
        _ = self.env._
        sep = _comma(self.env)
        items = "AND l.item_id = ANY(%(ids)s)" if item_ids is not None else ''
        cur.execute(f"""
            WITH latest AS (
                SELECT DISTINCT ON (l.item_id, l.unit_id, l.sto_id) l.item_id, l.unit_id, l.sto_id, l.price
                FROM invoice_line l
                WHERE l.doc_type = {SALE} AND l.qty > 0 AND l.price > 0
                      AND l.business_day BETWEEN %(start)s AND %(end)s {items} {self._where_store(stores, 'l.sto_id')}
                ORDER BY l.item_id, l.unit_id, l.sto_id, l.business_day DESC, l.month DESC, l.sth_id DESC),
            differ AS (
                SELECT item_id, unit_id FROM latest GROUP BY 1, 2
                HAVING max(price) - min(price) > %(tol)s)
            SELECT d.item_id, d.unit_id, array_agg(l.sto_id ORDER BY l.price, l.sto_id),
                   array_agg(l.price ORDER BY l.price, l.sto_id),
                   (SELECT coalesce(sum(s.sales_value - s.return_value), 0) FROM sales_day_item s
                    WHERE s.item_id = d.item_id AND s.unit_id = d.unit_id
                          AND s.business_day BETWEEN %(start)s AND %(end)s {self._where_store(stores, 's.sto_id')})
            FROM differ d JOIN latest l USING (item_id, unit_id)
            GROUP BY 1, 2 ORDER BY 5 DESC, 1, 2 LIMIT %(limit)s""",  # nosec B608 # SQL constants only; values are %(name)s params
                    {'start': p['start'], 'end': p['end'], 'stores': stores, 'ids': item_ids,
                     'tol': PRICE_TOLERANCE, 'limit': BRANCH_PRICE_ITEMS})
        found = cur.fetchall()
        info = self._items_info(cur, {r[0] for r in found})
        units = self._units(cur)
        period = {'start': p['start'], 'end': p['end']}
        rows = []
        for item, unit, sto_ids, prices, net in found:
            low, high = prices[0], prices[-1]
            rows.append({
                'name': info.get(item, {}).get('name'), 'item_code': info.get(item, {}).get('code'),
                'unit': units.get(unit, ''),
                'low_branch': names.get(sto_ids[0], str(sto_ids[0])), 'low': _num(low),
                'high_branch': names.get(sto_ids[-1], str(sto_ids[-1])), 'high': _num(high),
                'gap': _share(high - low, low), 'net': _num(net, 0),
                'every': sep.join(f"{names.get(s, s)} {_num(v)}" for s, v in zip(sto_ids, prices)),
                'every_prices': [(names.get(s, str(s)), _num(v)) for s, v in zip(sto_ids, prices)],
                # A price is no sum to open; the row opens every price the item sold at, and its
                # sales the item's own.
                'drills': {'low': None, 'high': None, 'gap': None,
                           'net': _drill('item', item_id=item, unit_id=unit, stores=stores, **period)},
                'drill': _drill('item_prices', item_id=item, unit_id=unit, stores=stores, **period),
            })
        section = _table(key, _("One item, a different price by branch"), [
            _column('name', _("Item"), 'text'), _column('unit', _("Unit"), 'text'),
            _column('low_branch', _("Cheapest in"), 'text'), _column('low', _("Its price"), 'money'),
            _column('high_branch', _("Dearest in"), 'text'), _column('high', _("Its price"), 'money'),
            _column('gap', _("Difference"), 'pct'), _column('every', _("Every branch"), 'text'),
            _column('net', _("Net sales"), 'amount'),
        ], rows, sub=_("the price on each branch's newest sale of the period, before any discount; the first "
                       "%(count)s by sales", count=BRANCH_PRICE_ITEMS),
            empty=_("Every branch sold each item at the same price in this selection."))
        section['print'] = [c[0] for c in section['columns'] if c[0] != 'every']
        # Excel: a price column a branch, never «زايد 84.0, الجيزة 105.0» in one cell.
        section['excel'] = {'every': [('every_prices', _("Price"), 'split')]}
        return section

    def _advise_items(self, data):
        _ = self.env._
        top = (_rows_of(data, 'by_demand') or [None])[0]
        if not top or not top['share']:
            return []
        return [_note('info', _("Items"),
                      _("%(item)s is in %(share)s of all invoices: the item that must never run out.",
                        item=top['name'], share=_fmt_pct(top['share'])), top['net'], drill=top['drill'])]

    # ------------------------------------------------------------------ what one branch sells more

    def _page_spread(self, cur, p, stores, names):
        """An item's share of a branch's sales against its share of the chain's: 2.0 means the
        branch sells twice as much of it as its size says. A low branch is a shelf, a price or a
        stock problem worth asking about; a high one is what the others could learn from."""
        _ = self.env._
        args = {'start': p['start'], 'end': p['end'], 'stores': stores, 'limit': SPREAD_ITEMS}
        cur.execute(f"""
            WITH top AS (
                SELECT item_id FROM sales_day_item
                WHERE business_day BETWEEN %(start)s AND %(end)s {self._where_store(stores)}
                GROUP BY 1 ORDER BY sum(sales_value - return_value) DESC LIMIT %(limit)s)
            SELECT s.item_id, s.sto_id, sum(s.sales_value - s.return_value)
            FROM sales_day_item s JOIN top USING (item_id)
            WHERE s.business_day BETWEEN %(start)s AND %(end)s {self._where_store(stores, 's.sto_id')}
            GROUP BY 1, 2""", args)  # nosec B608 # SQL constants only; values are %(name)s params
        by_item = {}
        for item, sto, value in cur.fetchall():
            by_item.setdefault(item, {})[sto] = value or 0
        totals = self._store_totals(cur, p['start'], p['end'], stores)
        branch_net = {s: v['net'] or 0 for s, v in totals.items() if (v['net'] or 0) > 0}
        chain = sum(branch_net.values())
        info = self._items_info(cur, by_item)
        rows = []
        for item, per in by_item.items():
            item_net = sum(per.values())
            if item_net <= 0 or not chain:
                continue
            index = {s: (per.get(s, 0) / net) / (item_net / chain) for s, net in branch_net.items()}
            best = max(index, key=index.get)
            worst = min(index, key=index.get)
            if index[best] < SPREAD_HIGH and index[worst] > SPREAD_LOW:
                continue
            rows.append({
                'name': info.get(item, {}).get('name'), 'item_code': info.get(item, {}).get('code'),
                'dept': info.get(item, {}).get('dept'),
                'net': _num(item_net, 0), 'best': names.get(best, str(best)), 'best_index': _num(index[best], 1),
                'worst': names.get(worst, str(worst)), 'worst_index': _num(index[worst], 1),
                'missing': sum(1 for s in branch_net if not per.get(s)),
                'spread': index[best] - index[worst],
                'tone': 'warn' if index[worst] <= SPREAD_LOW else None,
                'drill': self._item_drill(p, stores, item),
            })
        rows.sort(key=lambda r: -r.pop('spread'))
        return {'kpis': [
            _kpi('items', _("Items that differ"), len(rows), kind='int',
                 sub=_("of the %(count)s best sellers", count=len(by_item))),
        ], 'sections': [_table('spread', _("Items one branch sells far more or less of"), [
            _column('name', _("Item"), 'text'), _column('dept', _("Department"), 'text'),
            _column('net', _("Net sales"), 'amount'),
            _column('best', _("Sells most in"), 'text'), _column('best_index', _("× its size"), 'num'),
            _column('worst', _("Sells least in"), 'text'), _column('worst_index', _("× its size"), 'num'),
            _column('missing', _("Branches not selling it"), 'int'),
        ], rows, sub=_("1.0 = the branch sells it in proportion to its size; click an item for every branch"))]}

    def _advise_spread(self, data):
        _ = self.env._
        notes = []
        for row in [r for r in _rows_of(data, 'spread') if r['worst_index'] <= SPREAD_LOW][:2]:
            # A branch that sells none of it is the lowest of all, so the branch named is one of
            # the missing ones whenever there are any.
            if not row['missing']:
                text = _("%(item)s sells at %(index)s× its share in %(branch)s: a shelf, a price or a stock "
                         "question.", item=row['name'], index=row['worst_index'], branch=row['worst'])
            elif row['missing'] == 1:
                text = _("%(item)s does not sell at all in %(branch)s: a shelf, a price or a stock question.",
                         item=row['name'], branch=row['worst'])
            else:
                text = _("%(item)s does not sell at all in %(count)s branches, %(branch)s among them: a shelf, a "
                         "price or a stock question.", item=row['name'], count=row['missing'], branch=row['worst'])
            notes.append(_note('warn', _("Items"), text, row['net'], drill=row['drill']))
        return notes

    # ------------------------------------------------------------------ what goes with what

    def _page_basket(self, cur, p, stores, names):
        _ = self.env._
        # A bag goes with everything: the excluded items (settings/excluded_item.py) are not among the
        # items paired, while every invoice still counts towards the × chance.
        excluded, listed = self._excluded_items(), len(self.env['retail.sales.excluded.item']._item_ids())
        args = {'start': p['start'], 'end': p['end'], 'stores': stores, 'limit': BASKET_ITEMS, 'excluded': excluded}
        where = f"business_day BETWEEN %(start)s AND %(end)s AND doc_type = {SALE} {self._where_store(stores)}"
        cur.execute(f"""
            WITH top AS (
                SELECT item_id, count(DISTINCT (month, sth_id)) AS n FROM invoice_line
                WHERE {where} AND item_id <> ALL(%(excluded)s)
                GROUP BY 1 ORDER BY 2 DESC LIMIT %(limit)s),
            l AS (
                SELECT DISTINCT month, sth_id, item_id FROM invoice_line
                WHERE {where} AND item_id IN (SELECT item_id FROM top))
            SELECT a.item_id, b.item_id, count(*), ta.n, tb.n
            FROM l a JOIN l b ON a.month = b.month AND a.sth_id = b.sth_id AND a.item_id < b.item_id
            JOIN top ta ON ta.item_id = a.item_id JOIN top tb ON tb.item_id = b.item_id
            GROUP BY 1, 2, 4, 5 ORDER BY 3 DESC LIMIT 30""", args)  # nosec B608 # SQL constants only; values are %(name)s params
        pairs = cur.fetchall()
        cur.execute(f"SELECT count(*) FROM invoice WHERE {where}", args)  # nosec B608 # SQL constants only; values are %(name)s params
        invoices = cur.fetchone()[0]
        info = self._items_info(cur, {r[0] for r in pairs} | {r[1] for r in pairs})
        rows = [{
            'first': info.get(a, {}).get('name'), 'first_code': info.get(a, {}).get('code'),
            'second': info.get(b, {}).get('name'), 'second_code': info.get(b, {}).get('code'), 'together': n,
            'of_first': _share(n, na), 'of_second': _share(n, nb),
            'lift': _num(n * invoices / (na * nb), 1) if na and nb else None,
            'drill': _drill('invoices', start=p['start'], end=p['end'], stores=stores, doc_type=SALE,
                            item_ids=[a, b]),
        } for a, b, n, na, nb in pairs]
        return {'kpis': [], 'sections': [_table('pairs', _("Bought together"), [
            _column('first', _("Item"), 'text'), _column('second', _("With"), 'text'),
            _column('together', _("Invoices with both"), 'int'),
            _column('of_first', _("Of the first's invoices"), 'pct'),
            _column('of_second', _("Of the second's invoices"), 'pct'),
            _column('lift', _("× chance"), 'num'),
        ], rows, sub=_("among the %(count)s items most asked for, %(excluded)s excluded items left out; × chance "
                       "above 1 means they go together more than chance would", count=BASKET_ITEMS,
                       excluded=listed) if listed else
            _("among the %(count)s items most asked for; × chance above 1 means they go together more than chance "
              "would", count=BASKET_ITEMS))]}

    def _advise_basket(self, data):
        _ = self.env._
        pairs = [r for r in _rows_of(data, 'pairs') if (r['lift'] or 0) >= BASKET_LIFT]
        if not pairs:
            return []
        top = max(pairs, key=lambda r: r['together'])
        return [_note('info', _("Items"),
                      _("%(first)s and %(second)s are bought together %(lift)s× more than chance: shelve them "
                        "side by side, or offer them as a pair.", first=top['first'], second=top['second'],
                        lift=top['lift']),
                      drill=top['drill'])]

    # ------------------------------------------------------------------ what sells more and less

    def _movers(self, cur, p, stores, item_ids=None):
        """What sells more and what sells less than on the days compared:
        every item in its own unit on the branches already selling when those days began, as every
        growth here, so a new branch does not read as everything rising. Ranked by the change in
        pounds, the one measure that adds up across units; the quantity beside it says whether
        customers took more of it or only paid more for it. `item_ids` keeps it to those items (our
        products). Returns the items' (item, unit, qty, qty before, value, value before, change),
        a row maker for any of them, the columns and the windows its drills open."""
        _ = self.env._
        args = {'start': p['start'], 'end': p['end'], 'pstart': p['prev_start'], 'pend': p['prev_end'],
                'stores': stores, 'comparable': sorted(self._comparable(cur, p['prev_start'])), 'ids': item_ids}
        items_only = "AND s.item_id = ANY(%(ids)s)" if item_ids is not None else ''
        span = f"""
            FROM sales_day_item s JOIN item i ON i.item_id = s.item_id
            WHERE (s.business_day BETWEEN %(start)s AND %(end)s OR s.business_day BETWEEN %(pstart)s AND %(pend)s)
                  AND s.sto_id = ANY(%(comparable)s) {items_only} {self._where_store(stores, 's.sto_id')}"""
        sums = """
                   sum(s.sold_qty - s.returned_qty) FILTER (WHERE s.business_day >= %(start)s),
                   sum(s.sold_qty - s.returned_qty) FILTER (WHERE s.business_day <= %(pend)s),
                   coalesce(sum(s.sales_value - s.return_value) FILTER (WHERE s.business_day >= %(start)s), 0),
                   coalesce(sum(s.sales_value - s.return_value) FILTER (WHERE s.business_day <= %(pend)s), 0)"""
        cur.execute(f"SELECT s.item_id, s.unit_id, {sums} {span} GROUP BY 1, 2", args)
        items = [(i, u, q, qp, v, vp, v - vp) for i, u, q, qp, v, vp in cur.fetchall()]
        info = self._items_info(cur, {r[0] for r in items})
        units = self._units(cur)
        # Every figure here counts the same branches only, and so does what it opens.
        same = [s for s in args['comparable'] if stores is None or s in stores] or [-1]
        now = {'start': p['start'], 'end': p['end'], 'stores': same}
        before = {'start': p['prev_start'], 'end': p['prev_end'], 'stores': same}

        def row(item, unit, qty, qty_prev, value, value_prev, change):
            new = not qty_prev
            return {
                'name': info.get(item, {}).get('name'), 'item_code': info.get(item, {}).get('code'),
                'dept': info.get(item, {}).get('dept'),
                'qty': _num(qty or 0, 1), 'qty_unit': units.get(unit, ''),
                'qty_prev': _num(qty_prev or 0, 1), 'qty_prev_unit': units.get(unit, ''),
                'qty_growth': None if new else _pct(qty or 0, qty_prev),
                'badges': {'qty_growth': _("New")} if new else {},
                'net': _num(value, 0), 'change': _num(change, 0),
                'tone': 'good' if change > 0 else 'bad' if change < 0 else None,
                'drills': {'qty_prev': _drill('item', item_id=item, unit_id=unit, **before),
                           'qty_growth': None, 'change': None},
                'drill': _drill('item', item_id=item, unit_id=unit, **now),
            }

        columns = [
            _column('name', _("Item"), 'text'), _column('dept', _("Department"), 'text'),
            _column('qty', _("Quantity"), 'qty'), _column('qty_prev', self._compared(p)['title'], 'qty'),
            _column('qty_growth', _("Quantity change"), 'delta'), _column('net', _("Net sales"), 'amount'),
            _column('change', _("Change"), 'signed_amount'),
        ]
        sub = _("ranked by the change in pounds; the quantity in the item's own unit says whether customers took "
                "more of it or paid more for it; the branches already selling when the days compared began")
        return {'items': items, 'row': row, 'columns': columns, 'sub': sub, 'now': now, 'before': before,
                'span': span, 'sums': sums, 'args': args}

    def _page_movers(self, cur, p, stores, names):
        _ = self.env._
        if p['partial']:
            empty = _("%(day)s is not over: not compared", day=p['last'])
            return {'kpis': [], 'sections': [_table('up', _("Selling more"), [], [], empty=empty),
                                             _table('down', _("Selling less"), [], [], empty=empty)]}
        m = self._movers(cur, p, stores)
        items = m['items']
        cur.execute(f"SELECT i.dept_id, {m['sums']} {m['span']} GROUP BY 1", m['args'])
        depts = cur.fetchall()
        up = sorted((r for r in items if r[6] > 0), key=lambda r: -r[6])[:MOVERS]
        down = sorted((r for r in items if r[6] < 0), key=lambda r: r[6])[:MOVERS]
        dept_names = self._class_names(cur, 'dept')
        dept_rows = sorted(({
            'name': dept_names.get(d) or _("No department"), 'net': _num(v, 0), 'before': _num(vp, 0),
            'change': _num(v - vp, 0), 'growth': _pct(v, vp),
            'tone': 'good' if v > vp else 'bad' if v < vp else None,
            'drills': {'before': _drill('dept_items', dept_id=d, **m['before']), 'change': None, 'growth': None},
            'drill': _drill('dept_items', dept_id=d, **m['now']),
        } for d, _q, _qp, v, vp in depts if v or vp), key=lambda r: -(r['change'] or 0))
        return {'kpis': [
            _kpi('up', _("Items selling more"), sum(1 for r in items if r[6] > 0), kind='int',
                 sub=_("%(value)s EGP more", value=_fmt_money(sum(r[6] for r in items if r[6] > 0)))),
            _kpi('down', _("Items selling less"), sum(1 for r in items if r[6] < 0), kind='int',
                 tone='warn' if down else None,
                 sub=_("%(value)s EGP less", value=_fmt_money(-sum(r[6] for r in items if r[6] < 0)))),
            _kpi('change', _("Same branches"), _num(sum(r[6] for r in items), 0), kind='signed_amount',
                 sub=_("the change in net sales, the items' changes added up")),
        ], 'sections': [
            _table('up', _("Selling more"), m['columns'], [m['row'](*r) for r in up], span=6, sub=m['sub']),
            _table('down', _("Selling less"), m['columns'], [m['row'](*r) for r in down], span=6, sub=m['sub']),
            _table('depts', _("Departments"), [
                _column('name', _("Department"), 'text'), _column('net', _("This period"), 'amount'),
                _column('before', self._compared(p)['title'], 'amount'), _column('change', _("Change"), 'signed_amount'),
                _column('growth', _("Growth"), 'delta'),
            ], dept_rows, sub=_("the branches already selling when the days compared began")),
        ]}

    # ------------------------------------------------------------------ every discount and what it did

    def _discount_runs(self, cur, p, stores, item_ids=None):
        """Every price an item was sold at under the price of its day, read on its own as a discount
: how deep, whether an offer or a cashier's own discount (owner decision D2, over the
        whole chain), and its whole run, which may have begun before the period chosen and may
        still go on: the days the item sold at that price, followed back and forward from the
        period while no RUN_GAP days pass without one. Over the run: what sold at that price, in its
        unit and in pounds, and a day of the item's sales (any price) against a day of the
        OFFER_BEFORE days before the run began, in quantity and in pounds. A run with no history
        before it in the mirror is not compared."""
        _ = self.env._
        items = "AND item_id = ANY(%(ids)s)" if item_ids is not None else ''
        args = {'start': p['start'], 'end': p['end'], 'stores': stores, 'tol': PRICE_TOLERANCE, 'limit': OFFERS,
                'ids': item_ids}
        cur.execute(f"""
            WITH {self._day_priced(None, points=True)}
            SELECT item_id, unit_id, {paid_at()}, max(list_price), min(business_day), max(business_day),
                   bool_or(offer), max(point_branches)
            FROM classified WHERE offer IS NOT NULL {items} {self._where_store(stores)}
            GROUP BY 1, 2, 3 ORDER BY sum((list_price - paid) * qty) DESC, 1, 2, 3 LIMIT %(limit)s""", args)  # nosec B608 # SQL constants only; values are %(name)s params
        points = cur.fetchall()
        if not points:
            return []
        cur.execute("SELECT min(business_day) FROM sales_day_store")
        first_day = cur.fetchone()[0]
        each = {'n': list(range(len(points))), 'items': [r[0] for r in points], 'units': [r[1] for r in points],
                'paid': [r[2] for r in points], 'a': [r[4] for r in points], 'b': [r[5] for r in points],
                'stores': stores, 'last': p['last']}
        # The days each price was rung up on under the price of its day around the period, to find
        # where its run begins and ends: the lines drill's own test, so what the run sold is what it
        # opens. A day the same price was the day's price is no day of the discount. A day the item
        # sold at its full price and not once at the discount's is the price come back: the run
        # stops there. Both on the same day is a branch outside a chain's offer, and the offer goes
        # on.
        at = f"{paid_at('pr')} = o.paid AND {below_price('pr')}"
        cur.execute(f"""
            WITH {self._day_priced(stores, "AND l.item_id = ANY(%(items)s)")}
            SELECT o.n, pr.business_day, sum(pr.qty) FILTER (WHERE {at}), sum(pr.net_value) FILTER (WHERE {at}),
                   sum((pr.list_price - pr.paid) * pr.qty) FILTER (WHERE {at}),
                   bool_or({at_price('pr')})
            FROM unnest(%(n)s::int[], %(items)s::int[], %(units)s::int[], %(paid)s::numeric[]) AS o(n, item, unit, paid)
            JOIN priced pr ON pr.item_id = o.item AND pr.unit_id = o.unit
                 AND (({at}) OR {at_price('pr')})
            GROUP BY 1, 2""", {**each, 'tol': PRICE_TOLERANCE, 'end': p['last'],  # nosec B608 # SQL constants only; values are %(name)s params
                               'start': min(r[4] for r in points) - timedelta(days=RUN_LOOKBACK)})
        days, back = {}, {}
        for n, day, qty, value, given, full in cur.fetchall():
            if qty is not None:
                days.setdefault(n, {})[day] = (qty or 0, value or 0, given or 0)
            elif full:
                back.setdefault(n, []).append(day)
        runs = []
        for n, (_item, _unit, _paid, _price, a, b, _offer, _branches) in enumerate(points):
            sold_on = sorted(days.get(n, {}))
            returned = back.get(n, [])
            first = a
            for day in reversed([d for d in sold_on if d < a]):
                if (first - day).days > RUN_GAP or any(day < r < first for r in returned):
                    break
                first = day
            last = b
            for day in [d for d in sold_on if d > b]:
                if (day - last).days > RUN_GAP or any(last < r < day for r in returned):
                    break
                last = day
            ended = min((r for r in returned if r > last), default=None)
            runs.append((first, last, ended))
        cur.execute(f"""
            SELECT o.n,
                   coalesce(sum(s.sold_qty - s.returned_qty) FILTER (WHERE s.business_day >= o.a), 0),
                   coalesce(sum(s.sold_qty - s.returned_qty) FILTER (WHERE s.business_day < o.a), 0),
                   coalesce(sum(s.sales_value - s.return_value) FILTER (WHERE s.business_day >= o.a), 0),
                   coalesce(sum(s.sales_value - s.return_value) FILTER (WHERE s.business_day < o.a), 0),
                   count(DISTINCT s.business_day) FILTER (WHERE s.business_day < o.a AND s.sold_qty > 0)
            FROM unnest(%(n)s::int[], %(items)s::int[], %(units)s::int[], %(a)s::date[], %(b)s::date[])
                 AS o(n, item, unit, a, b)
            LEFT JOIN sales_day_item s ON s.item_id = o.item AND s.unit_id = o.unit
                 AND s.business_day BETWEEN o.a - {OFFER_BEFORE} AND o.b {self._where_store(stores, 's.sto_id')}
            GROUP BY o.n""", {**each, 'a': [r[0] for r in runs], 'b': [r[1] for r in runs]})  # nosec B608 # SQL constants only; values are %(name)s params
        sold = {n: rest for n, *rest in cur.fetchall()}
        info = self._items_info(cur, {r[0] for r in points})
        units = self._units(cur)
        rows = []
        for n, (item, unit, paid, list_price, _a, _b, offer, branches) in enumerate(points):
            first, last, ended = runs[n]
            # Not back at its price and still sold at the discount within a gap of the backup's
            # last day: a day with no sale at all does not end it.
            running = ended is None and (p['last'] - last).days <= RUN_GAP
            run = [v for d, v in days.get(n, {}).items() if first <= d <= last]
            qty_at, value_at, given = (sum(r[i] for r in run) for i in range(3))
            length = (last - first).days + 1
            during, before, value_during, value_before, days_before = sold.get(n, (0, 0, 0, 0, 0))
            known = first_day is not None and first - timedelta(days=OFFER_BEFORE) >= first_day
            per_day, per_day_before = during / length, before / OFFER_BEFORE
            # No real base, no percentage: the days before are still shown, as a new branch's growth is.
            based = known and days_before >= LIFT_MIN_DAYS
            lift = _pct(per_day, per_day_before) if based else None
            value_lift = _pct(value_during / length, value_before / OFFER_BEFORE) if based else None
            if not offer:
                tone = 'warn'
            elif lift is not None and lift <= 0:
                tone = 'bad'
            else:
                tone = 'good' if (lift or 0) >= OFFER_LIFT_GOOD else None
            # Said so the reader knows why there is no percentage.
            no_history = _("New: nothing sold before the offer to measure against")
            little = _("Too little before the offer to measure: sold on only %(days)s of the %(before)s days before it",
                       days=days_before, before=OFFER_BEFORE)
            rows.append({
                'item_id': item, 'unit_id': unit,
                'name': info.get(item, {}).get('name'), 'item_code': info.get(item, {}).get('code'),
                'unit': units.get(unit, ''),
                'list_price': _num(list_price), 'paid': _num(paid),
                'off': _share(list_price - paid, list_price) if list_price else None,
                'kind': self._discount_kind(offer, branches), 'offer': offer,
                'from': first.isoformat(), 'to': last.isoformat(), 'days': length,
                'running': _("running") if running else (
                    _("the price came back %(day)s", day=ended.isoformat()) if ended
                    else _("ended %(day)s", day=last.isoformat())),
                'is_running': running,
                'qty_at': _num(qty_at, 1), 'qty_at_unit': units.get(unit, ''), 'value_at': _num(value_at, 0),
                'qty_before': _num(before, 1) if known else None,
                'per_day': _num(per_day, 1), 'per_day_before': _num(per_day_before, 1) if known else None,
                'lift': lift, 'value_lift': value_lift,
                'extra': _num((per_day - per_day_before) * length, 1) if known else None,
                # The same in pounds, for the weekly report's offer that brought the most.
                'extra_value': _num((value_during / length - value_before / OFFER_BEFORE) * length, 0)
                if known else None,
                'given': _num(given, 0),
                'badges': ({'qty_before': no_history, 'per_day_before': no_history, 'lift': no_history,
                            'value_lift': no_history, 'extra': no_history} if not known else
                           {'lift': little, 'value_lift': little} if not based else {}),
                'tone': tone,
                # What sold at the price, and what it gave away, open those lines; the days before open
                # the item's sales then; its pounds, a day of them and a lift are worked out.
                'drills': {'qty_at': _drill('lines', kind='below_price', item_id=item, unit_id=unit,
                                            price=float(paid), stores=stores, start=first, end=last),
                           'qty_before': _drill('item', item_id=item, unit_id=unit, stores=stores,
                                                start=first - timedelta(days=OFFER_BEFORE),
                                                end=first - timedelta(days=1)),
                           'per_day': None, 'per_day_before': None, 'off': None, 'lift': None, 'value_lift': None,
                           'extra': None, 'days': None, 'running': None, 'value_at': None},
                'drill': _drill('lines', kind='below_price', item_id=item, unit_id=unit, price=float(paid),
                                stores=stores, start=first, end=last),
            })
        return rows

    def _discount_table(self, rows, key, title):
        """The discounts as cards on the screen: on each, how deep, what it did to the sales and what sold since it began, large; the
        rest in a line under them. The same rows and columns print and go to Excel as a table."""
        _ = self.env._
        section = _table(key, title, [
            _column('name', _("Item"), 'text'), _column('unit', _("Unit"), 'text'),
            _column('kind', _("Offer or discount"), 'text'),
            _column('list_price', _("Price before the discount"), 'money'),
            _column('paid', _("Price after the discount"), 'money'), _column('off', _("Discount"), 'pct'),
            _column('from', _("Since"), 'text'), _column('days', _("Days"), 'int'),
            _column('running', _("Now"), 'text'),
            _column('qty_at', _("Sold since it began"), 'qty'),
            _column('value_at', _("Sold since it began, EGP"), 'amount'),
            _column('qty_before', _("Sold in the days before"), 'num'),
            _column('per_day_before', _("A day before"), 'num'), _column('per_day', _("A day since"), 'num'),
            _column('lift', _("Sales against before the offer"), 'delta'), _column('value_lift', _("In pounds, against before the offer"), 'delta'),
            _column('extra', _("Sold more"), 'num'), _column('given', _("Discount value"), 'amount'),
        ], rows, sub=_("every price under the price of its day, read as a discount, from the day it began to the last "
                       "day it was sold at; the lift is a day since it began against a day of the %(days)s days "
                       "before, read only when it sold on %(min)s of them or more; red: an offer that sold no more; "
                       "green: %(lift)s%% more "
                       "or better; amber: a cashier's own discount", days=OFFER_BEFORE, lift=OFFER_LIFT_GOOD,
                       min=LIFT_MIN_DAYS),
            empty=_("Nothing was sold under the price of its day in this selection."))
        # On paper only what a decision needs; the screen and Excel keep every column.
        section['print'] = ['name', 'kind', 'list_price', 'paid', 'off', 'from', 'running', 'value_at', 'lift',
                            'given']
        # The price after the discount large and the one before it struck through, then two figures
        # and four facts; every column stays in the rows' view of the print columns, on paper and in
        # Excel.
        section['cards'] = {
            'title': 'name', 'tags': ['unit', 'kind', 'running'], 'views': True,
            'price': {'now': 'paid', 'was': 'list_price'},
            'big': [_column('off', _("Discount"), 'pct'), _column('lift', _("Sales against before the offer"), 'delta')],
            'facts': [_column('value_at', _("Sold since it began"), 'amount'),
                      _column('given', _("Discount value"), 'amount'),
                      _column('from', _("Since"), 'text'), _column('days', _("Days"), 'int')],
        }
        return section

    def _page_offers(self, cur, p, stores, names):
        _ = self.env._
        rows = self._discount_runs(cur, p, stores)
        offers = [r for r in rows if r['offer']]
        flat = [r for r in offers if r['tone'] == 'bad']
        running = [r for r in rows if r['is_running']]
        results = self._offer_results(cur, p, stores, rows)
        more = [r for r in results if r['growth'] and r['growth'] > 0]
        less = [r for r in results if r['growth'] and r['growth'] < 0]
        return {'kpis': [
            _kpi('offers', _("Offers"), len(offers), kind='int',
                 sub=_("a price under the day's at %(cashiers)s tills or in %(branches)s branches",
                       cashiers=OFFER_CASHIERS, branches=OFFER_BRANCHES)),
            _kpi('cashier', _("Cashiers' own discounts"), len(rows) - len(offers), kind='int',
                 tone='warn' if len(rows) > len(offers) else None,
                 sub=_("%(value)s EGP in discounts",
                       value=_fmt_money(sum(r['given'] or 0 for r in rows if not r['offer'])))),
            _kpi('running', _("Running now"), len(running), kind='int',
                 sub=_("still sold under its price, and the price not back")),
            _kpi('given', _("Discount value on offers"), _num(sum(r['given'] or 0 for r in offers), 0)),
            _kpi('flat', _("Offers that sold no more"), len(flat), kind='int', tone='bad' if flat else None,
                 sub=_("%(value)s EGP of discount on them", value=_fmt_money(sum(r['given'] or 0 for r in flat)))),
            _kpi('offers_result', _("Offers that sold more"), len(more) if results else None, kind='int',
                 tone='bad' if less and len(less) >= len(more) else 'good' if more else None,
                 sub=_("of %(count)s measured; %(less)s sold less than usual", count=len(results), less=len(less)),
                 hint=_("Each offer's sales on its days against the item's usual sales in as many days before it, "
                        "in pounds. Sales only: no cost is read.")),
        ], 'sections': [
            self._offer_results_table(results),
            # The price back, a discount leaves the running ones and is kept under them, for what it
            # did.
            self._discount_table(running, 'offers', _("Discounts running now")),
            self._discount_table([r for r in rows if not r['is_running']], 'offers_ended',
                                 _("Discounts over: the price is back")),
        ]}

    def _advise_offers(self, data):
        _ = self.env._
        notes = []
        fell = [r for r in _rows_of(data, 'offer_results') if r['growth'] is not None and r['growth'] < 0]
        if fell:
            worst = min(fell, key=lambda r: r['growth'])
            note = _note('bad', _("Prices"), _(
                "%(count)s offers sold less than usual although discounted; %(item)s the most, %(pct)s%% less. "
                "Check them before running them again.", count=len(fell), item=worst['name'] or '',
                pct=f"{-worst['growth']:,.0f}"),
                sum(-r['added'] for r in fell), drill=worst['drill'])
            # Kept with the offers' results (core/access.py).
            note['key'] = 'offers_result'
            notes.append(note)
        flat = [r for r in _rows_of(data, 'offers') + _rows_of(data, 'offers_ended') if r['tone'] == 'bad']
        if not flat:
            return notes
        given = sum(r['given'] or 0 for r in flat)
        # Opens those offers' own lines.
        stores = next((r['drill']['params'].get('stores') for r in flat if r.get('drill')), None)
        drill = _drill('offer_lines', offer=True, item_ids=sorted({r['item_id'] for r in flat}), stores=stores,
                       start=min(r['from'] for r in flat), end=max(r['to'] for r in flat))
        return notes + [_note('warn', _("Prices"),
                      _("%(count)s offers sold no more than in the %(days)s days before them, with %(value)s EGP of "
                        "discount: worth a second look.", count=len(flat), days=OFFER_BEFORE, value=_fmt_money(given)),
                      given, drill=drill)]
