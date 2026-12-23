"""What the competitor prices page opens (features/market.py): the comparisons a card counted, or one
item against every competitor at the chain's price and at each branch's own."""
from odoo import fields, models

from ..core.sections import _column, _drill, _num
from ..core.sql import DRILL_PAGE
from ..features.market import ITEM_FILTERS, UNDERCUT

# What a list of items prints: the item, what we sold, our price against the cheapest competitor's
# and the difference in pounds; the opportunity adds the price to ask, the rise a piece and the gain
# in a month.
ITEMS_PRINT = ['item', 'sales', 'qty', 'price_today', 'cheapest', 'gap_word', 'rank']
OPPORTUNITY_PRINT = ['item', 'sales', 'qty', 'price_today', 'cheapest', 'gap_word', 'suggested', 'room',
                     'monthly_gain']
PRICES_PRINT = ['where', 'item', 'competitor', 'price_today', 'price', 'gap_word', 'seen_on']


class RetailSmartSalesMarketDrills(models.AbstractModel):
    _inherit = 'retail.smart.sales'

    def _drill_market_prices(self, cur, params, names, offset):
        """`filter` is what a card counted ('dearer', 'cheaper', 'stale', 'current' or 'all'), for
        one `competitor` or all; with `item_id` and `unit_id`, that item alone, its branches' own
        prices under the chain's. Worked out by the page's own `_market_compare`, so a card and the
        rows it opens are one computation."""
        _ = self.env._
        last = self._last_days(cur)[0]
        stores = params.get('stores')
        item = ((self._number_param(params, 'item_id', int, required=True),
                 self._number_param(params, 'unit_id', int, required=True)) if params.get('item_id') else None)
        kind, competitor = params.get('filter') or 'all', params.get('competitor')
        if kind in ITEM_FILTERS:
            return self._drill_market_items(cur, params, last, stores, kind, offset)
        found = self._market_compare(cur, last, stores, item=item, **self._market_narrowed(params))
        rows = self._market_picked(found['chain'], kind, competitor)
        # The items shoppers know the price of (features/charts.py, `_charts_market`): those alone.
        known = self._ids_param(params, 'item_ids')
        if known is not None:
            rows = [r for r in rows if r['item_id'] in known]
        if item:
            branches = self._market_picked(found['branches'], kind, competitor)
            rows = [{**r, 'where': _("Chain")} for r in rows] + [
                {**r, 'where': names.get(r['sto_id'], str(r['sto_id']))} for r in branches]
        rows = [{**r, 'tone': self._market_row_tone(r), 'badges': {'gap': _("stale")} if r['stale'] else {},
                 'gap_word': self._market_gap_word(r['gap'])} for r in rows]
        name = found['competitors'].get(competitor, competitor) if competitor else None
        titles = {
            'dearer': _("Where we are dearer than %(name)s", name=name) if name else _("Where we are dearer"),
            'cheaper': _("Where we are cheaper than %(name)s", name=name) if name else _("Where we are cheaper"),
            'stale': _("Competitor prices too old to compare"),
            'offer': _("Competitor prices that are offers for now"),
            'current': (_("The items shoppers know the price of, against %(name)s", name=name)
                        if known is not None and name else _("Every price compared")),
            'all': _("%(item)s against every competitor", item=rows[0]['item']) if item and rows
            else _("%(name)s's prices against ours", name=name) if name else _("Every competitor price"),
        }
        columns = ([_column('where', _("Price of"), 'text')] if item else []) + [
            _column('item', _("Item"), 'wrap'), _column('unit', _("Unit"), 'text'),
            _column('competitor', _("Competitor"), 'text'), _column('their_item', _("Their product"), 'wrap'),
            _column('price_today', _("Our price"), 'money'), _column('price', _("Their price"), 'money'),
            _column('regular_price', _("Before their discount"), 'money'),
            _column('seen_on', _("Seen on"), 'date'), _column('gap_word', _("Price difference"), 'text'),
            _column('gap', _("Gap EGP"), 'signed_money'),
            _column('gap_pct', _("Gap %"), 'delta'), _column('verdict', _("Verdict"), 'text'),
            _column('area', _("Their branch"), 'text'),
            _column('source', _("Price from"), 'text'), _column('match', _("Linked by"), 'text'),
        ]
        # A page at a time, as every long list: every competitor's every item would be one reply.
        return {'title': titles.get(kind, titles['all']), 'columns': columns,
                'rows': rows[offset:offset + DRILL_PAGE], 'total': len(rows), 'offset': offset, 'page': DRILL_PAGE,
                'sub': _("Prices VAT in, as the customer pays them."), 'print': PRICES_PRINT}

    def _market_narrowed(self, params):
        """The department and competitor the page was narrowed to, sent with what it opens."""
        rival = params.get('rival')
        return {'dept': self._number_param(params, 'dept_id', int),
                'rival': rival if isinstance(rival, str) and rival else None}

    def _drill_market_items(self, cur, params, last, stores, kind, offset):
        """An item a row, at the cheapest competitor's price: what the page's item cards counted
        (features/market.py `_market_items_picked`), worked out by the same computation. The period
        orders them by our sales and, for the risk and the opportunity, picks them."""
        _ = self.env._
        start, end = params.get('start'), params.get('end')
        if not start:
            p = self._period(cur, {})
            start, end = p['start'], p['end']
        narrowed = self._market_narrowed(params)
        found = self._market_compare(cur, last, stores, start, end, **narrowed)
        rows = self._market_items_picked(self._market_items(found), kind)
        days = (fields.Date.to_date(end) - fields.Date.to_date(start)).days + 1
        # As the page's own cards: the sales open what was sold, a price or a rank opens nothing. Under
        # the cheapest competitor's price, who it is, how old its price is and how many we beat.
        rows = [{**r, **self._market_rise(r, days),
                 'subs': {'cheapest': ' · '.join(w for w in (r['cheapest_store'], r['age_word'], r['beats_word']) if w)},
                 'tone': 'bad' if r['verdict'] == 'dearer' else 'good' if r['verdict'] == 'cheaper' else None,
                 'drill': _drill('market_prices', filter='all', competitor=None, item_id=r['item_id'],
                                 unit_id=r['unit_id'], stores=stores,
                                 **{key: value for key, value in params.items() if key in ('dept_id', 'rival')}),
                 'drills': {'sales': _drill('item', item_id=r['item_id'], unit_id=r['unit_id'], start=start, end=end,
                                            stores=stores),
                            'qty': _drill('item', item_id=r['item_id'], unit_id=r['unit_id'], start=start, end=end,
                                          stores=stores),
                            'cheapest': None, 'their_was': None, 'rank': None, 'room': None, 'gain': None,
                            'suggested': None, 'monthly_gain': None}}
                for r in rows]
        titles = {
            'items_cheaper': _("The items we sell cheaper than every competitor"),
            'items_dearer': _("The items a competitor sells cheaper"),
            'items_same': _("The items at the same price as the cheapest competitor"),
            'risk': _("Our best sellers that are cheaper at a competitor"),
            'opportunity': _("The items that could rise and stay the cheapest"),
        }
        columns = self._market_item_columns()
        facts = [{'key': 'count', 'label': _("Items"), 'value': len(rows), 'kind': 'int'}]
        oldest = min((r['seen_on'] for r in rows if r['seen_on']), default=None)
        if kind == 'opportunity':
            columns += [_column('suggested', _("Suggested price"), 'money'),
                        _column('room', _("Rise a piece EGP"), 'money'),
                        _column('gain', _("Gain in the period"), 'money'),
                        _column('monthly_gain', _("Expected gain a month"), 'amount')]
            facts.append({'key': 'monthly_gain', 'label': _("Expected gain a month"),
                          'value': _num(sum(r['monthly_gain'] for r in rows), 0), 'kind': 'amount',
                          'sub': _("EGP, if the same pieces sell"), 'tone': 'good'})
            sub = _("Suggested price = the cheapest competitor's price less %(under)s EGP, so we stay the cheapest. "
                    "Expected gain a month = the rise a piece × the pieces sold in the %(days)s days ÷ %(days)s × 30. "
                    "Prices VAT in, as the customer pays them; the biggest gain first.",
                    under=f'{UNDERCUT:.2f}', days=days)
            printed = OPPORTUNITY_PRINT
        else:
            sub = _("Prices VAT in, as the customer pays them; the price difference is ours against the cheapest "
                    "competitor's, in pounds; most sold first.")
            printed = ITEMS_PRINT
        if oldest:
            facts.append({'key': 'oldest', 'label': _("Oldest competitor price"), 'kind': 'text',
                          'value': self._market_age_word(oldest, fields.Date.context_today(self))})
        return {'title': titles[kind], 'columns': columns, 'rows': rows[offset:offset + DRILL_PAGE],
                'total': len(rows), 'offset': offset, 'page': DRILL_PAGE, 'facts': facts, 'sub': sub,
                'print': printed}

    @staticmethod
    def _market_rise(row, days):
        """The price to ask (UNDERCUT under the cheapest competitor) and the gain a month at it, when
        there is room: the rise a piece on the pieces sold in the `days`, as many a 30-day month."""
        if not row['room']:
            return {'suggested': None, 'monthly_gain': 0}
        return {'suggested': _num(row['cheapest'] - UNDERCUT),
                'monthly_gain': _num(row['room'] * (row['qty'] or 0) / max(days, 1) * 30, 0)}
