"""The Stock menu: what is on the shelf and for how long, what runs out, what is below zero.

The stock is True5's own balance per store and item as it was in the backup (stock_item), not a
balance worked out from movements: the opening balances were never typed into True5, so a balance
added up from the documents would be wrong by exactly the amount nobody can see.

PIECES AND PACKS ARE ONE STOCK
A carton is opened on the shelf and sold a piece at a time, and nobody types the opening in: the piece
goes below zero and the carton sits there as if nobody wanted it. So within one approved family
(review/families.py) and one store, the pieces and the packs are added up in pieces before anything
is valued, listed below zero or called stagnant (`_netted_stock`): a piece at -12 and its carton of 6
at +5 are 18 pieces, neither a negative nor a stagnant carton. The stock, stagnant and below-zero
pages, the owner's and the branches' cards that repeat them, and the lists they open all read it, so
a card is the rows it opens. An item's own drill still shows each member as True5 holds it.

A BALANCE BELOW ZERO IS NEVER MONEY
Goods come in on a busy day and their receipt is not typed in, so they sell below zero. Once the
pieces and packs are netted, what is still below zero is a quantity to type in: the stock value adds
the balances above zero only (sql.stock_value), and nothing shows a value in pounds for one, nor
calls it a loss.

THE SPEED IS READ OVER THE DAYS ON THE SHELF
An empty shelf sells nothing, so an item out for half of the last SPEED_DAYS days sold at twice the
speed its sales over all of them say. The mirror holds no daily balance, so each day's is read back
from True5's balance of the backup, every movement after that day taken off (`_shelf_steps`), and
the speed is the sales over the days the balance was above zero or something sold, SPEED_MIN_DAYS
at least. An item out for all of them would drop off the list it most belongs on: it is listed
apart, at its speed over its last SPEED_DAYS days on the shelf (`_long_out`).
"""
from datetime import timedelta

from odoo import models

from ..advice.engine import _kpi_of, _note
from ..core.sections import _bars, _column, _comma, _drill, _fmt_money, _kpi, _matrix, _num, _quantity, _table
from ..core.sql import (COVER_DAYS, OUT_LOOKBACK_DAYS, PURCHASE, RECEIVED_DAYS, RETURN, RUNS_OUT_WITHIN, SALE,
                        SPEED_DAYS, SPEED_MIN_DAYS, STOCK_IN, STOCK_VALUE, STOCK_VAT, TRANSFER_IN)
from ..drills.trace import EFFECT_SQL, _units_text, doc_moves

STAGNANT = ('30', '60', '90', 'never')
# The reorder list shows at most this many store items out, and as many running out; its cards
# count them all.
RUNS_OUT_ROWS = 150
COVER_HIGH = 60            # days of sales on the shelf: money sitting still
# stock_item's columns after the store and the item, as `_netted_stock` gives them back.
STOCK_COLUMNS = ('balance', 'avg_cost', 'order_level', 'low_level', 'high_level', 'last_pur_price', 'last_pur_at',
                 'last_sale_price', 'last_sale_at')


def _received_column(days):
    """The column of `_netted_stock(cur, received_days=days)` that `_received_since(days)` reads."""
    return f"received_{int(days)}d"


class RetailSmartSalesStock(models.AbstractModel):
    _inherit = 'retail.smart.sales'

    def _stagnant_labels(self):
        _ = self.env._
        return {'30': _("30 to 59 days"), '60': _("60 to 89 days"), '90': _("90 days and more"),
                'never': _("Never sold")}

    def _shelf_stores(self):
        """SQL on stock_item: a store whose stock sits on a shelf. One marked a warehouse or other
        (the head office's store, the transfer buffer) never sells, so its age cannot be read from
        sales: all of it would read never sold. A store nobody has listed yet is counted, as in every
        other total."""
        others = self.env['retail.sales.store'].sudo().search([('kind', '!=', 'branch')]).mapped('sto_id')
        return f"stock_item.sto_id <> ALL(ARRAY{sorted(others)}::int[])" if others else "TRUE"

    @staticmethod
    def _received_since(days):
        """SQL on `_netted_stock(cur, received_days=days)`: received in the `days` days before the backup
        day, by a purchase, a transfer in or a stock-in note, any of the items the row adds up. A new
        item, or a new branch's opening stock, has not had the time to sell. A transfer does not move
        True5's last purchase date, so the documents count.

        The documents are read once, by `_netted_stock`, not here for each row: inside a sales cursor
        stock_doc_line is the merged view, whose item cannot use an index, so searching it for each row
        read the store's month of documents again for every store item -- the stagnant page took 76 s on
        production and never got past the statement timeout. A stock read without
        `received_days` has no such column, and the statement fails rather than reading slowly."""
        return (f"(coalesce(stock_item.last_pur_at >= CAST(%(snap)s AS date) - {int(days)}, false) "
                f"OR stock_item.{_received_column(days)})")

    def _stock_families(self, cur):
        """{item_id: (its family's piece, how many pieces it holds)} of the families that count
        (core/model.py `_item_families`: approved, or found by the barcode), each member whose pieces
        are counted. A member nobody counted the pieces of stays an item of its own; so does an item
        a family took first."""
        out = {}
        for members in self._item_families(cur).values():
            counted = [m for m in members if (m.get('factor') or 0) > 0 and m['item_id'] not in out]
            if len(counted) < 2:
                continue
            piece = min(counted, key=lambda m: (m['factor'], m['item_id']))
            for m in counted:
                out[m['item_id']] = (piece['item_id'], m['factor'] / piece['factor'])
        return out

    def _netted_stock(self, cur, netted=True, received_days=None):
        """SQL read as `FROM {this} stock_item`: True5's stock_item, with each store's pieces and packs
        of one family (`_stock_families`) on one row, the piece's, its balance in pieces (module
        docstring). Every row also carries `items`, the True5 items it adds up.

        The family's row costs a piece what the members above zero cost (a carton's cost over its
        pieces), so the stock it holds is worth what was on the shelf less what was sold out of it;
        its last sale and purchase are any member's newest. A store holding one member only keeps
        that member's row as True5 has it: nothing to add it to. `netted` False gives stock_item as
        it is, with `items` (an item's own balances, as its drill opens them).

        With `received_days`, every row also says in `received_<days>d` whether any of its items was
        received in its store in the days before %(snap)s (`_received_since`). The documents of those
        days are read once and joined to the store items, so it costs one read whatever the stock."""
        source, extra, any_extra = 'stock_item', '', ''
        if received_days is not None:
            flag = _received_column(received_days)
            source = f"""(SELECT s.*, r.item_id IS NOT NULL AS {flag} FROM stock_item s LEFT JOIN (
                SELECT DISTINCT sto_id, item_id FROM stock_doc_line
                WHERE doc_type IN ({PURCHASE}, {STOCK_IN}, {TRANSFER_IN})
                  AND doc_day >= CAST(%(snap)s AS date) - {int(received_days)}) r
                ON r.sto_id = s.sto_id AND r.item_id = s.item_id)"""
            extra, any_extra = f", s.{flag}", f", bool_or({flag})"
        columns = ', '.join(f"s.{column}" for column in STOCK_COLUMNS)
        plain = f"SELECT s.sto_id, s.item_id, {columns}, ARRAY[s.item_id] AS items{extra} FROM {source} s"
        families = self._stock_families(cur) if netted else {}
        if not families:
            return f"({plain})"
        ids = sorted(families)
        fam = cur.mogrify("SELECT * FROM unnest(%s::int[], %s::int[], %s::numeric[]) AS f(item_id, piece, factor)",
                          (ids, [families[i][0] for i in ids], [families[i][1] for i in ids])).decode()
        own = "FILTER (WHERE item_id = piece)"
        return f"""(
            WITH fam AS ({fam}),
            held AS (
                SELECT s.*, f.piece, f.factor, count(*) OVER (PARTITION BY s.sto_id, f.piece) AS members
                FROM {source} s JOIN fam f ON f.item_id = s.item_id)
            {plain} WHERE NOT EXISTS (SELECT 1 FROM fam f WHERE f.item_id = s.item_id)
            UNION ALL
            SELECT s.sto_id, s.item_id, {columns}, ARRAY[s.item_id]{extra} FROM held s WHERE s.members = 1
            UNION ALL
            SELECT sto_id, piece, sum(balance * factor),
                   coalesce(sum(greatest(balance, 0) * avg_cost) FILTER (WHERE avg_cost > 0)
                                / nullif(sum(greatest(balance, 0) * factor) FILTER (WHERE avg_cost > 0), 0),
                            max(avg_cost / factor) FILTER (WHERE avg_cost > 0 AND item_id = piece),
                            min(avg_cost / factor) FILTER (WHERE avg_cost > 0), max(avg_cost)),
                   max(order_level) {own}, max(low_level) {own}, max(high_level) {own},
                   (array_agg(last_pur_price / factor ORDER BY last_pur_at DESC NULLS LAST))[1], max(last_pur_at),
                   (array_agg(last_sale_price / factor ORDER BY last_sale_at DESC NULLS LAST))[1], max(last_sale_at),
                   array_agg(item_id ORDER BY factor, item_id){any_extra}
            FROM held WHERE members > 1 GROUP BY sto_id, piece)"""

    def _explain_stock(self, cur, rows, found, period=None):
        """Each of `rows` says how its balance came about, `found` being their (sto_id, item_id,
        balance, items) in order: a family's row its pieces and packs, added up in pieces, and opens
        each as True5 holds it; an item of its own below zero, its trace (drills/trace.py)."""
        _ = self.env._
        netted = [(sto, items) for sto, _item, _balance, items in found if len(items or ()) > 1]
        if netted:
            pairs = [(sto, member) for sto, items in netted for member in items]
            cur.execute("""
                SELECT s.sto_id, s.item_id, s.balance FROM stock_item s
                JOIN unnest(%s::int[], %s::int[]) AS w(sto_id, item_id) ON w.sto_id = s.sto_id AND w.item_id = s.item_id""",
                        ([s for s, _i in pairs], [i for _s, i in pairs]))
            held = {(sto, item): balance for sto, item, balance in cur.fetchall()}
            info = self._items_info(cur, {i for _s, i in pairs})
            pieces = self._stock_families(cur)
            for row, (sto, _item, _balance, items) in zip(rows, found):
                if len(items or ()) < 2:
                    continue
                parts = []
                for member in items:
                    qty, each = _units_text(held.get((sto, member)) or 0), pieces.get(member, (None, 1))[1]
                    name = info.get(member, {}).get('name') or member
                    parts.append(f"{name}: {qty}" if each == 1 else f"{name}: {qty} × {_units_text(each)}")
                row.setdefault('titles', {})['balance'] = _(
                    "Its pieces and packs in this branch, added up in pieces: %(parts)s. Click for each as True5 "
                    "holds it.", parts=_comma(self.env).join(parts))
                row.setdefault('drills', {})['balance'] = _drill('stock_items', filter='any', stores=[sto],
                                                                 item_ids=list(items), **(period or {}))
        self._explain_negatives(cur, rows, [(sto, item) if (balance or 0) < 0 and len(items or ()) < 2 else None
                                            for sto, item, balance, items in found])
        return rows

    def _stagnant_case(self, column='last_sale_at'):
        """A store item's STAGNANT bucket, or NULL: sold in the last 30 days, never sold but just
        received, or in a store that does not sell. The page, its top list and the drill all read it,
        on `_netted_stock(cur, received_days=RECEIVED_DAYS)`."""
        return f"""CASE WHEN NOT {self._shelf_stores()} THEN NULL
                        WHEN {column} IS NULL AND {self._received_since(RECEIVED_DAYS)} THEN NULL
                        WHEN {column} IS NULL THEN 'never'
                        WHEN {column} < CAST(%(snap)s AS date) - 90 THEN '90'
                        WHEN {column} < CAST(%(snap)s AS date) - 60 THEN '60'
                        WHEN {column} < CAST(%(snap)s AS date) - 30 THEN '30' END"""

    # ------------------------------------------------------------------ the shelf

    def _page_stock(self, cur, p, stores, names):
        _ = self.env._
        snap = self._stock_day(cur) or p['last']
        args = {'stores': stores}
        # A family's pieces and packs as one stock (module docstring), as every list it opens reads them.
        cur.execute(f"""
            SELECT sto_id,
                   count(*) FILTER (WHERE balance > 0),
                   coalesce(sum({STOCK_VALUE}), 0),
                   count(*) FILTER (WHERE balance < 0),
                   count(*) FILTER (WHERE balance > 0 AND coalesce(avg_cost, 0) <= 0),
                   count(*) FILTER (WHERE balance > 0 AND stock_item_vat.vat_rate IS NULL)
            FROM {self._netted_stock(cur)} stock_item {STOCK_VAT} WHERE TRUE {self._where_store(stores)}
            GROUP BY 1""", args)  # nosec B608 # SQL constants only; values are %(name)s params
        stock = {row[0]: row[1:] for row in cur.fetchall()}
        cost_a_day = self._cost_a_day(cur, p, stores)
        period = {'start': p['start'], 'end': p['end']}
        rows = []
        for sto in sorted(stock, key=lambda s: -stock[s][1]):
            items, value, neg, no_cost, _no_class = stock[sto]
            rows.append({
                'name': names.get(sto, str(sto)), 'value': _num(value, 0), 'items': items,
                'cover': _num(value / cost_a_day[sto], 0) if cost_a_day.get(sto) else None,
                'negative': neg, 'no_cost': no_cost,
                'drills': {
                    'value': _drill('stock_items', filter='in_stock', stores=[sto], **period),
                    'negative': _drill('stock_items', filter='negative', stores=[sto], **period),
                    'no_cost': _drill('stock_items', filter='no_cost', stores=[sto], **period),
                },
                'drill': _drill('stock_items', filter='in_stock', stores=[sto], **period),
            })
        value = sum(r[1] for r in stock.values())
        negative = sum(r[2] for r in stock.values())
        cost_total = sum(cost_a_day.values())
        no_class = sum(r[4] for r in stock.values())
        cur.execute(f"""
            SELECT snap_day, sum(stock_value) FROM stock_day_store
            WHERE TRUE {self._where_store(stores)} GROUP BY 1 ORDER BY 1 DESC LIMIT 30""", args)  # nosec B608 # SQL constants only; values are %(name)s params
        history = [{'label': f'{d:%m-%d}', 'now': float(v or 0), 'prev': 0} for d, v in reversed(cur.fetchall())]
        return {'kpis': [
            _kpi('value', _("Stock at cost"), _num(value),
                 sub=_("without VAT, as True5 had it on %(day)s", day=snap) if not no_class else
                 _("without VAT, as True5 had it on %(day)s; %(count)s item × branch have no tax class and are at "
                   "their cost as True5 keeps it", day=snap, count=no_class),
                 drill=_drill('stock_items', filter='in_stock', stores=stores, **period),
                 hint=self._money_hints()['stock']),
            _kpi('cover', _("Days of sales"), _num(value / cost_total, 0) if cost_total else None, kind='int',
                 sub=_("at the cost of a day's sales over the last %(days)s complete days", days=COVER_DAYS),
                 hint=_("Each branch's cost of sales over those days, divided by the days it really sold in "
                        "them: a branch open for ten of them is not spread over all of them.")),
            _kpi('negative', _("Items with a balance below zero"), negative, kind='int',
                 tone='bad' if negative else None,
                 sub=_("goods received and not typed in yet: a quantity to enter, never money"), page='negatives'),
            _kpi('no_cost', _("In stock without a cost"), sum(r[3] for r in stock.values()), kind='int',
                 drill=_drill('stock_items', filter='no_cost', stores=stores, **period)),
        ], 'sections': [
            _table('stock', _("Stock in every branch"), [
                _column('name', _("Branch"), 'text'), _column('value', _("At cost"), 'amount'),
                _column('items', _("Items in stock"), 'int'), _column('cover', _("Days of sales"), 'int'),
                _column('negative', _("Items below zero"), 'int'),
                _column('no_cost', _("Without a cost"), 'int'),
            ], rows, span=8),
            _bars('history', _("Stock value, backup by backup"), history, [_("stock at cost")],
                  sub=_("with VAT, as the agent kept each backup's value"), span=4),
        ]}

    def _advise_stock(self, data):
        _ = self.env._
        notes = []
        cover, value, no_cost = _kpi_of(data, 'cover'), _kpi_of(data, 'value'), _kpi_of(data, 'no_cost')
        if cover['value'] and cover['value'] >= COVER_HIGH:
            notes.append(_note('warn', _("Stock"),
                               _("The shelves hold %(days)s days of sales (%(value)s EGP at cost): money sitting "
                                 "still.", days=cover['value'], value=_fmt_money(value['value'])),
                               value['value'], drill=value['drill']))
        if no_cost['value']:
            notes.append(_note('warn', _("Stock"),
                               _("%(count)s item × branch are in stock without a cost: the stock value leaves them "
                                 "out.", count=no_cost['value']), drill=no_cost['drill']))
        return notes

    def _idle_where(self, days):
        """Store items (`_netted_stock(cur, received_days=days)`) in stock that have not sold for `days`
        days of the backup day, or never and were not received in them either, in a store that sells
        (as `_stagnant_case`)."""
        return (f"balance > 0 AND {self._shelf_stores()} AND (last_sale_at < CAST(%(snap)s AS date) - {int(days)} "
                f"OR (last_sale_at IS NULL AND NOT {self._received_since(days)}))")

    @staticmethod
    def _shelf_steps():
        """SQL: the CTEs `moves` and `steps` of the store items of a CTE `wanted` (sto_id, item_id,
        balance), whose sales less returns a day, in the item's base unit, a CTE `daily` (sto_id,
        item_id, day, units, value, sale) holds from %(from)s to the backup day.

        Each day's balance is read back from True5's balance of the backup (`balance`): every movement
        after that day taken back off it, the sales and returns of `daily` and the stock documents the
        negative trace lists (drills/trace.py). The mirror keeps no balance a day, and True5's of the
        backup is the only one it vouches for: added up from the documents instead, it would be wrong
        by the opening balances True5 never recorded. A row of `steps` is a day something moved:
        `bal` the balance at its end, `next_day` the next day something moved (none after the last),
        `opening` the balance before the first of them and `first_day` that day. Between two such days
        the balance stands still, so a few rows an item say every day of it."""
        return f"""
            moves AS (
                SELECT sto_id, item_id, day, coalesce(sum(effect), 0) AS effect, bool_or(sale) AS sale,
                       coalesce(sum(units), 0) AS units, coalesce(sum(value), 0) AS value
                FROM (SELECT d.sto_id, d.item_id, d.day, -d.units AS effect, d.sale, d.units, d.value
                      FROM daily d JOIN wanted w ON w.sto_id = d.sto_id AND w.item_id = d.item_id
                      UNION ALL
                      SELECT sto_id, item_id, day, {EFFECT_SQL} * qty, false, 0, 0
                      FROM ({doc_moves('%(from)s')}) docs) x
                GROUP BY 1, 2, 3),
            steps AS (
                SELECT m.sto_id, m.item_id, m.day, m.sale, m.units, m.value,
                       w.balance - (sum(m.effect) OVER later - m.effect) AS bal,
                       lag(m.day) OVER later AS next_day,
                       w.balance - sum(m.effect) OVER whole AS opening, min(m.day) OVER whole AS first_day
                FROM moves m JOIN wanted w ON w.sto_id = m.sto_id AND w.item_id = m.item_id
                WINDOW later AS (PARTITION BY m.sto_id, m.item_id ORDER BY m.day DESC),
                       whole AS (PARTITION BY m.sto_id, m.item_id))"""

    @staticmethod
    def _shelf_days(until):
        """SQL on `steps` (`_shelf_steps`): the days of a step on the shelf up to `until` (an SQL day):
        each day to the next step while the balance is above zero, else its own day if it sold."""
        return (f"CASE WHEN bal > 0 THEN greatest(least(coalesce(next_day, {until} + 1), {until} + 1) - day, 0) "
                f"WHEN sale AND day <= {until} THEN 1 ELSE 0 END")

    def _speed_args(self, cur, p, stores, item_ids, start):
        """The arguments `_runs_out` and `_long_out` read: the speed window's last day `b`, the backup
        day the balances are read back from (`snap`), and `from`, the first day they are read back to."""
        b = p['complete']
        return {'stores': stores, 'a': b - timedelta(days=SPEED_DAYS - 1), 'b': b, 'from': start,
                'snap': max(self._stock_day(cur) or b, b), 'days': SPEED_DAYS, 'min': SPEED_MIN_DAYS,
                'within': RUNS_OUT_WITHIN, 'items': list(item_ids or []), 'cap': RUNS_OUT_ROWS}

    def _runs_out(self, cur, p, stores, item_ids=None):
        """What sells and will be gone within RUNS_OUT_WITHIN days at the speed of the last SPEED_DAYS
        complete days: (rows, the window it was read over, totals). Speed is counted in the item's
        base unit (a carton sold is its pieces), the unit True5 keeps the balance in; what an empty
        shelf costs a day is the item's sales a day.

        Both are over the days of the window the item was on the shelf -- a balance above zero at the
        day's end, or a sale that day -- SPEED_MIN_DAYS at least: 7 sold in the 9 days before it ran out is 7 / 9 a day, not 7 / 14.

        Out is nothing left and nothing sold on the last complete day (owner, D1). True5 sells below
        zero, and most of its negatives are goods on the shelf whose receipt was never typed in: a
        negative still selling belongs to the negatives page, not to the sales an empty shelf loses.
        A zero balance that sold that day is running out with the rest. One that sold nothing in the
        whole window is `_long_out`'s.

        A row is (store, item, sold a day, sales a day, balance, order level, last purchase, out):
        the out ones first by sales a day, then the rest soonest first, at most RUNS_OUT_ROWS of
        each -- every out item has zero days left, and they used to fill the list before one still
        in time could show. The totals ('out', 'soon', 'lost' a day, 'branches') count every store
        item found, not only the rows."""
        args = self._speed_args(cur, p, stores, item_ids, p['complete'] - timedelta(days=SPEED_DAYS - 1))
        items = "AND item_id = ANY(%(items)s)" if item_ids is not None else ''
        # One read of the window's sale lines, a row a store item and day, to the backup day: the
        # speed adds up the window's, and the balances are read back through every one of them -- but
        # only for a store item that can run out: read over SPEED_MIN_DAYS at the fewest, a day sells
        # at most what the window sold ÷ SPEED_MIN_DAYS, so one holding more than RUNS_OUT_WITHIN such
        # days lasts longer whatever its days on the shelf, and most of the shop is spared the reading.
        # The totals are added up once (MATERIALIZED): guessing the list short, the planner added them
        # up again for every row it kept, 300 times over 88,000 store items of a large made-up mirror.
        cur.execute(f"""
            WITH daily AS (
                SELECT sto_id, item_id, business_day AS day,
                       sum(CASE WHEN doc_type = {RETURN} THEN -1 ELSE 1 END * qty * coalesce(unit_factor, 1)) AS units,
                       sum(CASE WHEN doc_type = {RETURN} THEN -1 ELSE 1 END * net_value) AS value,
                       bool_or(doc_type = {SALE}) AS sale
                FROM invoice_line
                WHERE business_day BETWEEN %(a)s AND %(snap)s AND doc_type IN ({SALE}, {RETURN})
                      {self._where_store(stores)} {items}
                GROUP BY 1, 2, 3),
            window_sales AS (
                SELECT sto_id, item_id, sum(units) AS units, sum(value) AS value,
                       max(day) FILTER (WHERE sale) AS last_day
                FROM daily WHERE day <= %(b)s GROUP BY 1, 2),
            wanted AS (
                SELECT s.sto_id, s.item_id, coalesce(st.balance, 0) AS balance
                FROM window_sales s LEFT JOIN stock_item st ON st.sto_id = s.sto_id AND st.item_id = s.item_id
                WHERE s.units > 0 AND greatest(coalesce(st.balance, 0), 0) * %(min)s <= s.units * %(within)s),
            {self._shelf_steps()},
            shelf AS (
                SELECT sto_id, item_id,
                       sum({self._shelf_days('%(b)s')})
                       + CASE WHEN min(opening) > 0 THEN least(min(first_day), %(b)s + 1) - %(a)s ELSE 0 END AS days
                FROM steps GROUP BY 1, 2),
            sold AS (
                SELECT s.sto_id, s.item_id, s.last_day,
                       s.units / greatest(h.days, %(min)s)::numeric AS per_day,
                       s.value / greatest(h.days, %(min)s)::numeric AS value_a_day
                FROM window_sales s JOIN shelf h ON h.sto_id = s.sto_id AND h.item_id = s.item_id),
            found AS (
                SELECT s.sto_id, s.item_id, s.per_day, s.value_a_day, st.balance, st.order_level, st.last_pur_at,
                       coalesce(greatest(st.last_sale_at::date, s.last_day) >= %(b)s, false) AS sold_last_day
                FROM sold s LEFT JOIN stock_item st ON st.sto_id = s.sto_id AND st.item_id = s.item_id
                WHERE s.per_day > 0 AND greatest(coalesce(st.balance, 0), 0) / s.per_day <= %(within)s),
            listed AS (
                SELECT *, coalesce(balance, 0) <= 0 AND NOT sold_last_day AS out FROM found
                WHERE coalesce(balance, 0) >= 0 OR NOT sold_last_day),
            ranked AS (
                SELECT *, row_number() OVER (PARTITION BY out ORDER BY greatest(coalesce(balance, 0), 0) / per_day,
                                                                    value_a_day DESC, sto_id, item_id) AS n
                FROM listed),
            totals AS MATERIALIZED (
                SELECT count(*) FILTER (WHERE out) AS out_count, count(*) FILTER (WHERE NOT out) AS soon_count,
                       coalesce(sum(value_a_day) FILTER (WHERE out), 0) AS lost, count(DISTINCT sto_id) AS branches
                FROM listed)
            SELECT r.sto_id, r.item_id, r.per_day, r.value_a_day, r.balance, r.order_level, r.last_pur_at, r.out,
                   t.out_count, t.soon_count, t.lost, t.branches
            FROM ranked r CROSS JOIN totals t
            WHERE r.n <= %(cap)s
            ORDER BY r.out DESC, r.n""", args)  # nosec B608 # SQL constants only; values are %(name)s params
        found = cur.fetchall()
        totals = dict(zip(('out', 'soon', 'lost', 'branches'), found[0][8:] if found else (0, 0, 0, 0)))
        return [r[:8] for r in found], args['a'], args['b'], totals

    def _runs_out_rows(self, cur, p, stores, names, item_ids=None, with_totals=False):
        """`_runs_out` as table rows: red when out, each opening the item in its branch. With
        `with_totals`, (the rows, `_runs_out`'s totals over every store item, listed or not)."""
        found, start, end, totals = self._runs_out(cur, p, stores, item_ids)
        info = self._items_info(cur, {r[1] for r in found})
        rows = [{
            'name': names.get(sto, str(sto)), 'item': info.get(item, {}).get('name'),
            'item_code': info.get(item, {}).get('code'), 'item_id': item,
            'dept': info.get(item, {}).get('dept'), 'balance': _num(balance or 0, 1), 'per_day': _num(per_day, 1),
            'days_left': _num(max(balance or 0, 0) / per_day, 1), 'value_a_day': _num(value_a_day, 0),
            'order_level': _num(order_level, 1),
            'last_purchase': last_pur.date().isoformat() if last_pur else None,
            'tone': 'bad' if out else 'warn',
            'drill': _drill('item', item_id=item, start=start, end=end, stores=[sto]),
        } for sto, item, per_day, value_a_day, balance, order_level, last_pur, out in found]
        return (rows, totals) if with_totals else rows

    def _long_out(self, cur, p, stores, item_ids=None):
        """The store items out for the whole of the last SPEED_DAYS complete days -- not a day on the
        shelf in them, so nothing sold and `_runs_out` never sees them -- that were still selling in
        the OUT_LOOKBACK_DAYS before (module docstring). Their speed is their last SPEED_DAYS days on
        the shelf before they ran out, SPEED_MIN_DAYS at least.

        Rows (store, item, sold a day, sales a day, balance, order level, last purchase, the first day
        out), the most sales a day first: every one, the card counting them and its drill opening
        them (drills/stock.py `_drill_long_out`)."""
        args = self._speed_args(cur, p, stores, item_ids, p['complete'] - timedelta(days=OUT_LOOKBACK_DAYS - 1))
        items = "AND item_id = ANY(%(items)s)" if item_ids is not None else ''
        # The candidates from True5's own last sale, before the window and inside the look back: a
        # few store items, whose lines are then read by their item. Of their steps back from the
        # newest, a step counts whole while its days are among the last SPEED_DAYS on the shelf: what
        # sold sold on its first day, and a step cut in two keeps only its later, quiet days.
        cur.execute(f"""
            WITH wanted AS (
                SELECT sto_id, item_id, coalesce(balance, 0) AS balance FROM stock_item
                WHERE coalesce(balance, 0) <= 0 AND last_sale_at >= %(from)s AND last_sale_at < %(a)s
                      {self._where_store(stores)} {items}),
            daily AS (
                SELECT l.sto_id, l.item_id, l.business_day AS day,
                       sum(CASE WHEN l.doc_type = {RETURN} THEN -1 ELSE 1 END * l.qty * coalesce(l.unit_factor, 1)) AS units,
                       sum(CASE WHEN l.doc_type = {RETURN} THEN -1 ELSE 1 END * l.net_value) AS value,
                       bool_or(l.doc_type = {SALE}) AS sale
                FROM invoice_line l JOIN wanted w ON w.sto_id = l.sto_id AND w.item_id = l.item_id
                WHERE l.business_day BETWEEN %(from)s AND %(snap)s AND l.doc_type IN ({SALE}, {RETURN})
                GROUP BY 1, 2, 3),
            {self._shelf_steps()},
            spans AS (
                SELECT sto_id, item_id, day, units, value, {self._shelf_days('%(b)s')} AS days FROM steps
                UNION ALL
                SELECT DISTINCT sto_id, item_id, CAST(%(from)s AS date), 0, 0,
                       CASE WHEN opening > 0 THEN least(first_day, %(b)s + 1) - %(from)s ELSE 0 END
                FROM steps),
            counted AS (
                SELECT *, sum(days) OVER (PARTITION BY sto_id, item_id ORDER BY day DESC) AS back FROM spans),
            speed AS (
                SELECT sto_id, item_id,
                       coalesce(sum(units) FILTER (WHERE back <= %(days)s), 0)
                           / greatest(least(max(back), %(days)s), %(min)s)::numeric AS per_day,
                       coalesce(sum(value) FILTER (WHERE back <= %(days)s), 0)
                           / greatest(least(max(back), %(days)s), %(min)s)::numeric AS value_a_day,
                       max(day + days) FILTER (WHERE days > 0) AS out_since
                FROM counted GROUP BY 1, 2)
            SELECT s.sto_id, s.item_id, s.per_day, s.value_a_day, st.balance, st.order_level, st.last_pur_at,
                   s.out_since
            FROM speed s JOIN stock_item st ON st.sto_id = s.sto_id AND st.item_id = s.item_id
            WHERE s.per_day > 0 AND s.out_since <= %(a)s
            ORDER BY s.value_a_day DESC, s.sto_id, s.item_id""", args)  # nosec B608 # SQL constants only; values are %(name)s params
        return cur.fetchall()

    def _long_out_rows(self, cur, p, stores, names, item_ids=None):
        """`_long_out` as table rows, red, each opening the item in its branch over the days its speed
        was looked for."""
        found = self._long_out(cur, p, stores, item_ids)
        info = self._items_info(cur, {r[1] for r in found})
        start = p['complete'] - timedelta(days=OUT_LOOKBACK_DAYS - 1)
        return [{
            'name': names.get(sto, str(sto)), 'item': info.get(item, {}).get('name'),
            'item_code': info.get(item, {}).get('code'), 'item_id': item,
            'dept': info.get(item, {}).get('dept'), 'balance': _num(balance or 0, 1), 'per_day': _num(per_day, 1),
            'value_a_day': _num(value_a_day, 0), 'out_since': out_since.isoformat(),
            'order_level': _num(order_level, 1),
            'last_purchase': last_pur.date().isoformat() if last_pur else None, 'tone': 'bad',
            'drill': _drill('item', item_id=item, start=start, end=p['complete'], stores=[sto]),
        } for sto, item, per_day, value_a_day, balance, order_level, last_pur, out_since in found]

    def _long_out_columns(self):
        _ = self.env._
        return [_column('name', _("Branch"), 'text'), _column('item', _("Item"), 'text'),
                _column('dept', _("Department"), 'text'), _column('balance', _("Balance"), 'num'),
                _column('per_day', _("Sold a day"), 'num'), _column('value_a_day', _("Sales a day"), 'amount'),
                _column('out_since', _("Out since"), 'date'),
                _column('order_level', _("Order level in True5"), 'num'),
                _column('last_purchase', _("Last purchase"), 'date')]

    def _page_reorder(self, cur, p, stores, names):
        """What sells and will be gone within RUNS_OUT_WITHIN days (`_runs_out`), and apart from it
        what has been out for the whole speed window and was selling before (`_long_out`)."""
        _ = self.env._
        rows, totals = self._runs_out_rows(cur, p, stores, names, with_totals=True)
        out, soon = totals['out'], totals['soon']
        sub = _("speed = what sold over the days of the last %(days)s complete days it was on the shelf or sold "
                "(%(min)s at least), in the unit True5 keeps the balance in; red: nothing left and none sold on "
                "%(day)s; below zero and still selling is on the Below zero page",
                days=SPEED_DAYS, min=SPEED_MIN_DAYS, day=p['complete'])
        if len(rows) < out + soon:
            sub = _("the first %(shown)s of %(count)s, up to %(cap)s out and %(cap)s running out; %(sub)s",
                    shown=len(rows), count=out + soon, cap=RUNS_OUT_ROWS, sub=sub)
        long_rows = self._long_out_rows(cur, p, stores, names)
        long_value = sum(r['value_a_day'] or 0 for r in long_rows)
        long_title = _("Out more than %(days)s days and still asked for", days=SPEED_DAYS)
        long_sub = _("speed = its last %(days)s days on the shelf before it ran out, looked for over the last "
                     "%(lookback)s days", days=SPEED_DAYS, lookback=OUT_LOOKBACK_DAYS)
        if len(long_rows) > RUNS_OUT_ROWS:
            long_sub = _("the first %(shown)s of %(count)s; the card opens them all; %(sub)s", shown=RUNS_OUT_ROWS,
                         count=len(long_rows), sub=long_sub)
        return {'kpis': [
            _kpi('soon', _("Run out within %(days)s days", days=RUNS_OUT_WITHIN), soon, kind='int',
                 tone='warn' if soon else None),
            _kpi('out', _("Already out and still asked for"), out, kind='int', tone='bad' if out else None,
                 sub=_("nothing left, and none sold on %(day)s", day=p['complete'])),
            _kpi('lost', _("A day's sales of the items that ran out"), _num(totals['lost']),
                 tone='bad' if out else None,
                 sub=_("what the items already out sold a day on the shelf over the last %(days)s days",
                       days=SPEED_DAYS),
                 hint=_("An item out of stock sells nothing, so its sales before it ran out are the best measure "
                        "of what is lost a day until it is back.")),
            # What they sold a day rides on the card for the advisor: the table shows RUNS_OUT_ROWS.
            dict(_kpi('long_out', long_title, len(long_rows), kind='int', tone='bad' if long_rows else None,
                      sub=_("they sold %(value)s EGP a day on the shelf before they ran out",
                            value=_fmt_money(long_value)),
                      drill=_drill('long_out', stores=stores, end=p['complete']),
                      hint=_("Nothing left and not a day on the shelf in the last %(days)s complete days, but sold "
                             "in the %(lookback)s days before: its speed is its last %(days)s days on the shelf "
                             "before it ran out.", days=SPEED_DAYS, lookback=OUT_LOOKBACK_DAYS)),
                 sales_a_day=long_value),
            _kpi('branches', _("Branches"), totals['branches'], kind='int'),
        ], 'sections': [_table('reorder', _("Reorder"), [
            _column('name', _("Branch"), 'text'), _column('item', _("Item"), 'text'),
            _column('dept', _("Department"), 'text'), _column('balance', _("Balance"), 'num'),
            _column('per_day', _("Sold a day"), 'num'), _column('days_left', _("Days left"), 'num'),
            _column('value_a_day', _("Sales a day"), 'amount'),
            _column('order_level', _("Order level in True5"), 'num'),
            _column('last_purchase', _("Last purchase"), 'date'),
        ], rows, sub=sub),
            _table('long_out', long_title, self._long_out_columns(), long_rows[:RUNS_OUT_ROWS], sub=long_sub,
                   empty=_("Nothing has been out that long."))]}

    def _advise_reorder(self, data):
        _ = self.env._
        soon, out, lost = _kpi_of(data, 'soon'), _kpi_of(data, 'out'), _kpi_of(data, 'lost')
        notes = []
        if out['value']:
            notes.append(_note('bad', _("Stock"),
                               _("%(out)s item × branch that customers ask for are already out: they sold about "
                                 "%(value)s EGP a day, order them so the sales go on, and %(soon)s more run out within "
                                 "%(days)s days.", out=out['value'], value=_fmt_money(lost['value']),
                                 soon=soon['value'], days=RUNS_OUT_WITHIN),
                               lost['value'] * RUNS_OUT_WITHIN, page='reorder'))
        elif soon['value']:
            notes.append(_note('warn', _("Stock"),
                               _("%(soon)s item × branch that customers ask for run out within %(days)s days.",
                                 soon=soon['value'], days=RUNS_OUT_WITHIN), page='reorder'))
        long_out = _kpi_of(data, 'long_out')
        if long_out and long_out['value']:
            notes.append(_note('warn', _("Stock"), _(
                "%(count)s item × branch have been out more than %(days)s days, and sold %(value)s EGP a day on the "
                "shelf before they ran out: order them, or let them go.", count=long_out['value'], days=SPEED_DAYS,
                value=_fmt_money(long_out.get('sales_a_day') or 0)),
                (long_out.get('sales_a_day') or 0) * RUNS_OUT_WITHIN, drill=long_out['drill']))
        return notes

    def _page_stagnant(self, cur, p, stores, names):
        """Stock that has not sold for 30 days or more, a family's pieces and packs as one stock: a
        carton opened and sold a piece at a time sold with its pieces, and the cards, the matrix and the lists they open all
        read the same rows (`_netted_stock`)."""
        _ = self.env._
        snap = self._stock_day(cur) or p['last']
        args = {'stores': stores, 'snap': snap}
        case = self._stagnant_case()
        stock = self._netted_stock(cur, received_days=RECEIVED_DAYS)
        cur.execute(f"""
            SELECT sto_id, bucket, value FROM (
                SELECT sto_id, {case} AS bucket, {STOCK_VALUE} AS value
                FROM {stock} stock_item {STOCK_VAT}
                WHERE balance > 0 {self._where_store(stores)}) x
            WHERE bucket IS NOT NULL""", args)  # nosec B608 # SQL constants only; values are %(name)s params
        cells, counts = {}, {}
        for sto, bucket, value in cur.fetchall():
            cells.setdefault(bucket, {})[sto] = cells.get(bucket, {}).get(sto, 0) + (value or 0)
            counts[bucket] = counts.get(bucket, 0) + 1
        labels = self._stagnant_labels()
        store_ids = sorted({s for row in cells.values() for s in row},
                           key=lambda s: -sum(row.get(s, 0) for row in cells.values()))
        period = {'start': p['start'], 'end': p['end']}
        rows = [{
            'label': labels[bucket],
            # Excel: the days as a figure.
            'excel_label': int(bucket) if bucket.isdigit() else labels[bucket],
            'cells': [_num(cells.get(bucket, {}).get(s, 0), 0) for s in store_ids],
            'cell_drills': [_drill('stock_items', filter='stagnant', bucket=bucket, snap=snap, stores=[s], **period)
                            for s in store_ids],
            'drill': _drill('stock_items', filter='stagnant', bucket=bucket, snap=snap, stores=stores, **period),
            'total': _num(sum(cells.get(bucket, {}).values()), 0), 'items': counts.get(bucket, 0),
        } for bucket in STAGNANT if bucket in cells]
        cur.execute(f"""
            SELECT sto_id, item_id, balance, {STOCK_VALUE}, last_sale_at, items FROM {stock} stock_item {STOCK_VAT}
            WHERE balance > 0 AND ({case}) IS NOT NULL {self._where_store(stores)}
            ORDER BY 4 DESC, sto_id, item_id LIMIT 30""", args)  # nosec B608 # SQL constants only; values are %(name)s params
        top = cur.fetchall()
        info = self._items_info(cur, {r[1] for r in top})
        top_rows = [{
            'name': names.get(sto, str(sto)), 'item': info.get(item, {}).get('name'),
            'item_code': info.get(item, {}).get('code'),
            'balance': _num(balance, 1), 'value': _num(value, 0),
            'last_sale': last.date().isoformat() if last else None,
            'days': (snap - last.date()).days if last else None,
            'badges': {} if last else {'days': _("never")},
            # A family's row is its pieces and packs, in pieces: the pointer says which.
            'note': _("Pieces and packs together") if len(items or ()) > 1 else '',
            'drill': _drill('item', item_id=item, stores=[sto], **period),
        } for sto, item, balance, value, last, items in top]
        self._explain_stock(cur, top_rows, [(sto, item, balance, items) for sto, item, balance, _v, _l, items in top],
                            period)
        total = sum(sum(v.values()) for v in cells.values())

        def bracket(key, bucket, label):
            return _kpi(key, label, _num(sum(cells.get(bucket, {}).values())),
                        sub=_("%(count)s store items", count=counts.get(bucket, 0)),
                        drill=_drill('stock_items', filter='stagnant', bucket=bucket, snap=snap, stores=stores,
                                     **period))

        # Every bracket on a card of its own, the total first.
        kpis = [
            _kpi('stagnant', _("Not sold for 30 days or more"), _num(total),
                 sub=_("%(count)s store items, at cost", count=sum(counts.values())),
                 drill=_drill('stock_items', filter='stagnant', bucket='all', snap=snap, stores=stores, **period)),
            bracket('thirty', '30', _("A month (30 to 59 days)")),
            bracket('sixty', '60', _("Two months (60 to 89 days)")),
            bracket('ninety', '90', _("Three months and more")),
            bracket('never', 'never', _("Never sold")),
        ]
        sections = [
            _matrix('stagnant', _("Stagnant stock in every branch"), _("Not sold for"),
                    [{'key': s, 'label': names.get(s, str(s))} for s in store_ids], rows,
                    sub=_("value at cost, by the last sale True5 recorded for the item in the store; what was "
                          "received in the last 30 days and never sold yet, and the stores that do not sell, "
                          "are left out; a carton and its pieces in one branch are one stock, counted in pieces, "
                          "and sold when either sold"),
                    extra=[_column('total', _("All"), 'amount'), _column('items', _("Items"), 'int')],
                    excel_row_label=_("Not sold for, days at least")),
            self._stagnant_twins(cur, case, args, names, period, stock),
            _table('top', _("The biggest stagnant items"), [
                _column('name', _("Branch"), 'text'), _column('item', _("Item"), 'text'),
                _column('balance', _("Balance"), 'num'), _column('value', _("At cost"), 'amount'),
                _column('last_sale', _("Last sale"), 'date'), _column('days', _("Days"), 'int'),
                _column('note', _("Note"), 'text'),
            ], top_rows),
        ]
        return {'kpis': kpis, 'sections': sections}

    def _stagnant_twins(self, cur, case, args, names, period, stock):
        """Stagnant items with another item of the same name that sells: the same product typed in twice, its sales on
        the other code. Each row opens the merge waiting for it, when there is one. `stock` is the
        page's own stock (`_netted_stock`)."""
        _ = self.env._
        cur.execute(f"""
            WITH still AS (
                SELECT sto_id, item_id, {STOCK_VALUE} AS value FROM {stock} stock_item {STOCK_VAT}
                WHERE balance > 0 AND ({case}) IS NOT NULL {self._where_store(args['stores'])}),
            named AS (SELECT item_id, lower(regexp_replace(btrim(name), '\\s+', ' ', 'g')) AS k FROM item),
            selling AS (
                SELECT item_id, sum(sales_value - return_value) AS sold FROM sales_day_item
                WHERE business_day > CAST(%(snap)s AS date) - 30 GROUP BY 1 HAVING sum(sales_value - return_value) > 0)
            SELECT s.sto_id, s.item_id, s.value, o.item_id, g.sold
            FROM still s JOIN named a ON a.item_id = s.item_id
            JOIN named o ON o.k = a.k AND o.item_id <> a.item_id
            JOIN selling g ON g.item_id = o.item_id
            ORDER BY s.value DESC, s.sto_id, s.item_id, g.sold DESC""", args)  # nosec B608 # SQL constants only; values are %(name)s params
        found, seen = [], set()
        for sto, item, value, twin, sold in cur.fetchall():
            if (sto, item) not in seen:
                seen.add((sto, item))
                found.append((sto, item, value, twin, sold))
        info = self._items_info(cur, {r[1] for r in found} | {r[3] for r in found})
        merges = {}
        for merge in self.env['retail.sales.merge'].sudo().search([('state', '=', 'pending')]):
            for member in merge.member_ids:
                merges[member.item_id] = merge
        rows = []
        for sto, item, value, twin, sold in found:
            merge = merges.get(item)
            rows.append({
                'name': names.get(sto, str(sto)), 'item': info.get(item, {}).get('name'),
                'item_code': info.get(item, {}).get('code'), 'value': _num(value, 0),
                'twin_code': info.get(twin, {}).get('code'), 'twin_sales': _num(sold, 0),
                'match': _("Match them") if merge else '',
                'action': {'type': 'ir.actions.act_window', 'res_model': 'retail.sales.merge',
                           'res_id': merge.id, 'views': [[False, 'form']], 'target': 'current'} if merge else None,
                'drill': None if merge else _drill('item', item_id=twin, **period),
            })
        section = _table('twins', _("Stagnant, but the same name sells on another code"), [
            _column('name', _("Branch"), 'text'), _column('item', _("Item"), 'text'),
            _column('value', _("At cost"), 'amount'), _column('twin_code', _("Code that sells"), 'text'),
            _column('twin_sales', _("Its sales in 30 days"), 'amount'), _column('match', _("Decision"), 'badge'),
        ], rows[:40], sub=_("the same product held twice in True5: matched, the stock counts as sold under one item"),
            empty=_("No stagnant item has a twin that sells."))
        section['twins'] = {'count': len(rows), 'value': sum(r[2] or 0 for r in found)}
        return section

    def _advise_stagnant(self, data):
        _ = self.env._
        notes = []
        twins = next((s for s in data.get('sections', []) if s.get('key') == 'twins'), None)
        if twins and twins.get('twins', {}).get('count'):
            found = twins['twins']
            notes.append(_note('warn', _("Stock"), _(
                "%(count)s stagnant items, %(value)s EGP, have the same name selling on another code: "
                "match them and they stop reading as stagnant.",
                count=found['count'], value=_fmt_money(found['value'])), found['value']))
        ninety, never = _kpi_of(data, 'ninety'), _kpi_of(data, 'never')
        if ninety['value']:
            notes.append(_note('warn', _("Stock"), _("%(value)s EGP of stock has not sold for 90 days or more.",
                                                     value=_fmt_money(ninety['value'])),
                               ninety['value'], drill=ninety['drill']))
        if never['value']:
            notes.append(_note('warn', _("Stock"), _("%(value)s EGP of stock has never sold where it is.",
                                                     value=_fmt_money(never['value'])),
                               never['value'], drill=never['drill']))
        return notes

    def _page_negatives(self, cur, p, stores, names):
        """The balances below zero, as items and quantities to type in, never as money. Most are goods received
        on a busy day whose receipt was not typed in, still selling at a profit: at cost they would only
        take money off the stock that is really there. A piece below zero whose cartons in the same
        branch cover it is no negative at all (`_netted_stock`)."""
        _ = self.env._
        args = {'stores': stores}
        stock = self._netted_stock(cur)
        cur.execute(f"""
            SELECT sto_id, count(*) FROM {stock} stock_item
            WHERE balance < 0 {self._where_store(stores)} GROUP BY 1 ORDER BY 2 DESC, 1""", args)  # nosec B608 # SQL constants only; values are %(name)s params
        found = cur.fetchall()
        period = {'start': p['start'], 'end': p['end']}
        rows = [{'name': names.get(sto, str(sto)), 'items': n,
                 'drill': _drill('stock_items', filter='negative', stores=[sto], **period)}
                for sto, n in found]
        # The largest quantities under zero, each in its item's own unit, so they are read one by one
        # and never added up; beside each, what it sold for in the period, money that came in. Branch
        # under branch, and on paper every one of them, not the forty the screen shows (p['every'],
        # set by the printed report).
        every = bool(p.get('every'))
        args.update(start=p['start'], end=p['end'])
        # What a family's row sold is what its pieces and packs sold.
        cur.execute(f"""
            WITH neg AS (
                SELECT sto_id, item_id, balance, last_pur_at, last_sale_at, items
                FROM {stock} stock_item WHERE balance < 0 {self._where_store(stores)}
                ORDER BY balance, sto_id, item_id {'' if every else 'LIMIT 40'}),
            sold AS (
                SELECT n.sto_id, n.item_id, sum(d.sales_value - d.return_value) AS value
                FROM sales_day_item d JOIN neg n ON n.sto_id = d.sto_id AND d.item_id = ANY(n.items)
                WHERE d.business_day >= %(start)s AND d.business_day <= %(end)s GROUP BY 1, 2)
            SELECT n.sto_id, n.item_id, n.balance, n.last_pur_at, n.last_sale_at, s.value, n.items
            FROM neg n LEFT JOIN sold s ON s.sto_id = n.sto_id AND s.item_id = n.item_id
            ORDER BY n.sto_id, n.balance, n.item_id""", args)  # nosec B608 # SQL constants only; values are %(name)s params
        top = cur.fetchall()
        info = self._items_info(cur, {r[1] for r in top})
        top_rows = [{
            'name': names.get(sto, str(sto)), 'item': info.get(item, {}).get('name'),
            'item_code': info.get(item, {}).get('code'),
            'sold': _num(value or 0, 0),
            'balance': _quantity(balance),
            'last_purchase': pur.date().isoformat() if pur else None,
            'last_sale': sale.date().isoformat() if sale else None,
            'drill': _drill('item', item_id=item, stores=[sto], **period),
        } for sto, item, balance, pur, sale, value, items in top]
        # Each balance says how it came about on the pointer, and opens it (drills/trace.py; a family's,
        # its pieces and packs): the screen's forty; paper has no pointer.
        if not every:
            self._explain_stock(cur, top_rows, [(sto, item, balance, items)
                                                for sto, item, balance, _p, _s, _v, items in top], period)
        below = sum(r[1] for r in found)
        cur.execute(f"""
            SELECT snap_day, sum(negative_items) FROM stock_day_store
            WHERE TRUE {self._where_store(stores)} GROUP BY 1 ORDER BY 1 DESC LIMIT 30""", args)  # nosec B608 # SQL constants only; values are %(name)s params
        history = [{'label': f'{d:%m-%d}', 'now': int(n or 0), 'prev': 0} for d, n in reversed(cur.fetchall())]
        return {'kpis': [
            _kpi('items', _("Items with a balance below zero"), below, kind='int', tone='bad' if below else None,
                 sub=_("goods received and not typed in yet: a quantity to enter, never money"),
                 drill=_drill('stock_items', filter='negative', stores=stores, **period),
                 hint=self._money_hints()['negative']),
        ], 'sections': [
            _table('branches', _("Below zero in every branch"), [
                _column('name', _("Branch"), 'text'), _column('items', _("Items"), 'int'),
            ], rows, span=4),
            _table('top', _("The biggest negative balances"), [
                _column('name', _("Branch"), 'text'), _column('item', _("Item"), 'text'),
                _column('sold', _("Sold for"), 'amount'),
                # A quantity, written as one: never with the two decimals that read as money.
                _column('balance', _("Balance below zero (quantity)"), 'text'),
                _column('last_purchase', _("Last purchase"), 'date'), _column('last_sale', _("Last sale"), 'date'),
            ], top_rows, span=8,
                sub=(_("all %(count)s store items below zero, branch by branch, each in its item's own unit",
                       count=below) if every else
                     _("the %(shown)s largest quantities of %(count)s store items below zero, branch by branch, "
                       "each in its item's own unit; the card opens them all", shown=len(top_rows), count=below))),
            _bars('history', _("Below zero, backup by backup"), history, [_("items below zero")], value_kind='int'),
        ]}

    def _advise_negatives(self, data):
        _ = self.env._
        items = _kpi_of(data, 'items')
        if not items['value']:
            return []
        return [_note('bad', _("Stock"), _("%(count)s item × branch have a balance below zero: goods received whose "
                                           "receipt was not typed in, sold before it was. Type their receipts in; "
                                           "they are a quantity, never money and never a loss.",
                                           count=items['value']),
                      drill=items['drill'])]
