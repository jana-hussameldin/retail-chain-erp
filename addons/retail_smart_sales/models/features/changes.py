"""What changed: the prices True5 changed in the chosen days, the
items each branch began or stopped selling, the purchase prices a supplier raised, and each
department's days of stock with the profit a pound of its stock makes. Each is a part of the page it
belongs on (core/model.py PARTS), read from the same mirror, nothing written anywhere.
"""
from datetime import timedelta

from odoo import models

from ..core.sections import _column, _drill, _kpi, _num, _pct, _share, _table
from ..core.sql import COST, COVER_DAYS, PURCHASE, REAL_COST, SALE, own_item_rows, stock_value, vat_join

# The tables list the newest price changes and the largest raises, this many each. Their cards count
# every one and open them all: a card was its table's length, and never said more than 60.
PRICE_CHANGES = 60
# A purchase price this much above the one before it from the same supplier is a raise worth seeing.
RAISE_PCT = 1.0
SUPPLIER_RAISES = 60


class RetailSmartSalesChanges(models.AbstractModel):
    _inherit = 'retail.smart.sales'

    # ------------------------------------------------------------------ s1 and s3: the items page

    def _price_changes(self, cur, start, end, stores, limit, offset=0):
        """(how many prices True5 changed from `start` to `end`, the newest `limit` of them from
        `offset`), each (item, unit, place, price before, price, saved at), the place 0 for the
        chain's own price. The card counts them all and its drill pages through the same query, so
        the two always agree.

        Each price is set against the one it replaced for the same True5 item, unit and place: the
        item the row really is (sql.own_item_rows), not the item a merge shows it as. One timeline for
        two merged items read the cheaper one's price after the dearer one's as a change nobody made.
        The merge still shows them as one: the same change saved on both on the same day is one
        change, listed once. A row saved with no price is no price (sql.day_price): the price after
        it is set against the one before it."""
        cur.execute(f"""
            WITH steps AS (
                SELECT item_id, unit_id, coalesce(sto_id, 0) AS sto, price, price_date, cip_id,
                       lag(price) OVER (PARTITION BY own_item_id, unit_id, coalesce(sto_id, 0)
                                        ORDER BY price_date NULLS FIRST, cip_id) AS before
                FROM {own_item_rows('item_price', 'AND price IS NOT NULL')} p),
            changed AS (
                SELECT DISTINCT ON (item_id, unit_id, sto, price_date::date, before, price)
                       item_id, unit_id, sto, before, price, price_date, cip_id
                FROM steps
                WHERE price_date::date BETWEEN %(start)s AND %(end)s AND before IS NOT NULL AND before <> price
                      {'AND (sto = 0 OR sto = ANY(%(stores)s))' if stores is not None else ''}
                ORDER BY item_id, unit_id, sto, price_date::date, before, price, price_date DESC, cip_id DESC)
            SELECT item_id, unit_id, sto, before, price, price_date, count(*) OVER () FROM changed
            ORDER BY price_date DESC, item_id, unit_id, sto, cip_id LIMIT %(limit)s OFFSET %(offset)s""",  # nosec B608 # SQL constants only; values are %(name)s params
                    {'start': start, 'end': end, 'stores': stores, 'limit': limit, 'offset': offset})
        found = cur.fetchall()
        if found:
            return found[0][6], [r[:6] for r in found]
        # Past the last page the count still says how many there are.
        return (self._price_changes(cur, start, end, stores, 1)[0] if offset else 0), []

    def _price_change_columns(self):
        _ = self.env._
        return [
            _column('day', _("Day"), 'date'), _column('name', _("Item"), 'text'), _column('unit', _("Unit"), 'text'),
            _column('where', _("Where"), 'text'), _column('before', _("Price before"), 'money'),
            _column('now', _("Price now"), 'money'), _column('change', _("Change"), 'delta'),
        ]

    def _price_change_rows(self, cur, found, names, stores, period):
        """The price changes table's rows, and the drill's its card opens: one shape for both."""
        _ = self.env._
        info = self._items_info(cur, {r[0] for r in found})
        units = self._units(cur)
        return [{
            'day': at.date().isoformat(), 'name': info.get(item, {}).get('name'),
            'item_code': info.get(item, {}).get('code'), 'unit': units.get(unit, ''),
            'where': names.get(sto, str(sto)) if sto else _("The whole chain"),
            'before': _num(before), 'now': _num(price), 'change': _pct(price, before),
            'drills': {'before': None, 'now': None, 'change': None, 'day': None},
            'drill': _drill('item_prices', item_id=item, unit_id=unit, stores=stores, **period),
        } for item, unit, sto, before, price, at in found]

    def _page_changes(self, cur, p, stores, names):
        _ = self.env._
        period = {'start': p['start'], 'end': p['end']}
        args = {**period, 'stores': stores}
        # Each price against the one it replaced, for the same unit at the same place (the chain's own,
        # or a branch's own price): the newest PRICE_CHANGES in the table, every one on the card.
        changed, found = self._price_changes(cur, p['start'], p['end'], stores, PRICE_CHANGES)
        changes = self._price_change_rows(cur, found, names, stores, period)

        # Begun: sold in the period and never before it in that branch. Stopped: sold in the days
        # compared and not once in the period; only over whole days, a day still being sold has not
        # had its chance.
        cur.execute(f"""
            WITH first AS (
                SELECT sto_id, item_id, min(business_day) AS first_day FROM sales_day_item
                WHERE true {self._where_store(stores)} GROUP BY 1, 2)
            SELECT sto_id, array_agg(item_id ORDER BY item_id) FROM first
            WHERE first_day BETWEEN %(start)s AND %(end)s GROUP BY 1""", args)  # nosec B608 # SQL constants only; values are %(name)s params
        began = dict(cur.fetchall())
        stopped = {}
        if not p['partial']:
            cur.execute(f"""
                SELECT b.sto_id, array_agg(DISTINCT b.item_id) FROM sales_day_item b
                WHERE b.business_day BETWEEN %(pstart)s AND %(pend)s AND b.sold_qty > 0 {self._where_store(stores, 'b.sto_id')}
                      AND NOT EXISTS (SELECT 1 FROM sales_day_item n WHERE n.sto_id = b.sto_id AND n.item_id = b.item_id
                                      AND n.business_day BETWEEN %(start)s AND %(end)s AND n.sold_qty > 0)
                GROUP BY 1""", {**args, 'pstart': p['prev_start'], 'pend': p['prev_end']})  # nosec B608 # SQL constants only; values are %(name)s params
            stopped = dict(cur.fetchall())
        prev = {'start': p['prev_start'], 'end': p['prev_end']}

        def lines(sto, ids, window):
            # As the list it opens counts them: an item in two units is two lines.
            if not ids:
                return 0
            cur.execute("""
                SELECT count(*) FROM (SELECT DISTINCT item_id, unit_id FROM sales_day_item
                                      WHERE sto_id = %(sto)s AND item_id = ANY(%(ids)s)
                                            AND business_day BETWEEN %(start)s AND %(end)s) x""",
                        {'sto': sto, 'ids': ids, **window})
            return cur.fetchone()[0]

        branches = []
        for sto in sorted(set(began) | set(stopped), key=lambda s: names.get(s, str(s))):
            new, gone = began.get(sto, []), stopped.get(sto, [])
            branches.append({
                'name': names.get(sto, str(sto)), 'began': lines(sto, new, period),
                'stopped': lines(sto, gone, prev) if not p['partial'] else None,
                'drills': {'name': _drill('branch', sto_id=sto, **period),
                           'began': _drill('dept_items', item_ids=new, title=_("Begun in %(branch)s",
                                                                                branch=names.get(sto, sto)),
                                           stores=[sto], **period) if new else None,
                           'stopped': _drill('dept_items', item_ids=gone, title=_("Stopped in %(branch)s",
                                                                                   branch=names.get(sto, sto)),
                                             stores=[sto], **prev) if gone else None},
            })
        if changed > len(changes):
            # Its own clause, which the printed reports keep: the clauses that say what a click opens
            # are the screen's (retail_reports SCREEN_ONLY).
            shown = _("the newest %(shown)s of %(count)s; the card opens every one; an item opens every price it "
                      "sold at", shown=len(changes), count=changed)
        else:
            shown = _("the newest first; an item opens every price it sold at")
        return {'kpis': [
            _kpi('price_changes', _("Prices changed"), changed, kind='int', sub=_("in True5 in these days"),
                 drill=_drill('price_changes', stores=stores, **period)),
        ], 'sections': [
            _table('price_changes', _("Prices True5 changed in these days"), self._price_change_columns(), changes,
                   span=7, sub=shown, empty=_("No price changed in these days.")),
            _table('began_stopped', _("Items begun and stopped in every branch"), [
                _column('name', _("Branch"), 'text'), _column('began', _("Began selling"), 'int'),
                _column('stopped', _("Stopped selling"), 'int'),
            ], branches, span=5, sub=_("began: sold for the first time in that branch; stopped: sold in the days "
                                       "compared and not once in these"),
                empty=_("No branch began or stopped an item in these days.")),
        ]}

    # ------------------------------------------------------------------ s2: the suppliers page

    def _supplier_raises(self, cur, start, end, stores, limit, offset=0):
        """(how many purchase prices a supplier raised from `start` to `end`, the largest `limit` of
        them from `offset`), each (supplier, item, unit, day received, price before, price, store):
        the newest raise of an item in a unit from a supplier. As the price changes, the card counts
        them all and its drill pages through the same query."""
        cur.execute(f"""
            WITH bought AS (
                SELECT d.supp_id, l.item_id, l.unit_id, l.doc_day, l.price, l.sto_id,
                       lag(l.price) OVER (PARTITION BY d.supp_id, l.item_id, l.unit_id
                                          ORDER BY l.doc_day, l.month, l.sth_id, l.line_no) AS before
                FROM stock_doc_line l JOIN stock_doc d ON d.month = l.month AND d.sth_id = l.sth_id
                WHERE l.doc_type = {PURCHASE} AND l.price > 0 AND d.supp_id IS NOT NULL),
            raised AS (
                SELECT DISTINCT ON (supp_id, item_id, unit_id) supp_id, item_id, unit_id, doc_day, before, price, sto_id
                FROM bought
                WHERE doc_day BETWEEN %(start)s AND %(end)s AND before > 0
                      AND price > before * (1 + %(raise)s / 100.0) {self._where_store(stores)}
                ORDER BY supp_id, item_id, unit_id, doc_day DESC)
            SELECT supp_id, item_id, unit_id, doc_day, before, price, sto_id, count(*) OVER () FROM raised
            ORDER BY price / before DESC, supp_id, item_id, unit_id LIMIT %(limit)s OFFSET %(offset)s""",  # nosec B608 # SQL constants only; values are %(name)s params
                    {'start': start, 'end': end, 'stores': stores, 'raise': RAISE_PCT, 'limit': limit,
                     'offset': offset})
        found = cur.fetchall()
        if found:
            return found[0][7], [r[:7] for r in found]
        return (self._supplier_raises(cur, start, end, stores, 1)[0] if offset else 0), []

    def _supplier_raise_columns(self):
        _ = self.env._
        return [
            _column('supplier', _("Supplier"), 'text'), _column('name', _("Item"), 'text'),
            _column('unit', _("Unit"), 'text'), _column('day', _("Received"), 'date'),
            _column('branch', _("Branch"), 'text'), _column('before', _("Price before"), 'money'),
            _column('now', _("Price now"), 'money'), _column('change', _("Change"), 'delta'),
        ]

    def _supplier_raise_rows(self, cur, found, names, stores, period):
        """The raises table's rows, and the drill's its card opens: one shape for both."""
        suppliers = self._supplier_names(cur)
        info = self._items_info(cur, {r[1] for r in found})
        units = self._units(cur)
        return [{
            'supplier': suppliers.get(supp, str(supp)), 'name': info.get(item, {}).get('name'),
            'item_code': info.get(item, {}).get('code'), 'unit': units.get(unit, ''), 'day': day.isoformat(),
            'branch': names.get(sto, str(sto)), 'before': _num(before), 'now': _num(price), 'change': _pct(price, before),
            'drills': {'before': None, 'now': None, 'change': None, 'day': None, 'supplier': None, 'branch': None},
            'drill': _drill('item', item_id=item, stores=stores, **period),
        } for supp, item, unit, day, before, price, sto in found]

    def _page_supplier_costs(self, cur, p, stores, names):
        """Every purchase price a supplier raised in the chosen days: the item's price a unit on the
        receipt against the one before it from the same supplier, in the same unit. The table lists
        the largest SUPPLIER_RAISES; the card counts every one and opens them all."""
        _ = self.env._
        period = {'start': p['start'], 'end': p['end']}
        raised, found = self._supplier_raises(cur, p['start'], p['end'], stores, SUPPLIER_RAISES)
        rows = self._supplier_raise_rows(cur, found, names, stores, period)
        if raised > len(rows):
            sub = _("more than %(pct)s%% above the same supplier's price before it, in the same unit; the largest "
                    "%(shown)s of %(count)s; the card opens every one", pct=RAISE_PCT, shown=len(rows), count=raised)
        else:
            sub = _("more than %(pct)s%% above the same supplier's price before it, in the same unit; the "
                    "largest raise first", pct=RAISE_PCT)
        return {'kpis': [
            _kpi('raised', _("Purchase prices raised"), raised, kind='int', tone='warn' if raised else None,
                 sub=_("by the supplier, against the receipt before"),
                 drill=_drill('supplier_raises', stores=stores, **period)),
        ], 'sections': [_table('raised', _("Purchase prices a supplier raised"), self._supplier_raise_columns(), rows,
                               sub=sub, empty=_("No supplier raised a purchase price in these days."))]}

    # ------------------------------------------------------------------ s4: the stock page

    def _page_dept_stock(self, cur, p, stores, names):
        """Each department's stock in days of its own sales, and the profit a pound of it made over
        the same last COVER_DAYS complete days: a department holding many days and making little on
        them is where money sits."""
        _ = self.env._
        a, b = p['complete'] - timedelta(days=COVER_DAYS - 1), p['complete']
        args = {'stores': stores, 'a': a, 'b': b}
        cur.execute(f"""
            SELECT i.dept_id, sum({stock_value('s')}) FROM {self._netted_stock(cur)} s {vat_join('s')}
            JOIN item i ON i.item_id = s.item_id
            WHERE true {self._where_store(stores, 's.sto_id')} GROUP BY 1""", args)  # nosec B608 # SQL constants only; values are %(name)s params
        value = dict(cur.fetchall())
        cur.execute(f"""
            SELECT i.dept_id, coalesce(sum(l.qty * {COST}) FILTER (WHERE {REAL_COST}), 0)
                       / greatest(count(DISTINCT l.business_day), 1)
            FROM invoice_line l {vat_join('l')} JOIN item i ON i.item_id = l.item_id
            WHERE l.business_day BETWEEN %(a)s AND %(b)s AND l.doc_type = {SALE} AND l.qty > 0
                  {self._where_store(stores, 'l.sto_id')}
            GROUP BY 1""", args)  # nosec B608 # SQL constants only; values are %(name)s params
        a_day = dict(cur.fetchall())
        margins = self._margins(cur, a, b, stores, group='i.dept_id', join='JOIN item i ON i.item_id = l.item_id')
        depts = self._class_names(cur, 'dept')
        rows = []
        for dept in sorted(value, key=lambda d: -(value[d] or 0)):
            stock = float(value[dept] or 0)
            if stock <= 0:
                continue
            cost = float(a_day.get(dept) or 0)
            margin = margins.get(dept)
            rows.append({
                'name': depts.get(dept) or _("No department"), 'stock_value': _num(stock, 0),
                'days': round(stock / cost) if cost else None,
                'per_pound': _num(float(margin['margin']) / stock, 2) if margin else None,
                'margin_pct': self._margin_pct(margin),
                'share': _share(stock, sum(float(v or 0) for v in value.values())),
                'drills': {'days': None, 'per_pound': None, 'margin_pct': None, 'share': None,
                           'stock_value': _drill('stock_items', filter='in_stock', dept_id=dept, stores=stores,
                                                 start=p['start'], end=p['end'])},
                'drill': _drill('dept_items', dept_id=dept, stores=stores, start=a, end=b),
            })
        return {'kpis': [], 'sections': [_table('dept_stock', _("Every department: days of stock and profit a pound"), [
            _column('name', _("Department"), 'text'), _column('stock_value', _("Stock at cost"), 'amount'),
            _column('share', _("Of the stock"), 'pct'), _column('days', _("Days of its sales"), 'int'),
            # A department selling below its cost makes less than nothing a pound: signed.
            _column('per_pound', _("Profit a pound of stock"), 'signed_money'),
            _column('margin_pct', _("Margin"), 'pct'),
        ], rows, sub=_("over the last %(days)s complete days, %(start)s to %(end)s: the stock at cost ÷ the cost of a "
                       "day's sales, and the recorded profit ÷ the stock at cost", days=COVER_DAYS, start=a, end=b))]}
