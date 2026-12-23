"""The Owner menu: the owner's dashboard and Zaki's own page.

The dashboard is one page of three parts: the cockpit (`_page_owner`), the
summary's eight things that matter and where the change came from (`_page_summary`), and the branch
scorecard's red figures folded into the cockpit's branch table (`_page_scorecard`, `_merge_owner`),
with a card for where the month is heading at its pace (the forecast's own figure).

Each file of features/ is one menu group of the screen: its pages (`_page_<name>`), and next to
each page the advisor's rules that read it (`_advise_<name>`, advice/engine.py)."""
from datetime import timedelta

from odoo import models

from ..advice.engine import GOOD_BRANCH, _kpi_of, _note, _rows_of
from ..core.market import STALE_DAYS
from ..core.sections import (_bars, _column, _drill, _fmt_money, _fmt_pct, _kpi, _notes, _num, _pct, _share,
                             _table)
from ..core.sql import (COST, COST_VAT_DAYS, COVER_DAYS, OFFER_BRANCHES, OFFER_CASHIERS, PACK_COST_TIMES, RETURN, SALE,
                        STOCK_VALUE, STOCK_VAT, vat_join)
from .control import NORMAL_WEEKS, RATE_MIN_GROSS, RATE_POINTS, RATE_TIMES
from .items import OFFER_BEFORE

WARN_BRANCH = -5.0         # a branch this far below the days compared
TOP_NOTES = 8
# The chain's returns above this share of what it sold. Not the returns page's RETURNS_ALERT, which
# flags an account against its own sales: moving one must not move the other. 2% since the review
# of, 5% before.
RETURNS_HIGH = 2.0
# The branch scorecard sets each branch's figure against the chain's own and colours it only past
# these margins, so a branch a hair off the chain is not painted. Points for a share or a growth;
# for the average invoice, percent of the chain's; for the items below zero, times the average
# branch's count.
SCORE_POINTS = {'growth': 5.0, 'returns_pct': 1.0, 'discount_pct': 1.0, 'margin_pct': 2.0}
SCORE_TICKET = 10.0
SCORE_NEGATIVES = 1.5
# More days of sales on the shelf than this is money sitting still (the stock page's own COVER_HIGH).
SCORE_COVER = 60


class RetailSmartSalesOwner(models.AbstractModel):
    _inherit = 'retail.smart.sales'

    # ------------------------------------------------------------------ executive summary

    def _page_summary(self, cur, p, stores, names, owner=None):
        _ = self.env._
        owner = owner or self._page_owner(cur, p, stores, names)
        now = self._store_totals(cur, p['start'], p['end'], stores)
        before = self._store_totals(cur, p['prev_start'], p['prev_end'], stores)
        comparable = self._comparable(cur, p['prev_start'])
        # A day still being sold set against a whole one is no change (the owner card says the same).
        compare = not p['partial']
        change = self._sum(now, 'net') - self._sum(before, 'net')
        rows = []
        for sto in sorted(set(now) | set(before), key=lambda s: -((now.get(s, {}).get('net') or 0)
                                                                - (before.get(s, {}).get('net') or 0))):
            n, b = now.get(sto, {}), before.get(sto, {})
            diff = (n.get('net') or 0) - (b.get('net') or 0)
            new = sto not in comparable
            rows.append({
                'name': names.get(sto, str(sto)), 'now': _num(n.get('net') or 0, 0),
                'before': _num(b.get('net') or 0, 0),
                'change': _num(diff, 0) if compare else None,
                'of_change': _share(diff, change) if compare and change else None,
                'invoices': (_pct(n.get('invoices'), b.get('invoices'))
                             if compare and b.get('invoices') and not new else None),
                'badges': {'invoices': _("New")} if new else {},
                'tone': 'bad' if compare and diff < 0 else None,
                # The days compared open their own days; a difference has no rows of its own.
                'drills': {'before': _drill('branch_days', sto_id=sto, start=p['prev_start'], end=p['prev_end']),
                           'change': None, 'of_change': None, 'invoices': None},
                'drill': _drill('branch_days', sto_id=sto, start=p['start'], end=p['end']),
            })
        # The cockpit's own notes always, then the most urgent of every other page up to eight: on
        # the owner's page this list is Zaki's section too.
        own = self._page_advice('owner', {**owner, 'partial': p['partial']})
        said = {n['text'] for n in own}
        others = [n for n in self._advice(cur, p, stores, names, owner=owner) if n['text'] not in said]
        notes = self._ordered_notes(own + others[:max(0, TOP_NOTES - len(own))])
        keys = ('net', 'lfl', 'invoices', 'ticket', 'discount_rate')
        if compare:
            sub = _("a branch with fewer invoices has had fewer customers")
        else:
            sub = _("%(day)s is not over: not compared", day=p['last'])
        return {'kpis': [k for k in owner['kpis'] if k['key'] in keys], 'sections': [
            _notes('top', _("The eight things that matter"), notes, span=6),
            _table('growth', _("Where the change came from"), [
                _column('name', _("Branch"), 'text'), _column('now', _("This period"), 'amount'),
                _column('before', self._compared(p)['title'], 'amount'), _column('change', _("Change"), 'signed_amount'),
                _column('of_change', _("Of the chain's change"), 'pct'),
                _column('invoices', _("Invoices"), 'delta'),
            ], rows, span=6, sub=sub),
        ]}

    # ------------------------------------------------------------------ owner cockpit

    def _page_owner(self, cur, p, stores, names):
        _ = self.env._
        now = self._store_totals(cur, p['start'], p['end'], stores)
        before = self._store_totals(cur, p['prev_start'], p['prev_end'], stores)
        comparable = self._comparable(cur, p['prev_start'])
        margins = self._margins(cur, p['start'], p['end'], stores)
        # A day still being sold set against a whole one reads as a fall: 'today' shows its own
        # figures and leaves the comparison out.
        compare = not p['partial']

        def growth(new, old):
            return _pct(new, old) if compare else None

        net, net_prev = self._sum(now, 'net'), self._sum(before, 'net')
        inv, inv_prev = self._sum(now, 'invoices'), self._sum(before, 'invoices')
        lfl_now, lfl_prev = self._sum(now, 'net', comparable), self._sum(before, 'net', comparable)
        lfl_inv_now = self._sum(now, 'invoices', comparable)
        lfl_inv_prev = self._sum(before, 'invoices', comparable)
        gross, returns = self._sum(now, 'gross'), self._sum(now, 'returns')
        card = self._sum(now, 'card')
        paid = card + self._sum(now, 'cash') + self._sum(now, 'other')
        margin = self._margin_total(margins)
        given = self._given_up(cur, p, stores)
        offers, cashiers, sold_ex_tax = (sum(g[i] for g in given.values()) for i in (0, 1, 2))
        ticket = net / inv if inv else None
        ticket_prev = net_prev / inv_prev if inv_prev else None
        lfl_ticket = growth(lfl_now / lfl_inv_now, lfl_prev / lfl_inv_prev) if lfl_inv_now and lfl_inv_prev else None

        # The stock page's own figure, the newest backup's balances at their cost without VAT
        # (sql.stock_value), a family's pieces and packs netted first (features/stock.py); below zero is
        # a count, never money.
        cur.execute(f"""
            SELECT count(*), coalesce(sum({STOCK_VALUE}), 0), count(*) FILTER (WHERE balance < 0)
            FROM {self._netted_stock(cur)} stock_item {STOCK_VAT} WHERE TRUE {self._where_store(stores)}""",  # nosec B608 # SQL constants only; values are %(name)s params
                    {'stores': stores})
        stock = cur.fetchone()
        stock = stock if stock and stock[0] else None
        # The stock page's own divisor, so the card and the page it opens show one number whatever
        # the period: a partial 'today' would otherwise multiply it.
        cost_a_day = sum(self._cost_a_day(cur, p, stores).values())
        cover = round(stock[1] / cost_a_day) if stock and cost_a_day else None

        # The profit's change is the same branches' (as the sales' own «same branches»), each period
        # on its own lines with a real cost: a branch opened in between is not growth.
        prev_margins = self._margins(cur, p['prev_start'], p['prev_end'], stores) if compare else {}
        profit = margin['margin']
        profit_same = sum(m['margin'] for s, m in margins.items() if s in comparable)
        profit_prev = sum(m['margin'] for s, m in prev_margins.items() if s in comparable)

        traded = set(now) | set(before)
        lfl_stores = sorted(comparable & (traded if stores is None else set(stores)))
        period = {'start': p['start'], 'end': p['end'], 'stores': stores}
        not_over = _("%(day)s is not over: not compared", day=p['last'])
        # The forecast page's own figure (features/outlook.py), on the month to the last whole day
        # whatever the period:.
        heading, month_start, month_end, _rest = self._forecast(cur, p, stores)
        kpis = [
            # Zaki takes the card apart, each step opening its rows (features/zaki.py).
            {**_kpi('net', _("Net sales"), _num(net), delta=growth(net, net_prev),
                    sub=self._compared(p)['vs'] if compare else not_over, drill=_drill('branches', **period),
                    hint=_("What customers paid, after discounts and tax, less what was returned.")),
             'steps': self._net_steps(cur, p['start'], p['end'], stores, now)},
            # Its change is the same branches' a day on last month, as the forecast page's card: two
            # new branches made the chain's total read +16% on a month the old ones held flat.
            _kpi('month_close', _("The month should close at"), _num(sum(f['forecast'] for f in heading.values())),
                 delta=self._forecast_same_growth(cur, heading, month_start, month_end),
                 sub=_("same branches, a day on last month · %(value)s last month, every branch",
                       value=_fmt_money(sum(f['last_month'] for f in heading.values()))),
                 page='forecast',
                 hint=_("This month to the last whole day, and every day left at the branch's average for that "
                        "weekday over the last four weeks: the forecast page's own figure, whatever period is "
                        "chosen. The change counts only the branches already selling when last month began.")),
            _kpi('lfl', _("Same branches only"), growth(lfl_now, lfl_prev), kind='delta',
                 sub=_("the real growth, new branches left out") if compare else not_over,
                 hint=_("Growth of the branches that sold in both periods only: a new branch does not make the "
                        "chain look bigger."),
                 drill=_drill('branches', start=p['start'], end=p['end'], stores=lfl_stores, compare=True,
                              prev_start=p['prev_start'], prev_end=p['prev_end'])),
            _kpi('invoices', _("Invoices"), inv, kind='int', delta=growth(inv, inv_prev),
                 sub=_("%(value)s same branches", value=_fmt_pct(_pct(lfl_inv_now, lfl_inv_prev), True))
                 if compare else not_over,
                 drill=_drill('invoices', doc_type=SALE, **period),
                 hint=_("Sale invoices, one a visit to the till; returns not counted.")),
            _kpi('ticket', _("Average invoice"), _num(ticket), kind='money', delta=growth(ticket, ticket_prev),
                 sub=_("%(value)s same branches", value=_fmt_pct(lfl_ticket, True)) if compare else not_over,
                 drill=_drill('branches', **period),
                 hint=_("Net sales ÷ invoices: what a customer spends on one visit.")),
            _kpi('returns', _("Returns"), _share(returns, gross), kind='pct', sub=_("of sales"),
                 drill=_drill('invoices', doc_type=RETURN, **period),
                 hint=_("What was returned ÷ what was sold, before the returns are taken off.")),
            self._discount_kpi(offers, cashiers, sold_ex_tax, page='discounts'),
            _kpi('card', _("Card"), _share(card, paid), kind='pct', sub=_("of what was paid"),
                 drill=_drill('branches', **period),
                 hint=_("Paid by card ÷ everything paid: card, cash and any other way.")),
            _kpi('margin', _("Recorded margin"), self._margin_pct(margin), kind='pct',
                 sub=_("without VAT · %(value)s EGP of sales with a missing cost left out",
                       value=_fmt_money(margin['cost_missing'])),
                 page='profit', hint=self._money_hints()['margin']),
            {**_kpi('profit', _("Gross profit"), _num(profit),
                    delta=growth(profit_same, profit_prev) if prev_margins else None,
                    sub=_("without VAT · the change on the same branches") if compare else not_over, page='profit',
                    hint=self._money_hints()['profit']),
             'steps': self._profit_steps(margin, p['start'], p['end'], stores)},
            _kpi('stock', _("Stock"), _num(stock[1]) if stock else None,
                 sub=_("without VAT · %(days)s days of sales · %(negative)s items with a balance below zero",
                       days=cover if cover is not None else '—', negative=stock[2] if stock else '—'),
                 page='stock', hint=self._money_hints()['stock']),
        ]

        rates = self._returns_vs_normal(cur, p['start'], p['end'], stores, now)[0]
        # One whole day is also set against the same weekday's normal, as the alert said at once reads
        # it (features/watch.py); a longer period has its comparison already.
        drops = self._net_vs_normal(cur, p['start'], stores) if p['days'] == 1 and not p['partial'] else {}
        rows = []
        for sto in sorted(now, key=lambda s: -(now[s]['net'] or 0)):
            n, b, m = now[sto], before.get(sto), margins.get(sto, {})
            new = sto not in comparable
            rows.append({
                'returns_normal': rates[sto]['normal'],
                'tones': {**({'returns_pct': 'bad'} if rates[sto]['above'] else {}),
                          **({'net': 'bad'} if drops.get(sto, {}).get('dropped') else {})},
                'net_normal': drops.get(sto, {}).get('normal'), 'net_share': drops.get(sto, {}).get('share'),
                'dropped': drops.get(sto, {}).get('dropped', False),
                # Worked out over the weeks before the period: no rows of its own to open.
                # The branch's name opens the branch at a glance; its figures, what they add up from.
                'drills': {'returns_normal': None, 'name': _drill('branch', sto_id=sto, start=p['start'], end=p['end'])},
                'sto_id': sto, 'name': names.get(sto, str(sto)), 'net': _num(n['net']),
                'growth': growth(n['net'], b['net']) if b and not new else None,
                'badges': {'growth': _("New")} if new else {},
                'invoices': n['invoices'],
                'ticket': _num(n['net'] / n['invoices']) if n['invoices'] else None,
                'returns_pct': _share(n['returns'], n['gross']),
                'discount_pct': self._discount_share(given.get(sto)),
                'card_pct': _share(n['card'], (n['card'] or 0) + (n['cash'] or 0) + (n['other'] or 0)),
                'margin_pct': self._margin_pct(m),
                'drill': _drill('branch_days', sto_id=sto, start=p['start'], end=p['end']),
            })
        branches = _table('branches', _("Branches"), [
            _column('name', _("Branch"), 'text'), _column('net', _("Net sales"), 'amount'),
            _column('growth', self._compared(p)['vs'], 'delta'), _column('invoices', _("Invoices"), 'int'),
            _column('ticket', _("Average invoice"), 'money'), _column('returns_pct', _("Returns"), 'pct'),
            _column('returns_normal', _("Its normal"), 'pct'),
            _column('discount_pct', _("Discount"), 'pct'), _column('card_pct', _("Card"), 'pct'),
            _column('margin_pct', _("Margin"), 'pct'),
        ], rows, span=8)

        cur.execute(f"""
            SELECT business_day, sum(net_sales) FROM sales_day_store
            WHERE business_day BETWEEN %(a)s AND %(b)s {self._where_store(stores)}
            GROUP BY business_day""", {'a': p['prev_start'], 'b': p['end'], 'stores': stores})  # nosec B608 # SQL constants only; values are %(name)s params
        series = {d: float(v) for d, v in cur.fetchall()}
        daily = []
        for i in range(p['days']):
            day = p['start'] + timedelta(days=i)
            daily.append({'label': f'{day:%d}', 'now': series.get(day, 0),
                          'prev': series.get(p['prev_start'] + timedelta(days=i), 0),
                          'drill': _drill('branches', start=day, end=day, stores=stores)})
        return {'kpis': kpis, 'facts': {'lfl_change': lfl_now - lfl_prev if compare else None}, 'sections': [
            branches,
            _bars('daily', _("Day by day"), daily, [_("this period"), self._compared(p)['noun']], span=4),
        ]}

    # ------------------------------------------------------------------ what every figure means

    def _money_hints(self):
        """How the money figures are worked out, said once for the owner's cards and the glossary
: «الرصيد» is a quantity and «المخزون» money, a balance below zero is never
        money, and the profit is the sale lines' own."""
        _ = self.env._
        return {
            'balance': _("A quantity, never money: how much of an item True5 holds in a store, in the item's own "
                         "unit, on the day of the backup. It can be below zero."),
            'stock': _("Money: each balance above zero × True5's average cost without VAT, on the day of the backup, "
                       "a carton and its pieces in one branch added up in pieces first; a balance below zero counts "
                       "no money. Days of sales = that value ÷ the cost of a day's sales over the last %(days)s "
                       "complete days, on the lines with a real cost.", days=COVER_DAYS),
            'negative': _("A balance under zero once a carton and its pieces in the branch are added up: goods "
                          "received whose receipt was not typed in yet, and sold. Counted in items and quantities to "
                          "type in, never as money: not in the stock, the profit or any loss."),
            # The VAT is taken off the cost as measured on the purchases, no longer at the rate
            # itself.
            'margin': _("(Sales before tax − each line's own cost without VAT) ÷ the same sales before tax, on the "
                        "lines with a real cost only, a sale below its cost included, the returns taken off. True5 "
                        "keeps a taxed item's cost with the VAT paid on it: it is taken off as much as True5 added "
                        "to the price before tax on the purchases of the last %(days)s days, for each VAT rate; a "
                        "rate bought on too few items is taken off at the rate itself.", days=COST_VAT_DAYS),
            'profit': _("Sales before tax − each line's own cost without VAT, in pounds, on the lines with a real "
                        "cost, the returns taken off: the recorded margin as money. Its change is the same "
                        "branches'."),
            'cost_missing': _("The sales before tax of the lines whose cost without VAT is none, or a pack's cost on "
                              "a line that sold one (%(times)s times the price or more): no cost is guessed for "
                              "them, so they are counted here and left out of the margin and its %%. A cost above "
                              "the price by less is a sale below cost, and the margin counts it.",
                              times=PACK_COST_TIMES),
        }

    def _page_glossary(self, cur, p, stores, names):
        """Every figure of the app in one place, worked out as the code works it out: two people reading one page must read one number. The cards say the same under
        their (i) when a definition fits on them."""
        _ = self.env._
        hints = self._money_hints()
        sales, control, stock, items = _("Sales"), _("Control"), _("Stock"), _("Items")
        terms = [
            (sales, _("Net sales"), _("What customers paid, after discounts and tax, less what was returned.")),
            (sales, _("The days compared"), _(
                "A whole calendar month against the whole month before it: September's 30 days against "
                "August's 31. The last 7 days against the 7 days just before them, and a single day against the "
                "same weekday a week before. Any other period, the month to date among them, against as many "
                "days ending a calendar month before it: 1-11 October against 1-11 September; a range longer "
                "than a month against as many days just before it.")),
            (sales, _("Same branches"), _(
                "Growth counts only the branches already selling when the days compared began: a new branch "
                "does not make the chain, a sector or a brand look bigger.")),
            (sales, _("A day not over"), _(
                "A day with a shift still open in any branch is partial: it is shown, never compared, as a half "
                "day set against a whole one reads as a loss. A shift left open for days was never closed in "
                "True5: it is named on the line under the title.")),
            (sales, _("Invoices"), _("Sale invoices, one a visit to the till; returns not counted.")),
            (sales, _("Average invoice"), _("Net sales ÷ invoices: what a customer spends on one visit.")),
            (sales, _("Returns"), _("What was returned ÷ what was sold, before the returns are taken off.")),
            (sales, _("Card"), _("Paid by card ÷ everything paid: card, cash and any other way.")),
            (sales, _("Gross profit"), hints['profit']),
            (sales, _("Recorded margin"), hints['margin']),
            (sales, _("Missing cost"), hints['cost_missing']),
            (control, _("Price of the day"), _(
                "The price True5 had for the item on the day it was sold, not today's: a price that rose inside "
                "the period does not make the days before it read as discounts.")),
            (control, _("Offer"), _(
                "A price under the price of the day rung up at %(cashiers)s tills or more, or in %(branches)s "
                "branches or more, counted over the whole chain. Under that it is a cashier's own discount.",
                cashiers=OFFER_CASHIERS, branches=OFFER_BRANCHES)),
            (control, _("Discount rate"), _(
                "Sold under the price of the day (offers and cashiers' own discounts) ÷ what the same sales were "
                "worth at that price, the price paid and the price of the day both before tax.")),
            (control, _("Returns rate"), _(
                "What was returned ÷ what was sold, against the same days of the week in the %(weeks)s weeks "
                "before. It is above its normal at %(times)s times it and %(points)s point over it, on %(floor)s "
                "EGP of sales a day or more.", weeks=NORMAL_WEEKS, times=RATE_TIMES, points=RATE_POINTS,
                floor=_fmt_money(RATE_MIN_GROSS))),
            (stock, _("Balance"), hints['balance']),
            (stock, _("Stock"), hints['stock']),
            (stock, _("Stagnant stock"), _(
                "Stock not sold for 30, 60 or 90 days, or never sold and not received in the last 30, at average "
                "cost, in a store that sells.")),
            (stock, _("Below zero"), hints['negative']),
            (stock, _("How a balance below zero came about"), _(
                "The pointer on it says it and a click opens it: the last receipt, what sold since, every movement "
                "the mirror's documents hold, what they add up to, True5's balance and the difference. The mirror "
                "holds some months only and True5 never recorded opening balances, so the difference is said, "
                "not hidden.")),
            (items, _("Last sale price"), _(
                "What a customer last paid a unit of the item in the branch, after discounts and with VAT, with the "
                "moment and the receipt: the newest sale line in the mirror, or True5's own last price of the store "
                "item when the mirror holds no sale of it there.")),
            (items, _("Average sale price in the period"), _(
                "Net sales ÷ the quantity sold in the period: a figure of the period, not the price of a sale.")),
            (items, _("Excluded items"), _(
                "Bags, delivery fees, services: the items the administrator lists under Settings, Excluded Items. "
                "They are left out of the items most asked for, the basket and the lines an invoice, never out of "
                "the sales or any money figure.")),
            (sales, _("Biggest invoices"), _(
                "The till keeps no customer, so a branch's biggest invoices are the closest to its biggest buyers; "
                "an invoice later returned is left out. The Loyalty page lists them and finds a receipt by its "
                "branch, day, number and amount.")),
            (items, _("Units"), _(
                "Kilos, pieces, boxes and cartons each in a column of their own, added up within it only: two "
                "cartons and five pieces are not seven. True5 has no factor from a carton to its pieces.")),
            (items, _("Main unit and level"), _(
                "A department's main unit is the one that brought most of its sales; its level is a day of that "
                "unit over the period, and its growth on the same branches.")),
            (items, _("Lift of an offer"), _(
                "A day on offer against a day of the %(days)s days before the offer began, in the item's own unit. "
                "An offer that sold no more is worth a second look.", days=OFFER_BEFORE)),
            (items, _("Branch scorecard"), _(
                "Each branch's figure against the chain's own, green or red only past a margin, so a branch a "
                "hair off the chain is not painted; the owner's branch table counts each row's red figures, "
                "and the printed scorecard puts the branch with the most red first.")),
            (sales, _("Gap against a competitor"), _(
                "Our price today less the competitor's newest price, in pounds and as a share of theirs: +10% means "
                "we are 10% dearer. A branch with a price of its own is compared at that price. Only items linked to "
                "the competitor's product count: by barcode at once, by name once the administrator approved it.")),
            (sales, _("Stale competitor price"), _(
                "A competitor price seen more than %(days)s days before the newest day of the backup: shown with its "
                "date, never compared.", days=STALE_DAYS)),
            (_("Receipts"), _("Owed to suppliers"), self._owed_hint()),
            (_("True5"), _("Not linked"), _(
                "A True5 store not linked to a branch is still counted in every total, under its True5 name; "
                "Settings > True5 Stores links it.")),
        ]
        return {'kpis': [], 'sections': [_table('glossary', _("What every figure means"), [
            _column('area', _("Area"), 'badge'), _column('term', _("Figure"), 'wrap'),
            _column('meaning', _("How it is worked out"), 'wrap'),
        ], [{'area': a, 'term': t, 'meaning': m} for a, t, m in terms])]}

    # ------------------------------------------------------------------ branch scorecard

    def _page_scorecard(self, cur, p, stores, names, owner=None):
        """One row a branch with every figure the general manager runs it by, each coloured against
        the chain's own past the SCORE_* margins, and the branches with the most red first: the
        branch that needs a visit tops the list, whatever its size. The chain's row is on top to
        read them against."""
        _ = self.env._
        owner = owner or self._page_owner(cur, p, stores, names)
        rows = [dict(r) for r in _rows_of(owner, 'branches')]
        cur.execute(f"""
            SELECT sto_id, count(*) FILTER (WHERE balance < 0),
                   coalesce(sum({STOCK_VALUE}), 0)
            FROM {self._netted_stock(cur)} stock_item {STOCK_VAT} WHERE TRUE {self._where_store(stores)} GROUP BY 1""",  # nosec B608 # SQL constants only; values are %(name)s params
                    {'stores': stores})
        shelf = {sto: (negative, value) for sto, negative, value in cur.fetchall()}
        cost_a_day = self._cost_a_day(cur, p, stores)
        chain = {
            'growth': _kpi_of(owner, 'lfl')['value'], 'ticket': _kpi_of(owner, 'ticket')['value'],
            'returns_pct': _kpi_of(owner, 'returns')['value'], 'discount_pct': _kpi_of(owner, 'discount_rate')['value'],
            'margin_pct': _kpi_of(owner, 'margin')['value'],
        }
        selling = [r for r in rows if r['sto_id'] in shelf] or rows
        chain['negative'] = sum(shelf.get(r['sto_id'], (0, 0))[0] for r in selling) / len(selling) if selling else None
        stock_value = sum(v for _n, v in shelf.values())
        chain['cover'] = round(stock_value / sum(cost_a_day.values())) if sum(cost_a_day.values()) else None
        higher_is_better = {'growth', 'ticket', 'margin_pct'}

        def tone(key, value):
            base = chain.get(key)
            if value is None or base is None:
                return None
            if key == 'ticket':
                gap = (value / base - 1) * 100 if base else 0
                margin = SCORE_TICKET
            elif key == 'negative':
                return 'bad' if value > base * SCORE_NEGATIVES and value > 0 else None
            elif key == 'cover':
                return 'bad' if value > SCORE_COVER else None
            else:
                gap, margin = value - base, SCORE_POINTS[key]
            if key not in higher_is_better:
                gap = -gap
            return 'good' if gap > margin else 'bad' if gap < -margin else None

        for row in rows:
            negative, value = shelf.get(row['sto_id'], (0, 0))
            row['negative'] = negative
            row['cover'] = round(value / cost_a_day[row['sto_id']]) if cost_a_day.get(row['sto_id']) else None
            row['tones'] = {key: t for key in (*SCORE_POINTS, 'ticket', 'negative', 'cover')
                            if (t := tone(key, row.get(key)))}
            row['flags'] = sum(1 for t in row['tones'].values() if t == 'bad')
            # The items below zero open the branch's negative balances; the days of stock and the count
            # of red are worked out, and the rest open the branch's days as on the owner's page.
            row['drills'] = {'negative': _drill('stock_items', filter='negative', stores=[row['sto_id']],
                                                start=p['start'], end=p['end']),
                             'cover': None, 'flags': None, 'growth': None}
        rows.sort(key=lambda r: (-r['flags'], -(r['net'] or 0)))
        top = {'name': _("The chain"), 'total_row': True, 'net': _kpi_of(owner, 'net')['value'],
               'invoices': _kpi_of(owner, 'invoices')['value'], 'negative': round(chain['negative'] or 0, 1),
               'cover': chain['cover'], **{k: v for k, v in chain.items() if k not in ('negative', 'cover')}}
        flagged = [r for r in rows if r['flags'] >= 2]
        return {'kpis': [
            {**_kpi('flagged', _("Branches to look at"), len(flagged), kind='int', tone='bad' if flagged else 'good',
                    sub=", ".join(r['name'] for r in flagged[:4]) or _("none has two red figures"),
                    hint=_("Branches with two red figures or more: each figure is set against the chain's own "
                           "and coloured only past a margin, so a branch a hair off the chain is not painted.")),
             'band': self._review_band()},
            *(k for k in owner['kpis'] if k['key'] in ('net', 'lfl', 'discount_rate', 'margin')),
        ], 'sections': [_table('scorecard', _("Branch scorecard"), [
            _column('name', _("Branch"), 'text'), _column('flags', _("Red figures"), 'int'),
            _column('net', _("Net sales"), 'amount'), _column('growth', self._compared(p)['vs'], 'delta'),
            _column('invoices', _("Invoices"), 'int'), _column('ticket', _("Average invoice"), 'money'),
            _column('returns_pct', _("Returns"), 'pct'), _column('discount_pct', _("Discount"), 'pct'),
            _column('margin_pct', _("Margin"), 'pct'), _column('negative', _("Items below zero"), 'int'),
            _column('cover', _("Days of stock"), 'int'),
        ], [top, *rows], sub=_(
            "each figure against the chain's: green better, red worse, past %(points)s points of growth, "
            "%(ticket)s%% of the average invoice, %(returns)s point of returns or discount, %(margin)s points of "
            "margin, %(negatives)s times the average branch's items below zero, or %(cover)s days of stock",
            points=SCORE_POINTS['growth'], ticket=SCORE_TICKET, returns=SCORE_POINTS['returns_pct'],
            margin=SCORE_POINTS['margin_pct'], negatives=SCORE_NEGATIVES, cover=SCORE_COVER))]}

    # ------------------------------------------------------------------ what True5 should look at

    def _review_band(self):
        return self.env._("To review in True5")

    def _page_review(self, cur, p, stores, names):
        """The owner's row of what to look at in True5, counts only: the items
        selling with a balance not typed in yet (receipts and transfers to enter, never money), the
        items sold for less than the cost True5 holds, and the items sold without a cost. Each opens
        the page that lists them."""
        _ = self.env._
        cur.execute(f"SELECT count(*) FROM {self._netted_stock(cur)} stock_item WHERE balance < 0 "
                    f"{self._where_store(stores)}", {'stores': stores})  # nosec B608 # SQL constants only; values are %(name)s params
        unrecorded = cur.fetchone()[0]
        cur.execute(f"""
            SELECT count(DISTINCT l.item_id) FILTER (WHERE {COST} > l.price AND l.price > 0),
                   count(DISTINCT l.item_id) FILTER (WHERE coalesce(l.cost, 0) <= 0)
            FROM invoice_line l {vat_join('l')}
            WHERE l.business_day BETWEEN %(start)s AND %(end)s AND l.doc_type = {SALE}
                  {self._where_store(stores, 'l.sto_id')}""", {'start': p['start'], 'end': p['end'], 'stores': stores})  # nosec B608 # SQL constants only; values are %(name)s params
        under, no_cost = cur.fetchone()
        band = self._review_band()
        return {'kpis': [
            {**_kpi('unrecorded', _("Selling with a balance not typed in"), unrecorded, kind='int', page='negatives',
                    sub=_("items × branch: receipts or transfers to enter, not money")), 'band': band},
            {**_kpi('under_cost', _("Price under the cost"), under, kind='int', page='odd',
                    sub=_("items whose cost in True5 is above their price")), 'band': band},
            {**_kpi('no_cost', _("Sold without a cost"), no_cost, kind='int', page='odd',
                    sub=_("items to give a cost in True5")), 'band': band},
        ], 'sections': []}

    def _merge_owner(self, built):
        """The owner's page: the cockpit's cards and the scorecard's count of branches to look at,
        the eight things that matter, one branch table, the days, and where the change came from.

        The branch table is the cockpit's, ranked by sales, with the scorecard's items below zero
        and days of stock beside it. Each cell is coloured once: against the chain past the
        scorecard's margins, except the returns, which the cockpit reads against the branch's own
        normal, and the sales of a day far under the branch's normal. "Red figures" counts the red
        cells of the row as shown. The scorecard itself, most red first with the chain's own row,
        is still what its printed report prints (retail_reports, part 'scorecard')."""
        _ = self.env._
        page = self._merged(built)
        sections = {s['key']: s for s in page['sections']}
        scorecard = built.get('scorecard', ({'sections': []},))[0]
        scores = {r.get('sto_id'): r for r in _rows_of(scorecard, 'scorecard')}
        branches = sections.get('branches')
        if branches and scores:
            rows = []
            for rank, row in enumerate(branches['rows'], 1):
                score = scores.get(row['sto_id'], {})
                tones = {**{k: t for k, t in score.get('tones', {}).items() if k != 'returns_pct'},
                         **row.get('tones', {})}
                rows.append({**row, 'rank': rank, 'negative': score.get('negative'), 'cover': score.get('cover'),
                             'flags': sum(1 for t in tones.values() if t == 'bad'), 'tones': tones,
                             'drills': {**row.get('drills', {}), 'rank': None, 'flags': None, 'cover': None,
                                        'negative': score.get('drills', {}).get('negative')}})
            chain = scores.get(None, {})
            sections['branches'] = {**branches, 'rows': rows, 'columns': [
                _column('rank', _("Rank"), 'int'), branches['columns'][0], _column('flags', _("Red figures"), 'int'),
                *branches['columns'][1:],
                _column('negative', _("Items below zero"), 'int'), _column('cover', _("Days of stock"), 'int'),
            ], 'sub': _(
                "ranked by sales; green or red against the chain past the scorecard's margins, the returns "
                "against the branch's own normal; the chain: %(negative)s items below zero a branch, "
                "%(cover)s days of stock", negative=chain.get('negative', '—'),
                cover=chain.get('cover') if chain.get('cover') is not None else '—')}
        page['sections'] = [{**sections[key], 'span': 12} for key in ('top', 'branches', 'daily', 'growth')
                            if key in sections]
        return page

    def _advise_owner(self, data):
        _ = self.env._
        notes = []
        vs = data.get('vs_compared') or _("vs the days compared")
        net, lfl, inv = _kpi_of(data, 'net'), _kpi_of(data, 'lfl'), _kpi_of(data, 'invoices')
        ticket, returns = _kpi_of(data, 'ticket'), _kpi_of(data, 'returns')
        if data.get('partial'):
            notes.append(_note('info', _("Sales"),
                               _("The last day is not over: its shifts are still open, so its sales are not "
                                 "compared with the days before."), drill=net['drill']))
        else:
            ranked = [r for r in _rows_of(data, 'branches') if r.get('growth') is not None]
            if net['value'] and net['delta'] is not None:
                # What the same branches gained or lost in pounds: the chain's change counts the new
                # branches the note tells the owner to look past, and the branch rows leave out a
                # comparable branch that sold nothing this time, whose whole loss is in the figure.
                same = (data.get('facts') or {}).get('lfl_change') or 0
                notes.append(_note(
                    'good' if (lfl['value'] or 0) >= 0 else 'bad', _("Sales"),
                    _("Sales are %(net)s EGP, %(growth)s %(vs)s; the same branches alone %(lfl)s.",
                      net=_fmt_money(net['value']), growth=_fmt_pct(net['delta'], True), vs=vs,
                      lfl=_fmt_pct(lfl['value'], True)),
                    same, drill=net['drill']))
            if inv['delta'] is not None and ticket['delta'] is not None and inv['delta'] < 0 < ticket['delta']:
                notes.append(_note(
                    'warn', _("Customers"),
                    _("Fewer invoices (%(inv)s) but each one bigger (%(ticket)s): fewer customers spending more.",
                      inv=_fmt_pct(inv['delta'], True), ticket=_fmt_pct(ticket['delta'], True)),
                    abs(inv['delta']) / 100 * (inv['value'] or 0) * (ticket['value'] or 0), drill=inv['drill']))
            if ranked:
                worst = min(ranked, key=lambda r: r['growth'])
                if worst['growth'] <= WARN_BRANCH:
                    notes.append(_note('bad', _("Sales"), _("%(branch)s is %(growth)s %(vs)s.", vs=vs,
                                                            branch=worst['name'],
                                                            growth=_fmt_pct(worst['growth'], True)),
                                       (worst['net'] or 0) * abs(worst['growth']) / 100, drill=worst['drill']))
                best = max(ranked, key=lambda r: r['growth'])
                if best['growth'] >= GOOD_BRANCH:
                    notes.append(_note('good', _("Sales"), _("%(branch)s is %(growth)s %(vs)s.", vs=vs,
                                                             branch=best['name'],
                                                             growth=_fmt_pct(best['growth'], True)),
                                       (best['net'] or 0) * best['growth'] / 100, drill=best['drill']))
        notes += [_note('bad', _("Sales"), _(
            "%(branch)s sold %(net)s EGP, %(share)s of its normal %(normal)s EGP for this day of the week.",
            branch=r['name'], net=_fmt_money(r['net']), share=_fmt_pct(r['net_share']),
            normal=_fmt_money(r['net_normal'])), r['net_normal'] - r['net'], drill=r['drill'])
            for r in _rows_of(data, 'branches') if r.get('dropped')]
        if (returns['value'] or 0) >= RETURNS_HIGH:
            notes.append(_note('warn', _("Control"), _("Returns are %(share)s of sales.",
                                                       share=_fmt_pct(returns['value'])),
                               drill=returns['drill']))
        return notes

    # ------------------------------------------------------------------ the advisor

    def _page_advisor(self, cur, p, stores, names):
        _ = self.env._
        notes = self._advice(cur, p, stores, names)
        return {'kpis': [
            _kpi('bad', _("To act on"), sum(1 for n in notes if n['tone'] == 'bad'), kind='int', tone='bad'),
            _kpi('warn', _("To watch"), sum(1 for n in notes if n['tone'] == 'warn'), kind='int', tone='warn'),
            _kpi('good', _("Going well"), sum(1 for n in notes if n['tone'] == 'good'), kind='int', tone='good'),
        ], 'sections': [{**_notes('advice', _("Zaki, the smart advisor"), notes,
                                  sub=_("fixed rules over the figures of the other pages; click a note to see them")),
                         # Three columns on the screen: what to act on now, what is going well to build
                         # on, and the rest to know.
                         'lanes': [{'key': 'urgent', 'label': _("Urgent"), 'tones': ['bad']},
                                   {'key': 'chance', 'label': _("Opportunity"), 'tones': ['good']},
                                   {'key': 'know', 'label': _("For your information"), 'tones': ['warn', 'info']}]}]}
