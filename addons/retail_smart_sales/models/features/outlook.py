"""The Outlook menu: the forecast and its early warning, and loyalty.

LOYALTY: FINDING A CUSTOMER'S RECEIPT IN TRUE5, AND THE BIGGEST INVOICES OF EVERY BRANCH
True5's till keeps no customer and prints no QR code (sth_qr_code is empty), so a photo of a receipt
is matched by what is printed on it: the branch, the day, the invoice number and the amount. The
number restarts, so it is never enough alone. The WhatsApp side is the owner's decision: WhatsApp
Business is a paid Meta service, and nothing here talks to it.
"""
import calendar
from datetime import date, timedelta

from dateutil.relativedelta import relativedelta

from odoo import api, models
from odoo.exceptions import UserError

from ..advice.engine import _kpi_of, _note, _rows_of
from ..core.sections import _bars, _column, _drill, _fmt_money, _fmt_pct, _kpi, _notes, _num, _pct, _table
from ..core.sql import RETURNED, SALE

PROFILE_DAYS = 28          # four of each weekday
TREND_DAYS = 7
WARN_TREND = -10.0         # a week this far below the one before
WARN_MONTH = -5.0          # a month heading this far below the last

TOP_INVOICES = 5
# A receipt photographed at 00:30 belongs to the sales day before.
DAY_SLACK = 1
AMOUNT_TOLERANCE = 1.0


class RetailSmartSalesOutlook(models.AbstractModel):
    _inherit = 'retail.smart.sales'

    # ------------------------------------------------------------------ forecast

    def _forecast(self, cur, p, stores):
        """Per store: this month to the last complete day, the rest of the month at the average of
        the same weekday over the last four weeks, last month's total, and the last week against the
        one before."""
        complete = p['complete']
        month_start = complete.replace(day=1)
        month_end = complete.replace(day=calendar.monthrange(complete.year, complete.month)[1])
        last_month_start = month_start - relativedelta(months=1)
        cur.execute(f"""
            SELECT sto_id, business_day, net_sales FROM sales_day_store
            WHERE business_day BETWEEN %(a)s AND %(b)s {self._where_store(stores)}""",  # nosec B608 # SQL constants only; values are %(name)s params
                    {'a': min(complete - timedelta(days=PROFILE_DAYS - 1), last_month_start), 'b': complete,
                     'stores': stores})
        days = {}
        for sto, day, net in cur.fetchall():
            days.setdefault(sto, {})[day] = net or 0
        rest = [complete + timedelta(days=i) for i in range(1, (month_end - complete).days + 1)]
        out = {}
        for sto, sales in days.items():
            recent = {d: v for d, v in sales.items() if d > complete - timedelta(days=PROFILE_DAYS)}
            by_weekday = {}
            for day, value in recent.items():
                by_weekday.setdefault(day.weekday(), []).append(value)
            overall = sum(recent.values()) / len(recent) if recent else 0
            profile = {wd: sum(v) / len(v) for wd, v in by_weekday.items()}
            mtd = sum(v for d, v in sales.items() if d >= month_start)
            ahead = sum(profile.get(d.weekday(), overall) for d in rest)
            last_week = sum(v for d, v in sales.items() if d > complete - timedelta(days=TREND_DAYS))
            week_before = sum(v for d, v in sales.items()
                              if complete - timedelta(days=2 * TREND_DAYS) < d <= complete - timedelta(days=TREND_DAYS))
            last_month = sum(v for d, v in sales.items() if last_month_start <= d < month_start)
            out[sto] = {'mtd': mtd, 'forecast': mtd + ahead, 'last_month': last_month,
                        'trend': _pct(last_week, week_before) if week_before else None,
                        'daily': {d: v for d, v in sales.items() if d >= month_start},
                        'profile': profile, 'overall': overall}
        return out, month_start, month_end, rest

    def _forecast_same_growth(self, cur, stores_fc, month_start, month_end):
        """The forecast's change a day on last month, over the branches already selling when last
        month began: the forecast page's card and the owner's both say it."""
        last_month_start = month_start - relativedelta(months=1)
        comparable = self._comparable(cur, last_month_start)
        forecast = sum(f['forecast'] for s, f in stores_fc.items() if s in comparable)
        last_month = sum(f['last_month'] for s, f in stores_fc.items() if s in comparable)
        days_now, days_last = month_end.day, (month_start - last_month_start).days
        return _pct(forecast / days_now, last_month / days_last) if last_month else None

    def _page_forecast(self, cur, p, stores, names):
        _ = self.env._
        stores_fc, month_start, month_end, rest = self._forecast(cur, p, stores)
        last_month_start = month_start - relativedelta(months=1)
        # A day's sales against a day's sales: February's whole month is 28/31 of January's at the
        # same pace, and would turn every branch red. And only the branches already selling when last
        # month began: one that opened during it would read as growth the chain never had.
        days_now, days_last = month_end.day, (month_start - last_month_start).days
        comparable = self._comparable(cur, last_month_start)

        def a_day(forecast, last_month):
            return _pct(forecast / days_now, last_month / days_last) if last_month else None

        rows = []
        for sto, f in sorted(stores_fc.items(), key=lambda kv: -kv[1]['forecast']):
            new = sto not in comparable
            vs_last = None if new else a_day(f['forecast'], f['last_month'])
            warn = ((vs_last is not None and vs_last <= WARN_MONTH)
                    or (f['trend'] is not None and f['trend'] <= WARN_TREND))
            rows.append({
                'name': names.get(sto, str(sto)), 'mtd': _num(f['mtd'], 0), 'forecast': _num(f['forecast'], 0),
                'last_month': _num(f['last_month'], 0), 'vs_last': vs_last, 'trend': f['trend'],
                'badges': {'vs_last': _("New")} if new else {},
                'tone': 'bad' if warn else None,
                # The days left are expected, not sold: nothing to open behind the forecast.
                'drills': {'last_month': _drill('branch_days', sto_id=sto, start=last_month_start,
                                                end=month_start - timedelta(days=1)),
                           'forecast': None, 'vs_last': None, 'trend': None},
                'drill': _drill('branch_days', sto_id=sto, start=month_start, end=p['complete']),
            })
        chain = {k: sum(f[k] for f in stores_fc.values()) for k in ('mtd', 'forecast', 'last_month')}
        same = {k: sum(f[k] for s, f in stores_fc.items() if s in comparable) for k in ('forecast', 'last_month')}
        cur.execute(f"""
            SELECT business_day, sum(net_sales) FROM sales_day_store
            WHERE business_day BETWEEN %(a)s AND %(b)s {self._where_store(stores)} GROUP BY 1""",  # nosec B608 # SQL constants only; values are %(name)s params
                    {'a': last_month_start, 'b': month_end - relativedelta(months=1), 'stores': stores})
        prev = {d: float(v or 0) for d, v in cur.fetchall()}
        bars = []
        for i in range((month_end - month_start).days + 1):
            day = month_start + timedelta(days=i)
            projected = day > p['complete']
            if projected:
                now = sum(f['profile'].get(day.weekday(), f['overall']) for f in stores_fc.values())
            else:
                now = sum(f['daily'].get(day, 0) for f in stores_fc.values())
            # 29-31 March have no day in February: not three bars of the 28th.
            back = day - relativedelta(months=1)
            bars.append({'label': f'{day:%d}', 'now': float(now),
                         'prev': prev.get(back, 0) if back.day == day.day else 0, 'projected': projected,
                         'drill': None if projected else _drill('branches', start=day, end=day, stores=stores)})
        warnings = [{
            'tone': 'bad', 'area': _("Sales"),
            'text': _("%(branch)s: the last week is %(trend)s on the week before.", branch=r['name'],
                      trend=_fmt_pct(r['trend'], True)),
            'drill': r['drill'],
        } for r in rows if r['trend'] is not None and r['trend'] <= WARN_TREND]
        warnings += [{
            'tone': 'warn', 'area': _("Sales"),
            'text': _("%(branch)s is heading for %(forecast)s EGP this month, %(change)s a day on last month.",
                      branch=r['name'], forecast=_fmt_money(r['forecast']), change=_fmt_pct(r['vs_last'], True)),
            'drill': r['drill'],
        } for r in rows if r['vs_last'] is not None and r['vs_last'] <= WARN_MONTH]
        return {'kpis': [
            _kpi('forecast', _("The month at this pace"), _num(chain['forecast']),
                 delta=a_day(same['forecast'], same['last_month']),
                 sub=_("same branches, a day on last month · %(value)s last month, every branch",
                       value=_fmt_money(chain['last_month'])),
                 hint=_("This month so far, and every day left at the branch's average for that weekday over the "
                        "last four weeks. The change is a day's sales against a day of last month, over the branches "
                        "already selling when last month began.")),
            _kpi('mtd', _("So far"), _num(chain['mtd']),
                 sub=_("to %(day)s; %(left)s days to go", day=p['complete'], left=len(rest)),
                 drill=_drill('branches', start=month_start, end=p['complete'], stores=stores)),
        ], 'sections': [
            _table('branches', _("Every branch to the end of the month"), [
                _column('name', _("Branch"), 'text'), _column('mtd', _("So far"), 'amount'),
                _column('forecast', _("At this pace"), 'amount'), _column('last_month', _("Last month"), 'amount'),
                _column('vs_last', _("vs last month, a day"), 'delta'),
                _column('trend', _("Last week vs the one before"), 'delta'),
            ], rows, span=7, sub=_("the days left at each branch's average for that weekday over the last "
                                  "four weeks")),
            _bars('month', _("The month day by day"), bars, [_("this month (faded: expected)"), _("last month")],
                  span=5),
            _notes('warnings', _("Early warning"), warnings or [{'tone': 'good', 'text': _("No branch is "
                                                                                          "slipping.")}]),
        ]}

    def _advise_forecast(self, data):
        """The forecast reads the month to the last whole day, whatever the period: a day not over
        is never in it. Its change is a day against a day of last month, over the same branches."""
        _ = self.env._
        forecast = _kpi_of(data, 'forecast')
        if not forecast['value'] or forecast['delta'] is None:
            return []
        return [_note('good' if forecast['delta'] >= 0 else 'warn' if forecast['delta'] > WARN_MONTH else 'bad',
                      _("Forecast"),
                      _("At this pace the month closes at %(value)s EGP, %(change)s a day on last month over the "
                        "same branches.", value=_fmt_money(forecast['value']),
                        change=_fmt_pct(forecast['delta'], True)),
                      forecast['value'] * abs(forecast['delta']) / 100, page='forecast')]

    # ------------------------------------------------------------------ loyalty

    def _page_loyalty(self, cur, p, stores, names):
        _ = self.env._
        cur.execute(f"""
            SELECT month, sth_id, sto_id, doc_no, sold_at, net_value, cashier_id FROM (
                SELECT *, row_number() OVER (PARTITION BY sto_id ORDER BY net_value DESC) AS rank
                FROM invoice
                WHERE business_day BETWEEN %(start)s AND %(end)s AND doc_type = {SALE}
                      AND coalesce(status, 0) <> {RETURNED} AND net_value > 0 {self._where_store(stores)}) x
            WHERE rank <= %(top)s ORDER BY sto_id, net_value DESC""",  # nosec B608 # SQL constants only; values are %(name)s params
                    {'start': p['start'], 'end': p['end'], 'stores': stores, 'top': TOP_INVOICES})
        found = cur.fetchall()
        cashiers = self._cashier_names(cur)
        rows = [{
            'name': names.get(sto, str(sto)), 'doc_no': no, 'at': at.strftime('%Y-%m-%d %H:%M'),
            'net': _num(net), 'cashier': cashiers.get(cid, str(cid)) if cid else '',
            'drill': _drill('invoice', month=month, sth_id=sth),
        } for month, sth, sto, no, at, net, cid in found]
        return {'kpis': [], 'sections': [
            {'key': 'check', 'kind': 'invoice_check', 'title': _("Find a receipt in True5"), 'span': 5,
             'sub': _("the branch, the day, the number and the amount printed on it")},
            _table('top', _("The biggest invoices of every branch"), [
                _column('name', _("Branch"), 'text'), _column('doc_no', _("Invoice no."), 'text'),
                _column('at', _("Time"), 'text'), _column('net', _("Amount"), 'money'),
                _column('cashier', _("Cashier"), 'text'),
            ], rows, span=7, sub=_("not counting invoices later returned; the till keeps no customer, so the "
                                  "biggest invoice is the closest to the biggest buyer")),
            _notes('whatsapp', _("WhatsApp"), [{
                'tone': 'info',
                'text': _("Receiving the photos on WhatsApp needs WhatsApp Business, a paid Meta service: "
                          "waiting for the owner's decision. Until then a receipt is checked here by hand."),
            }]),
        ]}

    def _advise_loyalty(self, data):
        _ = self.env._
        rows = _rows_of(data, 'top')
        if not rows:
            return []
        top = max(rows, key=lambda r: r['net'] or 0)
        return [_note('info', _("Customers"),
                      _("The biggest invoice was %(value)s EGP at %(branch)s: a customer worth knowing by name.",
                        value=_fmt_money(top['net']), branch=top['name']), drill=top['drill'])]

    @api.model
    def check_invoice(self, values):
        """The True5 invoices that match a receipt. An exact number on the day comes first; failing
        that, every sale of the day within a pound of the amount, so a misread number still finds it."""
        _ = self.env._
        self._check_smart_sales_access()
        try:
            day = date.fromisoformat(values.get('day') or '')
        except ValueError:
            raise UserError(_("Give the day printed on the receipt.")) from None
        number = (values.get('doc_no') or '').strip()
        amount = values.get('amount')
        try:
            amount = float(str(amount).replace(',', '')) if amount not in (None, '') else None
        except ValueError:
            raise UserError(_("The amount should be a number, as printed on the receipt.")) from None
        stores = self._stores_for([values['branch_id']] if values.get('branch_id') else None)
        args = {'a': day - timedelta(days=DAY_SLACK), 'b': day, 'stores': stores, 'no': number,
                'amount': amount, 'tol': AMOUNT_TOLERANCE}
        conditions = []
        if number:
            conditions.append("trim(i.doc_no) = %(no)s")
        if args['amount'] is not None:
            conditions.append("abs(i.net_value - %(amount)s) <= %(tol)s")
        if not conditions:
            raise UserError(_("Give the invoice number or the amount."))
        with self._cursor() as cur:
            names = self._store_names(cur)
            cashiers = self._cashier_names(cur)
            cur.execute(f"""
                SELECT i.month, i.sth_id, i.sto_id, i.doc_no, i.sold_at, i.net_value, i.cashier_id, i.status,
                       (trim(i.doc_no) = %(no)s) AS same_no
                FROM invoice i
                WHERE i.business_day BETWEEN %(a)s AND %(b)s AND i.doc_type = {SALE}
                      {self._where_store(stores, 'i.sto_id')} AND ({' OR '.join(conditions)})
                ORDER BY same_no DESC, abs(i.net_value - coalesce(%(amount)s, i.net_value)), i.sold_at
                LIMIT 20""", args)  # nosec B608 # SQL constants only; values are %(name)s params
            rows = []
            for month, sth, sto, no, at, net, cid, status, same_no in cur.fetchall():
                amount_ok = args['amount'] is None or abs(float(net) - args['amount']) <= AMOUNT_TOLERANCE
                match = (_("Number and amount") if same_no and amount_ok else
                         _("Number only") if same_no else _("Amount only"))
                # The screen shows the columns only: a refunded receipt says so where the match is read,
                # not just in a yellow that also means a partial match.
                if status == RETURNED:
                    match = _("%(match)s, returned later", match=match)
                rows.append({
                    'branch': names.get(sto, str(sto)), 'doc_no': no, 'at': at.strftime('%Y-%m-%d %H:%M'),
                    'net': _num(net), 'cashier': cashiers.get(cid, str(cid)) if cid else '', 'match': match,
                    'tone': 'good' if same_no and amount_ok and status != RETURNED else 'warn',
                    'drill': _drill('invoice', month=month, sth_id=sth),
                })
        return {'rows': rows, 'columns': [
            _column('match', _("Matches on"), 'text'), _column('branch', _("Branch"), 'text'),
            _column('doc_no', _("Invoice no."), 'text'), _column('at', _("Time"), 'text'),
            _column('net', _("Amount"), 'money'), _column('cashier', _("Cashier"), 'text'),
        ]}
