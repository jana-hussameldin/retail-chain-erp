"""The drawings on the pages.

A page's drawings are `_charts_<page>(cur, p, stores, names, data)`, called by core/compose.py once
the page is put together, for the screen only: the printed reports and the advisor's sweep read the
parts alone and never pay for them. Most drawings are the page's own rows seen another way (the
departments as tiles, the branches as cards); the few that need more read the same tables the page
does. Every figure opens the rows it adds up to, as a cell would, and tests/test_acceptance.py takes
them apart like the rest (`_chart` in core/sections.py says what a row carries).
"""
from datetime import timedelta

from odoo import models

from ..core.sections import _chart, _column, _drill, _fmt_money, _fmt_pct, _num, _share, _table
from ..core.sql import (CASH_SHORT, RECEIVED_DAYS, RETURN, RUNS_OUT_WITHIN, SALE, SHIFT_OPEN, STOCK_OUT, STOCK_VALUE,
                        STOCK_VAT)
from .control import RETURNS_ALERT
from .sales import DAY_STARTS_AT

# Today's hours against the same weekday of this many weeks before.
PULSE_WEEKS = 4
# The rings of «runs out soon», and the cards of.
RINGS = 12
ASLEEP = 9
# A branch that sold the item in this many complete days is where it can go.
SELLS_IN = 30
# The accounts shows.
EYE = 8
# The share of sales the few items carry (the 80/20 split).
PARETO = 80.0
# The B items carry the sales from PARETO to this percent; the C items the rest.
ABC_B = 95.0
ABC_SHELF_ROWS = 15
# The items a shopper knows the price of: of the items compared with a competitor, the ones on the
# most sale invoices in the period.
KVI_ITEMS = 150
# The cashiers' risk: the accounts shown, and the score from which one is amber and red. 50 is the
# chain's own rate on each count, 100 twice it or more.
RISK_ROWS = 8
# A branch this many points of its target behind how much of the month is gone is amber, further red.
TARGET_SLACK = 10
RISK_WARN, RISK_BAD = 50, 75


def _pace_tone(pace):
    """How a figure against its normal reads: green from 90%, amber from 70%, red under."""
    if pace is None:
        return None
    return 'good' if pace >= 90 else 'warn' if pace >= 70 else 'bad'


def _business_order(hour):
    """A shift past midnight sells at 00:00-03:00 of the same sales day: the day runs from the
    morning round to the small hours, as the hours page lists it."""
    return (hour - DAY_STARTS_AT) % 24


def _section(data, key):
    return next((s for s in data['sections'] if s['key'] == key), None)


def _insert(data, section, before=None, after=None):
    """`section` placed before or after the section `before`/`after`, else at the end."""
    keys = [s['key'] for s in data['sections']]
    if before in keys:
        data['sections'].insert(keys.index(before), section)
    elif after in keys:
        data['sections'].insert(keys.index(after) + 1, section)
    else:
        data['sections'].append(section)


class RetailSmartSalesCharts(models.AbstractModel):
    _inherit = 'retail.smart.sales'

    # ------------------------------------------------------------------ the owner's page

    def _charts_owner(self, cur, p, stores, names, data):
        pulse, race = self._pulse(cur, p, stores, names)
        _insert(data, pulse, after='top')
        _insert(data, race, after='pulse')
        league = self._league(cur, p, stores, data)
        if league:
            _insert(data, league, before='branches')
        _insert(data, self._targets(cur, p, stores, names), before='league' if league else 'branches')
        payments = self._payments(cur, p, stores)
        if payments:
            _insert(data, payments, after='targets')
        return data

    def _targets(self, cur, p, stores, names):
        """Each branch's net sales this month against its target (owner's design, «التارجت
        والدوري»), the month of the period's last day: how much of it is reached, against how much
        of the month is gone -- green on pace, amber within TARGET_SLACK points of it, red under.
        The targets are the administrator's (settings/target.py); none set says where to set them."""
        _ = self.env._
        month = p['last'].replace(day=1)
        targets = self.env['retail.sales.target']._of_month(month)
        if stores is not None:
            targets = {sto: amount for sto, amount in targets.items() if sto in stores}
        days = (month.replace(day=28) + timedelta(days=4)).replace(day=1) - month
        gone = _share((p['last'] - month).days + 1, days.days)
        rows = []
        if targets:
            cur.execute("""
                SELECT sto_id, sum(net_sales) FROM sales_day_store
                WHERE business_day BETWEEN %(a)s AND %(b)s AND sto_id = ANY(%(stores)s) GROUP BY 1""",
                        {'a': month, 'b': p['last'], 'stores': list(targets)})
            sold = {sto: float(value or 0) for sto, value in cur.fetchall()}
            for sto, amount in targets.items():
                reached = _share(sold.get(sto, 0), amount)
                rows.append({
                    'label': names.get(sto, str(sto)), 'value': reached, 'not_sum': True, 'bar': min(100.0, reached),
                    'tone': 'good' if reached >= gone else 'warn' if reached >= gone - TARGET_SLACK else 'bad',
                    'note': _("%(sold)s of %(target)s EGP", sold=_fmt_money(sold.get(sto, 0)),
                              target=_fmt_money(amount)),
                    'drill': _drill('branch_days', sto_id=sto, start=month, end=p['last']),
                })
            rows.sort(key=lambda r: (-r['value'], r['label']))
            for n, row in enumerate(rows, 1):
                row['rank'] = n
        chart = _chart('targets', 'hbars', _("The month's target, branch by branch"), rows, value_kind='pct', span=12,
                       sub=_("net sales from %(start)s to %(end)s against each branch's target; %(gone)s of the month "
                             "is gone", start=month, end=p['last'], gone=_fmt_pct(gone)),
                       empty=_("No target set for this month: the administrator sets them in Smart Sales > Settings > "
                               "Monthly Targets."))
        chart['paced'] = True
        chart['scale'] = _("green: on pace · amber: up to %(slack)s points behind · red: further behind",
                           slack=TARGET_SLACK)
        return chart

    def _payments(self, cur, p, stores):
        """How the period was paid (owner's design, «طرق الدفع»): cash, card and any other way (a
        wallet, InstaPay, on account), as True5 recorded them, and what the card and the other ways
        cost at the administrator's rates (settings/payment_fee.py), each day at its own rate."""
        _ = self.env._
        cur.execute(f"""
            SELECT business_day, sum(cash_value), sum(card_value), sum(other_value) FROM sales_day_store
            WHERE business_day BETWEEN %(start)s AND %(end)s {self._where_store(stores)} GROUP BY 1""",  # nosec B608 # SQL constants only; values are %(name)s params
                    {'start': p['start'], 'end': p['end'], 'stores': stores})
        days = [(day, float(cash or 0), float(card or 0), float(other or 0)) for day, cash, card, other in cur.fetchall()]
        cash, card, other = (sum(d[k] for d in days) for k in (1, 2, 3))
        paid = max(cash, 0) + card + other
        if not paid:
            return None
        Fee = self.env['retail.sales.payment.fee']
        spans = Fee._spans()
        fees = {method: sum(value * (Fee._rate_on(spans, method, day) or 0) / 100
                            for day, value in ((d[0], d[2] if method == 'card' else d[3]) for d in days))
                for method in ('card', 'other')}
        period = {'start': p['start'], 'end': p['end'], 'stores': stores}
        # A sale on account to a company carries no fee, and it is in other_value with the wallets.
        # The mirror keeps True5's payment type on every payment line (payment.pay_type), but only 0
        # cash and 1 card are known: which type, if any, is on account is not, and the till keeps no
        # customer. Until it is, the part and its fee say plainly that both are in them, and the
        # branches it opens name the column the same way.
        rows = [{'key': key, 'part': n, 'label': label, 'value': _num(value, 0), 'share': _share(value, paid),
                 'drill': _drill('branches', **period)}
                for n, (key, label, value) in enumerate((('cash', _("Cash"), max(cash, 0)), ('card', _("Card"), card),
                                                         ('other', _("Wallets and on account"), other)))
                if value > 0]
        if spans:
            foot = _("The card and the other ways cost %(value)s EGP in the period: card %(card)s, wallets and on "
                     "account together %(other)s, fee on all, at the rates set in Smart Sales > Settings > Payment "
                     "Fees. Smart Sales cannot tell a sale on account, which carries no fee, from a wallet yet: this is "
                     "the most they cost.",
                     value=_fmt_money(fees['card'] + fees['other']), card=_fmt_money(fees['card']),
                     other=_fmt_money(fees['other']))
        else:
            foot = _("What the card and the wallets cost shows once their fees are set in Smart Sales > Settings > "
                     "Payment Fees.")
        return _chart('payments', 'split', _("How it was paid"), rows, span=12, foot=foot,
                      sub=_("cash, card and any other way (a wallet, InstaPay, on account), as True5 recorded them"))

    def _pulse(self, cur, p, stores, names):
        """The newest day in the backup hour by hour against the average of the same weekday over
        the PULSE_WEEKS weeks before it, and the branches racing on it. On a day still being sold
        the hours not reached yet are left empty, not drawn as nothing sold. The average counts the
        weeks that sold (a branch that opened since is not divided by weeks it was shut)."""
        _ = self.env._
        day = p['last']
        weeks = [day - timedelta(days=7 * k) for k in range(1, PULSE_WEEKS + 1)]
        cur.execute(f"""
            SELECT business_day, sto_id, hour, sum(sales_value - return_value) FROM sales_day_hour
            WHERE business_day = ANY(%(days)s) {self._where_store(stores)}
            GROUP BY 1, 2, 3""", {'days': [day, *weeks], 'stores': stores})  # nosec B608 # SQL constants only; values are %(name)s params
        now, before, sold_weeks = {}, {}, {}
        for d, sto, hour, value in cur.fetchall():
            if d == day:
                now.setdefault(hour, {})[sto] = float(value or 0)
            else:
                before.setdefault(hour, {}).setdefault(sto, {})[d] = float(value or 0)
                sold_weeks.setdefault(sto, set()).add(d)
        chain_weeks = len(set().union(*sold_weeks.values())) if sold_weeks else 0
        hours = sorted(set(now) | set(before), key=_business_order)
        partial = day > p['complete']
        # How far a day still being sold has got is its last sale: the latest hour holding a sale was
        # a branch's sale at five in the morning, and the hours between read as nothing sold.
        cur.execute(f"SELECT max(sold_at) FROM invoice WHERE business_day = %(day)s {self._where_store(stores)}",  # nosec B608 # SQL constants only; values are %(name)s params
                    {'day': day, 'stores': stores})
        last_sale = cur.fetchone()[0]
        reached = _business_order(last_sale.hour) if partial and last_sale else \
            max((_business_order(h) for h in now), default=-1)

        def normal(hour, sto=None):
            per = before.get(hour, {})
            if sto is not None:
                weeks_sold = len(sold_weeks.get(sto, ()))
                return sum(per.get(sto, {}).values()) / weeks_sold if weeks_sold else 0.0
            return sum(sum(v.values()) for v in per.values()) / chain_weeks if chain_weeks else None

        rows = []
        for hour in hours:
            ahead = partial and _business_order(hour) > reached
            value = None if ahead else sum(now.get(hour, {}).values())
            rows.append({
                'label': self._egyptian_hour(hour, short=True), 'value': _num(value, 0), 'normal': _num(normal(hour), 0),
                'now': partial and _business_order(hour) == reached,
                'drill': None if ahead else _drill('invoices', start=day, end=day, stores=stores, hour=hour),
            })
        so_far = sum(sum(v.values()) for v in now.values())
        by_then = [h for h in hours if _business_order(h) <= reached]
        normal_then = sum(normal(h) or 0 for h in by_then) if chain_weeks else None
        last_hour = (last_sale.hour if partial and last_sale else max(now, key=_business_order)) if now else None
        if last_hour is None:
            sub = _("%(day)s: nothing sold yet", day=day)
        elif normal_then:
            sub = _("%(day)s up to %(hour)s: %(now)s EGP, %(pace)s of the normal %(normal)s EGP by the same hour "
                    "(the same weekday, the %(weeks)s weeks before)", day=day, hour=self._egyptian_hour(last_hour),
                    now=_fmt_money(so_far), pace=_fmt_pct(_share(so_far, normal_then)), normal=_fmt_money(normal_then),
                    weeks=PULSE_WEEKS)
        else:
            sub = _("%(day)s up to %(hour)s: %(now)s EGP; no same weekday before it to set it against",
                    day=day, hour=self._egyptian_hour(last_hour), now=_fmt_money(so_far))
        pace = _share(so_far, normal_then) if normal_then else None
        # Two halves of one size, each its own figure in the corner.
        pulse = _chart('pulse', 'curve', _("Today's sales, hour by hour"), rows, sub=sub, span=6,
                       legend=[_("today"), _("a normal day: the same weekday, %(weeks)s weeks' average",
                                             weeks=PULSE_WEEKS)],
                       partial=partial)
        pulse['headline'] = {'value': _fmt_money(so_far), 'unit': _("EGP"),
                             'chip': _("%(pace)s of normal", pace=_fmt_pct(pace)) if pace is not None else None,
                             'tone': _pace_tone(pace)}

        totals = {}
        for per in now.values():
            for sto, value in per.items():
                totals[sto] = totals.get(sto, 0) + value
        race = []
        for rank, sto in enumerate(sorted(totals, key=lambda s: -totals[s]), 1):
            expected = sum(normal(h, sto) for h in by_then)
            branch_pace = _share(totals[sto], expected) if expected else None
            race.append({
                'label': names.get(sto, str(sto)), 'value': _num(totals[sto], 0), 'rank': rank,
                'note': _("%(pace)s of its normal by now", pace=_fmt_pct(branch_pace))
                if branch_pace is not None else _("no same weekday before"),
                # The bar is how far the branch is to its own normal, coloured by it: green from 90%,
                # amber from 70%, red under.
                'bar': min(100.0, branch_pace or 0.0), 'tone': _pace_tone(branch_pace),
                'drill': _drill('invoices', start=day, end=day, stores=[sto]),
            })
        race_chart = _chart('race', 'hbars', _("The branches today"), race, span=6,
                            sub=_("each branch's sales so far, and how far it is to its own normal by the same hour"))
        race_chart['paced'] = True
        race_chart['scale'] = _("green: 90% or more · amber: 70 to 90% · red: under 70%")
        on_pace = sum(1 for r in race if r['tone'] == 'good')
        race_chart['headline'] = {'value': str(len(race)), 'unit': _("branches"),
                                  'chip': _("%(count)s at 90%% or more", count=on_pace) if race else None,
                                  'tone': 'good' if on_pace else 'warn'}
        return pulse, race_chart

    def _league(self, cur, p, stores, data):
        """The branch table's branches as cards: rank, sales and growth, and a line of their last 30
        days (to the period's last day) that opens those days."""
        _ = self.env._
        branches = _section(data, 'branches')
        if not branches or not branches['rows']:
            return None
        end = p['end']
        start = end - timedelta(days=29)
        cur.execute(f"""
            SELECT sto_id, business_day, sum(net_sales) FROM sales_day_store
            WHERE business_day BETWEEN %(a)s AND %(b)s {self._where_store(stores)} GROUP BY 1, 2""",  # nosec B608 # SQL constants only; values are %(name)s params
                    {'a': start, 'b': end, 'stores': stores})
        days = {}
        for sto, d, value in cur.fetchall():
            days.setdefault(sto, {})[d] = float(value or 0)
        # A branch's stagnant stock as a count of items: the card opens them, each with its value
        # and its twin that sells.
        snap = self._stock_day(cur) or p['last']
        cur.execute(f"""
            SELECT sto_id, count(*) FROM {self._netted_stock(cur, received_days=RECEIVED_DAYS)} stock_item
            WHERE balance > 0 AND ({self._stagnant_case()}) IS NOT NULL {self._where_store(stores)} GROUP BY 1""",  # nosec B608 # SQL constants only; values are %(name)s params
                    {'snap': snap, 'stores': stores})
        stagnant = dict(cur.fetchall())
        period = {'start': p['start'], 'end': p['end']}
        cards = []
        for rank, row in enumerate(branches['rows'], 1):
            sto = row['sto_id']
            growth = row.get('growth')
            cards.append({
                'label': row['name'], 'rank': row.get('rank') or rank, 'value': row['net'],
                'growth': growth, 'badge': (row.get('badges') or {}).get('growth'),
                # Coloured by where it stands against its own days compared, as the day's branches are.
                'tone': _pace_tone(100 + growth) if growth is not None else (row.get('tones') or {}).get('net'),
                'margin': row.get('margin_pct'), 'stagnant': stagnant.get(sto, 0),
                'stagnant_drill': _drill('stock_items', filter='stagnant', bucket='all', snap=snap, stores=[sto],
                                         **period),
                'drill': row['drill'],
                'series': [_num(days.get(sto, {}).get(start + timedelta(days=i), 0)) for i in range(30)],
                'series_drill': _drill('branch_days', sto_id=sto, start=start, end=end),
            })
        return _chart('league', 'league', _("Every branch"), cards,
                      sub=_("ranked by sales in the period, coloured by where each stands against its days compared; "
                            "the line is its last 30 days to %(day)s", day=end),
                      labels={'margin': _("Margin"), 'stagnant': _("Stagnant items")})

    # ------------------------------------------------------------------ sales

    def _charts_departments(self, cur, p, stores, names, data):
        """The departments as tiles: the biggest first,
        sized by its sales and shaded by its margin. The heat table's own rows."""
        _ = self.env._
        matrix = _section(data, 'departments')
        if not matrix:
            return data
        tiles = [{'label': r['label'], 'value': r['total'], 'shade': r.get('margin_pct'), 'share': r.get('share'),
                  'drill': r['drill']} for r in matrix['rows'] if (r['total'] or 0) > 0]
        _insert(data, _chart('tiles', 'treemap', _("Departments as tiles"), tiles,
                             sub=_("the biggest seller first; the size is its net sales, the shade its recorded "
                                   "margin, darker for more"), shade_label=_("Margin")), before='departments')
        return data

    def _charts_hours(self, cur, p, stores, names, data):
        """The rush hour by hour: the invoices of each hour, the busiest and the quietest marked."""
        _ = self.env._
        matrix = _section(data, 'hours')
        if not matrix or not matrix['rows']:
            return data
        peak, quiet = self._kpi_hour(data, 'peak'), self._kpi_hour(data, 'quiet')
        rows = [{'label': self._egyptian_hour(r['hour'], short=True), 'now': r['total'], 'prev': 0, 'drill': r['drill'],
                 'mark': 'peak' if r['label'] == peak else 'quiet' if r['label'] == quiet else None}
                for r in matrix['rows']]
        _insert(data, _chart('rush', 'bars', _("The rush, hour by hour"), rows, value_kind='int',
                             legend=[_("invoices")],
                             sub=_("sale invoices each hour; the busiest in plum, the quietest outlined")),
                before='hours')
        return data

    @staticmethod
    def _kpi_hour(data, key):
        kpi = next((k for k in data['kpis'] if k['key'] == key), None)
        return kpi and kpi['value']

    def _charts_items(self, cur, p, stores, names, data):
        """The month's podium (the three best sellers by value) and how few items make most of the
        sales: the items that carry PARETO percent of them, against all the others."""
        _ = self.env._
        best = _section(data, 'by_value')
        if best and best['rows']:
            podium = [{'label': r['name'], 'rank': n, 'value': r['net'], 'note': r.get('dept'), 'drill': r['drill']}
                      for n, r in enumerate(best['rows'][:3], 1)]
            _insert(data, _chart('podium', 'hbars', _("The podium"), podium, span=6, podium=True,
                                 sub=_("the three best sellers by value in the period")), before='by_value')
        cur.execute(f"""
            SELECT item_id, sum(sales_value - return_value) FROM sales_day_item
            WHERE business_day BETWEEN %(start)s AND %(end)s {self._where_store(stores)}
            GROUP BY 1 HAVING sum(sales_value - return_value) > 0 ORDER BY 2 DESC, 1""",  # nosec B608 # SQL constants only; values are %(name)s params
                    {'start': p['start'], 'end': p['end'], 'stores': stores})
        found = [(item, float(value)) for item, value in cur.fetchall()]
        whole = sum(v for _i, v in found)
        if not whole:
            return data
        # The A, B and C items: the best sellers that make PARETO percent of the sales, the next ones
        # to ABC_B percent, and all the rest.
        classes, carried, start = [], 0.0, 0
        for limit in (PARETO, ABC_B, None):
            end = start
            while end < len(found) and (limit is None or carried < whole * limit / 100):
                carried += found[end][1]
                end += 1
            classes.append(found[start:end])
            start = end
        period = {'start': p['start'], 'end': p['end'], 'stores': stores}
        labels = {0: _("A · the %(count)s items that make %(share)s"), 1: _("B · the next %(count)s"),
                  2: _("C · the other %(count)s")}
        parts = []
        for n, members in enumerate(classes):
            if not members:
                continue
            value = sum(v for _i, v in members)
            parts.append({
                'part': n, 'label': labels[n] % {'count': f'{len(members):,}', 'share': _fmt_pct(PARETO)},
                'value': _num(value, 0), 'share': _share(value, whole), 'count_share': _share(len(members), len(found)),
                'drill': _drill('dept_items', item_ids=[i for i, _v in members],
                                title=labels[n] % {'count': f'{len(members):,}', 'share': _fmt_pct(PARETO)}, **period)})
        few, rest = classes[0], classes[2]
        _insert(data, _chart('pareto', 'split', _("A, B and C: who carries the sales"), parts, span=6,
                             sub=_("%(few)s of the %(all)s items that sold (%(count_share)s) carry %(share)s of the net "
                                   "sales; %(c)s C items sell the last %(rest)s between them",
                                   few=f'{len(few):,}', all=f'{len(found):,}',
                                   count_share=_fmt_pct(_share(len(few), len(found))),
                                   share=_fmt_pct(_share(sum(v for _i, v in few), whole)), c=f'{len(rest):,}',
                                   rest=_fmt_pct(_share(sum(v for _i, v in rest), whole)))),
                after='podium')
        if rest:
            _insert(data, self._abc_shelf(cur, p, stores, [i for i, _v in rest], {i: v for i, v in found}, whole),
                    after='pareto')
        return data

    def _abc_shelf(self, cur, p, stores, c_items, sales, whole):
        """The C items holding the most stock (owner's design,: what sold
        least, at its cost on the shelves now, the first candidates to be dropped or not reordered."""
        _ = self.env._
        cur.execute(f"""
            SELECT item_id, sum({STOCK_VALUE}), max(last_sale_at) FROM {self._netted_stock(cur)} stock_item {STOCK_VAT}
            WHERE item_id = ANY(%(ids)s) AND balance > 0 {self._where_store(stores)}
            GROUP BY 1 HAVING sum({STOCK_VALUE}) > 0 ORDER BY 2 DESC, 1 LIMIT %(top)s""",  # nosec B608 # SQL constants only; values are %(name)s params
                    {'ids': c_items, 'stores': stores, 'top': ABC_SHELF_ROWS})
        found = cur.fetchall()
        info = self._items_info(cur, [r[0] for r in found])
        rows = [{
            'name': info.get(item, {}).get('name'), 'item_code': info.get(item, {}).get('code'),
            'dept': info.get(item, {}).get('dept'), 'net': _num(sales.get(item), 0),
            'share': _share(sales.get(item, 0), whole), 'stock_value': _num(value, 0),
            'last_sale': last.date().isoformat() if last else None,
            'drills': {'stock_value': _drill('stock_items', filter='in_stock', item_ids=[item], stores=stores,
                                             start=p['start'], end=p['end']), 'share': None, 'last_sale': None},
            'drill': self._item_drill(p, stores, item),
        } for item, value, last in found]
        return _table('abc_shelf', _("C items holding shelf space"), [
            _column('name', _("Item"), 'text'), _column('dept', _("Department"), 'text'),
            _column('net', _("Net sales"), 'amount'), _column('share', _("Of the sales"), 'pct'),
            _column('stock_value', _("Stock at cost"), 'amount'), _column('last_sale', _("Last sale"), 'date'),
        ], rows, span=6, sub=_("of the %(count)s C items, the ones with the most stock at cost: the first candidates "
                               "not to reorder", count=f'{len(c_items):,}'),
            empty=_("No C item holds stock."))

    # ------------------------------------------------------------------ the market

    def _charts_market(self, cur, p, stores, names, data):
        """The price index on the items shoppers know the price of (owner's design, «مؤشر الأصناف
        الحساسة»): for each competitor, what the KVI_ITEMS items bought most often, of those compared
        with it at the chain's price, cost there against here, ours 100. 103 is 3% dearer than us,
        94 cheaper. The page's own comparison rows, each index opening the prices it is made of."""
        _ = self.env._
        prices = _section(data, 'prices')
        current = [r for r in (prices['rows'] if prices else []) if r['gap'] is not None]
        if not current:
            return data
        cur.execute(f"""
            SELECT item_id FROM invoice_line
            WHERE business_day BETWEEN %(start)s AND %(end)s AND doc_type = {SALE} AND item_id = ANY(%(ids)s)
                  {self._where_store(stores)}
            GROUP BY 1 ORDER BY count(DISTINCT (month, sth_id)) DESC, 1 LIMIT {KVI_ITEMS}""",  # nosec B608 # SQL constants only; values are %(name)s params
                    {'start': p['start'], 'end': p['end'], 'ids': sorted({r['item_id'] for r in current}),
                     'stores': stores})
        known = {item for item, in cur.fetchall()}
        rows = []
        for competitor in {r['competitor_id'] for r in current}:
            picked = [r for r in current if r['competitor_id'] == competitor and r['item_id'] in known]
            ours = sum(r['price_today'] for r in picked)
            if not ours:
                continue
            index = round(sum(r['price'] for r in picked) / ours * 100)
            items = len({r['item_id'] for r in picked})
            rows.append({
                'label': picked[0]['competitor'], 'value': index, 'not_sum': True,
                'tone': 'good' if index > 100 else 'bad' if index < 100 else None,
                'note': _("%(verdict)s · on %(count)s items", count=items,
                          verdict=_("dearer than us") if index > 100 else _("cheaper than us") if index < 100
                          else _("the same as ours")),
                'drill': _drill('market_prices', filter='current', competitor=competitor,
                                item_ids=sorted({r['item_id'] for r in picked}), stores=stores),
            })
        if not rows:
            return data
        rows.sort(key=lambda r: (-r['value'], r['label']))
        _insert(data, _chart('kvi', 'hbars', _("The items shoppers know the price of"), rows, value_kind='int',
                             bare=True, sub=_("what the %(count)s items bought most often, of those with a competitor "
                                              "price, cost at each competitor, ours = 100: above 100 they are dearer "
                                              "than us", count=len(known))),
                before='stores')
        return data

    # ------------------------------------------------------------------ money

    def _charts_profit(self, cur, p, stores, names, data):
        """The margin as a waterfall (sales before tax with a real cost, less those lines' own cost,
        the margin: `_margins`), and each branch's margin as a ring."""
        _ = self.env._
        branches = _section(data, 'branches')
        if not branches or not branches['rows']:
            return data
        # From the lines, not the table's rows: those are rounded to the pound a branch.
        total = self._margin_total(self._margins(cur, p['start'], p['end'], stores))
        ex, cost = total['ex_tax'], total['cost']
        opens = _drill('margin_depts', stores=stores, start=p['start'], end=p['end'])
        steps = [
            {'label': _("Sales before tax with a real cost"), 'key': 'ex_tax', 'value': _num(ex, 0), 'step': 'total',
             'drill': opens},
            {'label': _("Cost without VAT"), 'key': 'cost', 'value': _num(cost, 0), 'step': 'down', 'drill': opens},
            {'label': _("Margin"), 'key': 'margin', 'value': _num(ex - cost, 0), 'step': 'total', 'drill': opens,
             'tone': 'bad' if ex - cost < 0 else 'good'},
        ]
        rings = [{'label': r['name'], 'value': r['margin_pct'], 'max': 100, 'not_sum': True,
                  'figure': r['margin'], 'tone': 'bad' if (r['margin_pct'] or 0) < 0 else None, 'drill': r['drill']}
                 for r in branches['rows']]
        _insert(data, _chart('waterfall', 'steps', _("From sales to margin"), steps, span=5,
                             sub=_("before tax, at each line's own cost; %(value)s EGP of sales with a missing cost "
                                   "left out", value=_fmt_money(total['cost_missing']))), before='branches')
        _insert(data, _chart('rings', 'rings', _("Each branch's margin"), rings, span=7, value_kind='pct',
                             figure_kind='amount', sub=_("the recorded margin of its sales before tax; under it, "
                                                         "the margin in pounds")), after='waterfall')
        return data

    # ------------------------------------------------------------------ stock

    def _charts_reorder(self, cur, p, stores, names, data):
        """«Runs out soon» as rings of the days left, out of RUNS_OUT_WITHIN, the soonest first: the
        reorder table's own rows still in stock."""
        _ = self.env._
        table = _section(data, 'reorder')
        soon = sorted((r for r in (table or {}).get('rows', []) if r.get('tone') != 'bad'),
                      key=lambda r: (r['days_left'] or 0, -(r['value_a_day'] or 0)))[:RINGS]
        if soon:
            rings = [{'label': r['item'], 'note': r['name'], 'value': r['days_left'], 'max': RUNS_OUT_WITHIN,
                      'not_sum': True, 'figure': r['value_a_day'], 'drill': r['drill'],
                      'tone': 'bad' if (r['days_left'] or 0) < 1 else 'warn'} for r in soon]
            _insert(data, _chart('soon', 'rings', _("Runs out soon"), rings, value_kind='num', figure_kind='amount',
                                 unit=_("days"), sub=_("days left at the speed of the last two weeks, soonest first; "
                                                       "under each, its sales a day")), before='reorder')
        return data

    def _charts_stagnant(self, cur, p, stores, names, data):
        """: the largest stock unsold for 90 days or never, each with the
        branch that sold most of the same item in the last SELLS_IN complete days, where it can go.
        A suggestion: nothing moves."""
        _ = self.env._
        snap = self._stock_day(cur) or p['last']
        case = self._stagnant_case()
        cur.execute(f"""
            SELECT sto_id, item_id, balance, {STOCK_VALUE}, last_sale_at, ({case})
            FROM {self._netted_stock(cur, received_days=RECEIVED_DAYS)} stock_item {STOCK_VAT}
            WHERE balance > 0 AND ({case}) IN ('90', 'never') {self._where_store(stores)}
            ORDER BY 4 DESC, sto_id, item_id LIMIT {ASLEEP}""", {'stores': stores, 'snap': snap})  # nosec B608 # SQL constants only; values are %(name)s params
        asleep = cur.fetchall()
        if not asleep:
            return data
        a, b = p['complete'] - timedelta(days=SELLS_IN - 1), p['complete']
        cur.execute(f"""
            SELECT item_id, sto_id, sum(CASE WHEN doc_type = {RETURN} THEN -net_value ELSE net_value END),
                   count(DISTINCT (month, sth_id)) FILTER (WHERE doc_type = {SALE})
            FROM invoice_line
            WHERE business_day BETWEEN %(a)s AND %(b)s AND doc_type IN ({SALE}, {RETURN}) AND item_id = ANY(%(items)s)
            GROUP BY 1, 2""", {'a': a, 'b': b, 'items': list({r[1] for r in asleep})})  # nosec B608 # SQL constants only; values are %(name)s params
        sellers = {}
        for item, sto, net, invoices in cur.fetchall():
            sellers.setdefault(item, []).append((sto, float(net or 0), invoices))
        info = self._items_info(cur, {r[1] for r in asleep})
        labels = self._stagnant_labels()
        period = {'start': p['start'], 'end': p['end']}
        rows = []
        for sto, item, balance, value, last, bucket in asleep:
            best = max((s for s in sellers.get(item, []) if s[0] != sto and s[1] > 0), key=lambda s: s[1], default=None)
            stock = _drill('stock_items', filter='stagnant', bucket=bucket, snap=snap, stores=[sto], item_ids=[item],
                           **period)
            row = {
                'item': info.get(item, {}).get('name'), 'branch': names.get(sto, str(sto)), 'bucket': labels[bucket],
                # Excel: the days as a figure, never «30 to 59 days» in one cell.
                'bucket_days': int(bucket) if bucket.isdigit() else labels[bucket],
                'value': _num(value, 0), 'balance': _num(balance, 1),
                'last_sale': last.date().isoformat() if last else None,
                'target': names.get(best[0], str(best[0])) if best else None,
                'net': _num(best[1], 0) if best else None, 'invoices': best[2] if best else None,
                'badges': {} if best else {'target': _("no other branch sold it in %(days)s days", days=SELLS_IN)},
                'tone': 'warn' if best else None,
                'drill': _drill('item', item_id=item, start=a, end=b, stores=None),
                'drills': {'value': stock, 'balance': stock, 'last_sale': None, 'bucket': None},
            }
            if best:
                sold = _drill('invoices', item_id=item, start=a, end=b, stores=[best[0]])
                row['drills'].update({'target': sold, 'net': sold,
                                      'invoices': _drill('invoices', item_id=item, start=a, end=b, stores=[best[0]],
                                                         doc_type=SALE)})
            rows.append(row)
        section = _table('asleep', _("Money asleep on the shelf"), [
            _column('item', _("Item"), 'text'), _column('branch', _("Where it sits"), 'text'),
            _column('bucket', _("Not sold for"), 'text'),
            _column('value', _("At cost"), 'amount'), _column('target', _("Move it to"), 'text'),
            _column('net', _("Its sales there"), 'amount'),
            _column('balance', _("Balance"), 'num'), _column('last_sale', _("Last sale"), 'date'),
            _column('invoices', _("Invoices there"), 'int'),
        ], rows, sub=_("the largest stock unsold for 90 days or never, and the branch that sold most of the same item "
                       "in the last %(days)s complete days, %(start)s to %(end)s: a suggestion, nothing is moved",
                       days=SELLS_IN, start=a, end=b))
        section['excel'] = {'bucket': [('bucket_days', _("Not sold for, days at least"), 'text')]}
        section['cards'] = {'title': 'item', 'tags': ['branch', 'bucket'],
                            'big': [c for c in section['columns'] if c[0] in ('value', 'target', 'net')],
                            'facts': [c for c in section['columns'] if c[0] in ('balance', 'last_sale', 'invoices')]}
        _insert(data, section, before='stagnant')
        return data

    # ------------------------------------------------------------------ control

    def _charts_loss(self, cur, p, stores, names, data):
        """What each department wrote off in stock-out notes as a share of what it sold (owner's
        design, «الطازج والهالك»): the notes' own value against the department's net sales in the
        period, red above the share of all the departments together. Waste nobody writes up is not
        in it, as the page says; a department that wrote off and sold nothing has no share."""
        _ = self.env._
        args = {'start': p['start'], 'end': p['end'], 'stores': stores}
        cur.execute(f"""
            SELECT i.dept_id, sum(l.net_value) FROM stock_doc_line l LEFT JOIN item i ON i.item_id = l.item_id
            WHERE l.doc_type = {STOCK_OUT} AND l.doc_day BETWEEN %(start)s AND %(end)s
                  {self._where_store(stores, 'l.sto_id')}
            GROUP BY 1""", args)  # nosec B608 # SQL constants only; values are %(name)s params
        waste = {dept: float(value) for dept, value in cur.fetchall() if value and value > 0}
        if not waste:
            return data
        cur.execute(f"""
            SELECT i.dept_id, sum(s.sales_value - s.return_value) FROM sales_day_item s JOIN item i ON i.item_id = s.item_id
            WHERE s.business_day BETWEEN %(start)s AND %(end)s {self._where_store(stores, 's.sto_id')}
            GROUP BY 1""", args)  # nosec B608 # SQL constants only; values are %(name)s params
        sold = {dept: float(value or 0) for dept, value in cur.fetchall()}
        whole = _share(sum(waste.values()), sum(v for v in sold.values() if v > 0))
        dept_names = self._class_names(cur, 'dept')
        period = {'start': p['start'], 'end': p['end'], 'stores': stores}
        rows = []
        for dept, value in waste.items():
            if sold.get(dept, 0) <= 0:
                continue
            share = _share(value, sold[dept])
            rows.append({
                'label': dept_names.get(dept) or _("No department"), 'value': share, 'not_sum': True,
                'tone': 'bad' if whole is not None and share > whole else None,
                'note': _("%(waste)s EGP written off of %(sold)s EGP sold", waste=_fmt_money(value),
                          sold=_fmt_money(sold[dept])),
                'drill': _drill('doc_lines', doc_types=[STOCK_OUT], dept_id=dept, **period),
            })
        if not rows:
            return data
        rows.sort(key=lambda r: (-r['value'], r['label']))
        _insert(data, _chart('waste', 'hbars', _("Waste as a share of each department's sales"), rows,
                             value_kind='pct', span=8,
                             sub=_("what the stock-out notes wrote off, at their own value, against the department's "
                                   "net sales; red above the %(share)s of all the departments together",
                                   share=_fmt_pct(whole))),
                before='branches')
        return data

    def _charts_returns(self, cur, p, stores, names, data):
        """An eye on the till: the accounts to look at first (red ones, then the most returned),
        each bar its returns, opening them."""
        _ = self.env._
        table = _section(data, 'cashiers')
        if not table or not table['rows']:
            return self._cashier_risk(cur, p, stores, data)
        ranked = sorted(table['rows'], key=lambda r: (r.get('tone') != 'bad', -(r['returns'] or 0)))[:EYE]
        rows = []
        for n, r in enumerate(ranked, 1):
            if r['share'] is None:
                said = _("returns without selling")
            else:
                said = _("%(share)s of its own sales", share=_fmt_pct(r['share']))
            rows.append({'label': r['name'], 'rank': n, 'value': r['returns'], 'tone': r.get('tone'),
                         'drill': r['drill'], 'note': f"{said} · {r['branches']}" if r['branches'] else said})
        _insert(data, _chart('eye', 'hbars', _("An eye on the till"), rows, span=12,
                             sub=_("the accounts to look at first: red above %(share)s of their own sales or returning "
                                   "without selling, then the most returned", share=_fmt_pct(RETURNS_ALERT))),
                before='cashiers')
        return self._cashier_risk(cur, p, stores, data)

    def _cashier_risk(self, cur, p, stores, data):
        """One risk score an account (owner's design, «درجة خطر لكل كاشير»): what it returned, the
        discounts typed at its till and the cash its shifts came out short, each as a share of its
        own sales against the chain's same share, 50 being the chain's and 100 twice it or more,
        averaged over the counts the chain has any of. True5 keeps no cancelled line, so
        cancellations are not in it. A score is not a
        sum: it opens the list behind the count that weighs most in it."""
        _ = self.env._
        args = {'start': p['start'], 'end': p['end'], 'stores': stores}
        cur.execute(f"""
            SELECT cashier_id, coalesce(sum(net_value) FILTER (WHERE doc_type = {SALE}), 0),
                   coalesce(sum(net_value) FILTER (WHERE doc_type = {RETURN}), 0),
                   coalesce(sum(coalesce(line_disc, 0) + coalesce(head_disc, 0)) FILTER (WHERE doc_type = {SALE}), 0)
            FROM invoice WHERE business_day BETWEEN %(start)s AND %(end)s {self._where_store(stores)}
            GROUP BY 1""", args)  # nosec B608 # SQL constants only; values are %(name)s params
        found = {cid: (float(sold), float(returned), float(typed)) for cid, sold, returned, typed in cur.fetchall()
                 if cid is not None and sold > 0}
        if not found:
            return data
        cur.execute(f"""
            WITH {self._shift_branches(stores)}, {self._shift_cashiers(stores)}
            SELECT r.cashier_id, coalesce(sum(s.calc_cash - s.actual_cash) FILTER (WHERE {CASH_SHORT}), 0)
            FROM shift s JOIN till t ON t.ps_id = s.ps_id JOIN rang r ON r.ps_id = s.ps_id
            WHERE s.status IS DISTINCT FROM {SHIFT_OPEN} GROUP BY 1""", args)  # nosec B608 # SQL constants only; values are %(name)s params
        short = {cid: float(value) for cid, value in cur.fetchall()}
        counts = {cid: (returned, typed, short.get(cid, 0)) for cid, (_sold, returned, typed) in found.items()}
        sold = {cid: v[0] for cid, v in found.items()}
        chain = [_share(sum(c[k] for c in counts.values()), sum(sold.values())) for k in range(3)]
        counted = [k for k in range(3) if chain[k]]

        def against(rate, normal):
            return min(100.0, 50 * rate / normal) if normal else 0.0

        cashiers = self._cashier_names(cur)
        period = {'start': p['start'], 'end': p['end']}
        rows = []
        for cid, values in counts.items():
            rates = [_share(v, sold[cid]) for v in values]
            parts = [against(rate, normal) for rate, normal in zip(rates, chain)]
            # A count the whole chain has none of (no discount typed anywhere) is no measure of anyone.
            score = round(sum(parts) / len(counted)) if counted else 0
            heaviest = max(range(3), key=lambda k: (parts[k], -k))
            drill = (_drill('invoices', doc_type=RETURN, cashier_id=cid, stores=stores, **period),
                     _drill('lines', kind='discounted', cashier_id=cid, stores=stores, **period),
                     _drill('shifts', counted='short', cashier_id=cid, stores=stores, **period))[heaviest]
            rows.append({
                'label': cashiers.get(cid, str(cid)), 'value': score, 'not_sum': True,
                'tone': 'bad' if score >= RISK_BAD else 'warn' if score >= RISK_WARN else 'good',
                'note': _("returns %(returns)s · typed discounts %(typed)s · cash short %(short)s",
                          returns=_fmt_pct(rates[0]), typed=_fmt_pct(rates[1]), short=_fmt_pct(rates[2])),
                'drill': drill,
            })
        rows.sort(key=lambda r: (-r['value'], r['label']))
        rows = rows[:RISK_ROWS]
        for n, row in enumerate(rows, 1):
            row['rank'] = n
        _insert(data, _chart('risk', 'hbars', _("A risk score for each cashier"), rows, value_kind='int', bare=True,
                             span=12, sub=_("returns, discounts typed at the till and cash short at closing, each as a "
                                            "share of the account's own sales against the chain's: 50 is the chain's, "
                                            "100 twice it or more; True5 keeps no cancelled line, so cancellations are "
                                            "not in it")),
                after='eye')
        return data
