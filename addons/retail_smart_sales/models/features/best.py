"""The best of the chosen days: the items, the departments, the branches and our products that sold most, each a tab, over
whatever period the chips say. Nothing here is worked out anew: the same sales the other pages read,
ranked, with today's price beside every item and the same item at two prices flagged.
"""
from odoo import models

from ..advice.engine import _note, _rows_of
from ..core.sections import _column, _drill, _fmt_money, _kpi, _num, _pct, _share, _table
from ..core.sql import SALE

BEST_ITEMS = 20
BEST_DEPTS = 12


class RetailSmartSalesBest(models.AbstractModel):
    _inherit = 'retail.smart.sales'

    def _best_items(self, cur, p, stores, ids=None):
        """[(item_id, net, qty)] of the period, the best first; `ids` narrows them to a list. The
        items of an approved merge count as one, under the item it shows them as (review/merges.py)."""
        shown = self.env['retail.sales.merge']._merge_map()
        cur.execute(f"""
            SELECT item_id, sum(sales_value - return_value), sum(sold_qty - returned_qty) FROM sales_day_item
            WHERE business_day BETWEEN %(start)s AND %(end)s {self._where_store(stores)}
                  {'AND item_id = ANY(%(ids)s)' if ids is not None else ''}
            GROUP BY 1 HAVING sum(sales_value - return_value) > 0 ORDER BY 2 DESC, 1 LIMIT %(limit)s""",  # nosec B608 # SQL constants only; values are %(name)s params
                    {'start': p['start'], 'end': p['end'], 'stores': stores, 'ids': ids,
                     # Enough beyond the list for merged items to climb into it.
                     'limit': BEST_ITEMS + len(shown)})
        merged = {}
        for item, net, qty in cur.fetchall():
            main = shown.get(item, item)
            n, q = merged.get(main, (0, 0))
            merged[main] = (n + (net or 0), q + (qty or 0))
        ranked = sorted(merged.items(), key=lambda kv: (-kv[1][0], kv[0]))[:BEST_ITEMS]
        return [(item, net, qty) for item, (net, qty) in ranked]

    def _best_item_rows(self, cur, p, stores, sold, total):
        """The rows of a list of best items: today's price of the unit each sells most in, flagged
        when the branches charge two for it today, and each opens its analysis."""
        _ = self.env._
        ids = [i for i, _v, _q in sold]
        if not ids:
            return []
        cur.execute(f"""
            SELECT DISTINCT ON (item_id) item_id, unit_id FROM sales_day_item
            WHERE business_day BETWEEN %(start)s AND %(end)s AND item_id = ANY(%(ids)s) {self._where_store(stores)}
            GROUP BY item_id, unit_id ORDER BY item_id, sum(sold_qty) DESC""",  # nosec B608 # SQL constants only; values are %(name)s params
                    {'start': p['start'], 'end': p['end'], 'stores': stores, 'ids': ids})
        unit_of = dict(cur.fetchall())
        prices = self._prices_today(cur, ids)
        info = self._items_info(cur, ids)
        shown = self.env['retail.sales.merge']._merge_map()
        by_item = self._margins(cur, p['start'], p['end'], stores, group='l.item_id',
                                item_ids=ids + [i for i, m in shown.items() if m in ids and i not in ids])
        margins = {}
        for it, m in by_item.items():
            margins.setdefault(shown.get(it, it), {})[it] = m
        margins = {it: self._margin_total(ms) for it, ms in margins.items()}
        rows = []
        for item, net, qty in sold:
            unit = unit_of.get(item)
            today = {round(float(price), 2) for key, (price, _at) in prices.items()
                     if key[0] == item and key[1] == unit and price is not None}
            chain = prices.get((item, unit))
            rows.append({
                'name': info.get(item, {}).get('name'), 'item_code': info.get(item, {}).get('code'),
                'dept': info.get(item, {}).get('dept'), 'net': _num(net, 0), 'share': _share(net, total),
                'price_today': _num(chain[0]) if chain and chain[0] is not None else (min(today) if today else None),
                'margin_pct': self._margin_pct(margins.get(item)),
                'pills': {'price_today': _("Two prices")} if len(today) > 1 else {},
                'titles': {'price_today': _("Today from %(low)s to %(high)s, branch by branch",
                                            low=min(today), high=max(today))} if len(today) > 1 else {},
                'drills': {'price_today': None, 'share': None, 'margin_pct': None},
                'drill': self._item_drill(p, stores, item),
            })
        return rows

    def _page_best(self, cur, p, stores, names):
        _ = self.env._
        totals = self._store_totals(cur, p['start'], p['end'], stores)
        chain = self._sum(totals, 'net')
        compare = not p['partial']
        before = self._store_totals(cur, p['prev_start'], p['prev_end'], stores) if compare else {}
        period = {'start': p['start'], 'end': p['end']}

        items = self._best_item_rows(cur, p, stores, self._best_items(cur, p, stores), chain)

        cur.execute(f"""
            WITH now AS (
                SELECT i.dept_id, sum(s.sales_value - s.return_value) AS net
                FROM sales_day_item s JOIN item i ON i.item_id = s.item_id
                WHERE s.business_day BETWEEN %(start)s AND %(end)s {self._where_store(stores, 's.sto_id')} GROUP BY 1),
            prev AS (
                SELECT i.dept_id, sum(s.sales_value - s.return_value) AS net
                FROM sales_day_item s JOIN item i ON i.item_id = s.item_id
                WHERE s.business_day BETWEEN %(pstart)s AND %(pend)s {self._where_store(stores, 's.sto_id')} GROUP BY 1)
            SELECT now.dept_id, c.name, now.net, prev.net FROM now
            LEFT JOIN prev ON prev.dept_id IS NOT DISTINCT FROM now.dept_id
            LEFT JOIN item_class c ON c.level = 'dept' AND c.class_id = now.dept_id
            WHERE now.net > 0 ORDER BY now.net DESC LIMIT %(limit)s""",  # nosec B608 # SQL constants only; values are %(name)s params
                    {**period, 'stores': stores, 'pstart': p['prev_start'], 'pend': p['prev_end'], 'limit': BEST_DEPTS})
        depts = [{'name': (dname or '').strip() or _("No department"), 'net': _num(net, 0),
                  'share': _share(net, chain), 'growth': _pct(net, prev) if compare else None,
                  'drills': {'share': None, 'growth': None},
                  'drill': _drill('dept_items', dept_id=dept, stores=stores, **period)}
                 for dept, dname, net, prev in cur.fetchall()]

        margins = self._margins(cur, p['start'], p['end'], stores)
        branches = []
        for rank, sto in enumerate(sorted((s for s in totals if (totals[s]['net'] or 0) > 0),
                                          key=lambda s: -totals[s]['net']), 1):
            n, b = totals[sto], before.get(sto)
            branches.append({
                'rank': rank, 'name': names.get(sto, str(sto)), 'net': _num(n['net'], 0),
                'growth': _pct(n['net'], b['net']) if b else None, 'invoices': n['invoices'],
                'margin_pct': self._margin_pct(margins.get(sto)),
                'drills': {'rank': None, 'growth': None, 'margin_pct': None,
                           'net': _drill('branch_days', sto_id=sto, **period),
                           'invoices': _drill('invoices', doc_type=SALE, stores=[sto], **period)},
                'drill': _drill('branch', sto_id=sto, **period),
            })

        own_ids = sorted({i for _b, ids in self._brand_items(cur) for i in ids})
        own = self._best_item_rows(cur, p, stores, self._best_items(cur, p, stores, own_ids), chain) if own_ids else []

        def lead(rows, label, kind_sub):
            top = rows[0] if rows else None
            return {**_kpi(kind_sub, label, top['name'] if top else None, kind='text',
                           sub=_("%(value)s EGP", value=_fmt_money(top['net'])) if top else None,
                           drill=top['drill'] if top else None), 'band': _("The best of these days")}

        item_columns = [_column('name', _("Item"), 'text'), _column('dept', _("Department"), 'text'),
                        _column('net', _("Net sales"), 'amount'), _column('share', _("Of the sales"), 'pct'),
                        _column('price_today', _("Price today"), 'money'), _column('margin_pct', _("Margin"), 'pct')]
        return {'kpis': [
            lead(items, _("Best product"), 'best_item'),
            lead(depts, _("Best department"), 'best_dept'),
            lead(branches, _("Best branch"), 'best_branch'),
            lead(own, _("Best of our products"), 'best_own'),
        ], 'sections': [
            _table('best_items', _("The products that sold most"), item_columns, items,
                   sub=_("«Two prices»: the branches charge it at more than one price today; an item opens "
                         "its analysis, branch by branch")),
            _table('best_depts', _("The departments that sold most"), [
                _column('name', _("Department"), 'text'), _column('net', _("Net sales"), 'amount'),
                _column('share', _("Of the sales"), 'pct'), _column('growth', self._compared(p)['vs'], 'delta'),
            ], depts),
            _table('best_branches', _("The branches, the best first"), [
                _column('rank', _("Rank"), 'int'), _column('name', _("Branch"), 'text'),
                _column('net', _("Net sales"), 'amount'), _column('growth', self._compared(p)['vs'], 'delta'),
                _column('invoices', _("Invoices"), 'int'), _column('margin_pct', _("Margin"), 'pct'),
            ], branches, sub=_("A branch opens its own page")),
            _table('best_own', _("Our products that sold most"), item_columns, own,
                   empty=_("None of our products sold in these days.")),
        ]}

    def _advise_best(self, data):
        _ = self.env._
        notes = []
        rows = _rows_of(data, 'best_items')
        two = [r for r in rows if r.get('pills')]
        if two:
            notes.append(_note('info', _("Items"), _(
                "%(count)s of the best sellers are at two prices today across the branches, %(item)s first: "
                "is that on purpose?", count=len(two), item=two[0]['name']), two[0]['net'], drill=two[0]['drill']))
        return notes
