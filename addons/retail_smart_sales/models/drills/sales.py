"""The drills behind the sales figures: the branches, a branch day by day, the invoices and one
invoice."""
from odoo import models
from odoo.exceptions import UserError

from ..core.sections import _column, _drill, _fmt_pct, _num, _pct, _share
from ..core.sql import COST, DRILL_PAGE, RETURN, SALE, line_vat, vat_join
from .common import _money


class RetailSmartSalesSalesDrills(models.AbstractModel):
    _inherit = 'retail.smart.sales'

    # ------------------------------------------------------------------ branches and days

    def _drill_branches(self, cur, params, names, offset):
        """The branches behind a sales figure. With `compare`, each against the window the page
        compared with, `prev_start`..`prev_end` as _period worked it out (`_compared_days`): the card's
        own days, sent with it, never worked out again here."""
        _ = self.env._
        start, end = self._dates(params)
        stores = params.get('stores')
        now = self._store_totals(cur, start, end, stores)
        compare = params.get('compare')
        before = {}
        if compare:
            prev_start, prev_end = self._dates({'start': params.get('prev_start'), 'end': params.get('prev_end')})
            before = self._store_totals(cur, prev_start, prev_end, stores)
        parts = self._sales_parts(cur, start, end, stores, now)
        rows = []
        for sto in sorted(set(now) | set(before), key=lambda s: -((now.get(s) or {}).get('net') or 0)):
            n = now.get(sto) or {'net': 0, 'invoices': 0, 'returns': 0, 'card': 0, 'cash': 0, 'other': 0, 'gross': 0}
            paid = (n['card'] or 0) + (n['cash'] or 0) + (n['other'] or 0)
            row = {
                'branch': names.get(sto, str(sto)), 'net': _num(n['net']), 'invoices': n['invoices'],
                'ticket': _num(n['net'] / n['invoices']) if n['invoices'] else None,
                'returns': _num(n['returns']), 'card_pct': _share(n['card'], paid),
                **self._parts_row(parts.get(sto)),
                'cash': _num(n['cash']), 'card': _num(n['card']), 'other': _num(n['other']),
                'drill': _drill('branch_days', sto_id=sto, start=start, end=end),
                'drills': {'branch': _drill('branch', sto_id=sto, start=start, end=end),
                           **self._parts_drills(start, end, [sto])},
            }
            if compare:
                b = before.get(sto) or {}
                row.update({'before': _num(b.get('net') or 0), 'growth': _pct(n['net'], b.get('net'))})
                row['drills'].update({'before': _drill('branch_days', sto_id=sto, start=prev_start, end=prev_end),
                                      'growth': None})
            rows.append(row)
        columns = [_column('branch', _("Branch"), 'text'), _column('net', _("Net sales"), 'money')]
        if compare:
            compared = self._compared({'start': start, 'end': end, 'prev_start': prev_start,
                                       'prev_end': prev_end})['title']
            columns += [_column('before', compared, 'money'), _column('growth', _("Growth"), 'delta')]
        # 'other' is named as the payment card's part that opens this list (features/charts.py,
        # `_payments`): which of True5's payment types is on account is not known yet.
        columns += [_column('invoices', _("Invoices"), 'int'), _column('ticket', _("Average invoice"), 'money'),
                    *self._parts_columns(), _column('card_pct', _("Card"), 'pct'),
                    _column('cash', _("Cash"), 'signed_money'), _column('card', _("Paid by card"), 'money'),
                    _column('other', _("Wallets and on account"), 'money')]
        # Summed before rounding, as the card that opened it was: rows rounded to the piastre first
        # can miss it by a piastre a branch.
        total = self._sum(now, 'net')
        if compare:
            title = _("%(count)s branches, %(value)s, %(start)s to %(end)s, compared with %(prev_start)s to "
                      "%(prev_end)s", count=len(rows), value=_money(total), start=start, end=end,
                      prev_start=prev_start, prev_end=prev_end)
        else:
            title = _("%(count)s branches, %(value)s, %(start)s to %(end)s", count=len(rows), value=_money(total),
                      start=start, end=end)
        return {'title': title, 'columns': columns, 'rows': rows, 'total': len(rows), 'offset': 0,
                'sub': self._parts_sub()}

    def _parts_row(self, part):
        """A row's share of `_sales_parts`: what its net is made of."""
        part = part or {}
        return {key: _num(part.get(key) or 0) for key in ('list_ex', 'discount', 'vat', 'rounding', 'net_ex')}

    @staticmethod
    def _parts_drills(start, end, stores):
        """The parts open the lines that make them; the VAT and the rounding are worked out."""
        return {'list_ex': None, 'vat': None, 'rounding': None, 'net_ex': None,
                'discount': _drill('lines', kind='discounted', stores=stores, start=start, end=end)}

    def _parts_columns(self):
        _ = self.env._
        return [_column('list_ex', _("At list price before tax"), 'money'),
                _column('discount', _("Discounts"), 'money'), _column('vat', _("VAT"), 'money'),
                _column('returns', _("Returns with VAT"), 'money'),
                _column('rounding', _("Receipt rounding"), 'signed_money'),
                _column('net_ex', _("Net before tax"), 'money')]

    def _parts_sub(self):
        return self.env._("net sales = at list price before tax − discounts + VAT − returns with VAT + receipt "
                          "rounding; the cash is net of the refunds paid out")

    def _drill_branch_days(self, cur, params, names, offset):
        _ = self.env._
        start, end = self._dates(params)
        sto = self._number_param(params, 'sto_id', int, required=True)
        cur.execute("""
            SELECT business_day, net_sales, sales_count, return_value, card_value, cash_value, other_value, sales_value
            FROM sales_day_store WHERE sto_id = %s AND business_day BETWEEN %s AND %s
            ORDER BY business_day DESC""", (sto, start, end))
        found = cur.fetchall()
        parts = self._sales_parts(cur, start, end, [sto], {(sto, d): {'net': n, 'returns': r, 'gross': g}
                                                         for d, n, c, r, card, cash, other, g in found}, by_day=True)
        # A day opens its sale invoices, which its count is; its net opens them with the returns
        # taken off, and its returns the returns. An average or a share has no rows of its own.
        rows = [{
            'day': d.isoformat(), 'net': _num(n), 'invoices': c, 'ticket': _num(n / c) if c else None,
            'returns': _num(r), 'card_pct': _share(card, (card or 0) + (cash or 0) + (other or 0)),
            **self._parts_row(parts.get((sto, d))),
            'cash': _num(cash), 'card': _num(card), 'other': _num(other),
            'drills': {'net': _drill('invoices', start=d, end=d, stores=[sto]),
                       'returns': _drill('invoices', start=d, end=d, stores=[sto], doc_type=RETURN),
                       'ticket': None, 'card_pct': None, 'cash': None, 'card': None, 'other': None,
                       **self._parts_drills(d, d, [sto])},
            'drill': _drill('invoices', start=d, end=d, stores=[sto], doc_type=SALE),
        } for d, n, c, r, card, cash, other, g in found]
        return {'title': _("%(branch)s, day by day", branch=names.get(sto, sto)),
                'columns': [_column('day', _("Day"), 'date'), _column('net', _("Net sales"), 'money'),
                            _column('invoices', _("Invoices"), 'int'), _column('ticket', _("Average invoice"), 'money'),
                            *self._parts_columns(), _column('card_pct', _("Card"), 'pct'),
                            _column('cash', _("Cash"), 'signed_money'), _column('card', _("Paid by card"), 'money'),
                            _column('other', _("Wallets and on account"), 'money')],
                'rows': rows, 'total': len(rows), 'offset': 0, 'sub': self._parts_sub()}

    def _drill_branch(self, cur, params, names, offset):
        """One branch at a glance: where it stands among the
        branches, its sales and its margin, its best items at today's price there, its best
        departments, the items it charges a price of its own for, and how many items it sells with a
        balance not typed in yet -- a count, never money. Every branch name opens it."""
        _ = self.env._
        start, end = self._dates(params)
        sto = self._number_param(params, 'sto_id', int, required=True)
        name = names.get(sto, str(sto))
        totals = self._store_totals(cur, start, end, None)
        ranked = sorted(totals, key=lambda s: -(totals[s]['net'] or 0))
        mine = totals.get(sto) or {'net': 0, 'invoices': 0}
        margin = self._margins(cur, start, end, [sto]).get(sto)
        cur.execute(f"SELECT count(*) FROM {self._netted_stock(cur)} stock_item WHERE sto_id = %s AND balance < 0",  # nosec B608 # SQL constants only; values are %(name)s params
                    (sto,))
        unrecorded = cur.fetchone()[0]
        args = {'start': start, 'end': end, 'stores': [sto]}
        cur.execute("""
            SELECT s.item_id, sum(s.sales_value - s.return_value), sum(s.sold_qty - s.returned_qty)
            FROM sales_day_item s
            WHERE s.sto_id = %(sto)s AND s.business_day BETWEEN %(start)s AND %(end)s
            GROUP BY 1 HAVING sum(s.sales_value - s.return_value) > 0 ORDER BY 2 DESC""", {**args, 'sto': sto})
        sold = cur.fetchall()
        cur.execute("""
            SELECT DISTINCT ON (item_id) item_id, unit_id FROM sales_day_item
            WHERE sto_id = %(sto)s AND business_day BETWEEN %(start)s AND %(end)s AND item_id = ANY(%(ids)s)
            GROUP BY item_id, unit_id ORDER BY item_id, sum(sold_qty) DESC""",
                    {**args, 'sto': sto, 'ids': [i for i, *_r in sold]})
        unit_of = dict(cur.fetchall())
        prices = self._prices_today(cur, [i for i, *_r in sold])
        info = self._items_info(cur, [i for i, *_r in sold[:15]] + [i for i, *_r in sold if (i, unit_of.get(i), sto) in prices])

        def priced(item):
            chain, own = prices.get((item, unit_of.get(item))), prices.get((item, unit_of.get(item), sto))
            # A price row True5 saved without a price says nothing: it is neither price.
            own = own if own and own[0] is not None else None
            chain = chain if chain and chain[0] is not None else None
            here = own or chain
            differs = bool(own and chain and round(float(own[0]), 2) != round(float(chain[0]), 2))
            return (_num(here[0]) if here else None), (_num(chain[0]) if chain and differs else None)

        def item_row(item, net, qty):
            here, chain = priced(item)
            return {'name': info.get(item, {}).get('name') or str(item), 'item_code': info.get(item, {}).get('code'),
                    'net': _num(net, 0), 'qty': _num(qty, 3), 'price_today': here, 'chain_price': chain,
                    # Another price for the chain: the same item at two prices today.
                    'pills': {'price_today': _("Two prices")} if chain is not None else {},
                    'titles': {'price_today': _("The chain's price is %(price)s", price=_money(chain))}
                    if chain is not None else {},
                    'drills': {'price_today': None, 'chain_price': None},
                    'drill': _drill('item', item_id=item, start=start, end=end, stores=[sto])}

        best = [item_row(*row) for row in sold[:15]]
        own_price = [item_row(*row) for row in sold if priced(row[0])[1] is not None][:15]
        cur.execute("""
            SELECT i.dept_id, max(c.name), sum(s.sales_value - s.return_value)
            FROM sales_day_item s JOIN item i ON i.item_id = s.item_id
            LEFT JOIN item_class c ON c.level = 'dept' AND c.class_id = i.dept_id
            WHERE s.sto_id = %(sto)s AND s.business_day BETWEEN %(start)s AND %(end)s
            GROUP BY 1 ORDER BY 3 DESC LIMIT 8""", {**args, 'sto': sto})
        depts = [{'name': (dname or '').strip() or _("No department"), 'net': _num(v, 0),
                  'share': _share(v, mine['net']),
                  'drill': _drill('dept_items', dept_id=dept, start=start, end=end, stores=[sto])}
                 for dept, dname, v in cur.fetchall()]
        rank = ranked.index(sto) + 1 if sto in ranked else None
        facts = [
            {'key': 'rank', 'label': _("Among the branches"), 'kind': 'text',
             'value': _("%(rank)s of %(count)s", rank=rank, count=len(ranked)) if rank else None,
             # Excel: two figures, never «1 of 3» in one cell.
             'excel': [(_("Rank among the branches"), rank, 'int'), (_("Branches ranked"), len(ranked), 'int')]},
            {'key': 'net', 'label': _("Net sales"), 'value': _num(mine['net'], 0), 'kind': 'amount',
             'sub': _("%(count)s invoices", count=mine['invoices'] or 0),
             'drill': _drill('branch_days', sto_id=sto, start=start, end=end)},
            {'key': 'margin', 'label': _("Margin"), 'value': self._margin_pct(margin), 'kind': 'pct'},
            {'key': 'unrecorded', 'label': _("Selling with a balance not typed in"), 'value': unrecorded,
             'kind': 'int', 'sub': _("items, not money")},
        ]
        # The drill screen: the branch's sales against the days its page compared them with
        # (`_drill_period`), Zaki's strip on it, and its departments as bars with their margin. No
        # growth on a day still being sold, nor for a branch that opened after those days began: the
        # pages show neither.
        p = self._drill_period(cur, params, start, end)
        before = self._store_totals(cur, p['prev_start'], p['prev_end'], [sto])
        net_before = (before.get(sto) or {}).get('net') or 0
        compare = not p['partial'] and sto in self._comparable(cur, p['prev_start'])
        growth = _pct(mine['net'], net_before) if compare and net_before > 0 else None
        if growth is not None:
            facts[1]['sub'] = _("%(count)s invoices · %(arrow)s %(pct)s %(vs)s",
                                count=mine['invoices'] or 0, arrow='▲' if growth >= 0 else '▼',
                                pct=_fmt_pct(abs(growth)), vs=self._compared(p)['vs'])
            facts[1]['tone'] = 'good' if growth >= 0 else 'bad'
        facts.insert(2, {'key': 'ticket', 'label': _("Average invoice"),
                         'value': _num(mine['net'] / mine['invoices']) if mine['invoices'] else None, 'kind': 'money'})
        if margin:
            facts.insert(3, {'key': 'profit', 'label': _("Profit without VAT"), 'value': _num(margin['margin'], 0),
                             'kind': 'signed_amount',
                             'sub': _("margin %(pct)s", pct=_fmt_pct(self._margin_pct(margin)))})
        # The departments as its best departments above and the departments page read them, which
        # is what each bar's dept_items adds up: an item missing from the item list in neither.
        dept_margins = self._margins(cur, start, end, [sto], group='i.dept_id',
                                     join='JOIN item i ON i.item_id = l.item_id')
        cur.execute("""
            SELECT i.dept_id, sum(s.sales_value - s.return_value) FROM sales_day_item s
            JOIN item i ON i.item_id = s.item_id
            WHERE s.sto_id = %(sto)s AND s.business_day BETWEEN %(start)s AND %(end)s GROUP BY 1""",
                    {**args, 'sto': sto})
        dept_net = {d: float(v or 0) for d, v in cur.fetchall()}
        dept_names = self._class_names(cur, 'dept')
        top = max(dept_net.values(), default=0) or 1
        bars = [{'label': dept_names.get(d) or _("No department"), 'value': _num(v, 0),
                 'share': round(max(v, 0) / top * 100, 1), 'margin': self._margin_pct(dept_margins.get(d)),
                 'drill': _drill('dept_items', dept_id=d, start=start, end=end, stores=[sto])}
                for d, v in sorted(dept_net.items(), key=lambda kv: -kv[1])[:8]]
        alerts = [a for a in self._alert_branch_drops(cur, end, [sto], names)]
        alerts += self._alert_old_prices(cur, end, [sto], names)[:3]
        alerts += self._alert_negative_selling(cur, end, [sto])
        lead = best[0]['name'] if best else None
        top_dept = depts[0]['name'] if depts else None
        zaki = _("%(branch)s is %(rank)s of %(count)s branches in these days; it sells %(item)s most, and %(dept)s "
                 "is its strongest department.", branch=name, rank=rank or '—', count=len(ranked),
                 item=lead or '—', dept=top_dept or '—')
        item_columns = [_column('name', _("Item"), 'text'), _column('net', _("Net sales"), 'amount'),
                        _column('qty', _("Quantity"), 'num'), _column('price_today', _("Price today here"), 'money')]
        return {
            'title': _("%(branch)s at a glance", branch=name), 'facts': facts, 'zaki': zaki,
            'alerts': self._for_viewer(alerts), 'bars': bars,
            'columns': item_columns, 'rows': best, 'total': len(best), 'offset': 0,
            'extra': [
                {'title': _("Its best departments"), 'rows': depts,
                 'columns': [_column('name', _("Department"), 'text'), _column('net', _("Net sales"), 'amount'),
                             _column('share', _("Of the branch"), 'pct')]},
                {'title': _("Items at a price of its own here"), 'rows': own_price,
                 'columns': item_columns[:2] + [_column('price_today', _("Price today here"), 'money'),
                                                _column('chain_price', _("The chain's price"), 'money')],
                 'empty': _("Every item sells here at the chain's price.")},
            ],
        }

    # ------------------------------------------------------------------ invoices

    def _drill_invoices(self, cur, params, names, offset):
        """Invoices of one `doc_type`, or of both: then a return counts against the sales (its net
        and its item figures negative), so the list adds up to a net with the returns taken off.
        With `item_id` (and `unit_id`) the total is that item's own lines, not the whole baskets it
        was in. `item_ids` keeps the invoices carrying every one of them, `dept_id` those carrying
        an item of the department, and `discounted` those with a discount typed on a line sold."""
        _ = self.env._
        start, end = self._dates(params)
        stores = params.get('stores')
        item_ids = self._ids_param(params, 'item_ids') or []
        number = {key: self._number_param(params, key, int)
                  for key in ('doc_type', 'cashier_id', 'item_id', 'unit_id', 'hour', 'dept_id')}
        args = {'start': start, 'end': end, 'stores': stores, 'doc_type': number['doc_type'],
                'cashier': number['cashier_id'], 'item': number['item_id'], 'unit': number['unit_id'],
                'hour': number['hour'], 'dept': number['dept_id'], 'limit': DRILL_PAGE, 'offset': offset}
        unit = "AND unit_id = %(unit)s " if args['unit'] else ''
        item_join = ("JOIN (SELECT month, sth_id, sum(qty) AS q, sum(net_value) AS v, max(price) AS pr "
                     "FROM invoice_line WHERE item_id = %(item)s AND business_day BETWEEN %(start)s AND %(end)s "
                     f"{unit}GROUP BY 1, 2) x ON x.month = i.month AND x.sth_id = i.sth_id") if args['item'] else ''
        signed = not args['doc_type']
        sign = f"CASE WHEN i.doc_type = {RETURN} THEN -1 ELSE 1 END * " if signed else ''
        carries = " AND EXISTS (SELECT 1 FROM invoice_line t {} WHERE t.month = i.month AND t.sth_id = i.sth_id AND {})"
        args.update({f'carried_{n}': item for n, item in enumerate(item_ids)})
        together = ''.join(carries.format('', f't.item_id = %(carried_{n})s') for n in range(len(item_ids)))
        if 'dept_id' in params:
            together += carries.format('JOIN item d ON d.item_id = t.item_id', 'd.dept_id = %(dept)s'
                                       if args['dept'] is not None else 'd.dept_id IS NULL')
        if params.get('discounted'):
            # As the discounts page counts them: a line sold, with a discount on it or its share of
            # the receipt's.
            together += carries.format('', 't.qty > 0 AND coalesce(t.disc_value, 0) + coalesce(t.head_disc, 0) > 0')
        cashier = self._cashier_condition(params, 'i.cashier_id')
        where = f"""
            WHERE i.business_day BETWEEN %(start)s AND %(end)s {self._where_store(stores, 'i.sto_id')}
              {'AND i.doc_type = %(doc_type)s' if args['doc_type'] else ''}
              {'AND ' + cashier if cashier else ''}
              {'AND extract(hour FROM i.sold_at) = %(hour)s' if args['hour'] is not None else ''}
              {together}"""
        measure = 'x.v' if args['item'] else 'i.net_value'
        cur.execute(f"SELECT count(*), coalesce(sum({sign}{measure}), 0) FROM invoice i {item_join} {where}", args)  # nosec B608 # SQL constants only; values are %(name)s params
        total, value = cur.fetchone()
        extra = ", x.q, x.v, x.pr" if args['item'] else ", NULL, NULL, NULL"
        # The invoice's own key settles the ties of a minute: a sort with ties is not the same order
        # from one page to the next (DRILL_PAGE), and rows would repeat while others never show.
        cur.execute(f"""
            SELECT i.month, i.sth_id, i.sold_at, i.sto_id, i.cashier_id, c.name, i.doc_no, i.doc_type,
                   i.net_value, i.head_disc, i.line_disc,
                   coalesce(i.line_tax, 0) + coalesce(i.head_tax, 0) {extra}
            FROM invoice i LEFT JOIN cashier c ON c.user_id = i.cashier_id {item_join} {where}
            ORDER BY i.sold_at DESC, i.month DESC, i.sth_id DESC LIMIT %(limit)s OFFSET %(offset)s""", args)  # nosec B608 # SQL constants only; values are %(name)s params
        rows = []
        for m, sth, at, sto, cid, cname, no, dt, net, hd, ld, vat, q, v, pr in cur.fetchall():
            k = -1 if signed and dt == RETURN else 1
            rows.append({
                'at': at.strftime('%Y-%m-%d %H:%M'), 'branch': names.get(sto, sto),
                'cashier': (cname or '').strip() or (str(cid) if cid else ''), 'doc_no': no,
                'type': _("Return") if dt == RETURN else _("Sale"), 'net': _num(k * net),
                'discount': _num((hd or 0) + (ld or 0)), 'vat': _num(k * (vat or 0)), 'ex_tax': _num(k * ((net or 0) - (vat or 0))),
                'badges': {'qty': _("Returned")} if k < 0 else {},
                'item_qty': _num(k * q) if q is not None else None,
                'item_net': _num(k * v) if v is not None else None, 'item_price': _num(pr),
                'drill': _drill('invoice', month=m, sth_id=sth),
            })
        columns = [_column('at', _("Time"), 'text'), _column('branch', _("Branch"), 'text'),
                   _column('cashier', _("Cashier"), 'text'), _column('doc_no', _("Invoice no."), 'text'),
                   _column('type', _("Type"), 'text'), _column('net', _("Net"), 'money'),
                   _column('discount', _("Discount"), 'money'), _column('vat', _("VAT"), 'money'),
                   _column('ex_tax', _("Net before tax"), 'money')]
        if args['item']:
            columns += [_column('item_qty', _("Item qty"), 'num'), _column('item_price', _("Line price"), 'money'),
                        _column('item_net', _("Item net"), 'money')]
        return {'title': _("%(count)s invoices, %(value)s", count=f'{total:,}', value=_money(value)),
                'columns': columns, 'rows': rows, 'total': total, 'offset': offset, 'page': DRILL_PAGE,
                'print': ['at', 'branch', 'cashier', 'doc_no', 'type', 'net', 'discount', 'item_qty', 'item_net']}

    def _drill_invoice(self, cur, params, names, offset):
        _ = self.env._
        month, sth = params.get('month'), self._number_param(params, 'sth_id', int, required=True)
        cur.execute("""
            SELECT i.doc_no, i.sold_at, i.sto_id, c.name, i.net_value, i.doc_type
            FROM invoice i LEFT JOIN cashier c ON c.user_id = i.cashier_id
            WHERE i.month = %s AND i.sth_id = %s""", (month, sth))
        head = cur.fetchone()
        if not head:
            raise UserError(_("This invoice is no longer in the sales mirror."))
        cur.execute(f"""
            SELECT l.line_no, l.item_id, it.name, u.name, l.qty, l.price, l.disc_value, l.head_disc, l.net_value,
                   {COST}, l.cost, {line_vat()}, coalesce(l.tax_value, 0) + coalesce(l.head_tax, 0)
            FROM invoice_line l {vat_join('l')}
            LEFT JOIN item it ON it.item_id = l.item_id LEFT JOIN unit u ON u.unit_id = l.unit_id
            WHERE l.month = %s AND l.sth_id = %s ORDER BY l.line_no""", (month, sth))  # nosec B608 # SQL constants only; values are %(name)s params
        rows = [{'no': n, 'item': (name or '').strip() or str(i), 'unit': (un or '').strip(), 'qty': _num(q, 3),
                 'price': _num(pr), 'discount': _num((d or 0) + (hd or 0)), 'net': _num(v), 'cost': _num(c),
                 'cost_vat': _num(c_vat), 'vat_rate': _num(rate * 100, 0) if rate is not None else None,
                 'gross': _num((pr or 0) * (q or 0)), 'vat': _num(tax), 'ex_tax': _num((v or 0) - (tax or 0))}
                for n, i, name, un, q, pr, d, hd, v, c, c_vat, rate, tax in cur.fetchall()]
        no, at, sto, cname, net, dt = head
        # Each line: at list price before tax − discount = net before tax, + VAT = net.
        return {'sub': _("each line: at list price before tax − discount = net before tax; + VAT = net"),
                'title': _("%(type)s %(no)s, %(branch)s, %(at)s, %(cashier)s, %(net)s",
                           type=_("Return") if dt == RETURN else _("Invoice"), no=no, branch=names.get(sto, sto),
                           at=at.strftime('%Y-%m-%d %H:%M'), cashier=(cname or '').strip(), net=_money(net)),
                'columns': [_column('no', "#", 'int'), _column('item', _("Item"), 'text'),
                            _column('unit', _("Unit"), 'text'), _column('qty', _("Quantity"), 'num'),
                            _column('price', _("Price before tax"), 'money'),
                            _column('gross', _("At list price before tax"), 'money'),
                            _column('discount', _("Discount"), 'money'), _column('ex_tax', _("Net before tax"), 'money'),
                            _column('vat', _("VAT"), 'money'),
                            _column('net', _("Net"), 'money'), _column('cost', _("Cost without VAT"), 'money'),
                            _column('vat_rate', _("VAT %"), 'pct'), _column('cost_vat', _("Cost with VAT"), 'money')],
                'rows': rows, 'total': len(rows), 'offset': 0,
                'print': ['no', 'item', 'qty', 'price', 'discount', 'vat', 'net', 'cost']}
