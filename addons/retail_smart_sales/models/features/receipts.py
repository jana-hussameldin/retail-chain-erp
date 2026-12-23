"""The Receipts menu: what came in and from whom -- the receipts and transfers of every branch,
and the suppliers with what is owed to each."""
from datetime import timedelta

from odoo import models

from ..advice.engine import _kpi_of, _note, _rows_of
from ..core.sections import _column, _drill, _fmt_money, _fmt_pct, _kpi, _num, _share, _table
from ..core.sql import (LATE_AFTER_DAYS, PURCHASE, PURCHASE_RETURNS, RECEIVED, SUPPLIER_BALANCES, TRANSFER_IN,
                        TRANSFER_OUT)

# A transfer still open after this many days was sent and never booked in at the other end.
TRANSFER_GRACE_DAYS = 2
SAME_DAY_TARGET = 90.0     # percent of receipts typed in on their day
SUPPLIER_SHARE = 30.0      # one supplier this share of purchases is a dependence
SUPPLIER_RETURNS = 10.0    # returns above this share of a supplier's purchases


class RetailSmartSalesReceipts(models.AbstractModel):
    _inherit = 'retail.smart.sales'

    # ------------------------------------------------------------------ receipts

    def _page_receipts(self, cur, p, stores, names):
        _ = self.env._
        args = {'start': p['start'], 'end': p['end'], 'stores': stores,
                'cutoff': p['last'] - timedelta(days=TRANSFER_GRACE_DAYS), 'late': LATE_AFTER_DAYS}
        cur.execute(f"""
            SELECT sto_id, doc_type, sum(docs), sum(entered_same_day), sum(net_value)
            FROM stock_doc_day_store
            WHERE doc_day BETWEEN %(start)s AND %(end)s {self._where_store(stores)}
            GROUP BY 1, 2""", args)  # nosec B608 # SQL constants only; values are %(name)s params
        by_store = {}
        for sto, doc_type, docs, same_day, value in cur.fetchall():
            by_store.setdefault(sto, {})[doc_type] = (docs, same_day, value or 0)
        cur.execute(f"""
            SELECT sto_id, count(*) FROM stock_doc
            WHERE doc_type = {PURCHASE} AND doc_day BETWEEN %(start)s AND %(end)s
                  AND entered_at::date > doc_day + %(late)s {self._where_store(stores)}
            GROUP BY 1""", args)  # nosec B608 # SQL constants only; values are %(name)s params
        late = dict(cur.fetchall())
        cur.execute(f"""
            SELECT sto_id, count(*), sum(net_value) FROM stock_doc
            WHERE doc_type = {TRANSFER_OUT} AND coalesce(status, 0) <> {RECEIVED} AND doc_day <= %(cutoff)s
                  {self._where_store(stores)}
            GROUP BY 1""", args)  # nosec B608 # SQL constants only; values are %(name)s params
        open_transfers = {s: (n, v or 0) for s, n, v in cur.fetchall()}

        def value(sto, types):
            return sum(by_store.get(sto, {}).get(t, (0, 0, 0))[2] for t in types)

        period = {'start': p['start'], 'end': p['end']}
        rows = []
        for sto in sorted(set(by_store) | set(open_transfers), key=lambda s: -value(s, (PURCHASE,))):
            docs, same_day, purchases = by_store.get(sto, {}).get(PURCHASE, (0, 0, 0))
            rows.append({
                'name': names.get(sto, str(sto)), 'purchases': _num(purchases, 0), 'docs': docs,
                'same_day': _share(same_day, docs), 'late': late.get(sto, 0),
                'returns': _num(value(sto, PURCHASE_RETURNS), 0),
                'out': _num(value(sto, (TRANSFER_OUT,)), 0), 'in': _num(value(sto, (TRANSFER_IN,)), 0),
                'open': open_transfers.get(sto, (0, 0))[0],
                'tone': 'warn' if late.get(sto) or open_transfers.get(sto) else None,
                'drills': {
                    'purchases': _drill('docs', doc_types=[PURCHASE], stores=[sto], **period),
                    'same_day': _drill('docs', doc_types=[PURCHASE], stores=[sto], entered='not_same_day',
                                       **period),
                    'late': _drill('docs', doc_types=[PURCHASE], stores=[sto], entered='late', **period),
                    'returns': _drill('docs', doc_types=list(PURCHASE_RETURNS), stores=[sto], **period),
                    'out': _drill('docs', doc_types=[TRANSFER_OUT], stores=[sto], **period),
                    'in': _drill('docs', doc_types=[TRANSFER_IN], stores=[sto], **period),
                    'open': _drill('docs', doc_types=[TRANSFER_OUT], stores=[sto], open_only=True,
                                   start=None, end=args['cutoff']),
                },
            })
        total_docs = sum(r['docs'] for r in rows)
        total_same = sum(by_store.get(s, {}).get(PURCHASE, (0, 0, 0))[1] for s in by_store)
        open_count = sum(n for n, _v in open_transfers.values())
        open_value = sum(v for _n, v in open_transfers.values())
        return {'kpis': [
            _kpi('purchases', _("Purchases"), _num(sum(value(s, (PURCHASE,)) for s in by_store)),
                 sub=_("%(count)s receipts", count=total_docs),
                 drill=_drill('docs', doc_types=[PURCHASE], stores=stores, **period)),
            _kpi('same_day', _("Typed in on the day"), _share(total_same, total_docs), kind='pct',
                 sub=_("a receipt typed in late is the first sign of one never typed in"),
                 drill=_drill('docs', doc_types=[PURCHASE], stores=stores, entered='not_same_day', **period)),
            _kpi('open', _("Transfers not booked in"), open_count, kind='int',
                 sub=_("worth %(value)s, sent more than %(days)s days ago", value=_fmt_money(open_value),
                       days=TRANSFER_GRACE_DAYS),
                 tone='bad' if open_count else None,
                 drill=_drill('docs', doc_types=[TRANSFER_OUT], stores=stores, open_only=True, start=None,
                              end=args['cutoff'])),
        ], 'sections': [_table('receipts', _("Receipts and transfers in every branch"), [
            _column('name', _("Branch"), 'text'), _column('purchases', _("Purchases"), 'amount'),
            _column('docs', _("Receipts"), 'int'), _column('same_day', _("Typed in on the day"), 'pct'),
            _column('late', _("Typed in late"), 'int'), _column('returns', _("Returned to suppliers"), 'amount'),
            _column('out', _("Transferred out"), 'amount'), _column('in', _("Transferred in"), 'amount'),
            _column('open', _("Open transfers"), 'int'),
        ], rows, sub=_("click any figure for its documents"))]}

    def _advise_receipts(self, data):
        _ = self.env._
        notes = []
        open_ = _kpi_of(data, 'open')
        if open_['value']:
            notes.append(_note('bad', _("Receipts"),
                               _("%(count)s transfers were sent and never booked in at the other end.",
                                 count=open_['value']), drill=open_['drill']))
        same_day = _kpi_of(data, 'same_day')
        if same_day['value'] is not None and same_day['value'] < SAME_DAY_TARGET:
            notes.append(_note('warn', _("Receipts"), _("Only %(share)s of receipts were typed in on their day.",
                                                        share=_fmt_pct(same_day['value'])),
                               drill=same_day['drill']))
        return notes

    # ------------------------------------------------------------------ suppliers

    def _page_suppliers(self, cur, p, stores, names):
        _ = self.env._
        args = {'start': p['start'], 'end': p['end'], 'stores': stores}
        types = (PURCHASE, *PURCHASE_RETURNS)
        cur.execute(f"""
            SELECT supp_id,
                   coalesce(sum(net_value) FILTER (WHERE doc_type = {PURCHASE}), 0),
                   count(*) FILTER (WHERE doc_type = {PURCHASE}),
                   coalesce(sum(net_value) FILTER (WHERE doc_type <> {PURCHASE}), 0),
                   count(DISTINCT sto_id), max(doc_day) FILTER (WHERE doc_type = {PURCHASE})
            FROM stock_doc
            WHERE doc_day BETWEEN %(start)s AND %(end)s AND doc_type = ANY(%(types)s) {self._where_store(stores)}
            GROUP BY 1 ORDER BY 2 DESC""", {**args, 'types': list(types)})  # nosec B608 # SQL constants only; values are %(name)s params
        found = cur.fetchall()
        suppliers = self._supplier_names(cur)
        total = sum(r[1] for r in found)
        period = {'stores': stores, 'start': p['start'], 'end': p['end']}
        # Returns are stored positive: one list of both would add them to the purchases. The row
        # opens the receipts, Returned its own documents, and Net, a difference, opens nothing.
        rows = [{
            'name': suppliers.get(supp, str(supp)) if supp else _("No supplier"),
            'purchases': _num(bought, 0), 'docs': docs, 'returns': _num(returned, 0),
            'net': _num(bought - returned, 0), 'share': _share(bought, total), 'branches': branches,
            'last': last.isoformat() if last else None,
            'drill': _drill('docs', doc_types=[PURCHASE], supp_id=supp, **period),
            'drills': {'returns': _drill('docs', doc_types=list(PURCHASE_RETURNS), supp_id=supp, **period),
                       'net': None},
        } for supp, bought, docs, returned, branches, last in found]
        balances, day = self._supplier_balances(cur)
        for row, (supp, *_rest) in zip(rows, found):
            balance = (balances or {}).get(supp)
            row['owed'] = _num(balance['owed'], 0) if balance else None
            # A supplier True5 holds no balance row for (or a mirror without the balances) has no
            # figure there, and nothing behind it to open.
            row['drills']['owed'] = _drill('supplier_balances', supp_id=supp) if balance else None
        top_share = rows[0]['share'] if rows else None
        return {'kpis': [
            _kpi('suppliers', _("Suppliers bought from"), len(rows), kind='int'),
            _kpi('purchases', _("Purchases"), _num(total),
                 drill=_drill('docs', doc_types=[PURCHASE], stores=stores, start=p['start'], end=p['end'])),
            _kpi('top', _("The biggest supplier's share"), top_share, kind='pct',
                 sub=rows[0]['name'] if rows else None),
            self._owed_kpi(balances, day),
        ], 'sections': [_table('suppliers', _("Suppliers"), [
            _column('name', _("Supplier"), 'text'), _column('purchases', _("Purchases"), 'amount'),
            _column('docs', _("Receipts"), 'int'), _column('returns', _("Returned"), 'amount'),
            _column('net', _("Net"), 'amount'), _column('share', _("Of purchases"), 'pct'),
            _column('branches', _("Branches"), 'int'), _column('last', _("Last receipt"), 'date'),
            _column('owed', _("Owed now"), 'amount'),
        ], rows, sub=_("Owed now: the whole company as True5 had it on the day of the backup, whatever the "
                       "period or branch; True5 keeps no due dates"))]}

    def _supplier_balances(self, cur):
        """({supp_id: its SUPPLIER_BALANCES row}, the backup day they are of), or (None, None) on a
        mirror the agent has not brought the balances to yet."""
        if not self._mirror_has(cur, 'supplier_balance'):
            return None, None
        cur.execute(SUPPLIER_BALANCES)
        keys = [column.name for column in cur.description]
        balances = {row[0]: dict(zip(keys, row)) for row in cur.fetchall()}
        cur.execute("SELECT max(snap_day) FROM supplier_balance_day")
        return balances, cur.fetchone()[0]

    def _owed_hint(self):
        _ = self.env._
        return _("True5's own account of each supplier: the opening balance + what was credited to it (bought on "
                 "account) − what was debited (paid or sent back), the whole company as of the backup. Only the "
                 "suppliers owed something are added up; one paid ahead is said apart. True5 keeps no due dates.")

    def _owed_kpi(self, balances, day):
        _ = self.env._
        if balances is None:
            return _kpi('owed', _("Owed to suppliers"), None, hint=self._owed_hint(),
                        sub=_("The agent has not brought True5's supplier balances to the mirror yet"))
        owed = [b['owed'] for b in balances.values() if b['owed'] > 0]
        ahead = [b['owed'] for b in balances.values() if b['owed'] < 0]
        if ahead:
            sub = _("As True5 had it on %(day)s; %(value)s EGP paid ahead to %(count)s suppliers",
                    day=day or '—', value=_fmt_money(-sum(ahead)), count=len(ahead))
        else:
            sub = _("As True5 had it on %(day)s, the whole company", day=day or '—')
        return _kpi('owed', _("Owed to suppliers"), _num(sum(owed)), sub=sub, hint=self._owed_hint(),
                    drill=_drill('supplier_balances', side='owed'))

    def _advise_suppliers(self, data):
        _ = self.env._
        notes = []
        rows = _rows_of(data, 'suppliers')
        if rows and (rows[0]['share'] or 0) >= SUPPLIER_SHARE:
            notes.append(_note('warn', _("Suppliers"),
                               _("%(name)s is %(share)s of all purchases: a late delivery from one supplier "
                                 "empties shelves.", name=rows[0]['name'], share=_fmt_pct(rows[0]['share'])),
                               rows[0]['purchases'], drill=rows[0]['drill']))
        returned = [r for r in rows if r['purchases'] and r['returns'] / r['purchases'] * 100 >= SUPPLIER_RETURNS]
        if returned:
            top = max(returned, key=lambda r: r['returns'])
            notes.append(_note('warn', _("Suppliers"),
                               _("%(value)s EGP went back to %(name)s, %(share)s of what was bought from it.",
                                 value=_fmt_money(top['returns']), name=top['name'],
                                 share=_fmt_pct(top['returns'] / top['purchases'] * 100)),
                               top['returns'], drill=top['drills']['returns']))
        return notes
