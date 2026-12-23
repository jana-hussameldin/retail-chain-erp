"""Did each offer sell more?

An offer is one of the discount runs of items.py that the chain ran (an offer, not a cashier's own
discount) and that has a real base: the item sold on enough of the OFFER_BEFORE days before it. Its
result is the item's sales on the offer's days against its usual sales in as many days -- the
OFFER_BEFORE days before it, a day against a day -- in pounds and in units, returns taken off. Once
the offer has been over OFFER_BEFORE days, the days after it are set against the days before too:
the customers who stocked up during the offer and bought less after it.

Sales alone, never a profit: True5's costs are mostly wrong (the cost page lists them), and an offer
read through them was called a loss of 6,712 EGP while it sold five times its usual. And no money
below zero: the pounds are what sold, and a fall
is a percentage said in words."""
from datetime import date, timedelta

from odoo import models

from ..core.sections import _column, _drill, _num, _pct, _table
from ..core.sql import RETURN, SALE
from .items import OFFER_BEFORE


class RetailSmartSalesPromo(models.AbstractModel):
    _inherit = 'retail.smart.sales'

    def _offer_results(self, cur, p, stores, runs):
        """[row] for the offers of `runs` (_discount_runs' rows) that can be measured, the biggest
        change in pounds first."""
        _ = self.env._
        offers = _one_a_unit([r for r in runs if r['offer'] and r['lift'] is not None])
        if not offers:
            return []
        first = [_day(r['from']) for r in offers]
        last = [_day(r['to']) for r in offers]
        sign = f"CASE WHEN l.doc_type = {RETURN} THEN -1 ELSE 1 END"
        sales, units = f"{sign} * l.net_value", f"{sign} * l.qty"
        windows = {
            'during': "l.business_day BETWEEN o.a AND o.b",
            'before': f"l.business_day BETWEEN o.a - {OFFER_BEFORE} AND o.a - 1",
            'after': f"l.business_day BETWEEN o.b + 1 AND o.b + {OFFER_BEFORE}",
        }
        sums = ', '.join(f"coalesce(sum({value}) FILTER (WHERE {condition}), 0)"
                         for condition in windows.values() for value in (sales, units))
        cur.execute(f"""
            SELECT o.n, {sums}
            FROM unnest(%(n)s::int[], %(items)s::int[], %(units)s::int[], %(a)s::date[], %(b)s::date[])
                 AS o(n, item, unit, a, b)
            JOIN invoice_line l ON l.item_id = o.item AND l.unit_id = o.unit
                 AND l.business_day BETWEEN o.a - {OFFER_BEFORE} AND o.b + {OFFER_BEFORE}
            WHERE l.doc_type IN ({SALE}, {RETURN}) AND l.qty > 0 {self._where_store(stores, 'l.sto_id')}
            GROUP BY o.n""", {  # nosec B608 # SQL constants only; values are %(name)s params
            'n': list(range(len(offers))), 'items': [r['item_id'] for r in offers],
            'units': [r['unit_id'] for r in offers], 'a': first, 'b': last, 'stores': stores})
        found = {n: rest for n, *rest in cur.fetchall()}
        rows = []
        for n, offer in enumerate(offers):
            during, units_during, before, units_before, after, _units_after = found.get(n, (0,) * 6)
            days = offer['days']
            usual = before / OFFER_BEFORE * days
            usual_units = units_before / OFFER_BEFORE * days
            growth = _pct(during, usual)
            # The days after, only once the offer has been over that long, every one of them closed.
            measured_after = not offer['is_running'] and last[n] + timedelta(days=OFFER_BEFORE) <= p['complete']
            after_growth = _pct(after, before) if measured_after else None
            rows.append({
                'name': offer['name'], 'unit': offer['unit'], 'item_id': offer['item_id'],
                'from': offer['from'], 'to': offer['to'], 'days': days, 'running': offer['running'],
                'off': offer['off'], 'list_price': offer['list_price'], 'paid': offer['paid'],
                'usual_sales': _num(usual, 0), 'sales': _num(during, 0),
                'usual_units': _num(usual_units, 1), 'units': _num(units_during, 1),
                'growth': growth, 'units_growth': _pct(units_during, usual_units), 'after': after_growth,
                # What it sold above the usual, in pounds: the order and Zaki's weight, never shown.
                'added': during - usual,
                # A change said in words, never a figure below zero.
                'growth_word': _said(_, growth), 'after_word': _said(_, after_growth) if measured_after else None,
                'verdict': _("Sales %(change)s", change=_said(_, growth)),
                # When it began and ended and how many days exactly.
                'started': _shown(first[n]), 'ended': None if offer['is_running'] else _shown(last[n]),
                'length': _length(_, days),
                'tone': 'good' if growth and growth > 0 else 'warn' if growth and growth < 0 else None,
                'tones': {'growth_word': 'good' if growth and growth > 0 else 'warn' if growth and growth < 0
                          else None},
                'badges': ({'ended': _("still running"), 'after_word': _("still running")} if offer['is_running']
                           else {} if measured_after else
                           {'after_word': _("shows after %(days)s days", days=OFFER_BEFORE)}),
                # What the item sold on the offer's days.
                'drill': _drill('item', item_id=offer['item_id'], unit_id=offer['unit_id'], stores=stores,
                                start=first[n], end=last[n]),
                'drills': {'units': None, 'usual_units': None, 'sales': None, 'usual_sales': None,
                           'growth': None, 'growth_word': None, 'units_growth': None, 'after': None,
                           'after_word': None, 'off': None, 'days': None, 'running': None, 'started': None,
                           'ended': None, 'length': None},
            })
        return sorted(rows, key=lambda r: -abs(r['added']))

    def _offer_results_table(self, rows):
        _ = self.env._
        section = _table('offer_results', _("Offers: did each sell more?"), [
            _column('name', _("Item"), 'text'), _column('unit', _("Unit"), 'text'),
            _column('off', _("Discount"), 'pct'), _column('started', _("Began"), 'text'),
            _column('ended', _("Ended"), 'text'), _column('length', _("Length"), 'text'),
            _column('usual_sales', _("Usual sales in as many days"), 'amount'),
            _column('sales', _("Sales in the offer"), 'amount'),
            _column('growth_word', _("Sales"), 'text'),
            _column('usual_units', _("Usual units in as many days"), 'num'),
            _column('units', _("Units in the offer"), 'num'),
            _column('after_word', _("Sales after it"), 'text'),
        ], rows, sub=_("the item's sales on the offer's days against its usual sales in as many days (the "
                       "%(days)s days before it), in pounds and units, returns taken off; and the %(days)s days "
                       "after it against the days before, once it is over. Sales only: no cost is read. Offers "
                       "without enough sales before them are not measured", days=OFFER_BEFORE),
            empty=_("No offer in this selection has enough sales before it to measure."))
        section['print'] = ['name', 'off', 'started', 'ended', 'length', 'usual_sales', 'sales', 'growth_word',
                            'usual_units', 'units', 'after_word']
        section['cards'] = {
            'title': 'name', 'tags': ['unit', 'running'],
            'price': {'now': 'paid', 'was': 'list_price'},
            'big': [_column('growth_word', _("Sales"), 'text'), _column('off', _("Discount"), 'pct')],
            'facts': [_column('started', _("Began"), 'text'), _column('ended', _("Ended"), 'text'),
                      _column('length', _("Length"), 'text'),
                      _column('usual_sales', _("Usual sales in as many days"), 'amount'),
                      _column('sales', _("Sales in the offer"), 'amount'),
                      _column('usual_units', _("Usual units in as many days"), 'num'),
                      _column('units', _("Units in the offer"), 'num'),
                      _column('after_word', _("Sales after it"), 'text')],
        }
        return section


def _day(iso):
    return date.fromisoformat(iso)


def _shown(day):
    """A day as the cards write it, 16-10-2026."""
    return f"{day:%d-%m-%Y}"


def _length(_, days):
    """How many days, said as the cashiers say it: «يومين», «7 أيام», «14 يوم»."""
    if days == 1:
        return _("one day")
    if days == 2:
        return _("two days")
    return _("%(days)s days", days=days) if days <= 10 else _("%(days)s days long", days=days)


def _said(_, growth):
    """A change in words, «up 224%» or «down 20%», never a figure below zero."""
    if not growth:
        return _("as usual")
    return (_("up %(pct)s%%", pct=f"{growth:,.0f}") if growth > 0
            else _("down %(pct)s%%", pct=f"{-growth:,.0f}"))


def _one_a_unit(offers):
    """The offers with one item in one unit measured once: two prices of it at the same time (9.50 in
    some branches, 9 in others) are two runs of _discount_runs over the item's same sales, and would
    each claim all of them. Runs of an item that overlap are one offer over the days of all of them,
    named by the one that sold the most."""
    merged = []
    for offer in sorted(offers, key=lambda r: (r['item_id'], r['unit_id'], r['from'])):
        before = merged[-1] if merged else None
        if before and (before['item_id'], before['unit_id']) == (offer['item_id'], offer['unit_id']) \
                and offer['from'] <= before['to']:
            lead = max((before, offer), key=lambda r: r['qty_at'] or 0)
            first, last = before['from'], max(before['to'], offer['to'])
            running = before if before['is_running'] else offer
            merged[-1] = {**lead, 'from': first, 'to': last, 'days': (_day(last) - _day(first)).days + 1,
                          'is_running': running['is_running'], 'running': running['running']}
        else:
            merged.append(offer)
    return merged
