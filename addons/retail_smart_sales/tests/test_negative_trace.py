"""The owner's three requests of against the made-up chain of tests/common.py and a few
more rows: a product clicked shows the price it last sold at, a balance below zero says how it came
about, and loyalty is a page of its own again.

    oil (600) at Giza (3) 10 bought on 15 September, 4 sent to Zayed the day after, 3 come in from
                            Zayed by a store-to-store note on 3 October, 2 found short at a count
                            that day; 14 sold on 3 October at 30 and 1 taken back. The documents say
                            13 - 14 + 1 - 4 - 2 = -6; True5 says -4: 2 are not in the mirror.
    oil (600) at Zayed (2) no sale of it in the mirror; True5 last sold it at 27.50
    Reva at Zayed (2) sold 2 at 84 on 3 October (tests/common.py) and 1 at 100 on the 4th, never
                            received: the documents say -3, as True5 does.
"""
from datetime import date, datetime, timedelta

from odoo.tests import tagged

from ..models.core.access import DRILL_GROUPS, FULL
from ..models.core.model import HOST, PAGES, PARTS, TABS
from .common import D_MID, D_OCT, LAST
from .test_core import sell
from .test_drills import receipt
from .test_sales_pages import G3Case, rebuild

OIL, REVA = 600, 22773
D_MID1 = D_MID + timedelta(days=1)


def _doc(cur, month, sth, doc_type, sto, day, value, item, qty, to_sto=None):
    at = datetime.combine(day, datetime.min.time())
    cur.execute("INSERT INTO stock_doc (month, sth_id, doc_type, status, sto_id, doc_no, doc_at, doc_day, entered_at, "
                "net_value) VALUES (%s, %s, %s, 1, %s, %s, %s, %s, %s, %s)",
                (month, sth, doc_type, sto, f'T{sth}', at, day, at, value))
    cur.execute("INSERT INTO stock_doc_line (month, sth_id, line_no, doc_day, sto_id, doc_type, item_id, unit_id, qty, "
                "unit_factor, price, cost, net_value, to_sto) "
                "VALUES (%s, %s, 1, %s, %s, %s, %s, 1, %s, 1, 0, 0, %s, %s)",
                (month, sth, day, sto, doc_type, item, qty, value, to_sto))


@tagged('post_install', '-at_install')
class TestOwnerRequests(G3Case):

    @classmethod
    def _more(cls, cur):
        receipt(cur, 801, D_OCT, 3, 51, [(OIL, 14, 30)], hour=10)
        receipt(cur, 802, D_OCT, 3, 17, [(OIL, 1, 30)], hour=11)
        sell(cur, cls.sink, 803, LAST, 2, REVA, 1, 100, 90, hour=20)
        rebuild(cur, cls.sink, D_OCT, 3)
        _doc(cur, '26_09', 50, 2, 3, D_MID, '300', OIL, 10)
        _doc(cur, '26_09', 51, 15, 3, D_MID1, '120', OIL, 4, to_sto=2)
        _doc(cur, '26_10', 52, 19, 3, D_OCT, '-60', OIL, 2)
        _doc(cur, '26_10', 53, 8, 2, D_OCT, '90', OIL, 3, to_sto=3)
        for day, sto in ((D_MID, 3), (D_MID1, 3), (D_OCT, 3), (D_OCT, 2)):
            cur.execute("DELETE FROM stock_doc_day_store WHERE doc_day = %s AND sto_id = %s", (day, sto))
            cur.execute(cls.sink._DOC_SUMMARY, (day, sto, day, sto))
        cur.execute("INSERT INTO stock_item (sto_id, item_id, balance, avg_cost, last_sale_at) "
                    "VALUES (3, %s, -4, 22, %s)", (OIL, datetime.combine(D_OCT, datetime.min.time())))
        cur.execute("UPDATE stock_item SET last_sale_price = 27.5 WHERE sto_id = 2 AND item_id = %s", (OIL,))

    def rows_of(self, drill):
        found = self.drill(drill)
        rows = list(found['rows'])
        while len(rows) < (found['total'] or 0) and found.get('page'):
            rows += self.drill(drill, len(rows))['rows']
        return found, rows

    def item(self, item, **params):
        return self.drill({'kind': 'item', 'params': {'item_id': item, 'start': '2026-10-01',
                                                       'end': D_OCT.isoformat(), **params}})

    # ------------------------------------------------------------------ the last sale price

    def test_a_product_leads_with_the_price_it_last_sold_at(self):
        found = self.item(REVA)
        keys = [c[0] for c in found['columns']]
        self.assertEqual(keys[:5], ['branch', 'unit', 'last_price', 'last_sold_at', 'price_today'])
        zayed = self.row(found['rows'], branch='زايد')
        # 2 at 84 in the period, its average; the newest sale is the 100 of the 4th, after it.
        self.assertEqual((zayed['avg_price'], zayed['last_price'], zayed['price_today']), (84.0, 100.0, 105.0))
        self.assertEqual(zayed['last_sold_at'], '2026-10-04 20:00')
        last = self.drill(zayed['drills']['last_price'])
        self.assertEqual([(r['item'], r['qty'], r['net']) for r in last['rows']],
                         [('ريفا بطاطس درجة تانيه', 1.0, 100.0)])
        giza = self.row(found['rows'], branch='الجيزة')
        self.assertEqual((giza['avg_price'], giza['last_price'], giza['last_sold_at']),
                         (105.0, 105.0, '2026-10-03 18:00'))
        labels = dict((c[0], c[1]) for c in found['columns'])
        self.assertEqual((labels['last_price'], labels['avg_price']),
                         ("Last sale price", "Average sale price in the period"))

    def test_the_last_price_is_the_newest_sale_line_whatever_the_period(self):
        # September: Reva did not sell at Zayed, which still shows what it last paid.
        found = self.item(REVA, start='2026-09-01', end='2026-09-30')
        zayed = self.row(found['rows'], branch='زايد')
        self.assertEqual((zayed['qty'], zayed['avg_price'], zayed['last_price']), (0.0, None, 100.0))
        Sales = self.env['retail.smart.sales']
        with Sales._cursor() as cur:
            cur.execute("SELECT l.net_value / l.qty FROM invoice_line l JOIN invoice i USING (month, sth_id) "
                        "WHERE l.item_id = %s AND l.sto_id = 2 AND l.doc_type = 51 ORDER BY i.sold_at DESC LIMIT 1",
                        (REVA,))
            self.assertEqual(float(cur.fetchone()[0]), zayed['last_price'])

    def test_without_a_sale_in_the_mirror_the_last_price_is_true5s_own(self):
        zayed = self.row(self.item(OIL)['rows'], branch='زايد')
        self.assertEqual(zayed['last_price'], 27.5)
        self.assertIsNone(zayed['drills']['last_price'])
        self.assertTrue(zayed['titles']['last_price'])
        self.assertEqual(zayed['last_sold_at'], (LAST - timedelta(days=45)).isoformat())

    def test_every_price_it_sold_at_starts_with_the_newest(self):
        found = self.drill({'kind': 'item_prices', 'params': {'item_id': REVA, 'unit_id': 1,
                                                               'start': '2026-10-01', 'end': LAST.isoformat()}})
        self.assertEqual([r['paid'] for r in found['rows']], [100.0, 105.0, 84.0])
        self.assertIn('100.00', found['title'])

    # ------------------------------------------------------------------ a balance below zero

    def trace(self, sto, item):
        return self.drill({'kind': 'negative_trace', 'params': {'sto_id': sto, 'item_id': item}})

    def test_a_negative_balance_adds_up_from_its_documents_as_it_says(self):
        found = self.trace(3, OIL)
        steps = {r['step']: r for r in found['rows']}
        self.assertEqual([r['step'] for r in found['rows']],
                         ['last_receipt', 'sold_since', 'received', 'sold', 'customer_returns', 'transfers_out',
                          'count_short', 'documents', 'true5', 'gap'])
        self.assertEqual((steps['last_receipt']['qty'], steps['last_receipt']['last']), (3.0, D_OCT.isoformat()))
        self.assertEqual(steps['sold_since']['qty'], 13.0)
        self.assertEqual({k: steps[k]['effect'] for k in ('received', 'sold', 'customer_returns', 'transfers_out',
                                                           'count_short')},
                         {'received': 13.0, 'sold': -14.0, 'customer_returns': 1.0, 'transfers_out': -4.0,
                          'count_short': -2.0})
        movements = [r for r in found['rows'] if r['step'] in ('received', 'sold', 'customer_returns',
                                                                'transfers_out', 'count_short')]
        self.assertEqual(sum(r['effect'] for r in movements), steps['documents']['effect'])
        self.assertEqual(steps['documents']['effect'], -6.0)
        self.assertEqual(steps['true5']['effect'], -4.0)
        self.assertEqual(steps['documents']['effect'] + steps['gap']['effect'], steps['true5']['effect'])
        self.assertEqual(steps['gap']['tone'], 'bad')
        self.assertIn('do not add up', steps['gap']['note'])
        # Units, never money: nothing below zero in pounds.
        self.assertFalse([c for c in found['columns'] if c[2] in ('money', 'amount', 'signed_money')])
        # Each movement opens its lines, which add up to it.
        for row in found['rows']:
            if row.get('drill'):
                with self.subTest(step=row['step']):
                    _found, lines = self.rows_of(row['drill'])
                    self.assertAlmostEqual(sum(r['qty'] for r in lines), row['qty'], places=3)
                    for line in lines:
                        self.assertIn(line['drill']['kind'], ('invoice', 'doc'))
        received = self.rows_of(steps['received']['drill'])[1]
        self.assertEqual(sorted((r['type'], r['from'], r['qty']) for r in received),
                         [('Purchase', '', 10.0), ('Store to store', 'زايد', 3.0)])

    def test_a_balance_never_received_says_so(self):
        found = self.trace(2, REVA)
        steps = {r['step']: r for r in found['rows']}
        first = found['rows'][0]
        self.assertEqual((first['step'], first['qty'], first['drill'], first['tone']),
                         ('last_receipt', None, None, 'warn'))
        self.assertIn('never recorded opening balances', first['note'])
        self.assertEqual(steps['sold_since']['qty'], 3.0)
        self.assertEqual((steps['received']['qty'], steps['received']['drill']), (0.0, None))
        self.assertEqual((steps['documents']['effect'], steps['true5']['effect'], steps['gap']['effect']),
                         (-3.0, -3.0, 0.0))
        self.assertEqual(steps['gap']['tone'], 'good')

    def test_wherever_a_negative_balance_shows_it_explains_itself(self):
        top = self.section(self.page('negatives'), 'top')['rows']
        oil = self.row(top, name='الجيزة', item='زيت عباد')
        self.assertEqual(oil['drills']['balance'], {'kind': 'negative_trace', 'params': {'sto_id': 3, 'item_id': OIL}})
        hint = oil['titles']['balance']
        self.assertIn('Last receipt on 2026-10-03', hint)
        self.assertIn('Sold since: \u206613\u2069', hint)
        self.assertIn('\u20662\u2069 is not in the mirror', hint)
        reva = self.row(top, name='زايد', item='ريفا بطاطس درجة تانيه')
        self.assertIn('No receipt recorded', reva['titles']['balance'])
        # The store items below zero, and the item in every branch, explain theirs the same way.
        below = self.drill(self.kpi(self.page('negatives'), 'items')['drill'])['rows']
        self.assertEqual({r['drills']['balance']['params']['item_id'] for r in below}, {OIL, REVA})
        self.assertEqual(self.row(below, item='زيت عباد')['titles']['balance'], hint)
        giza = self.row(self.item(OIL)['rows'], branch='الجيزة')
        self.assertEqual((giza['titles']['balance'], giza['drills']['balance']), (hint, oil['drills']['balance']))
        # A balance above zero has nothing to explain.
        zayed = self.row(self.item(OIL)['rows'], branch='زايد')
        self.assertIsNone(zayed['drills']['balance'])
        self.assertNotIn('balance', zayed['titles'])
        self.assertEqual(DRILL_GROUPS['negative_trace'], FULL)

    # ------------------------------------------------------------------ loyalty, a page again

    def test_loyalty_is_its_own_page_and_the_returns_do_not_repeat_it(self):
        self.assertIn('loyalty', PAGES)
        self.assertNotIn('returns', PARTS)
        self.assertNotIn('returns', TABS)
        self.assertEqual(HOST['loyalty'], 'loyalty')
        self.assertIn('loyalty', self.env['retail.smart.sales'].get_options()['pages'])
        loyalty = self.page('loyalty', period='last_month')
        self.assertEqual([s['key'] for s in loyalty['sections'] if s['key'] != 'advice'], ['check', 'top', 'whatsapp'])
        self.assertTrue(self.section(loyalty, 'top')['rows'])
        returns = self.page('returns', period='last_month')
        keys = {s['key'] for s in returns['sections']}
        self.assertFalse(keys & {'check', 'top', 'whatsapp'})
        self.assertTrue({'eye', 'cashiers', 'branches'} <= keys)
        self.assertEqual(returns['tabs'], [])
        # Zaki's note on the biggest invoice is on the loyalty page now, not the returns'.
        self.assertTrue([n for n in self.section(loyalty, 'advice')['items'] if 'biggest invoice' in n['text']])
        self.assertFalse([n for n in self.section(returns, 'advice')['items'] if 'biggest invoice' in n['text']])
        action = self.env.ref('retail_smart_sales.action_smart_sales_loyalty')
        self.assertEqual(action.params, {'page': 'loyalty'})
        # Opened as a tab of the cashiers' page: no menu of its own, its action kept.
        self.assertFalse(self.env.ref('retail_smart_sales.menu_smart_sales_loyalty', raise_if_not_found=False))
