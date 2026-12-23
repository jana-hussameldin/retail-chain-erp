"""The drills behind the stock figures: the stock documents, one document, the store items, and what
is owed to each supplier and the purchase prices a supplier raised."""
from odoo import fields, models
from odoo.exceptions import UserError

from ..core.sections import _column, _drill, _num
from ..core.sql import (COUNT_SETTLEMENT, DRILL_PAGE, LATE_AFTER_DAYS, PURCHASE_RETURNS, RECEIVED, RECEIVED_DAYS,
                        SPEED_DAYS, STOCK_VALUE, STOCK_VAT, SUPPLIER_BALANCES)
from .common import _money

# The suppliers a balance drill lists: owed to (above zero), paid ahead (below), or all of them.
BALANCE_SIDES = {'owed': "owed > 0", 'ahead': "owed < 0", None: "TRUE"}

STOCK_FILTERS = {
    'in_stock': "balance > 0",
    'negative': "balance < 0",
    # Every store holding it or short of it: an item's balance card opens what it adds up from.
    'any': "balance <> 0",
    # Below zero and still selling since `since` (Zaki's alert): a receipt to type in.
    'negative_selling': "balance < 0 AND last_sale_at::date >= %(since)s",
    'no_cost': "balance > 0 AND coalesce(avg_cost, 0) <= 0",
}


class RetailSmartSalesStockDrills(models.AbstractModel):
    _inherit = 'retail.smart.sales'

    # ------------------------------------------------------------------ stock documents

    def _drill_docs(self, cur, params, names, offset):
        """Stock documents. `sign` 'short' or 'over' keeps the ones of that sign: a count settlement
        is signed, and a shortage the owner clicks must not be netted against a surplus. `signed`
        counts a return to the supplier against the purchases, so a supplier's net opens one list
        that adds up to it."""
        _ = self.env._
        stores = params.get('stores')
        types = self._ids_param(params, 'doc_types') or []
        signed = bool(params.get('signed'))
        args = {'start': self._day_param(params, 'start'), 'end': self._day_param(params, 'end'), 'stores': stores,
                'types': types, 'supp': self._number_param(params, 'supp_id', int),
                'item': self._number_param(params, 'item_id', int), 'limit': DRILL_PAGE, 'offset': offset}
        where = ['d.doc_type = ANY(%(types)s)']
        if args['start']:
            where.append('d.doc_day >= %(start)s')
        if args['end']:
            where.append('d.doc_day <= %(end)s')
        if stores is not None:
            where.append('d.sto_id = ANY(%(stores)s)')
        if 'supp_id' in params:
            where.append('d.supp_id = %(supp)s' if args['supp'] is not None else 'd.supp_id IS NULL')
        if params.get('open_only'):
            where.append(f'coalesce(d.status, 0) <> {RECEIVED}')
        if params.get('entered') == 'late':
            where.append(f'd.entered_at::date > d.doc_day + {LATE_AFTER_DAYS}')
        elif params.get('entered') == 'not_same_day':
            where.append('d.entered_at::date IS DISTINCT FROM d.doc_day')
        if args['item']:
            where.append('EXISTS (SELECT 1 FROM stock_doc_line x WHERE x.month = d.month AND x.sth_id = d.sth_id '
                         'AND x.item_id = %(item)s)')
        sign = params.get('sign')
        if sign not in (None, 'short', 'over'):
            raise UserError(_("Unknown drill %s.", sign))
        if sign:
            where.append('d.net_value < 0' if sign == 'short' else 'd.net_value > 0')
        where = ' AND '.join(where)
        returned = ', '.join(str(t) for t in PURCHASE_RETURNS)
        # What a count found short is money short, said as such: never a value below zero. A list of
        # both signs nets them, and shows the netting signed.
        value_sql = (f"CASE WHEN d.doc_type IN ({returned}) THEN -d.net_value ELSE d.net_value END"
                     if signed else "abs(d.net_value)" if sign else "d.net_value")
        netted = not sign and COUNT_SETTLEMENT in types
        cur.execute(f"SELECT count(*), coalesce(sum({value_sql}), 0) FROM stock_doc d WHERE {where}", args)  # nosec B608 # SQL constants only; values are %(name)s params
        total, value = cur.fetchone()
        cur.execute(f"""
            SELECT d.month, d.sth_id, d.doc_day, d.sto_id, d.doc_type, d.doc_no, d.supp_id, d.net_value,
                   d.entered_at, d.status
            FROM stock_doc d WHERE {where}
            ORDER BY d.doc_day DESC, d.month DESC, d.sth_id DESC LIMIT %(limit)s OFFSET %(offset)s""", args)  # nosec B608 # SQL constants only; values are %(name)s params
        found = cur.fetchall()
        suppliers = self._supplier_names(cur)
        types_label = self._doc_types()
        rows = [{
            'day': day.isoformat(), 'branch': names.get(sto, str(sto)), 'type': types_label.get(dt, str(dt)),
            'doc_no': no, 'supplier': suppliers.get(supp, '') if supp else '',
            'net': _num(-net if signed and dt in PURCHASE_RETURNS else abs(net) if sign else net),
            'entered': entered.strftime('%Y-%m-%d %H:%M') if entered else None,
            'late': (entered.date() - day).days if entered and entered.date() > day else None,
            'tone': 'warn' if entered and (entered.date() - day).days > LATE_AFTER_DAYS else None,
            # A shortage opens its lines as the shortage it is: their values counted short, not below zero.
            'drill': _drill('doc', month=m, sth_id=sth, **({'short': True} if sign == 'short' else {})),
        } for m, sth, day, sto, dt, no, supp, net, entered, status in found]
        return {'title': _("%(count)s documents, %(value)s", count=f'{total:,}', value=_money(value)),
                'columns': [_column('day', _("Date"), 'date'), _column('branch', _("Branch"), 'text'),
                            _column('type', _("Type"), 'text'), _column('doc_no', _("Document no."), 'text'),
                            _column('supplier', _("Supplier"), 'text'),
                            _column('net', _("Value"), 'signed_money' if netted or signed else 'money'),
                            _column('entered', _("Typed in"), 'text'), _column('late', _("Days late"), 'int')],
                'rows': rows, 'total': total, 'offset': offset, 'page': DRILL_PAGE}

    def _drill_doc_lines(self, cur, params, names, offset):
        """The lines of the stock documents of `doc_types` in the period, of one department
        (`dept_id`, None for the items in none): what a department wrote off in stock-out notes
        (features/charts.py, `_charts_loss`), each line opening its note."""
        _ = self.env._
        start, end = self._dates(params)
        stores = params.get('stores')
        args = {'start': start, 'end': end, 'stores': stores, 'types': self._ids_param(params, 'doc_types') or [],
                'dept': self._number_param(params, 'dept_id', int), 'limit': DRILL_PAGE, 'offset': offset}
        where = "l.doc_type = ANY(%(types)s) AND l.doc_day BETWEEN %(start)s AND %(end)s"
        if 'dept_id' in params:
            where += " AND it.dept_id = %(dept)s" if args['dept'] is not None else " AND it.dept_id IS NULL"
        where += self._where_store(stores, 'l.sto_id')
        lines = "stock_doc_line l LEFT JOIN item it ON it.item_id = l.item_id"
        cur.execute(f"SELECT count(*), coalesce(sum(l.net_value), 0) FROM {lines} WHERE {where}", args)  # nosec B608 # SQL constants only; values are %(name)s params
        total, value = cur.fetchone()
        cur.execute(f"""
            SELECT l.month, l.sth_id, l.doc_day, l.sto_id, d.doc_no, l.item_id, l.qty, l.net_value
            FROM {lines} JOIN stock_doc d ON d.month = l.month AND d.sth_id = l.sth_id
            WHERE {where}
            ORDER BY l.net_value DESC, l.doc_day DESC, l.month, l.sth_id, l.line_no LIMIT %(limit)s OFFSET %(offset)s""",  # nosec B608 # SQL constants only; values are %(name)s params
                    args)
        found = cur.fetchall()
        info = self._items_info(cur, {r[5] for r in found})
        rows = [{
            'day': day.isoformat(), 'branch': names.get(sto, str(sto)), 'doc_no': no,
            'item': info.get(item, {}).get('name', str(item)), 'item_code': info.get(item, {}).get('code'),
            'qty': _num(qty, 3), 'net': _num(net), 'drill': _drill('doc', month=m, sth_id=sth),
        } for m, sth, day, sto, no, item, qty, net in found]
        return {'title': _("%(count)s lines, %(value)s", count=f'{total:,}', value=_money(value)),
                'columns': [_column('day', _("Date"), 'date'), _column('branch', _("Branch"), 'text'),
                            _column('doc_no', _("Document no."), 'text'), _column('item', _("Item"), 'text'),
                            _column('qty', _("Quantity"), 'num'), _column('net', _("Value"), 'money')],
                'rows': rows, 'total': total, 'offset': offset, 'page': DRILL_PAGE}

    def _drill_doc(self, cur, params, names, offset):
        _ = self.env._
        month, sth = params.get('month'), self._number_param(params, 'sth_id', int, required=True)
        cur.execute("SELECT doc_no, doc_day, sto_id, doc_type, supp_id, net_value FROM stock_doc "
                    "WHERE month = %s AND sth_id = %s", (month, sth))
        head = cur.fetchone()
        if not head:
            raise UserError(_("This document is no longer in the sales mirror."))
        cur.execute("""
            SELECT l.line_no, l.item_id, it.name, u.name, l.qty, l.price, l.cost, l.net_value, l.to_sto
            FROM stock_doc_line l LEFT JOIN item it ON it.item_id = l.item_id LEFT JOIN unit u ON u.unit_id = l.unit_id
            WHERE l.month = %s AND l.sth_id = %s ORDER BY l.line_no""", (month, sth))
        short = self._flag_param(params, 'short')
        rows = [{'no': n, 'item': (name or '').strip() or str(i), 'unit': (un or '').strip(), 'qty': _num(q, 3),
                 'price': _num(pr), 'cost': _num(c), 'net': _num(abs(v or 0) if short else v),
                 'to': names.get(to, str(to)) if to else ''}
                for n, i, name, un, q, pr, c, v, to in cur.fetchall()]
        no, day, sto, dt, supp, net = head
        net = abs(net or 0) if short else net
        # A count settlement opened from both signs keeps its own: below zero is what it found short.
        signed = dt == COUNT_SETTLEMENT and not short
        supplier = self._supplier_names(cur).get(supp, '') if supp else ''
        return {'title': _("%(type)s %(no)s, %(branch)s, %(day)s %(supplier)s, %(net)s",
                           type=self._doc_types().get(dt, str(dt)), no=no, branch=names.get(sto, str(sto)),
                           day=day, supplier=supplier, net=_money(net)),
                'columns': [_column('no', "#", 'int'), _column('item', _("Item"), 'text'),
                            _column('unit', _("Unit"), 'text'), _column('qty', _("Quantity"), 'num'),
                            _column('price', _("Price"), 'money'), _column('cost', _("Cost"), 'money'),
                            _column('net', _("Value"), 'signed_money' if signed else 'money'),
                            _column('to', _("Going to"), 'text')],
                'rows': rows, 'total': len(rows), 'offset': 0}

    # ------------------------------------------------------------------ stock

    def _drill_stock_items(self, cur, params, names, offset):
        """Store items as the stock pages count them: a family's pieces and packs in one branch on one
        row, in pieces (features/stock.py `_netted_stock`), so a card is the rows it opens. 'any', an
        item's balance card, opens each item as True5 holds it."""
        _ = self.env._
        stores = params.get('stores')
        flt = params.get('filter', 'in_stock')
        received_days = None
        args = {'stores': stores, 'snap': self._day_param(params, 'snap') or self._stock_day(cur), 'limit': DRILL_PAGE,
                'offset': offset, 'since': self._since(params, required=flt == 'negative_selling')}
        if flt == 'stagnant':
            bucket = params.get('bucket')
            if bucket not in ('30', '60', '90', 'never', 'all'):
                raise UserError(_("Unknown drill %s.", bucket))
            # 'all': every bracket, as a branch card counts its stagnant items.
            condition = f"balance > 0 AND ({self._stagnant_case()}) IS NOT NULL" if bucket == 'all' else \
                f"balance > 0 AND ({self._stagnant_case()}) = %(bucket)s"
            order = f"{STOCK_VALUE} DESC"
            received_days = RECEIVED_DAYS
            args['bucket'] = bucket
        elif flt == 'idle':
            received_days = self._number_param(params, 'days', int) or 0
            condition = self._idle_where(received_days)
            order = f"{STOCK_VALUE} DESC"
        elif flt in STOCK_FILTERS:
            condition = STOCK_FILTERS[flt]
            # Below zero, the largest quantities under it first: they carry no money to sort by.
            order = "balance" if flt in ('negative', 'negative_selling', 'any') else f"{STOCK_VALUE} DESC"
        else:
            raise UserError(_("Unknown drill %s.", flt))
        if params.get('item_ids') is not None:
            # Any of the items a row adds up: a family's row is found by its carton too.
            condition += " AND items && %(items)s::int[]"
            args['items'] = self._ids_param(params, 'item_ids')
        if 'dept_id' in params:
            # A department's stock (the stock page's departments): no department is a department too.
            args['dept'] = self._number_param(params, 'dept_id', int)
            condition += (" AND item_id IN (SELECT item_id FROM item WHERE dept_id = %(dept)s)" if args['dept'] is not None
                          else " AND item_id IN (SELECT item_id FROM item WHERE dept_id IS NULL)")
        where = f"WHERE {condition} {self._where_store(stores)}"
        stock = f"{self._netted_stock(cur, netted=flt != 'any', received_days=received_days)} stock_item {STOCK_VAT}"
        cur.execute(f"SELECT count(*), coalesce(sum({STOCK_VALUE}), 0) FROM {stock} {where}", args)  # nosec B608 # SQL constants only; values are %(name)s params
        total, value = cur.fetchone()
        cur.execute(f"""
            SELECT sto_id, item_id, balance, avg_cost, {STOCK_VALUE}, last_sale_at, last_pur_at, items
            FROM {stock} {where} ORDER BY {order}, item_id, sto_id LIMIT %(limit)s OFFSET %(offset)s""", args)  # nosec B608 # SQL constants only; values are %(name)s params
        found = cur.fetchall()
        info = self._items_info(cur, {r[1] for r in found})
        period = {k: params[k] for k in ('start', 'end') if params.get(k)}
        rows = [{
            'branch': names.get(sto, str(sto)), 'item': info.get(item, {}).get('name'),
            'item_code': info.get(item, {}).get('code'),
            'dept': info.get(item, {}).get('dept'), 'balance': _num(balance, 3), 'avg_cost': _num(cost),
            # Below zero is a quantity: no value in pounds beside it, not even a nought.
            'value': _num(v) if (balance or 0) >= 0 else None, 'last_sale': ls.date().isoformat() if ls else None,
            'last_purchase': lp.date().isoformat() if lp else None,
            'drill': _drill('item', item_id=item, stores=[sto], **period) if period else None,
        } for sto, item, balance, cost, v, ls, lp, _items in found]
        columns = [_column('branch', _("Branch"), 'text'), _column('item', _("Item"), 'text'),
                   _column('dept', _("Department"), 'text'), _column('balance', _("Balance (quantity)"), 'num'),
                   _column('avg_cost', _("Average cost with VAT"), 'money'),
                   _column('value', _("At cost without VAT"), 'money'),
                   _column('last_sale', _("Last sale"), 'date'), _column('last_purchase', _("Last purchase"), 'date')]
        # A balance says how it came about on the pointer, and opens it: a family's its pieces and packs,
        # one below zero its trace (drills/trace.py).
        self._explain_stock(cur, rows, [(sto, item, balance, items) for sto, item, balance, *_rest, items in found],
                            period)
        if flt in ('negative', 'negative_selling'):
            # A balance below zero is a quantity to type in, never money.
            return {'title': _("%(count)s store items below zero: goods received and not typed in yet, a quantity "
                               "and never money", count=f'{total:,}'),
                    'columns': [c for c in columns if c[0] not in ('avg_cost', 'value')],
                    'rows': [{k: v for k, v in row.items() if k not in ('avg_cost', 'value')} for row in rows],
                    'total': total, 'offset': offset, 'page': DRILL_PAGE}
        return {'title': _("%(count)s store items, %(value)s at cost", count=f'{total:,}', value=_money(value)),
                'columns': columns, 'rows': rows, 'total': total, 'offset': offset, 'page': DRILL_PAGE}

    def _drill_long_out(self, cur, params, names, offset):
        """What the reorder page's card counts, every one of them: the
        same `_long_out` over the speed window ending `end`."""
        _ = self.env._
        end = self._day_param(params, 'end')
        if not end:
            raise UserError(_("This list needs %s.", 'end'))
        rows = self._long_out_rows(cur, {'complete': end}, params.get('stores'), names)
        value = sum(r['value_a_day'] or 0 for r in rows)
        return {'title': _("%(count)s store items out more than %(days)s days and still asked for: they sold %(value)s "
                           "a day on the shelf before they ran out", count=f'{len(rows):,}', days=SPEED_DAYS,
                           value=_money(value)),
                'columns': self._long_out_columns(), 'rows': rows[offset:offset + DRILL_PAGE], 'total': len(rows),
                'offset': offset, 'page': DRILL_PAGE}

    # ------------------------------------------------------------------ supplier balances

    def _drill_supplier_balances(self, cur, params, names, offset):
        """What True5 holds against each supplier as of the newest backup, the whole company whatever
        branch is chosen: the opening balance, the debit and the credit as True5 keeps them, and what
        they leave owed (core/sql.py SUPPLIER_BALANCES). `side` 'owed' lists the suppliers owed
        something, 'ahead' the ones paid ahead; `supp_id` one supplier."""
        _ = self.env._
        if not self._mirror_has(cur, 'supplier_balance'):
            raise UserError(_("The sales mirror holds no supplier balances yet: the agent brings them on its "
                              "next sync."))
        side = params.get('side')
        if side not in BALANCE_SIDES:
            raise UserError(_("Unknown drill %s.", side))
        where = [BALANCE_SIDES[side]]
        if 'supp_id' in params:
            where.append('supp_id = %(supp)s')
        args = {'supp': params.get('supp_id'), 'limit': DRILL_PAGE, 'offset': offset}
        base = f"FROM ({SUPPLIER_BALANCES}) b WHERE {' AND '.join(where)}"
        cur.execute(f"SELECT count(*), coalesce(sum(owed), 0) {base}", args)
        total, owed = cur.fetchone()
        cur.execute(f"""
            SELECT supp_id, start_balance, debit, credit, owed, purchases, purchase_returns, credit_limit
            {base} ORDER BY owed DESC, supp_id LIMIT %(limit)s OFFSET %(offset)s""", args)
        found = cur.fetchall()
        suppliers = self._supplier_names(cur)
        cur.execute("SELECT max(snap_day) FROM supplier_balance_day")
        day = cur.fetchone()[0]
        rows = [{
            'supplier': suppliers.get(supp, str(supp)), 'start': _num(start), 'debit': _num(debit),
            'credit': _num(credit), 'owed': _num(value), 'bought': _num(bought), 'returned': _num(returned),
            'limit': _num(limit),
        } for supp, start, debit, credit, value, bought, returned, limit in found]
        return {'title': _("%(count)s suppliers as True5 had them on %(day)s, %(value)s owed",
                           count=f'{total:,}', day=day or '—', value=_money(owed)),
                'columns': [_column('supplier', _("Supplier"), 'text'),
                            _column('start', _("Opening balance"), 'money'),
                            _column('credit', _("Credit (bought on account)"), 'money'),
                            _column('debit', _("Debit (paid and returned)"), 'money'),
                            _column('owed', _("Owed now"), 'money'),
                            _column('bought', _("Purchases in True5"), 'money'),
                            _column('returned', _("Returns in True5"), 'money'),
                            _column('limit', _("Credit limit"), 'money')],
                'rows': rows, 'total': total, 'offset': offset, 'page': DRILL_PAGE}

    def _drill_supplier_raises(self, cur, params, names, offset):
        """Every purchase price a supplier raised in the period, the largest raise first, a page at a
        time: what the «Purchase prices raised» card counts, past the SUPPLIER_RAISES its table shows
        (features/changes.py `_supplier_raises`)."""
        _ = self.env._
        start, end = self._dates(params)
        stores = params.get('stores')
        total, found = self._supplier_raises(cur, start, end, stores, DRILL_PAGE, offset)
        rows = self._supplier_raise_rows(cur, found, names, stores, {'start': start, 'end': end})
        return {'title': _("%(count)s purchase prices a supplier raised, %(start)s to %(end)s, in %(where)s",
                           count=f'{total:,}', start=start, end=end, where=self._where_label(stores, names)),
                'columns': self._supplier_raise_columns(), 'rows': rows, 'total': total, 'offset': offset,
                'page': DRILL_PAGE}
