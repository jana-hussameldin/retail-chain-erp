"""What Zaki says on his own, every figure the screen's own and opening down to the
invoice, and never money below zero:

TRUST IN THE FIGURE
On opening, after his greeting, whether today's and yesterday's figures are whole: a day with a
shift still open in any branch is not (core/model.py `_last_days`), and he names the branches and
opens the shifts. The period buttons carry the same «still partial» or «complete ✓».

WHY THIS FIGURE IS WHAT IT IS
A money card carries its own taking apart (`steps`): the net sales at list price before tax, less
the discounts, plus the VAT, less the returns, plus the receipts' rounding, equal to the card to the
piastre; the gross profit as sold less returned before tax, less their cost without VAT. Each step
opens its invoices, lines or items.

SMART ALERTS
On the last complete day: a branch down past BRANCH_DROP on the same weekday a week before, and
whether fewer invoices or smaller ones made it; a cashier's own discounts far above their normal;
items sold under their cost without VAT; items selling with a balance below zero; items sold at an
old price in some branches while today's is higher. Each has a key: the screen says it once a day
to each reader and remembers it.
"""
from datetime import timedelta

from odoo import api, models

from ..core.sections import _comma, _drill, _fmt_money, _fmt_pct
from ..core.sql import (COST, PAID_EX_TAX, PRICE_TOLERANCE, RETURN, SALE, SHIFT_OPEN, STUCK_SHIFT_DAYS, own_item_rows,
                        vat_join)
from ..drills.common import _money

# A branch's day is said at this share below the same weekday a week before, or worse.
BRANCH_DROP = 25.0
# Items sold at an old price: the days looked back over, and how many items are said.
OLD_PRICE_DAYS = 7
ALERTS_TOP = 5


class RetailSmartSalesZaki(models.AbstractModel):
    _inherit = 'retail.smart.sales'

    # ------------------------------------------------------------------ trust in the figure

    def _trust(self, cur):
        """{'today': whole?, 'yesterday': whole?, 'open': [(branch, shifts)], 'note', 'drill'}."""
        _ = self.env._
        last, complete = self._last_days(cur)
        if not last:
            return None
        cur.execute("""
            SELECT coalesce((SELECT min(i.sto_id) FROM invoice i WHERE i.ps_id = s.ps_id), -1), count(*)
            FROM shift s WHERE s.status = %s AND s.business_day > %s AND s.business_day <= %s
            GROUP BY 1 ORDER BY 2 DESC, 1""", (SHIFT_OPEN, last - timedelta(days=STUCK_SHIFT_DAYS), last))
        found = cur.fetchall()
        names = self._store_names(cur)
        branches = [(names.get(sto, str(sto)) if sto != -1 else _("a till with no sale yet"), n) for sto, n in found]
        count = sum(n for _b, n in branches)
        today, yesterday = last <= complete, last - timedelta(days=1) <= complete
        listed = _comma(self.env).join(name for name, _n in branches[:4])
        if today:
            note = _("Today's figures are complete ✓: every shift is closed.")
        elif yesterday:
            note = _("Today's figures are still partial: %(count)s shifts are open in %(branches)s. Yesterday's "
                     "figures are complete ✓", count=count, branches=listed)
        else:
            note = _("Today's and yesterday's figures are still partial: %(count)s shifts are open in "
                     "%(branches)s.", count=count, branches=listed)
        return {'today': today, 'yesterday': yesterday, 'open': branches, 'count': count, 'note': note,
                'drill': _drill('shifts', open=True, since=last - timedelta(days=STUCK_SHIFT_DAYS - 1)) if count else None}

    # ------------------------------------------------------------------ why this figure

    def _net_steps(self, cur, start, end, stores, totals):
        """The net sales of `totals` taken apart, each step opening its rows; they add up to the net."""
        _ = self.env._
        parts = self._sales_parts(cur, start, end, stores, totals)
        add = {k: sum(p[k] for p in parts.values()) for k in ('list_ex', 'discount', 'vat', 'returns', 'rounding')}
        net = self._sum(totals, 'net')
        # A store with sales but no lines (none in the mirror) still counts in the net: its whole
        # sales are the rounding then, so the steps never miss the card.
        add['rounding'] = net - (add['list_ex'] - add['discount'] + add['vat'] - add['returns'])
        period = {'start': start, 'end': end, 'stores': stores}
        steps = [
            {'label': _("Sales at list price before tax"), 'value': round(add['list_ex'], 2), 'sign': '',
             'drill': _drill('invoices', doc_type=SALE, **period)},
            {'label': _("Discounts on the lines and the receipts"), 'value': round(add['discount'], 2), 'sign': '−',
             'drill': _drill('lines', kind='discounted', **period)},
            {'label': _("VAT"), 'value': round(add['vat'], 2), 'sign': '+', 'drill': _drill('invoices', doc_type=SALE,
                                                                                            **period)},
            {'label': _("Returns with their VAT"), 'value': round(add['returns'], 2), 'sign': '−',
             'drill': _drill('invoices', doc_type=RETURN, **period)},
        ]
        if abs(add['rounding']) >= 0.005:
            steps.append({'label': _("Receipt rounding"), 'value': round(abs(add['rounding']), 2),
                          'sign': '+' if add['rounding'] > 0 else '−', 'drill': None})
        steps.append({'label': _("Net sales"), 'value': round(net, 2), 'sign': '=', 'total': True,
                      'drill': _drill('branches', **period)})
        return steps

    def _profit_steps(self, margin, start, end, stores):
        """The gross profit taken apart: sold less returned before tax, less their cost without VAT."""
        _ = self.env._
        opens = _drill('margin_depts', start=start, end=end, stores=stores)
        return [
            {'label': _("Sold before tax, with a real cost"), 'value': round(margin['sold_ex'], 2), 'sign': '',
             'drill': opens},
            {'label': _("Returned before tax"), 'value': round(margin['returned_ex'], 2), 'sign': '−', 'drill': opens},
            {'label': _("Their cost without VAT"), 'value': round(margin['cost'], 2), 'sign': '−', 'drill': opens},
            {'label': _("Gross profit"), 'value': round(margin['margin'], 2), 'sign': '=', 'total': True,
             'drill': opens},
        ]

    # ------------------------------------------------------------------ smart alerts

    @api.model
    def get_alerts(self, filters=None):
        """Zaki's alerts on the last complete day, for the branches of `filters`: [{'key', 'tone', 'title',
        'text', 'drill'}], the money first. The screen says each once a day to each reader."""
        self._check_reader()
        if not self._may_open_part('owner'):
            return []
        filters = filters or {}
        stores = self._stores_for(filters.get('branch_ids'))
        with self._cursor() as cur:
            day = self._last_days(cur)[1]
            if not day:
                return []
            names = self._store_names(cur)
            alerts = (self._alert_branch_drops(cur, day, stores, names) + self._alert_cashiers(cur, day, stores)
                      + self._alert_below_cost(cur, day, stores) + self._alert_negative_selling(cur, day, stores)
                      + self._alert_old_prices(cur, day, stores, names))
        alerts.sort(key=lambda a: (-(a['amount'] or 0), a['key']))
        return self._for_viewer(alerts)

    def _alert_branch_drops(self, cur, day, stores, names):
        _ = self.env._
        before = day - timedelta(days=7)
        now, then = self._store_totals(cur, day, day, stores), self._store_totals(cur, before, before, stores)
        # A branch whose shift of either day is still open has not totalled it: its fall is the
        # shift, named on the freshness line, not its sales (production, 18 October: −98%).
        cur.execute(f"""
            SELECT DISTINCT i.sto_id FROM shift s JOIN invoice i ON i.ps_id = s.ps_id
            WHERE s.status = {SHIFT_OPEN} AND s.business_day IN (%s, %s)""", (day, before))  # nosec B608 # SQL constants only; values are %(name)s params
        open_now = {r[0] for r in cur.fetchall()}
        found = []
        for sto, n in now.items():
            if sto in open_now:
                continue
            b = then.get(sto)
            if not b or not b['net'] or not n['invoices'] or not b['invoices'] or b['net'] <= 0:
                continue
            fall = (1 - n['net'] / b['net']) * 100
            if fall < BRANCH_DROP:
                continue
            fewer = n['invoices'] / b['invoices'] <= (n['net'] / n['invoices']) / (b['net'] / b['invoices'])
            why = (_("the gap comes from the number of invoices (%(now)s against %(then)s), not the average invoice",
                     now=n['invoices'], then=b['invoices']) if fewer else
                   _("the gap comes from the average invoice (%(now)s against %(then)s EGP), not the number of invoices",
                     now=_fmt_money(n['net'] / n['invoices']), then=_fmt_money(b['net'] / b['invoices'])))
            found.append({
                'key': f"drop:{sto}:{day}", 'tone': 'bad', 'amount': b['net'] - n['net'],
                'title': _("%(branch)s is down", branch=names.get(sto, str(sto))),
                'text': _("%(branch)s sold %(now)s EGP on %(day)s, %(fall)s less than the same weekday a week before "
                          "(%(then)s EGP): %(why)s.", branch=names.get(sto, str(sto)), now=_fmt_money(n['net']),
                          day=day, fall=_fmt_pct(fall), then=_fmt_money(b['net']), why=why),
                'drill': _drill('branches', start=day, end=day, stores=[sto], compare=True, prev_start=before,
                                prev_end=before),
            })
        return found

    def _alert_cashiers(self, cur, day, stores):
        _ = self.env._
        cashiers = self._cashier_names(cur)
        found = []
        for cid, r in self._discounts_vs_normal(cur, day).items():
            if not r['above'] or (stores is not None and not set(r['stores']) & set(stores)):
                continue
            found.append({
                'key': f"cashier:{cid}:{day}", 'tone': 'bad', 'amount': r['lost'] - (r['normal'] or 0),
                'title': _("A cashier's discounts"),
                'text': _("%(cashier)s gave %(value)s EGP under the price of the day on their own on %(day)s, against "
                          "a usual %(normal)s EGP.", cashier=cashiers.get(cid, str(cid)), value=_fmt_money(r['lost']),
                          day=day, normal=_fmt_money(r['normal'])),
                'drill': _drill('offer_lines', offer=False, cashier_id=cid, start=day, end=day),
            })
        return found

    def _alert_below_cost(self, cur, day, stores):
        _ = self.env._
        below = self._odd_where('below_cost')
        cur.execute(f"""
            SELECT count(DISTINCT l.item_id), coalesce(sum(({COST} - {PAID_EX_TAX}) * l.qty), 0)
            FROM invoice_line l {vat_join('l')}
            WHERE l.business_day = %(day)s AND l.doc_type = {SALE} AND {below} {self._where_store(stores, 'l.sto_id')}""",  # nosec B608 # SQL constants only; values are %(name)s params
                    {'day': day, 'start': day, 'end': day, 'stores': stores})
        items, under = cur.fetchone()
        if not items:
            return []
        return [{'key': f"below_cost:{day}", 'tone': 'bad', 'amount': under,
                 'title': _("Sold under its cost"),
                 'text': _("%(count)s items were sold on %(day)s under their cost without VAT, %(value)s EGP under it.",
                           count=items, day=day, value=_fmt_money(under)),
                 'drill': _drill('lines', kind='below_cost', start=day, end=day, stores=stores)}]

    def _alert_negative_selling(self, cur, day, stores):
        _ = self.env._
        cur.execute(f"""
            SELECT count(*) FROM {self._netted_stock(cur)} stock_item
            WHERE balance < 0 AND last_sale_at::date >= %(day)s {self._where_store(stores)}""",  # nosec B608 # SQL constants only; values are %(name)s params
                    {'day': day, 'stores': stores})
        count = cur.fetchone()[0]
        if not count:
            return []
        return [{'key': f"negative:{day}", 'tone': 'warn', 'amount': 0,
                 'title': _("Selling with a balance below zero"),
                 'text': _("%(count)s item × branch sold on %(day)s with a balance below zero: their receipts are "
                           "still to be typed in. A quantity, never money.", count=count, day=day),
                 'drill': _drill('stock_items', filter='negative_selling', since=day, stores=stores,
                                 start=day, end=day)}]

    def _old_prices(self, cur, day, stores, item_ids=None):
        """{(item, unit): {'new', 'since', 'branches': {sto: [old price, qty sold at it since]}}} for
        the items whose till price in some branches, on their newest sale of the last OLD_PRICE_DAYS,
        is under today's price there, was rung up after today's price was saved, and is a price the
        item had before it: a till left on an old price, not an offer. Each line is read against its
        own True5 item's prices (sql.own_item_rows), as a discount is: two merged items keep their own
        prices, and the merged timeline called the cheaper one's own price an old price."""
        items = "AND l.item_id = ANY(%(items)s)" if item_ids is not None else ''
        cur.execute(f"""
            SELECT DISTINCT ON (l.item_id, l.unit_id, l.sto_id) l.item_id, l.unit_id, l.sto_id, l.price, i.sold_at,
                   l.own_item_id
            FROM {own_item_rows('invoice_line')} l JOIN invoice i ON i.month = l.month AND i.sth_id = l.sth_id
            WHERE l.doc_type = {SALE} AND l.qty > 0 AND l.business_day BETWEEN %(a)s AND %(b)s
                  {self._where_store(stores, 'l.sto_id')} {items}
            ORDER BY l.item_id, l.unit_id, l.sto_id, i.sold_at DESC, l.month DESC, l.sth_id DESC""",  # nosec B608 # SQL constants only; values are %(name)s params
                    {'a': day - timedelta(days=OLD_PRICE_DAYS - 1), 'b': day, 'stores': stores,
                     'items': list(item_ids or [])})
        newest = [r for r in cur.fetchall() if r[3] is not None and r[4] is not None]
        prices = self._own_prices_today(cur, {r[5] for r in newest})
        candidates = {}
        for item, unit, sto, price, sold_at, own in newest:
            today = prices.get((own, unit, sto)) or prices.get((own, unit))
            if not today or today[0] is None or today[1] is None:
                continue
            if float(price) < float(today[0]) - PRICE_TOLERANCE and sold_at >= today[1]:
                candidates[(item, unit, sto)] = (float(price), float(today[0]), today[1], own)
        if not candidates:
            return {}
        # The prices each item had before: an old price is one of them, never an offer's.
        cur.execute("""
            SELECT item_id, unit_id, price, price_date FROM public.item_price
            WHERE item_id = ANY(%s) AND price IS NOT NULL AND price_date IS NOT NULL""",
                    (list({c[3] for c in candidates.values()}),))
        history = {}
        for own, unit, price, at in cur.fetchall():
            history.setdefault((own, unit), []).append((float(price), at))
        found = {}
        for (item, unit, sto), (old, new, saved, own) in candidates.items():
            if not any(abs(p - old) < 0.005 and at < saved for p, at in history.get((own, unit), [])):
                continue
            entry = found.setdefault((item, unit), {'new': new, 'since': saved.date(), 'saved': saved, 'branches': {},
                                                    'own': {}})
            entry['branches'][sto] = [old, 0.0]
            entry['own'][sto] = own
        if found:
            cur.execute(f"""
                SELECT l.item_id, l.unit_id, l.sto_id, l.price, i.sold_at, l.qty, l.own_item_id
                FROM {own_item_rows('invoice_line')} l JOIN invoice i ON i.month = l.month AND i.sth_id = l.sth_id
                WHERE l.doc_type = {SALE} AND l.qty > 0 AND l.business_day BETWEEN %(a)s AND %(b)s
                      AND l.item_id = ANY(%(items)s) {self._where_store(stores, 'l.sto_id')}""",  # nosec B608 # SQL constants only; values are %(name)s params
                        {'a': min(e['since'] for e in found.values()), 'b': day, 'stores': stores,
                         'items': list({k[0] for k in found})})
            for item, unit, sto, price, sold_at, qty, own in cur.fetchall():
                entry = found.get((item, unit))
                old = entry and entry['branches'].get(sto)
                # Only the item that was flagged: its twin at the same figure is at its own price.
                if (old and own == entry['own'][sto] and price is not None and abs(float(price) - old[0]) < 0.005
                        and sold_at >= entry['saved']):
                    old[1] += float(qty or 0)
        for entry in found.values():
            del entry['saved'], entry['own']
        return found

    def _alert_old_prices(self, cur, day, stores, names):
        _ = self.env._
        found = self._old_prices(cur, day, stores)
        info = self._items_info(cur, {k[0] for k in found})
        rows = []
        for (item, unit), e in found.items():
            short = sum((e['new'] - old) * qty for old, qty in e['branches'].values())
            rows.append((short, item, unit, e))
        rows.sort(key=lambda r: (-r[0], r[1]))
        alerts = []
        for short, item, unit, e in rows[:ALERTS_TOP]:
            olds = sorted({old for old, _q in e['branches'].values()})
            alerts.append({
                'key': f"old_price:{item}:{unit}:{day}", 'tone': 'bad', 'amount': short,
                'title': _("Sold at an old price"),
                'text': _("%(item)s sells at %(old)s in %(branches)s while today's price, since %(since)s, is %(new)s.",
                          item=info.get(item, {}).get('name') or item, old=" / ".join(_money(o) for o in olds),
                          branches=_comma(self.env).join(names.get(s, str(s)) for s in e['branches']), since=e['since'],
                          new=_money(e['new'])),
                'drill': _drill('item', item_id=item, unit_id=unit, start=e['since'], end=day,
                                stores=sorted(e['branches'])),
            })
        return alerts
