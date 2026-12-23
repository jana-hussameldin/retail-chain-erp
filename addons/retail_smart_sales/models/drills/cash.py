"""The drill behind the cash counts: the closed shifts, counted or not, short or over."""
from odoo import models
from odoo.exceptions import UserError

from ..core.sections import _column, _drill, _num
from ..core.sql import CASH_COUNTED, CASH_MISTYPED, CASH_OVER, CASH_SHORT, DRILL_PAGE, RETURN, SALE, SHIFT_OPEN
from .common import _money


class RetailSmartSalesCashDrills(models.AbstractModel):
    _inherit = 'retail.smart.sales'

    # ------------------------------------------------------------------ shifts

    def _drill_shifts(self, cur, params, names, offset):
        """The closed shifts behind a cash-count figure: all of them, the counted ones, the ones
        that came out short or over, or the ones whose count was typed wrong (sql.CASH_TYPO)."""
        _ = self.env._
        if self._flag_param(params, 'open'):
            return self._open_shifts(cur, params, names)
        stores = params.get('stores')
        start, end = self._dates(params)
        counted = {
            None: 'TRUE', 'yes': CASH_COUNTED, 'no': f'NOT ({CASH_COUNTED})',
            'short': CASH_SHORT, 'over': CASH_OVER, 'typo': CASH_MISTYPED,
        }.get(params.get('counted'))
        if counted is None:
            raise UserError(_("Unknown drill %s.", params.get('counted')))
        args = {'start': start, 'end': end, 'stores': stores, 'limit': DRILL_PAGE, 'offset': offset,
                'cashier': self._number_param(params, 'cashier_id', int)}
        # One account's shifts (features/charts.py, the cashiers' risk): those it rang up most of.
        rang, of = '', ''
        if 'cashier_id' in params:
            rang, of = f", {self._shift_cashiers(stores)}", " JOIN rang r ON r.ps_id = s.ps_id AND r.cashier_id = %(cashier)s"
        query = f"""
            WITH {self._shift_branches(stores)}{rang}
            SELECT s.ps_id, s.business_day, t.sto_id, s.safe_id, s.start_at, s.end_at, s.calc_cash, s.actual_cash,
                   {CASH_COUNTED} AS counted, {CASH_SHORT} AS short, {CASH_OVER} AS over, {CASH_MISTYPED} AS typo
            FROM shift s JOIN till t ON t.ps_id = s.ps_id{of}
            WHERE s.status IS DISTINCT FROM {SHIFT_OPEN} AND {counted}"""
        cur.execute(f"""
            SELECT count(*),
                   coalesce(sum(calc_cash - actual_cash) FILTER (WHERE short), 0),
                   coalesce(sum(actual_cash - calc_cash) FILTER (WHERE over), 0)
            FROM ({query}) x""", args)  # nosec B608 # SQL constants only; values are %(name)s params
        total, short, over = cur.fetchone()
        cur.execute(f"{query} ORDER BY s.business_day DESC, s.ps_id DESC LIMIT %(limit)s OFFSET %(offset)s", args)
        found = cur.fetchall()
        cur.execute("SELECT safe_id, name FROM safe")
        safes = dict(cur.fetchall())
        rows = [{
            'day': day.isoformat(), 'branch': names.get(sto, str(sto)), 'safe': safes.get(safe) or str(safe or ''),
            'opened': opened.strftime('%Y-%m-%d %H:%M') if opened else None,
            'closed': closed.strftime('%Y-%m-%d %H:%M') if closed else None,
            'system': _num(calc), 'counted': _num(actual) if is_counted else None,
            'difference': _num((actual or 0) - (calc or 0)) if is_counted else None,
            'badges': ({'counted': _("not counted")} if not is_counted else
                       {'counted': _("typed wrong?")} if typo else {}),
            'tone': 'warn' if typo else 'bad' if is_short else None,
        } for ps, day, sto, safe, opened, closed, calc, actual, is_counted, is_short, _over, typo in found]
        return {'title': _("%(count)s shifts: %(short)s short, %(over)s over", count=f'{total:,}',
                           short=_money(short), over=_money(over)),
                'columns': [_column('day', _("Day"), 'date'), _column('branch', _("Branch"), 'text'),
                            _column('safe', _("Till"), 'text'), _column('opened', _("Opened"), 'text'),
                            # A shift that only paid refunds out ends with cash below zero: money out, signed.
                            _column('closed', _("Closed"), 'text'),
                            _column('system', _("Cash on the system"), 'signed_money'),
                            _column('counted', _("Cash counted"), 'signed_money'),
                            _column('difference', _("Difference"), 'signed_money')],
                'rows': rows, 'total': total, 'offset': offset, 'page': DRILL_PAGE}

    def _open_shifts(self, cur, params, names):
        """The shifts still open (Zaki's trust in the figure): a day with one is not complete. Each with
        the branch its sales were rung up in, when it opened and what it has sold so far, which True5
        has not totalled yet; one open for days was never closed."""
        _ = self.env._
        stores = params.get('stores')
        # Zaki's sentence counts the shifts of the last days; one left open longer is named apart.
        since = self._since(params)
        # Each open shift's own invoices, on invoice_shift: the whole invoice table was added up on
        # every click for the few shifts still open.
        cur.execute(f"""
            SELECT s.ps_id, s.business_day, s.start_at, s.safe_id, t.sto_id, coalesce(t.invoices, 0), coalesce(t.net, 0)
            FROM shift s
            LEFT JOIN LATERAL (
                SELECT min(i.sto_id) AS sto_id, count(*) FILTER (WHERE i.doc_type = {SALE}) AS invoices,
                       sum(CASE WHEN i.doc_type = {RETURN} THEN -i.net_value ELSE i.net_value END) AS net
                FROM invoice i WHERE i.ps_id = s.ps_id) t ON true
            WHERE s.status = {SHIFT_OPEN} {'AND t.sto_id = ANY(%(stores)s)' if stores is not None else ''}
                  {'AND s.business_day >= %(since)s' if since else ''}
            ORDER BY s.business_day DESC, s.start_at DESC""", {'stores': stores, 'since': since})  # nosec B608 # SQL constants only; values are %(name)s params
        found = cur.fetchall()
        cur.execute("SELECT safe_id, name FROM safe")
        safes = dict(cur.fetchall())
        rows = [{
            'day': day.isoformat(), 'branch': names.get(sto, str(sto)) if sto is not None else '',
            'safe': safes.get(safe) or str(safe or ''), 'opened': opened.strftime('%Y-%m-%d %H:%M') if opened else None,
            'invoices': invoices, 'net': _num(net),
            'drill': _drill('invoices', start=day, end=day, stores=[sto]) if sto is not None else None,
        } for ps, day, opened, safe, sto, invoices, net in found]
        return {'title': _("%(count)s shifts still open", count=len(rows)),
                'columns': [_column('day', _("Day"), 'date'), _column('branch', _("Branch"), 'text'),
                            _column('safe', _("Till"), 'text'), _column('opened', _("Opened"), 'text'),
                            _column('invoices', _("Invoices"), 'int'), _column('net', _("Sold so far"), 'signed_money')],
                'rows': rows, 'total': len(rows), 'offset': 0}
