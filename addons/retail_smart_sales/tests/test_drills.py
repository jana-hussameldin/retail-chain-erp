"""The drills (drills/) against the made-up chain of tests/common.py and a few more rows:
every list adds up to the figure that opened it, to the piastre, and a page of a long list is never
the page before it again.

    store 2 sold 40 on 30 August and 70 on 31 August, so it is the one branch already selling when
              30 September - 3 October is compared (from 31 August); on 2 October 170 receipts, each
              of another item, one tin and two by turns, at 12:00 and 13:00 by turns: ties a sort
              may order one way for a page and another for the next
    store 3 on 3 October a receipt of 2 oil at 30 and a sugar at 10, and 1 oil taken back; on 2
              October 100 of sugar, half by card and half another way
    1 Oct each of stores 2, 3 and 9 sold a sugar for 0.004: three fractions of a piastre
    receipts 150 of Pepsico's 1,400 went back to it from Zayed; Zayed's count came out 30 over,
              Giza's (tests/common.py) 35 short
"""
import re
from datetime import date, datetime, timedelta

from odoo.tests import tagged

from odoo.addons.retail_smart_sales.models.core.sections import _pct, _share

from .common import D_OCT
from .test_sales_pages import D_OCT1, D_OCT2, G3Case, rebuild

D_AUG30, D_AUG31 = date(2026, 8, 30), date(2026, 8, 31)
TINS = 170


def receipt(cur, sth, day, sto, doc_type, lines, payments=None, hour=12):
    """One invoice of several lines (item, qty, price), paid as `payments` (pay type, value), in cash
    by default. The caller rebuilds the day's summaries."""
    month = f'{day:%y_%m}'
    net = sum(qty * price for _item, qty, price in lines)
    at = datetime.combine(day, datetime.min.time())
    cur.execute("INSERT INTO shift (ps_id, safe_id, start_at, status, business_day, calc_cash, actual_cash) "
                "VALUES (%s, 1, %s, 1, %s, 0, 0)", (sth, at, day))
    cur.execute("INSERT INTO invoice (month, sth_id, doc_type, status, sto_id, ps_id, cashier_id, doc_no, sold_at, "
                "business_day, total_value, net_value) VALUES (%s, %s, %s, 1, %s, %s, 63, %s, %s, %s, %s, %s)",
                (month, sth, doc_type, sto, sth, str(sth), at + timedelta(hours=hour), day, net, net))
    for n, (item, qty, price) in enumerate(lines, 1):
        cur.execute("INSERT INTO invoice_line (month, sth_id, line_no, business_day, sto_id, doc_type, item_id, "
                    "unit_id, qty, unit_factor, price, cost, net_value) "
                    "VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, 1, %s, 0, %s)",
                    (month, sth, n, day, sto, doc_type, item, 3 if item >= 2000 else 1, qty, price, qty * price))
    sign = -1 if doc_type == 17 else 1
    for n, (pay_type, value) in enumerate(payments or [(0, net)], 1):
        cur.execute("INSERT INTO payment VALUES (%s, %s, %s, %s, %s, %s, %s, %s)",
                    (month, sth, n, day, sto, doc_type, pay_type, sign * value))


@tagged('post_install', '-at_install')
class TestG5Drills(G3Case):

    @classmethod
    def _more(cls, cur):
        cur.execute("INSERT INTO unit VALUES (3, 'علبة')")
        cur.execute("INSERT INTO item (item_id, name, sector_id, dept_id) SELECT g, 'علبة ' || g, 2, 31 "
                    "FROM generate_series(2000, %s) g", (2000 + TINS - 1,))
        receipt(cur, 990, D_AUG30, 2, 51, [(500, 4, 10)])
        receipt(cur, 991, D_AUG31, 2, 51, [(500, 7, 10)])
        receipt(cur, 992, D_OCT, 3, 51, [(600, 2, 30), (500, 1, 10)])
        receipt(cur, 993, D_OCT, 3, 17, [(600, 1, 30)])
        receipt(cur, 994, D_OCT2, 3, 51, [(500, 10, 10)], payments=[(1, 50), (7, 50)])
        for n, sto in enumerate((2, 3, 9)):
            receipt(cur, 995 + n, D_OCT1, sto, 51, [(500, 1, 0.004)])
        for n in range(TINS):
            receipt(cur, 1100 + n, D_OCT2, 2, 51, [(2000 + n, 1 + n % 2, 1)], hour=12 + n % 2)
        for day, sto in ((D_AUG30, 2), (D_AUG31, 2), (D_OCT, 3), (D_OCT2, 3), (D_OCT2, 2),
                         (D_OCT1, 2), (D_OCT1, 3), (D_OCT1, 9)):
            rebuild(cur, cls.sink, day, sto)
        for sth, doc_type, supp, value in ((60, 6, 40, '150'), (61, 19, None, '30')):
            cur.execute("INSERT INTO stock_doc (month, sth_id, doc_type, status, sto_id, supp_id, doc_no, doc_at, "
                        "doc_day, entered_at, net_value) VALUES ('26_10', %s, %s, 1, 2, %s, %s, %s, %s, %s, %s)",
                        (sth, doc_type, supp, f'P{sth}', D_OCT, D_OCT, D_OCT, value))
        cur.execute("DELETE FROM stock_doc_day_store WHERE doc_day = %s AND sto_id = 2", (D_OCT,))
        cur.execute(cls.sink._DOC_SUMMARY, (D_OCT, 2, D_OCT, 2))

    @staticmethod
    def title_value(found):
        """The money in a drill's title, as the screen prints it."""
        return float(re.search('\u2066(-?[\\d,]+\\.\\d\\d)\u2069', found['title']).group(1).replace(',', ''))

    def period(self, **params):
        return {'start': D_OCT1.isoformat(), 'end': D_OCT.isoformat(), 'stores': None, **params}

    # ------------------------------------------------------------------ R3, R14: a day's net and returns

    def test_a_day_s_net_opens_its_sales_less_its_returns(self):
        zayed = self.row(self.section(self.page('owner'), 'branches')['rows'], name='زايد')
        day = self.row(self.drill(zayed['drill'])['rows'], day=D_OCT.isoformat())
        # 120 + 168 sold, 10 taken back.
        self.assertEqual((day['net'], day['returns'], day['invoices']), (278.0, 10.0, 2))
        net = self.drill(day['drills']['net'])
        self.assertEqual(self.title_value(net), 278.0)
        self.assertAlmostEqual(sum(r['net'] for r in net['rows']), 278.0, places=2)
        self.assertEqual([r['net'] for r in self.drill(day['drills']['returns'])['rows']], [10.0])
        self.assertEqual(len(self.drill(day['drill'])['rows']), day['invoices'])
        self.assertEqual((day['drills']['ticket'], day['drills']['card_pct']), (None, None))

    # ------------------------------------------------------------------ R15, R3: an item in a branch

    def test_an_item_in_a_branch_opens_its_own_lines_returns_taken_off(self):
        item = self.drill({'kind': 'item', 'params': self.period(item_id=600)})
        giza = self.row(item['rows'], branch='الجيزة')
        # 2 oil on a receipt of 70 with a sugar on it, then 1 taken back.
        self.assertEqual((giza['qty'], giza['net']), (1.0, 30.0))
        lines = self.drill(giza['drill'])
        self.assertEqual(self.title_value(lines), 30.0)
        self.assertEqual(sorted(r['item_net'] for r in lines['rows']), [-30.0, 60.0])
        self.assertEqual(sum(r['item_qty'] for r in lines['rows']), 1.0)
        self.assertEqual(sorted(r['net'] for r in lines['rows']), [-30.0, 70.0])

    # ------------------------------------------------------------------ R7: stock that did not sell

    def test_a_balance_that_did_not_sell_still_shows_in_its_item(self):
        stagnant = self.section(self.page('stagnant'), 'top')['rows']
        oil = self.row(stagnant, item='زيت عباد')
        found = self.drill(oil['drill'])['rows']
        # 10 oil at Zayed, last sold 45 days before the backup: none of it in October.
        self.assertEqual([(r['branch'], r['balance'], r['avg_cost'], r['net']) for r in found],
                         [('زايد', 10.0, 20.0, 0.0)])
        everywhere = self.drill({'kind': 'item', 'params': self.period(item_id=600)})['rows']
        self.assertEqual({r['branch'] for r in everywhere}, {'الجيزة', 'زايد'})

    # ------------------------------------------------------------------ R21: paging

    def test_each_page_of_a_long_list_shows_rows_the_last_did_not(self):
        for kind, params, key in (
                ('unit_items', self.period(unit_id=3), 'item'),
                ('invoices', self.period(start=D_OCT2.isoformat(), end=D_OCT2.isoformat(), stores=[2], doc_type=51),
                 'doc_no')):
            with self.subTest(drill=kind):
                first = self.drill({'kind': kind, 'params': params})
                self.assertEqual(first['total'], TINS)
                seen = []
                for offset in range(0, first['total'], first['page']):
                    seen += [r[key] for r in self.drill({'kind': kind, 'params': params}, offset)['rows']]
                self.assertEqual(len(seen), TINS)
                self.assertEqual(len(set(seen)), TINS)

    # ------------------------------------------------------------------ U1: the piastre

    def test_the_branches_add_up_to_the_card_to_the_piastre(self):
        net = self.kpi(self.page('owner'), 'net')
        # Three sales of 0.004: 0.012 on the card, 0.00 from three rows rounded first.
        self.assertEqual(round(net['value'] * 100) % 10, 1)
        self.assertEqual(self.title_value(self.drill(net['drill'])), net['value'])

    # ------------------------------------------------------------------ D3 and the card share

    def test_same_branches_opens_the_days_the_card_was_compared_with(self):
        page = self.page('owner', period='custom', date_from='2026-09-30', date_to='2026-10-03')
        self.assertEqual((page['period']['prev_start'], page['period']['prev_end']), ('2026-08-31', '2026-09-03'))
        lfl = self.kpi(page, 'lfl')
        compared = self.drill(lfl['drill'])
        # Store 2 alone: 70 on 31 August and 100 on 1 September; not the 40 of 30 August.
        self.assertEqual([(r['branch'], r['before']) for r in compared['rows']], [('زايد', 170.0)])
        self.assertEqual(lfl['value'], _pct(compared['rows'][0]['net'], 170.0))
        self.assertIn('2026-08-31', compared['title'])
        row = compared['rows'][0]
        self.assertAlmostEqual(sum(d['net'] for d in self.drill(row['drills']['before'])['rows']), 170.0)
        self.assertIsNone(row['drills']['growth'])

    def test_the_card_share_of_a_branch_and_a_day_counts_every_way_of_paying(self):
        giza = self.row(self.drill(self.kpi(self.page('owner'), 'net')['drill'])['rows'], branch='الجيزة')
        # Giza on 1-3 October: 50 by card, 50 another way, and 105 + 70 - 30 + 0.004 in cash.
        self.assertEqual(giza['card_pct'], _share(50, 50 + 50 + 145.004))
        day = self.row(self.drill(giza['drill'])['rows'], day=D_OCT2.isoformat())
        self.assertEqual(day['card_pct'], 50.0)

    # ------------------------------------------------------------------ U16: the language's comma

    def test_branch_names_in_a_title_are_joined_with_the_language_s_comma(self):
        self.env['res.lang']._activate_lang('ar_001')
        Sales = self.env['retail.smart.sales'].with_context(lang='ar_001')
        title = Sales.drill('dept_items', self.period(dept_id=31, stores=[2, 3]), 0)['title']
        self.assertIn('زايد، الجيزة', title)

    # ------------------------------------------------------------------ documents and margins

    def test_count_shortages_and_surpluses_open_apart(self):
        params = self.period(doc_types=[19])
        short = self.drill({'kind': 'docs', 'params': {**params, 'sign': 'short'}})
        over = self.drill({'kind': 'docs', 'params': {**params, 'sign': 'over'}})
        # A shortage is money found short, never a value below zero.
        self.assertEqual(([r['net'] for r in short['rows']], self.title_value(short)), ([35.0], 35.0))
        self.assertEqual(([r['net'] for r in over['rows']], self.title_value(over)), ([30.0], 30.0))

    def test_a_supplier_s_net_opens_one_list_that_adds_up_to_it(self):
        pepsico = self.row(self.section(self.page('suppliers'), 'suppliers')['rows'], name='بيبسيكو')
        self.assertEqual(pepsico['net'], 1250.0)
        found = self.drill({'kind': 'docs', 'params': self.period(doc_types=[2, 6, 16], supp_id=40, signed=True)})
        self.assertEqual(self.title_value(found), 1250.0)
        self.assertEqual(sorted(r['net'] for r in found['rows']), [-150.0, 400.0, 1000.0])

    def test_the_margin_of_a_list_of_items_opens_item_by_item(self):
        found = self.drill({'kind': 'margin_items', 'params': self.period(item_ids=[22773, 600], title='منتجاتنا')})
        self.assertTrue(found['title'].startswith('منتجاتنا'))
        self.assertEqual({r['item'] for r in found['rows']}, {'ريفا بطاطس درجة تانيه', 'زيت عباد'})
        self.assertEqual(self.title_value(found), round(sum(r['margin'] for r in found['rows']), 2))
