"""The drills down to the sale line: the lines behind an odd value, a price, a discount or a margin,
and the lines sold under the price of their day told apart as offers or cashiers' discounts."""
from odoo import models
from odoo.exceptions import UserError

from ..core.sections import _column, _drill, _num
from ..core.sql import DRILL_PAGE, PRICE_TOLERANCE, REAL_COST, below_price, line_vat, paid_at
from .common import _money

ODD_KINDS = ('below_cost', 'big_discount', 'big_qty', 'no_price', 'negative_qty', 'bad_cost')
# 'margin' lists the sale lines with a real cost, with their sales before tax, their own cost and
# the margin between them: the lines behind a margin (`_margins`). A line whose cost is missing is
# 'bad_cost', counted by its sales before tax, which is what the margin leaves out.
LINE_KINDS = ODD_KINDS + ('below_price', 'discounted', 'margin')


class RetailSmartSalesLineDrills(models.AbstractModel):
    _inherit = 'retail.smart.sales'

    # ------------------------------------------------------------------ sale lines

    def _drill_lines(self, cur, params, names, offset):
        _ = self.env._
        start, end = self._dates(params)
        stores = params.get('stores')
        kind = params.get('kind', 'all')
        if kind not in LINE_KINDS + ('all',):
            raise UserError(_("Unknown drill %s.", kind))
        args = {'start': start, 'end': end, 'stores': stores, 'tol': PRICE_TOLERANCE,
                'cashier': params.get('cashier_id'), 'item': params.get('item_id'), 'unit': params.get('unit_id'),
                'price': params.get('price'), 'vat': self._number_param(params, 'vat'),
                'limit': DRILL_PAGE, 'offset': offset}
        inside = ''
        if args['item']:
            inside += ' AND l.item_id = %(item)s'
        if args['vat'] is not None:
            inside += f' AND round({line_vat()} * 100, 2) = %(vat)s'
        if args['unit']:
            inside += ' AND l.unit_id = %(unit)s'
        if kind in ODD_KINDS:
            inside += ' AND ' + self._odd_where(kind)
        if kind == 'margin':
            inside += ' AND ' + REAL_COST
        outside = ['TRUE']
        if kind == 'below_price':
            outside.append(below_price())
        if kind == 'discounted':
            outside.append('disc > 0')
        cashier = self._cashier_condition(params, 'cashier_id')
        if cashier:
            outside.append(cashier)
        if args['price'] is not None:
            outside.append(f"{paid_at()} = %(price)s")
        margin = kind == 'margin'
        # A margin and a missing cost take the returned lines off, as `_margins` does.
        signed = kind in ('margin', 'bad_cost')
        measure = {
            'below_price': "(list_price - paid) * qty", 'discounted': "disc",
            'below_cost': "(cost - paid_ex_tax) * qty", 'margin': "sign * (ex_tax - qty * cost)",
            'bad_cost': "sign * ex_tax",
        }.get(kind, "abs(net_value)" if kind in ODD_KINDS else "net_value")
        # The odd-value checks count every sale line, a zero or negative quantity included; a margin
        # and a missing cost never read one as money.
        priced = self._day_priced(stores, inside, any_qty=kind in ODD_KINDS and kind != 'bad_cost',
                                  returns=signed)
        where = ' AND '.join(outside)
        cur.execute(f"WITH {priced} SELECT count(*), coalesce(sum({measure}), 0) FROM priced WHERE {where}", args)  # nosec B608 # SQL constants only; values are %(name)s params
        total, value = cur.fetchone()
        cur.execute(f"""
            WITH {priced}
            SELECT month, sth_id, sold_at, sto_id, cashier_id, doc_no, item_id, unit_id, qty, price, list_price,
                   paid, cost, disc, {measure}, sign * ex_tax, sign * qty * coalesce(cost, 0), sign * net_value,
                   sign * qty * coalesce(cost_vat, 0), cost_vat, vat_rate, sign
            FROM priced WHERE {where}
            ORDER BY {measure} DESC NULLS LAST, sold_at DESC, month DESC, sth_id DESC, line_no
            LIMIT %(limit)s OFFSET %(offset)s""", args)  # nosec B608 # SQL constants only; values are %(name)s params
        found = cur.fetchall()
        info = self._items_info(cur, {r[6] for r in found})
        units = self._units(cur)
        cashiers = self._cashier_names(cur)
        rows = [{
            'at': at.strftime('%Y-%m-%d %H:%M'), 'branch': names.get(sto, str(sto)),
            'cashier': cashiers.get(cid, str(cid)) if cid else '', 'doc_no': no,
            'item': info.get(item, {}).get('name'), 'item_code': info.get(item, {}).get('code'),
            'unit': units.get(unit, ''), 'qty': _num(qty, 3),
            'price': _num(price), 'list_price': _num(list_price), 'paid': _num(paid),
            # On a margin, a line's cost is what it cost in all, as the margin pages count it.
            'cost': _num(cost_value if margin else cost), 'ex_tax': _num(ex_tax),
            'sales_vat': _num(sales_vat), 'cost_vat': _num(cost_vat_value if margin else cost_vat),
            'vat_rate': _num(rate * 100, 0) if rate is not None else None,
            'discount': _num(disc), 'value': _num(measure_value),
            'badges': {'qty': _("Returned")} if sign < 0 else {},
            'drill': _drill('invoice', month=m, sth_id=sth),
        } for (m, sth, at, sto, cid, no, item, unit, qty, price, list_price, paid, cost, disc, measure_value, ex_tax,
               cost_value, sales_vat, cost_vat_value, cost_vat, rate, sign) in found]
        columns = [_column('at', _("Time"), 'text'), _column('branch', _("Branch"), 'text'),
                   _column('cashier', _("Cashier"), 'text'), _column('doc_no', _("Invoice no."), 'text'),
                   _column('item', _("Item"), 'text'), _column('unit', _("Unit"), 'text'),
                   _column('qty', _("Quantity"), 'num'), _column('price', _("Line price"), 'money')]
        vat_columns = [_column('vat_rate', _("VAT %"), 'pct'), _column('sales_vat', _("Sales with VAT"), 'money'),
                       _column('cost_vat', _("Cost with VAT"), 'money')]
        if margin:
            columns += [_column('ex_tax', _("Sales before tax"), 'money'),
                        # A line sold below its cost has a margin below zero: signed.
                        _column('cost', _("Cost without VAT"), 'money'),
                        _column('value', _("Margin"), 'signed_money'),
                        *vat_columns]
        else:
            columns += [_column('list_price', _("Price of the day"), 'money'),
                        _column('paid', _("Paid a unit before tax"), 'money'),
                        _column('cost', _("Cost without VAT"), 'money'),
                        _column('discount', _("Discount"), 'money'),
                        _column('value', _("Sales before tax") if kind == 'bad_cost' else _("Counted"), 'money')]
            if kind in ('bad_cost', 'below_cost'):
                columns += [vat_columns[0], vat_columns[2]]
        # Portrait paper: when, where, which invoice and item, and the money.
        printed = (['at', 'branch', 'doc_no', 'item', 'qty', 'ex_tax', 'cost', 'value'] if margin
                   else ['at', 'branch', 'cashier', 'doc_no', 'item', 'qty', 'list_price', 'paid', 'discount', 'value'])
        return {'title': _("%(count)s lines, %(value)s", count=f'{total:,}', value=_money(value)),
                'columns': columns, 'rows': rows, 'total': total, 'offset': offset, 'page': DRILL_PAGE,
                'print': printed}

    # ------------------------------------------------------------------ offers and cashiers' discounts

    def _drill_offer_lines(self, cur, params, names, offset):
        """The sale lines under the price of their day, told apart as the discounts page tells them
        (owner, D2): `offer` true lists the offers, false the cashiers' own discounts, none both.
        Like the page, the price points are read over every store and the lines then kept to the
        stores asked, so the list adds up to the figure that opened it. `item_ids` keeps a list of
        items, our products for one."""
        _ = self.env._
        start, end = self._dates(params)
        stores = params.get('stores')
        args = {'start': start, 'end': end, 'stores': stores, 'tol': PRICE_TOLERANCE,
                'cashier': params.get('cashier_id'), 'item': params.get('item_id'), 'unit': params.get('unit_id'),
                'ids': params.get('item_ids'), 'offer': params.get('offer'), 'limit': DRILL_PAGE, 'offset': offset}
        inside = ''
        if args['item']:
            inside += ' AND l.item_id = %(item)s'
        if args['ids'] is not None:
            inside += ' AND l.item_id = ANY(%(ids)s)'
        if args['unit']:
            inside += ' AND l.unit_id = %(unit)s'
        where = ['offer IS NOT NULL']
        if args['offer'] is not None:
            where.append('offer = %(offer)s')
        if stores is not None:
            where.append('sto_id = ANY(%(stores)s)')
        cashier = self._cashier_condition(params, 'cashier_id')
        if cashier:
            where.append(cashier)
        where = ' AND '.join(where)
        classified = self._day_priced(None, inside, points=True)
        measure = "(list_price - paid) * qty"
        cur.execute(f"WITH {classified} SELECT count(*), coalesce(sum({measure}), 0) FROM classified WHERE {where}",  # nosec B608 # SQL constants only; values are %(name)s params
                    args)
        total, value = cur.fetchone()
        cur.execute(f"""
            WITH {classified}
            SELECT month, sth_id, sold_at, sto_id, cashier_id, doc_no, item_id, unit_id, qty, price, list_price,
                   paid, cost, disc, {measure}
            FROM classified WHERE {where}
            ORDER BY {measure} DESC, sold_at DESC, month, sth_id, line_no LIMIT %(limit)s OFFSET %(offset)s""", args)  # nosec B608 # SQL constants only; values are %(name)s params
        found = cur.fetchall()
        info = self._items_info(cur, {r[6] for r in found})
        units = self._units(cur)
        cashiers = self._cashier_names(cur)
        rows = [{
            'at': at.strftime('%Y-%m-%d %H:%M'), 'branch': names.get(sto, str(sto)),
            'cashier': cashiers.get(cid, str(cid)) if cid else '', 'doc_no': no,
            'item': info.get(item, {}).get('name'), 'item_code': info.get(item, {}).get('code'),
            'unit': units.get(unit, ''), 'qty': _num(qty, 3),
            'price': _num(price), 'list_price': _num(list_price), 'paid': _num(paid), 'cost': _num(cost),
            'discount': _num(disc), 'value': _num(measure_value),
            'drill': _drill('invoice', month=m, sth_id=sth),
        } for m, sth, at, sto, cid, no, item, unit, qty, price, list_price, paid, cost, disc, measure_value in found]
        return {'title': _("%(count)s lines, %(value)s", count=f'{total:,}', value=_money(value)),
                'columns': [_column('at', _("Time"), 'text'), _column('branch', _("Branch"), 'text'),
                            _column('cashier', _("Cashier"), 'text'), _column('doc_no', _("Invoice no."), 'text'),
                            _column('item', _("Item"), 'text'), _column('unit', _("Unit"), 'text'),
                            _column('qty', _("Quantity"), 'num'), _column('price', _("Line price"), 'money'),
                            _column('list_price', _("Price of the day"), 'money'),
                            _column('paid', _("Paid a unit"), 'money'), _column('cost', _("Cost"), 'money'),
                            _column('discount', _("Discount"), 'money'), _column('value', _("Counted"), 'money')],
                'rows': rows, 'total': total, 'offset': offset, 'page': DRILL_PAGE,
                'print': ['at', 'branch', 'cashier', 'doc_no', 'item', 'qty', 'list_price', 'paid', 'discount',
                          'value']}
