"""No money below zero, anywhere: a balance may be below zero -- sold before its
receipt was typed in -- but it is a quantity, never money, and no figure of money on any page, its
sections or the lists its cards open reads below zero. A change between two periods, a gap to a
competitor or a till's difference is a difference, shown signed on purpose (`signed_*`), and a
line the list itself takes off (a return in a list of sales and returns) is marked as such.

The made-up chain of tests/common.py, which already holds Reva 3 below zero at Zayed, plus oil
1,851.401 below zero at Giza at an average cost of 20, a sale line whose True5 cost is below zero
and one sold at a quantity below zero.
"""
from datetime import datetime, time

import psycopg2

from odoo.tests import tagged

from odoo.addons.retail_smart_sales.models.core.model import PAGES

from .common import D_OCT, LAST, SalesMirrorCase

MONEY = {'amount', 'money'}
# October: the made-up chain's September has Giza taking back more than it sold (105 against 70), a
# true net below zero True5's own shift totals carry, kept as it is and asked of the owner apart.
PERIODS = ({'period': 'month'}, {'period': 'today'}, {'period': 'yesterday'},
           {'period': 'custom', 'date_from': '2026-10-01', 'date_to': LAST.isoformat()})


@tagged('post_install', '-at_install')
class TestNoNegativeMoney(SalesMirrorCase):

    @classmethod
    def _fill(cls):
        super()._fill()
        cnx = psycopg2.connect(cls.dsn)
        cur = cnx.cursor()
        cur.execute("INSERT INTO stock_item (sto_id, item_id, balance, avg_cost, last_sale_at) VALUES "
                    "(3, 600, -1851.401, 20, %s)", (datetime.combine(D_OCT, time()),))
        month = f'{D_OCT:%y_%m}'
        for sth, qty, cost, net in ((801, 2, -5, 20), (802, -1, 8, -10)):
            cur.execute("INSERT INTO shift (ps_id, safe_id, start_at, status, business_day, calc_cash, actual_cash) "
                        "VALUES (%s, 1, %s, 1, %s, %s, %s)", (sth, datetime.combine(D_OCT, time(9)), D_OCT, net, net))
            cur.execute("INSERT INTO invoice (month, sth_id, doc_type, status, sto_id, ps_id, cashier_id, doc_no, "
                        "sold_at, business_day, total_value, net_value) VALUES (%s, %s, 51, 1, 3, %s, 63, %s, %s, %s, "
                        "%s, %s)", (month, sth, sth, str(sth), datetime.combine(D_OCT, time(10)), D_OCT, net, net))
            cur.execute("INSERT INTO invoice_line (month, sth_id, line_no, business_day, sto_id, doc_type, item_id, "
                        "unit_id, qty, unit_factor, price, cost, net_value) VALUES (%s, %s, 1, %s, 3, 51, 500, 1, %s, 1, "
                        "10, %s, %s)", (month, sth, D_OCT, qty, cost, net))
            cur.execute("INSERT INTO payment VALUES (%s, %s, 1, %s, 3, 51, 0, %s)", (month, sth, D_OCT, net))
        for table in ('sales_day_store', 'sales_day_hour', 'sales_day_item', 'sales_day_unit'):
            cur.execute(f"DELETE FROM {table} WHERE business_day = %s AND sto_id = 3", (D_OCT,))
        for statement in cls.sink._SUMMARIES:
            cur.execute(statement, (D_OCT, 3) * (statement.count('%s') // 2))
        cur.execute("DELETE FROM stock_day_store WHERE snap_day = %s", (LAST,))
        cur.execute(cls.sink._STOCK_DAY_SUMMARY, (LAST,))
        cnx.commit()
        cnx.close()

    def _below_zero(self, where, kind, value, found):
        if kind in MONEY and isinstance(value, (int, float)) and value < -0.005:
            found.append(f"{where}: {value}")

    # The forecast's «last month» is September's net, Giza's below zero in this chain (see PERIODS).
    SEPTEMBER = {('forecast', 'branches', 'last_month')}

    def _rows(self, where, columns, rows, found):
        page, section = where.split(' ')[0], where.split(' ')[-1]
        kinds = {c[0]: c[2] for c in columns or [] if (page, section, c[0]) not in self.SEPTEMBER}
        for row in rows or []:
            if row.get('badges', {}).get('qty'):
                continue        # a returned line, taken off by the list it is in
            for key, kind in kinds.items():
                self._below_zero(f"{where} {row.get('name') or row.get('item') or row.get('branch')} {key}",
                                 kind, row.get(key), found)

    def test_no_money_figure_is_below_zero(self):
        found = []
        sales = self.env['retail.smart.sales']
        for filters in PERIODS:
            for name in PAGES:
                page = sales.get_page(name, filters)
                where = f"{name} {filters['period']}"
                for kpi in page['kpis']:
                    self._below_zero(f"{where} card {kpi['key']}", kpi.get('kind') or 'money', kpi.get('value'), found)
                    drill = kpi.get('drill')
                    if drill and drill['kind'] not in ('invoices', 'lines', 'offer_lines'):
                        opened = self.drill(drill)
                        self._rows(f"{where} card {kpi['key']} > {drill['kind']}", opened.get('columns'),
                                   opened.get('rows'), found)
                for section in page['sections']:
                    if section.get('kind') == 'table':
                        self._rows(f"{where} {section['key']}", section.get('columns'), section.get('rows'), found)
                    elif section.get('kind') == 'bars':
                        for bar in section.get('rows') or []:
                            for key in ('now', 'prev'):
                                self._below_zero(f"{where} {section['key']} {bar.get('label')} {key}",
                                                 section.get('value_kind') or 'amount', bar.get(key), found)
        self.assertFalse(found, "money below zero:\n" + '\n'.join(found[:60]))

    def test_a_balance_below_zero_reads_as_a_quantity(self):
        item = self.env['retail.smart.sales'].drill('item', {'item_id': 600, 'start': '2026-10-01',
                                                                 'end': LAST.isoformat()})
        balance = next(f for f in item['facts'] if f['key'] == 'balance')
        self.assertEqual(balance['kind'], 'num')
        self.assertIn('not money', balance['label'].lower())
        self.assertIn('receipt', (balance['sub'] or '').lower())
        self.assertEqual(balance['drill']['kind'], 'stock_items')
        self.assertEqual(balance['drill']['params']['filter'], 'any')
        self.assertEqual(balance['tone'], 'warn')
        negatives = self.drill(balance['drill'])
        self.assertTrue(any(r['item'] == 'زيت عباد' for r in negatives['rows']))
        stock = self.env['retail.smart.sales'].get_page('stock', {'period': 'month'})
        self.assertGreaterEqual(next(k for k in stock['kpis'] if k['key'] == 'value')['value'], 0)

    def test_a_balance_below_zero_takes_nothing_off_the_stock(self):
        """goods received on a busy day and not typed in sell below zero, and a
        product below zero can still bring in a lot: it is never counted as money. Giza's stock is its
        sugar (100 × 8) and Reva (5 × 90), the oil 1,851.401 below zero at 20 taking nothing off
        it; the oil's own row shows no value at all; the below-zero list says what it is, never a
        loss, and shows no money but what it sold for."""
        stock = self.page('stock')
        giza = next(r for r in self.section(stock, 'stock')['rows'] if r['name'] == 'الجيزة')
        self.assertEqual(giza['value'], 1250.0)
        self.assertEqual(giza['negative'], 1)
        any_balance = {'kind': 'stock_items', 'params': {'filter': 'any', 'stores': [3], 'item_ids': [600]}}
        [oil] = self.drill(any_balance)['rows']
        self.assertEqual((oil['balance'], oil['value']), (-1851.401, None))
        negatives = self.page('negatives')
        items = self.kpi(negatives, 'items')
        self.assertIn('not typed in', items['sub'])
        opened = self.drill(items['drill'])
        self.assertFalse({c[0] for c in opened['columns']} & {'value', 'avg_cost'})
        self.assertIn('never money', opened['title'])
        money = [c[0] for s in negatives['sections'] if s['kind'] == 'table' for c in s['columns']
                 if c[2] in ('amount', 'money')]
        self.assertEqual(money, ['sold'])
        [note] = [n for n in self.section(negatives, 'advice')['items'] if 'below zero' in n['text']]
        self.assertIn('never a loss', note['text'])
