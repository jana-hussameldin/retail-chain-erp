"""The Control menu: returns by the account that rang them up, discounts and prices, values that
cannot be right, and what can and cannot be said about loss."""
from odoo import models

from ..advice.engine import _kpi_of, _note, _rows_of
from ..core.sections import _column, _comma, _drill, _fmt_money, _fmt_pct, _kpi, _notes, _num, _share, _table
from ..core.sql import (CHAIN_BRANCHES, BAD_COST, CASH_COUNTED, CASH_MISTYPED, CASH_OVER, CASH_SHORT, COST, COUNT_SETTLEMENT, OFFER_BRANCHES, OFFER_CASHIERS, PAID_EX_TAX,
                        PRICE_TOLERANCE, REAL_COST, RETURN, SALE, SHIFT_OPEN, STOCK_OUT, paid_at, vat_join)

# Returns above this share of an account's own sales are worth a look.
RETURNS_ALERT = 5.0
# A branch's returns rate against its own normal. The normal is the branch's own returns ÷ gross
# over the same days of the week in the NORMAL_WEEKS weeks before: a branch that always takes back
# more (a big fresh counter) is not painted red every day, and a Friday is set against Fridays. A
# rate is above its normal only past both margins -- times the normal, so a branch normally at 4% is
# not flagged at 4.5%, and points over it, so one normally at 0.2% is not flagged at 0.4% -- on days
# that sold at least RATE_MIN_GROSS a day, as two returns on a quiet day make any rate, and with at
# least NORMAL_MIN_WEEKS of those weeks selling, or there is no normal to speak of.
NORMAL_WEEKS = 8
NORMAL_MIN_WEEKS = 4
RATE_TIMES = 1.5
RATE_POINTS = 1.0
RATE_MIN_GROSS = 5000
# Odd values. A discount above a quarter of the line, and quantities no single customer buys.
BIG_DISCOUNT = 0.25
BIG_QTY = {2: 25, 4: 20}          # kilos, cartons
BIG_QTY_OTHER = 48                # pieces, boxes
# The one cashier "most of" the cashiers' discounts can be put on.
MOST_OF = 50.0


class RetailSmartSalesControl(models.AbstractModel):
    _inherit = 'retail.smart.sales'

    def _odd_where(self, kind):
        """The sale lines each odd-value check counts, as a condition on invoice_line `l` joined with
        vat_join('l'), the cost read without VAT (sql.COST) against the price before tax. The same
        condition feeds the drill, so its rows are the ones counted. Sold below cost is the lines with
        a real cost (sql.REAL_COST) paid under it: the very losses the margin takes off. A line whose cost cannot be right -- none, or a pack's (sql.BAD_COST) -- is the
        cost page's instead: a line is a loss or a wrong cost, never both, by the one rule the margin
        reads too. It was told by the item's own cost of one (`_pack_size`), worked out again for every
        line, while the margin read the price: a line could be both, or neither."""
        big_qty = ' OR '.join(f"(l.unit_id = {unit} AND l.qty > {qty})" for unit, qty in BIG_QTY.items())
        units = ', '.join(str(u) for u in BIG_QTY)
        return {
            'below_cost': f"{REAL_COST} AND l.qty > 0 AND {PAID_EX_TAX} < {COST}",
            'big_discount': (f"l.price * l.qty > 0 AND coalesce(l.disc_value, 0) + coalesce(l.head_disc, 0) "
                             f"> {BIG_DISCOUNT} * l.price * l.qty"),
            'big_qty': f"({big_qty} OR (l.unit_id NOT IN ({units}) AND l.qty > {BIG_QTY_OTHER}))",
            'no_price': "l.qty > 0 AND l.net_value <= 0",
            'negative_qty': "l.qty < 0",
            'bad_cost': BAD_COST,
        }[kind]

    # ------------------------------------------------------------------ returns and the accounts

    def _returns_vs_normal(self, cur, start, end, stores, totals):
        """({sto_id: figures}, the chain's figures) for `start`..`end`, from `totals` (its
        `_store_totals`). Figures are 'rate' (returns ÷ gross, the owner card's), 'normal' (the same
        over the same days NORMAL_WEEKS weeks back each, None without NORMAL_MIN_WEEKS of them
        selling), 'gross', 'returns', and 'above' by the RATE_* margins. A period longer than a week
        is read whole, as many weeks back as end before it starts, then a week further each time, so
        every weekday weighs as in it. Each window ends before the period: a window a week back over a
        month held most of the month itself, and a month of high returns lifted its own normal
."""
        cur.execute(f"""
            SELECT s.sto_id, sum(s.return_value), sum(s.sales_value)
            FROM generate_series(1, {NORMAL_WEEKS}) AS w(k)
            JOIN sales_day_store s
              ON s.business_day BETWEEN %(start)s::date - 7 * (w.k + %(behind)s)
                                    AND %(end)s::date - 7 * (w.k + %(behind)s)
            WHERE TRUE {self._where_store(stores, 's.sto_id')}
            GROUP BY s.sto_id, w.k HAVING sum(s.sales_value) > 0""",  # nosec B608 # SQL constants only; values are %(name)s params
                    {'start': start, 'end': end, 'stores': stores, 'behind': ((end - start).days) // 7})
        past = {}
        for sto, returned, gross in cur.fetchall():
            weeks, r, g = past.get(sto, (0, 0, 0))
            past[sto] = (weeks + 1, r + float(returned or 0), g + float(gross or 0))
        floor = RATE_MIN_GROSS * ((end - start).days + 1)

        def figures(returned, gross, before):
            weeks, r, g = before
            rate = _share(returned, gross)
            normal = _share(r, g) if weeks >= NORMAL_MIN_WEEKS else None
            above = (rate is not None and normal is not None and float(gross or 0) >= floor
                     and rate >= normal * RATE_TIMES and rate >= normal + RATE_POINTS)
            return {'rate': rate, 'normal': normal, 'gross': float(gross or 0), 'returns': float(returned or 0),
                    'above': above}

        by_store = {sto: figures(v['returns'], v['gross'], past.get(sto, (0, 0, 0))) for sto, v in totals.items()}
        # The chain's normal counts as many weeks as its longest-selling branch.
        weeks = max((w for w, _r, _g in past.values()), default=0)
        chain = figures(self._sum(totals, 'returns'), self._sum(totals, 'gross'),
                        (weeks, sum(r for _w, r, _g in past.values()), sum(g for _w, _r, g in past.values())))
        return by_store, chain

    def _page_returns(self, cur, p, stores, names):
        _ = self.env._
        args = {'start': p['start'], 'end': p['end'], 'stores': stores}
        cur.execute(f"""
            SELECT cashier_id,
                   coalesce(sum(net_value) FILTER (WHERE doc_type = {SALE}), 0),
                   count(*) FILTER (WHERE doc_type = {RETURN}),
                   coalesce(sum(net_value) FILTER (WHERE doc_type = {RETURN}), 0),
                   array_agg(DISTINCT sto_id) FILTER (WHERE doc_type = {RETURN})
            FROM invoice
            WHERE business_day BETWEEN %(start)s AND %(end)s {self._where_store(stores)}
            GROUP BY 1 HAVING count(*) FILTER (WHERE doc_type = {RETURN}) > 0
            ORDER BY 4 DESC""", args)  # nosec B608 # SQL constants only; values are %(name)s params
        found = cur.fetchall()
        cashiers = self._cashier_names(cur)
        period = {'start': p['start'], 'end': p['end']}
        sep = _comma(self.env)
        rows = []
        for cid, sold, count, returned, sto_ids in found:
            share = _share(returned, sold)
            rows.append({
                'name': cashiers.get(cid, str(cid)), 'branches': sep.join(names.get(s, str(s)) for s in sto_ids or []),
                'sales': _num(sold, 0), 'returns': _num(returned, 0), 'count': count, 'share': share,
                'badges': {} if sold else {'share': _("returns without selling")},
                'tone': 'bad' if not sold or (share or 0) >= RETURNS_ALERT else None,
                'drills': {'sales': _drill('invoices', doc_type=SALE, cashier_id=cid, stores=stores, **period)},
                'drill': _drill('invoices', doc_type=RETURN, cashier_id=cid, stores=stores, **period),
            })
        totals = self._store_totals(cur, p['start'], p['end'], stores)
        rates, chain = self._returns_vs_normal(cur, p['start'], p['end'], stores, totals)
        branch_rows = [{
            'name': names.get(s, str(s)), 'returns': _num(v['returns'], 0), 'count': v['return_count'],
            'share': rates[s]['rate'], 'normal': rates[s]['normal'], 'above': rates[s]['above'],
            'gross': rates[s]['gross'], 'tones': {'share': 'bad'} if rates[s]['above'] else {},
            # The normal is worked out over weeks before the period: it has no rows of its own here.
            'drills': {'normal': None},
            'drill': _drill('invoices', doc_type=RETURN, stores=[s], **period),
        } for s, v in sorted(totals.items(), key=lambda kv: -(kv[1]['returns'] or 0)) if v['return_count']]
        returned = sum(v['returns'] or 0 for v in totals.values())
        gross = sum(v['gross'] or 0 for v in totals.values())
        flagged = sum(1 for r in rows if r['tone'] == 'bad')
        return {'kpis': [
            _kpi('returns', _("Returns"), _num(returned),
                 sub=_("%(share)s of sales", share=_fmt_pct(_share(returned, gross))),
                 drill=_drill('invoices', doc_type=RETURN, stores=stores, **period)),
            _kpi('rate', _("Returns rate"), chain['rate'], kind='pct',
                 sub=_("normal %(normal)s", normal=_fmt_pct(chain['normal'])),
                 tone='bad' if chain['above'] else None,
                 drill=_drill('invoices', doc_type=RETURN, stores=stores, **period),
                 hint=_("What was returned ÷ what was sold, against the same days of the week in the %(weeks)s "
                        "weeks before. It is above its normal at %(times)s times it and %(points)s point over it, "
                        "on %(floor)s EGP of sales a day or more.", weeks=NORMAL_WEEKS, times=RATE_TIMES,
                        points=RATE_POINTS, floor=_fmt_money(RATE_MIN_GROSS))),
            _kpi('count', _("Returned invoices"), sum(v['return_count'] or 0 for v in totals.values()), kind='int',
                 drill=_drill('invoices', doc_type=RETURN, stores=stores, **period)),
            _kpi('flagged', _("Accounts to look at"), flagged, kind='int', tone='bad' if flagged else None,
                 sub=_("returns above %(share)s of their own sales, or returns without selling",
                       share=_fmt_pct(RETURNS_ALERT))),
        ], 'sections': [
            _table('cashiers', _("Returns by the account that rang them up"), [
                _column('name', _("Account"), 'text'), _column('branches', _("Returned in"), 'text'),
                _column('sales', _("Its sales"), 'amount'), _column('returns', _("Returns"), 'amount'),
                _column('count', _("Invoices"), 'int'), _column('share', _("Of its sales"), 'pct'),
            ], rows, span=8, sub=_("an account that returns in branches where it does not sell is someone "
                                  "else's till, or a manager's code")),
            _table('branches', _("Returns in every branch"), [
                _column('name', _("Branch"), 'text'), _column('returns', _("Returns"), 'amount'),
                _column('count', _("Invoices"), 'int'), _column('share', _("Of sales"), 'pct'),
                _column('normal', _("Its normal"), 'pct'),
            ], branch_rows, span=4, sub=_("red: above its own normal, the same days of the %(weeks)s weeks before",
                                          weeks=NORMAL_WEEKS)),
        ]}

    def _advise_returns(self, data):
        _ = self.env._
        # Each branch above its own normal, worth what it returned past that normal.
        notes = [_note('bad', _("Control"), _(
            "%(branch)s returned %(rate)s of its sales, against its normal %(normal)s.",
            branch=r['name'], rate=_fmt_pct(r['share']), normal=_fmt_pct(r['normal'])),
            r['returns'] - r['normal'] / 100 * r['gross'], drill=r['drill'])
            for r in _rows_of(data, 'branches') if r.get('above')]
        flagged = [r for r in _rows_of(data, 'cashiers') if r['tone'] == 'bad']
        if not flagged:
            return notes
        top = flagged[0]
        if top['share'] is None:
            text = _("The account %(name)s returned %(value)s EGP in %(branches)s without selling anything.",
                     name=top['name'], value=_fmt_money(top['returns']), branches=top['branches'])
        else:
            text = _("The account %(name)s returned %(value)s EGP (%(share)s of its own sales) in %(branches)s.",
                     name=top['name'], value=_fmt_money(top['returns']), share=_fmt_pct(top['share']),
                     branches=top['branches'])
        return [*notes, _note('bad', _("Control"), text, top['returns'], drill=top['drill'])]

    # ------------------------------------------------------------------ discounts and prices

    def _given_up(self, cur, p, stores):
        """{sto_id: (offers, cashiers, sold)}: what each store sold under the price of its day, told
        apart by the one test of owner decision D2 over the whole chain, as the discounts page does,
        and what it sold before tax, which the discount rate reads it against. The price paid and
        the price of the day are both before tax (`_day_priced`)."""
        cur.execute(f"""
            WITH {self._day_priced(None, points=True)}
            SELECT sto_id, coalesce(sum((list_price - paid) * qty) FILTER (WHERE offer), 0),
                   coalesce(sum((list_price - paid) * qty) FILTER (WHERE NOT offer), 0), coalesce(sum(ex_tax), 0)
            FROM classified WHERE TRUE {self._where_store(stores)} GROUP BY 1""",  # nosec B608 # SQL constants only; values are %(name)s params
                    {'start': p['start'], 'end': p['end'], 'stores': stores, 'tol': PRICE_TOLERANCE})
        return {sto: (offers, cashiers, sold) for sto, offers, cashiers, sold in cur.fetchall()}

    @staticmethod
    def _discount_share(given):
        """A store's discount rate from its `_given_up` figures."""
        if not given:
            return None
        offers, cashiers, sold = given
        return _share(offers + cashiers, (sold or 0) + offers + cashiers)

    def _discount_kpi(self, offers, cashiers, sold, page=None, drill=None):
        """The discount rate card: what was given up under the price of the day, out of what the
        same sales were worth at that price, both before tax (`sold`, the sale lines before tax)."""
        _ = self.env._
        worth = (sold or 0) + offers + cashiers
        return _kpi('discount_rate', _("Discount rate"), _share(offers + cashiers, worth), kind='pct',
                    sub=_("offers %(offers)s · cashiers %(cashiers)s", offers=_fmt_pct(_share(offers, worth)),
                          cashiers=_fmt_pct(_share(cashiers, worth))),
                    tone='warn' if cashiers else None, page=page, drill=drill,
                    hint=_("Sold under the price of the day (offers and cashiers' own discounts) ÷ what the same "
                           "sales were worth at that price, the price paid and the price of the day both before "
                           "tax."))

    def _page_discounts(self, cur, p, stores, names):
        """What was sold under the price of its day, and the discounts typed at the till. Under the
        price is two figures (owner, D2): offers, the same price rung up by OFFER_CASHIERS tills or
        in OFFER_BRANCHES branches, and the cashiers' own discounts. Only the second is ever put on a
        cashier. The price points are told apart over every store and the figures then kept to the
        chosen ones, so a chain-wide offer is still one when a single branch is chosen."""
        _ = self.env._
        sep = _comma(self.env)
        args = {'start': p['start'], 'end': p['end'], 'stores': stores, 'tol': PRICE_TOLERANCE}
        classified = self._day_priced(None, points=True)
        cur.execute(f"""
            WITH {classified}
            SELECT cashier_id, count(*) FILTER (WHERE NOT offer),
                   coalesce(sum((list_price - paid) * qty) FILTER (WHERE NOT offer), 0),
                   coalesce(sum(disc), 0), count(DISTINCT (month, sth_id)) FILTER (WHERE disc > 0),
                   array_agg(DISTINCT sto_id),
                   count(*) FILTER (WHERE offer), coalesce(sum((list_price - paid) * qty) FILTER (WHERE offer), 0),
                   coalesce(sum(ex_tax), 0),
                   coalesce(sum((list_price - paid) * qty) FILTER (WHERE offer AND point_branches >= {CHAIN_BRANCHES}), 0)
            FROM classified WHERE TRUE {self._where_store(stores)} GROUP BY 1
            ORDER BY 3 DESC, 1""", args)  # nosec B608 # SQL constants only; values are %(name)s params
        every = cur.fetchall()
        sold = sum(r[8] for r in every)
        found = [r[:8] for r in every if r[6] or r[1] or (r[3] or 0) > 0]
        cashier_total = sum(r[2] for r in found)
        offer_total = sum(r[7] for r in found)
        chain_total = sum(r[9] for r in every)
        branch_total = offer_total - chain_total
        cashiers = self._cashier_names(cur)
        period = {'start': p['start'], 'end': p['end']}
        rows = []
        for cid, below, lost, disc, invoices, sto_ids, _offers, _offer_value in found:
            if not below and not disc:
                continue        # sold under the price only at offers: none of it is the cashier's
            own = _drill('offer_lines', offer=False, cashier_id=cid, stores=stores, **period)
            rows.append({
                'name': cashiers.get(cid, str(cid)), 'branches': sep.join(names.get(s, str(s)) for s in sto_ids or []),
                'below': below, 'lost': _num(lost, 0), 'share': _share(lost, cashier_total),
                'discount': _num(disc, 0), 'invoices': invoices,
                'drills': {'below': own, 'lost': own,
                           'discount': _drill('lines', kind='discounted', cashier_id=cid, stores=stores, **period),
                           'invoices': _drill('invoices', doc_type=SALE, discounted=True, cashier_id=cid,
                                              stores=stores, **period)},
                'drill': own,
            })
        # One whole day: each cashier against their own normal for that weekday (features/watch.py).
        if p['days'] == 1 and not p['partial']:
            spikes = self._discounts_vs_normal(cur, p['start'])
            for row in rows:
                spike = spikes.get(row['drill']['params']['cashier_id'], {})
                row.update(normal=spike.get('normal'), above=spike.get('above', False))
        cur.execute(f"""
            WITH {classified}
            SELECT c.item_id, c.unit_id, {paid_at('c')}, max(c.list_price), count(*), sum(c.qty),
                   sum((c.list_price - c.paid) * c.qty), max(c.point_cashiers), max(c.point_branches),
                   count(DISTINCT c.business_day), bool_or(c.offer)
            FROM classified c
            WHERE c.offer IS NOT NULL {self._where_store(stores, 'c.sto_id')}
            GROUP BY 1, 2, 3 ORDER BY 7 DESC, 1, 2, 3 LIMIT 60""", args)  # nosec B608 # SQL constants only; values are %(name)s params
        points = cur.fetchall()
        info = self._items_info(cur, {r[0] for r in points})
        units = self._units(cur)
        point_rows = []
        # The cashiers and branches of a price point are the chain's, which made it an offer or not.
        for item, unit, paid, list_price, lines, qty, lost, n_cashiers, n_branches, days, offer in points:
            point_rows.append({
                'name': info.get(item, {}).get('name'), 'unit': units.get(unit, ''),
                'list_price': _num(list_price), 'paid': _num(paid), 'lines': lines, 'qty': _num(qty, 1),
                'lost': _num(lost, 0), 'cashiers': n_cashiers, 'branches': n_branches, 'days': days,
                'offer': offer, 'verdict': self._discount_kind(offer, n_branches),
                'tone': None if offer else 'warn',
                'drill': _drill('lines', kind='below_price', item_id=item, unit_id=unit, price=float(paid),
                                stores=stores, **period),
            })
        return {'kpis': [
            self._discount_kpi(offer_total, cashier_total, sold,
                               drill=_drill('lines', kind='below_price', stores=stores, **period)),
            _kpi('lost', _("Sold under the price of the day"), _num(cashier_total + offer_total),
                 sub=_("%(count)s lines", count=sum(r[1] + r[6] for r in found)),
                 drill=_drill('lines', kind='below_price', stores=stores, **period)),
            _kpi('offers', _("Of it, offers"), _num(offer_total),
                 sub=_("on the whole chain: %(chain)s · a branch's own: %(branch)s",
                       chain=_fmt_money(chain_total), branch=_fmt_money(branch_total)),
                 drill=_drill('offer_lines', offer=True, stores=stores, **period)),
            _kpi('cashier', _("Of it, cashiers' own discounts"), _num(cashier_total),
                 tone='warn' if cashier_total else None,
                 sub=_("a price rung up at fewer than %(cashiers)s tills, in fewer than %(branches)s branches",
                       cashiers=OFFER_CASHIERS, branches=OFFER_BRANCHES),
                 drill=_drill('offer_lines', offer=False, stores=stores, **period)),
            _kpi('discount', _("Discounts typed at the till"), _num(sum(r[3] for r in found)),
                 drill=_drill('lines', kind='discounted', stores=stores, **period)),
        ], 'sections': [
            _table('cashiers', _("By cashier"), [
                _column('name', _("Cashier"), 'text'), _column('branches', _("Branches"), 'text'),
                _column('below', _("Lines under the price"), 'int'), _column('lost', _("Discount value"), 'amount'),
                _column('share', _("Of the cashiers' discounts"), 'pct'),
                _column('discount', _("Discounts typed"), 'amount'),
                _column('invoices', _("Invoices with a discount"), 'int'),
            ], rows, span=6, sub=_("discount value: only the cashier's own discounts under the price, never the offers")),
            _table('points', _("Each price under the list price"), [
                _column('name', _("Item"), 'text'), _column('unit', _("Unit"), 'text'),
                _column('list_price', _("Price of the day"), 'money'), _column('paid', _("Sold at"), 'money'),
                _column('lines', _("Lines"), 'int'), _column('lost', _("Discount value"), 'amount'),
                _column('cashiers', _("Cashiers"), 'int'), _column('branches', _("Branches"), 'int'),
                _column('verdict', _("Kind"), 'text'),
            ], point_rows, span=6, sub=_("the chain's offer: %(chain)s branches or more; a branch's offer: the same "
                                         "price at %(cashiers)s cashiers or in %(branches)s branches; else the "
                                         "cashier's own", chain=CHAIN_BRANCHES, cashiers=OFFER_CASHIERS,
                                         branches=OFFER_BRANCHES)),
        ]}

    def _discount_kind(self, offer, branches):
        """The three kinds of a price under the day's."""
        _ = self.env._
        if not offer:
            return _("A cashier's discount")
        return _("The chain's offer") if (branches or 0) >= CHAIN_BRANCHES else _("A branch's offer")

    def _advise_discounts(self, data):
        """Only the cashiers' own discounts are ever put on a cashier (owner, D2); the offers, the
        same price at many tills or in several branches, are nobody's."""
        _ = self.env._
        lost, offers, cashier = _kpi_of(data, 'lost'), _kpi_of(data, 'offers'), _kpi_of(data, 'cashier')
        if not lost['value']:
            return []
        spikes = [_note('bad', _("Control"), _(
            "%(cashier)s gave %(value)s EGP under the price of the day on their own, against their normal "
            "%(normal)s EGP for this day of the week.", cashier=r['name'], value=_fmt_money(r['lost']),
            normal=_fmt_money(r['normal'])), r['lost'] - r['normal'], drill=r['drill'])
            for r in _rows_of(data, 'cashiers') if r.get('above')]
        if not cashier['value']:
            return [_note('info', _("Prices"),
                          _("%(value)s EGP sold under the price of the day, all of it as offers: no cashier's own "
                            "discount.", value=_fmt_money(offers['value'])),
                          drill=offers['drill'])]
        top = _rows_of(data, 'cashiers')[0]
        if (top['share'] or 0) > MOST_OF:
            text = _("%(value)s EGP of cashiers' own discounts under the price of the day, offers left "
                     "out; most of it, %(share)s, by %(cashier)s.", value=_fmt_money(cashier['value']),
                     share=_fmt_pct(top['share']), cashier=top['name'])
        else:
            text = _("%(value)s EGP of cashiers' own discounts under the price of the day, offers left "
                     "out; the largest share, %(share)s, by %(cashier)s.", value=_fmt_money(cashier['value']),
                     share=_fmt_pct(top['share']), cashier=top['name'])
        return [*spikes, _note('warn', _("Prices"), text, cashier['value'], drill=cashier['drill'])]

    # ------------------------------------------------------------------ values that cannot be right

    def _odd_checks(self):
        """The odd-value checks in the page's order, each with its label: the page and the review
        board's cards name a check the same way."""
        _ = self.env._
        # Dicts, not tuples: the term export would read a tuple after a _ as another _ call.
        return [
            {'kind': 'below_cost', 'label': _("Sold below cost"),
             'note': _("the price paid is under the cost, and not by a pack's worth")},
            {'kind': 'big_discount', 'label': _("Discount above a quarter of the line"), 'note': None},
            {'kind': 'big_qty', 'label': _("Quantities no single customer buys"),
             'note': _("over %(kg)s kg, %(cartons)s cartons or %(pieces)s pieces on one line",
                       kg=BIG_QTY[2], cartons=BIG_QTY[4], pieces=BIG_QTY_OTHER)},
            {'kind': 'no_price', 'label': _("Sold for nothing"), 'note': None},
            {'kind': 'negative_qty', 'label': _("Negative quantity on a sale"), 'note': None},
        ]

    def _page_odd(self, cur, p, stores, names):
        _ = self.env._
        args = {'start': p['start'], 'end': p['end'], 'stores': stores}
        period = {'start': p['start'], 'end': p['end']}
        kpis, rows = [], []
        for check in self._odd_checks():
            kind, label, note = check['kind'], check['label'], check['note']
            # Sold below cost is counted by how far under the cost it went, as the drill counts it.
            # A line sold at a quantity below zero carries a value below zero: counted by its size.
            measure = f"({COST} - {PAID_EX_TAX}) * l.qty" if kind == 'below_cost' else "abs(l.net_value)"
            cur.execute(f"""
                SELECT l.sto_id, count(*), coalesce(sum({measure}), 0) FROM invoice_line l {vat_join('l')}
                WHERE l.business_day BETWEEN %(start)s AND %(end)s AND l.doc_type = {SALE}
                      AND {self._odd_where(kind)} {self._where_store(stores, 'l.sto_id')}
                GROUP BY 1""", args)  # nosec B608 # SQL constants only; values are %(name)s params
            per_store = cur.fetchall()
            count = sum(r[1] for r in per_store)
            kpis.append(_kpi(kind, label, count, kind='int', sub=note, tone='warn' if count else None,
                             drill=_drill('lines', kind=kind, stores=stores, **period)))
            if kind == 'below_cost':
                # How far under the cost, in pounds: the loss page's card until the pages were
                # merged, still a column of its branch table.
                kpis.append(_kpi('under_cost', _("Sold below cost"), _num(sum(r[2] for r in per_store)),
                                 sub=_("how far under the cost, in pounds"),
                                 drill=_drill('lines', kind='below_cost', stores=stores, **period)))
            for sto, n, value in per_store:
                rows.append({'check': label, 'name': names.get(sto, str(sto)), 'lines': n, 'value': _num(value, 0),
                             'drill': _drill('lines', kind=kind, stores=[sto], **period)})
        rows.sort(key=lambda r: -r['lines'])
        return {'kpis': kpis, 'sections': [_table('odd', _("Odd values in every branch"), [
            _column('check', _("Check"), 'text'), _column('name', _("Branch"), 'text'),
            _column('lines', _("Lines"), 'int'), _column('value', _("Value"), 'amount'),
        ], rows, sub=_("value: what the lines sold for, or for a sale below cost how far under the cost; "
                       "click a row for the lines and their invoices"))]}

    def _advise_odd(self, data):
        _ = self.env._
        # The checks' line counts, not the pounds under cost beside them.
        found = [k for k in data['kpis'] if k['value'] and k['key'] != 'under_cost']
        if not found:
            return []
        top = max(found, key=lambda k: k['value'])
        return [_note('warn', _("Control"), _("%(count)s sale lines: %(check)s.", count=top['value'],
                                              check=top['label']),
                      drill=top['drill'])]

    # ------------------------------------------------------------------ loss

    def _shift_branches(self, stores):
        """CTE `till` (ps_id, sto_id): the period's shifts and the branch their invoices were rung
        up in. True5 ties a safe to its branch only by its name, so the invoices are the evidence."""
        return f"""
            till AS (
                SELECT ps_id, min(sto_id) AS sto_id FROM invoice
                WHERE business_day BETWEEN %(start)s AND %(end)s AND ps_id IS NOT NULL
                      {self._where_store(stores)}
                GROUP BY 1)"""

    def _shift_cashiers(self, stores):
        """CTE `rang` (ps_id, cashier_id): the account that rang up most of each shift's sales, the
        one a shift's cash count is put on. A shift is one till's, so it is mostly one account's."""
        return f"""
            rang AS (
                SELECT DISTINCT ON (ps_id) ps_id, cashier_id FROM invoice
                WHERE business_day BETWEEN %(start)s AND %(end)s AND ps_id IS NOT NULL AND doc_type = {SALE}
                      {self._where_store(stores)}
                GROUP BY 1, 2 ORDER BY ps_id, count(*) DESC, cashier_id)"""

    def _cash_counts(self, cur, start, end, stores):
        """Per branch, the closed shifts of the period, how many had their cash counted, what the
        counted ones came out short or over, and how many counts were typed wrong (sql.CASH_TYPO: a
        digit too many or too few), which are in neither. True5 copies the system's figure into the
        count when nobody types one, so a count equal to it to the piastre is a count that never
        happened."""
        cur.execute(f"""
            WITH {self._shift_branches(stores)}
            SELECT t.sto_id, count(*), count(*) FILTER (WHERE {CASH_COUNTED}),
                   coalesce(sum(s.calc_cash - s.actual_cash) FILTER (WHERE {CASH_SHORT}), 0),
                   coalesce(sum(s.actual_cash - s.calc_cash) FILTER (WHERE {CASH_OVER}), 0),
                   count(*) FILTER (WHERE {CASH_MISTYPED})
            FROM shift s JOIN till t ON t.ps_id = s.ps_id
            WHERE s.status IS DISTINCT FROM {SHIFT_OPEN}
            GROUP BY 1""", {'start': start, 'end': end, 'stores': stores})  # nosec B608 # SQL constants only; values are %(name)s params
        return {sto: {'closed': closed, 'counted': counted, 'short': short, 'over': over, 'typo': typo}
                for sto, closed, counted, short, over, typo in cur.fetchall()}

    def _page_loss(self, cur, p, stores, names):
        """What the data can say about loss, and plainly what it cannot."""
        _ = self.env._
        args = {'start': p['start'], 'end': p['end'], 'stores': stores}
        cur.execute(f"""
            SELECT sto_id, doc_type, sum(docs), sum(net_value) FROM stock_doc_day_store
            WHERE doc_day BETWEEN %(start)s AND %(end)s
                  AND doc_type IN ({STOCK_OUT}, {COUNT_SETTLEMENT})
                  {self._where_store(stores)}
            GROUP BY 1, 2""", args)  # nosec B608 # SQL constants only; values are %(name)s params
        docs = {}
        for sto, doc_type, n, value in cur.fetchall():
            docs.setdefault(sto, {})[doc_type] = (n, value or 0)
        # A count settlement is signed: one count's surplus would hide another's shortage in the sum.
        cur.execute(f"""
            SELECT coalesce(sum(net_value) FILTER (WHERE net_value < 0), 0),
                   coalesce(sum(net_value) FILTER (WHERE net_value > 0), 0)
            FROM stock_doc
            WHERE doc_type = {COUNT_SETTLEMENT} AND doc_day BETWEEN %(start)s AND %(end)s
                  {self._where_store(stores)}""", args)  # nosec B608 # SQL constants only; values are %(name)s params
        count_short, count_over = cur.fetchone()
        cur.execute(f"""
            SELECT sto_id, count(*) FROM {self._netted_stock(cur)} stock_item
            WHERE balance < 0 {self._where_store(stores)} GROUP BY 1""", args)  # nosec B608 # SQL constants only; values are %(name)s params
        negative = dict(cur.fetchall())
        below = self._odd_where('below_cost')
        cur.execute(f"""
            SELECT l.sto_id, coalesce(sum(({COST} - {PAID_EX_TAX}) * l.qty), 0) FROM invoice_line l {vat_join('l')}
            WHERE l.business_day BETWEEN %(start)s AND %(end)s AND l.doc_type = {SALE} AND {below}
                  {self._where_store(stores, 'l.sto_id')}
            GROUP BY 1""", args)  # nosec B608 # SQL constants only; values are %(name)s params
        under_cost = dict(cur.fetchall())
        cash = self._cash_counts(cur, p['start'], p['end'], stores)
        period = {'start': p['start'], 'end': p['end']}
        rows = []
        for sto in sorted(set(docs) | set(negative) | set(under_cost), key=lambda s: names.get(s, str(s))):
            out = docs.get(sto, {}).get(STOCK_OUT, (0, 0))
            count = docs.get(sto, {}).get(COUNT_SETTLEMENT, (0, 0))
            rows.append({
                'name': names.get(sto, str(sto)), 'out': _num(out[1], 0), 'out_docs': out[0],
                'count': _num(count[1], 0), 'negative': negative.get(sto, 0),
                'under_cost': _num(under_cost.get(sto, 0), 0),
                'drills': {
                    'out': _drill('docs', doc_types=[STOCK_OUT], stores=[sto], **period),
                    'count': _drill('docs', doc_types=[COUNT_SETTLEMENT], stores=[sto], **period),
                    'negative': _drill('stock_items', filter='negative', stores=[sto], **period),
                    'under_cost': _drill('lines', kind='below_cost', stores=[sto], **period),
                },
            })
        # The cards add the stores' own sums, not the rows rounded to the pound for the table.
        total_out = sum(d.get(STOCK_OUT, (0, 0))[1] for d in docs.values())
        total_count = sum(d.get(COUNT_SETTLEMENT, (0, 0))[1] for d in docs.values())
        cash_rows = [{
            'name': names.get(sto, str(sto)), 'closed': c['closed'], 'counted': c['counted'],
            'counted_pct': _share(c['counted'], c['closed']), 'short': _num(c['short'], 0),
            'over': _num(c['over'], 0), 'typo': c['typo'],
            'tone': 'bad' if c['closed'] and not c['counted'] else None,
            'drills': {'closed': _drill('shifts', stores=[sto], **period),
                       'counted': _drill('shifts', stores=[sto], counted='yes', **period),
                       'short': _drill('shifts', stores=[sto], counted='short', **period),
                       'over': _drill('shifts', stores=[sto], counted='over', **period),
                       'typo': _drill('shifts', stores=[sto], counted='typo', **period)},
            'drill': _drill('shifts', stores=[sto], **period),
        } for sto, c in sorted(cash.items(), key=lambda kv: names.get(kv[0], str(kv[0])))]
        closed = sum(c['closed'] for c in cash.values())
        counted = sum(c['counted'] for c in cash.values())
        short = sum(c['short'] for c in cash.values())
        typos = sum(c['typo'] for c in cash.values())
        return {'kpis': [
            _kpi('cash_counted', _("Shifts with the cash counted"), _share(counted, closed), kind='pct',
                 tone='bad' if closed and counted < closed else None,
                 sub=_("%(counted)s of %(closed)s closed shifts; the rest closed on the system's own figure",
                       counted=counted, closed=closed),
                 drill=_drill('shifts', stores=stores, **period)),
            _kpi('cash_short', _("Cash short at closing"), _num(short), tone='bad' if short else None,
                 sub=_("only on the shifts whose cash was counted"),
                 drill=_drill('shifts', stores=stores, counted='short', **period)),
            _kpi('cash_typo', _("Counts typed wrong"), typos, kind='int', tone='warn' if typos else None,
                 sub=_("a digit too many or too few against the system's figure: to correct in True5, in neither "
                       "the short nor the over"),
                 drill=_drill('shifts', stores=stores, counted='typo', **period)),
            _kpi('out', _("Stock-out notes"), _num(total_out),
                 sub=_("waste and damage, when someone writes them"),
                 drill=_drill('docs', doc_types=[STOCK_OUT], stores=stores, **period)),
            # Netted, a surplus less a shortage: a difference, shown signed, never a value below zero.
            _kpi('count', _("Count settlements"), _num(total_count), kind='signed_amount',
                 sub=_("%(short)s found short and %(over)s found over, netted here",
                       short=_fmt_money(abs(count_short)), over=_fmt_money(count_over)),
                 drill=_drill('docs', doc_types=[COUNT_SETTLEMENT], stores=stores, **period)),
            _kpi('count_short', _("Found short at a count"), _num(abs(count_short)),
                 tone='bad' if count_short else None,
                 sub=_("the counts that found less than True5 held, not netted against the others"),
                 drill=_drill('docs', doc_types=[COUNT_SETTLEMENT], stores=stores, sign='short', **period)),
            # A balance below zero is goods received and not typed in, never money, once a carton and
            # its pieces are added up (features/stock.py).
            _kpi('negative', _("Items below zero now"), sum(negative.values()), kind='int', page='negatives',
                 sub=_("goods received and not typed in yet: a quantity to enter, never money")),
            # «Sold below cost» in pounds is a card of the odd values part now; the table keeps each
            # branch's figure beside the rest of what it lost.
        ], 'sections': [
            _table('branches', _("What can be measured, branch by branch"), [
                _column('name', _("Branch"), 'text'), _column('out', _("Stock-out notes"), 'amount'),
                _column('out_docs', _("Notes"), 'int'), _column('count', _("Count settlements"), 'signed_amount'),
                _column('negative', _("Items below zero now"), 'int'),
                _column('under_cost', _("Sold below cost"), 'amount'),
            ], rows, span=8),
            _notes('cannot', _("What the data cannot show"), [
                {'tone': 'info', 'text': _("Goods taken without a document leave no row anywhere: only a stock "
                                          "count shows them, as a count settlement.")},
                {'tone': 'info', 'text': _("Waste nobody writes up as a stock-out note looks exactly like a sale "
                                          "that never happened.")},
                {'tone': 'info', 'text': _("A balance below zero is mostly goods received on a busy day and not "
                                          "typed in yet: without opening balances in True5 they cannot be told "
                                          "from goods sold before they came, and neither is money lost.")},
                {'tone': 'info', 'text': _("A return on an account that does not sell in that branch is on the "
                                          "returns page: it is the closest the till comes to a sign.")},
            ], span=4),
            _table('cash', _("Cash counted at closing"), [
                _column('name', _("Branch"), 'text'), _column('closed', _("Closed shifts"), 'int'),
                _column('counted', _("Shifts counted"), 'int'), _column('counted_pct', _("Of the shifts"), 'pct'),
                _column('short', _("Short"), 'amount'), _column('over', _("Over"), 'amount'),
                _column('typo', _("Typed wrong"), 'int'),
            ], cash_rows, sub=_("a shift closed with the counted cash equal to the system's to the piastre "
                                "was not counted: the till copies the figure when nobody types the count")),
        ]}

    def _advise_loss(self, data):
        _ = self.env._
        notes = []
        counted, short, out = _kpi_of(data, 'cash_counted'), _kpi_of(data, 'cash_short'), _kpi_of(data, 'out')
        typo = _kpi_of(data, 'cash_typo')
        if typo and typo['value']:
            notes.append(_note('warn', _("Cash"), _(
                "%(count)s closing counts look typed wrong: far off the system's figure, they are left out of the "
                "short and the over until True5 corrects them.", count=typo['value']), drill=typo['drill']))
        if counted['value'] is not None and counted['value'] < 100:
            notes.append(_note('bad', _("Cash"),
                               _("The cash was counted at closing on %(share)s of the shifts: on the others a till "
                                 "short by any amount cannot be seen.", share=_fmt_pct(counted['value'])),
                               drill=counted['drill']))
        if short['value']:
            notes.append(_note('bad', _("Cash"), _("Counted tills came out %(value)s EGP short.",
                                                   value=_fmt_money(short['value'])),
                               short['value'], drill=short['drill']))
        if not out['value']:
            notes.append(_note('warn', _("Stock"),
                               _("Not one stock-out note was written in the period: either nothing was wasted, or "
                                 "waste is not being written up."), drill=out['drill']))
        return notes
