"""The stock, receipts, profit and control pages (features/stock.py, receipts.py, profit.py, control.py)
against the made-up chain of tests/common.py and a few more rows:

    reorder corn oil (901) at Giza, none left, last sold 28 September; tuna (902) at Zayed, -4,
              last sold 25 September; rice (903) at Zayed, 10 left at 4 a day
    shelf store 1, the head office's warehouse, holds 50 oil it never sells; Zayed received a new
              cheese (800) five days ago and holds an item (802) bought three months ago, never
              sold; Giza got 801 by a transfer in on 30 September
    receipts 150 of Pepsico's 1,400 went back to it from Zayed in October; Zayed's count on 3 October
              came out 30 over, Giza's 35 short
    prices pasta (920, 25 a day) sold at 20 in both branches: an offer; tea (921, 30) at 26 twice
              by the account 27 at Giza alone: a cashier's own discount
    costs in September at Zayed: 810 (8.77 before its 14% VAT, 10 with it, costs 7 without VAT)
              with a carton of 12 on a piece line at 84; 811 (10, costs 8.75) once at 17.5, two of
              it; 812 (8.77 before VAT, costs 7) once at 16.5. As in True5, the price of a taxed line
              is before tax and its cost carries the VAT paid on it (× 1.14). Under 1.9 times its
              price, 811's 17.5 and 812's 16.5 are sales below cost
"""
from datetime import date, datetime, timedelta
from unittest.mock import patch

import psycopg2

from odoo.tests import tagged

from .common import D_OCT, LAST, SalesMirrorCase
from .test_core import sell

STOCK = 'odoo.addons.retail_smart_sales.models.features.stock'
PROFIT = 'odoo.addons.retail_smart_sales.models.features.profit'
D_COSTS = date(2026, 9, 10)
TAX = 1.22807                     # the 14% in a price of 10
EX_TAX = 10 - TAX


def _at(day):
    return datetime.combine(day, datetime.min.time())


@tagged('post_install', '-at_install')
class TestG4Pages(SalesMirrorCase):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.env['retail.sales.store'].create({'sto_id': 1, 'name': 'المخزن الرئيسي', 'kind': 'warehouse'})

    @classmethod
    def _fill(cls):
        super()._fill()
        cnx = psycopg2.connect(cls.dsn)
        cur = cnx.cursor()
        cur.execute("INSERT INTO store VALUES (1, 'المخزن الرئيسي', 1)")
        cur.execute("INSERT INTO item (item_id, name, sector_id, dept_id) VALUES "
                    "(800, 'جبنة جديدة', 2, 31), (801, 'عسل', 2, 31), (802, 'مربى', 2, 31), "
                    "(810, 'جبنة رومي', 2, 31), (811, 'لبنة', 2, 31), (812, 'زبدة', 2, 31), "
                    "(901, 'زيت ذرة', 2, 31), (902, 'تونة', 2, 31), (903, 'أرز', 2, 31), "
                    "(920, 'مكرونة', 2, 31), (921, 'شاي', 2, 31)")
        cur.execute("INSERT INTO item_price (cip_id, item_id, unit_id, price, price_date, sto_id) VALUES "
                    "(20, 920, 1, 25, '2026-08-01', 0), (21, 921, 1, 30, '2026-08-01', 0)")
        sales = [  # sth, day, store, item, qty, price, cost, cashier
            (1001, date(2026, 9, 28), 3, 901, 7, 20, 15, 63),
            (1002, date(2026, 9, 25), 2, 902, 2, 10, 8, 63),
            (1003, date(2026, 10, 1), 2, 903, 56, 5, 4, 63),
            (1004, date(2026, 10, 2), 2, 920, 1, 20, 15, 63),
            (1005, date(2026, 10, 2), 3, 920, 1, 20, 15, 27),
            (1006, date(2026, 10, 2), 3, 921, 2, 26, 20, 27),
        ]
        costs = [(1010, 810, 7), (1011, 810, 7), (1012, 810, 7), (1013, 810, 84),
                 (1014, 811, 8.75), (1015, 811, 8.75), (1016, 811, 17.5), (1017, 812, 7), (1018, 812, 16.5)]
        sales += [(sth, D_COSTS, 2, item, 1, 10, cost, 63) for sth, item, cost in costs]
        for sth, day, sto, item, qty, price, cost, cashier in sales:
            sell(cur, cls.sink, sth, day, sto, item, qty, price, cost, cashier=cashier)
        cur.execute("UPDATE invoice_line SET tax_value = %s, price = %s, cost = cost * 1.14 WHERE item_id IN (810, 812)",
                    (TAX, EX_TAX))
        stock = [  # store, item, balance, cost, last sale, last purchase
            (3, 901, 0, 15, date(2026, 9, 28), None), (2, 902, -4, 8, date(2026, 9, 25), None),
            (2, 903, 10, 4, date(2026, 10, 1), None),
            (2, 920, 100, 15, date(2026, 10, 2), None), (3, 920, 100, 15, date(2026, 10, 2), None),
            (3, 921, 100, 20, date(2026, 10, 2), None),
            (1, 600, 50, 20, None, None), (2, 800, 6, 5, None, LAST - timedelta(days=5)),
            (3, 801, 2, 25, None, None), (2, 802, 3, 10, None, LAST - timedelta(days=90)),
        ]
        for sto, item, balance, cost, last_sale, last_pur in stock:
            cur.execute("INSERT INTO stock_item (sto_id, item_id, balance, avg_cost, last_sale_at, last_pur_at) "
                        "VALUES (%s, %s, %s, %s, %s, %s)",
                        (sto, item, balance, cost, last_sale and _at(last_sale), last_pur and _at(last_pur)))
        docs = [  # month, id, type, store, supplier, day, item, value
            ('26_10', 7, 6, 2, 40, D_OCT, 500, '150'),
            ('26_09', 8, 22, 3, None, date(2026, 9, 30), 801, '50'),
            ('26_10', 9, 19, 2, None, D_OCT, 500, '30'),
        ]
        for month, sth, dt, sto, supp, day, item, value in docs:
            cur.execute("INSERT INTO stock_doc (month, sth_id, doc_type, status, sto_id, supp_id, doc_no, doc_at, "
                        "doc_day, entered_at, net_value) VALUES (%s, %s, %s, 1, %s, %s, %s, %s, %s, %s, %s)",
                        (month, sth, dt, sto, supp, f'P{sth}', _at(day), day, _at(day), value))
            cur.execute("INSERT INTO stock_doc_line (month, sth_id, line_no, doc_day, sto_id, doc_type, item_id, "
                        "unit_id, qty, price, cost, net_value) VALUES (%s, %s, 1, %s, %s, %s, %s, 1, 1, %s, %s, %s)",
                        (month, sth, day, sto, dt, item, value, value, value))
            cur.execute("DELETE FROM stock_doc_day_store WHERE doc_day = %s AND sto_id = %s", (day, sto))
            cur.execute(cls.sink._DOC_SUMMARY, (day, sto, day, sto))
        cnx.commit()
        cnx.close()

    def giza(self):
        return self.env['retail.sales.store'].search([('sto_id', '=', 3)]).department_id

    def assert_adds_up(self, drill, value, key='value'):
        rows = self.drill(drill)['rows']
        self.assertAlmostEqual(sum(r[key] or 0 for r in rows), value, places=1)
        return rows

    # ------------------------------------------------------------------ reorder (R1, R8, R9, R16, D1, C8)

    def test_out_is_nothing_left_and_nothing_sold_on_the_last_whole_day(self):
        page = self.page('reorder')
        rows = self.section(page, 'reorder')['rows']
        # Out: corn oil at Giza (0, last sold 28 September), then tuna at Zayed (-4, 25 September).
        # Running out: sugar in the unlinked store, nothing left but sold on 3 October, and rice at
        # Zayed, 10 at 4 a day. Reva at Zayed (-3) sold on 3 October, the last whole day: it is
        # the negatives page's, not a lost sale.
        self.assertEqual([(r['item'], r['tone']) for r in rows],
                         [('زيت ذرة', 'bad'), ('تونة', 'bad'), ('سكر', 'warn'), ('أرز', 'warn')])
        self.assertEqual([r['name'] for r in rows][:2], ['الجيزة', 'زايد'])
        self.assertEqual((self.kpi(page, 'out')['value'], self.kpi(page, 'soon')['value']), (2, 2))
        # What the two out sold a day on the shelf: the oil 140 over the 9 days from 20 September to
        # its last sale on the 28th, the tuna, never above zero, 20 over the one day it sold, read
        # as three.
        self.assertEqual(self.kpi(page, 'lost')['value'], round(140 / 9 + 20 / 3, 2))
        self.assertEqual(self.kpi(page, 'branches')['value'], 3)
        self.assertEqual({r['item_id'] for r in rows}, {901, 902, 500, 903})

    def test_the_reorder_cards_count_what_the_list_leaves_out(self):
        with patch(f'{STOCK}.RUNS_OUT_ROWS', 1):
            page = self.page('reorder')
        table = self.section(page, 'reorder')
        # One of each kind is listed, so the one still in time shows; the cards count all four.
        self.assertEqual([(r['item'], r['tone']) for r in table['rows']], [('زيت ذرة', 'bad'), ('سكر', 'warn')])
        self.assertEqual((self.kpi(page, 'out')['value'], self.kpi(page, 'soon')['value']), (2, 2))
        self.assertEqual(self.kpi(page, 'lost')['value'], round(140 / 9 + 20 / 3, 2))
        self.assertTrue(table['sub'].startswith('the first 2 of 4'))

    # ------------------------------------------------------------------ the shelf (R24, R11, R7, R41)

    def test_days_of_sales_divide_by_the_days_a_branch_sold(self):
        page = self.page('stock')
        giza = next(r for r in self.section(page, 'stock')['rows'] if r['name'] == 'الجيزة')
        # Giza holds 4,800 at cost and sold on 4 of the 30 days to 3 October, for 258 of real cost
        # (the cheese at a carton's cost, 120, is not one): 64.5 a day, not 258 / 30.
        self.assertEqual(giza['value'], 4800.0)
        self.assertEqual(giza['cover'], round(4800 / (258 / 4)))

    def test_stock_just_received_or_in_the_warehouse_is_not_stagnant(self):
        page = self.page('stagnant')
        # Never sold: Reva at Giza (450) and 802 at Zayed (30). Not the warehouse's oil, the
        # cheese received five days ago, or the honey transferred in on 30 September.
        never = self.kpi(page, 'never')
        self.assertEqual(never['value'], 480.0)
        items = {r['item'] for r in self.assert_adds_up(never['drill'], 480.0)}
        self.assertEqual(items, {'ريفا بطاطس درجة تانيه', 'جبنة شيدر كرتونة', 'مربى'})
        # The top list reads the same buckets: Giza's sugar, Reva and cheese, Zayed's oil and 802.
        top = self.section(page, 'top')['rows']
        self.assertEqual({(r['drill']['params']['stores'][0], r['item']) for r in top},
                         {(3, 'سكر'), (3, 'ريفا بطاطس درجة تانيه'), (3, 'جبنة شيدر كرتونة'), (2, 'زيت عباد'),
                          (2, 'مربى')})
        # Not sold for 60 days, as the own page counts it: the same stock left out.
        idle = {'kind': 'stock_items', 'params': {'filter': 'idle', 'days': 60, 'snap': LAST.isoformat(),
                                                    'stores': None}}
        self.assertEqual({r['item'] for r in self.drill(idle)['rows']},
                         {'سكر', 'ريفا بطاطس درجة تانيه', 'جبنة شيدر كرتونة', 'مربى'})

    def test_every_stagnant_bracket_has_its_card_and_they_add_up(self):
        """a month, two, three and never sold, each on a card, under the total;
        and the stagnant items that sell under another code have a list of their own."""
        page = self.page('stagnant')
        brackets = [self.kpi(page, key)['value'] or 0 for key in ('thirty', 'sixty', 'ninety', 'never')]
        self.assertAlmostEqual(sum(brackets), self.kpi(page, 'stagnant')['value'], places=0)
        twins = self.section(page, 'twins')
        self.assertEqual(twins['kind'], 'table')
        self.assertEqual(twins['twins']['count'], len(twins['rows']))

    def test_a_stock_row_opens_the_branch_that_was_clicked(self):
        stagnant = self.section(self.page('stagnant'), 'top')['rows']
        negatives = self.section(self.page('negatives'), 'top')
        names = {s.sto_id: s.department_id.name for s in self.env['retail.sales.store'].search([])}
        for row in stagnant + negatives['rows']:
            with self.subTest(item=row['item'], branch=row['name']):
                stores = row['drill']['params']['stores']
                self.assertEqual(len(stores), 1)
                self.assertEqual(names.get(stores[0]) or row['name'], row['name'])
        # Reva and tuna at Zayed are below zero, both listed: the table says how many of how many.
        self.assertTrue(negatives['sub'].startswith('the 2 largest quantities of 2 '))

    # ------------------------------------------------------------------ suppliers and profit (R5, R6)

    def test_a_supplier_row_opens_its_receipts_and_its_returns_apart(self):
        page = self.page('suppliers')
        row = next(r for r in self.section(page, 'suppliers')['rows'] if r['name'] == 'بيبسيكو')
        self.assertEqual((row['purchases'], row['returns'], row['net'], row['docs']), (1400.0, 150.0, 1250.0, 2))
        receipts = self.drill(row['drill'])
        self.assertEqual(receipts['total'], row['docs'])
        self.assertAlmostEqual(sum(r['net'] for r in receipts['rows']), row['purchases'])
        self.assert_adds_up(row['drills']['returns'], row['returns'], key='net')
        self.assertIsNone(row['drills']['net'])

    def test_what_is_owed_to_suppliers_opens_their_true5_balances(self):
        page = self.page('suppliers')
        owed = self.kpi(page, 'owed')
        # Pepsico 500 + 2,000 - 1,200 over its two companies' rows, and Juhayna's 700.50, though
        # nothing was bought from it this month; Almarai, paid ahead, is said apart.
        self.assertEqual(owed['value'], 2000.5)
        self.assertIn('250', owed['sub'])
        self.assertIn(LAST.isoformat(), owed['sub'])
        found = self.drill(owed['drill'])
        self.assertEqual(sorted((r['supplier'], r['owed']) for r in found['rows']),
                         [('بيبسيكو', 1300.0), ('جهينة', 700.5)])
        self.assertIn('2,000.50', found['title'])
        ahead = self.drill({'kind': 'supplier_balances', 'params': {'side': 'ahead'}})
        self.assertEqual([(r['supplier'], r['start'], r['credit'], r['debit'], r['owed']) for r in ahead['rows']],
                         [('المراعي', 100.0, 50.0, 400.0, -250.0)])
        # The whole company whatever the branch: one branch chosen, the same figure.
        zayed = self.env['retail.sales.store'].search([('sto_id', '=', 2)]).department_id
        self.assertEqual(self.kpi(self.page('suppliers', branch_ids=zayed.ids), 'owed')['value'], 2000.5)
        row = next(r for r in self.section(page, 'suppliers')['rows'] if r['name'] == 'بيبسيكو')
        self.assertEqual(row['owed'], 1300.0)
        self.assertEqual(self.drill(row['drills']['owed'])['rows'][0]['owed'], 1300.0)
        # The glossary says what the card says.
        glossary = {r['term']: r['meaning'] for r in self.section(self.page('glossary'), 'glossary')['rows']}
        self.assertEqual(glossary['Owed to suppliers'], owed['hint'])

    def test_with_nobody_paid_ahead_the_owed_card_is_the_whole_company(self):
        kpi = self.env['retail.smart.sales']._owed_kpi(
            {40: {'owed': 1300.0}, 41: {'owed': 700.5}, 43: {'owed': 0.0}}, LAST)
        self.assertEqual(kpi['value'], 2000.5)
        self.assertIn('the whole company', kpi['sub'])
        self.assertNotIn('ahead', kpi['sub'])

    def test_a_mirror_without_the_supplier_balances_still_opens_the_suppliers(self):
        # Odoo deployed before the agent that brings them has synced.
        cnx = psycopg2.connect(self.dsn)
        cnx.autocommit = True
        cnx.cursor().execute("ALTER TABLE supplier_balance RENAME TO supplier_balance_later")
        self.addCleanup(cnx.close)
        self.addCleanup(cnx.cursor().execute, "ALTER TABLE supplier_balance_later RENAME TO supplier_balance")
        page = self.page('suppliers')
        owed = self.kpi(page, 'owed')
        self.assertEqual((owed['value'], owed['drill']), (None, None))
        row = next(r for r in self.section(page, 'suppliers')['rows'] if r['name'] == 'بيبسيكو')
        self.assertEqual((row['purchases'], row['owed'], row['drills']['owed']), (1400.0, None, None))

    def test_a_profit_branch_opens_its_margin_by_department(self):
        page = self.page('profit', period='last_month')
        for row in self.section(page, 'branches')['rows']:
            with self.subTest(branch=row['name']):
                depts = self.drill(row['drill'])['rows']
                for key in ('ex_tax', 'cost', 'margin'):
                    self.assertAlmostEqual(sum(d[key] for d in depts), row[key], places=0)
                for dept in depts:
                    self.assertAlmostEqual(sum(i['margin'] for i in self.drill(dept['drill'])['rows']),
                                           dept['margin'], places=1)

    # ------------------------------------------------------------------ costs (R2, R10, U34)

    def test_a_carton_on_a_piece_line_is_read_against_the_item_s_own_cost(self):
        page = self.page('odd', period='last_month')
        rows = {r['name']: r for r in self.section(page, 'cost')['rows']}
        carton = rows['جبنة رومي']
        # 84 is 12 times the 7 a piece costs. Against the price (8.4) it read as a pack of 8.
        self.assertEqual(carton['ratio'], 12.0)
        self.assertIn('12', carton['reading'])
        # Four sold at 8.77 before tax against 3 x 7 and one carton of 84, divided by 12.
        self.assertEqual(carton['corrected'], round(4 * EX_TAX - 21 - 84 / 12))
        # 811 at 17.5 and 812 at 16.5 are under 1.9 times their price: costs that can be right, sold
        # below them, in the margin and not on this page.
        self.assertFalse({'لبنة', 'زبدة'} & set(rows))

    def test_the_cost_cards_count_every_item_the_list_leaves_out(self):
        with patch(f'{PROFIT}.COST_ROWS', 1):
            page = self.page('odd', period='last_month')
        table = self.section(page, 'cost')
        self.assertEqual(len(table['rows']), 1)
        self.assertEqual(self.kpi(page, 'items')['value'], 2)
        # Recorded, the profit page's margin of each: only the lines with a real cost -- cheese 10 at
        # 8, 810 three at 7. Corrected, each pack's line joins at its cost divided (the cheese's 120
        # by 15, 810's 84 by 12).
        recorded = 2 + (3 * EX_TAX - 21)
        self.assertAlmostEqual(self.kpi(page, 'recorded')['value'], recorded, places=1)
        corrected = 4 + (4 * EX_TAX - 28)
        self.assertAlmostEqual(self.kpi(page, 'corrected')['value'], corrected, places=1)
        self.assertTrue(table['sub'].startswith('the first 1 of 2'))

    def test_a_line_is_a_loss_or_a_pack_s_cost_never_both(self):
        odd = self.page('odd', period='last_month')
        below = self.kpi(odd, 'below_cost')
        # 812 at 16.5 and 811 at 17.5 are under 1.9 times their price, sold below a cost that can be
        # right: losses, in the margin. The carton of 810 and the cheese, a pack's cost, are the cost
        # page's and not losses: the one rule of the margin (sql.BAD_COST).
        lines = self.drill(below['drill'])['rows']
        self.assertEqual(below['value'], 2)
        self.assertEqual([r['item'] for r in lines], ['زبدة', 'لبنة'])
        self.assertAlmostEqual(lines[0]['value'], 16.5 - EX_TAX, places=2)
        self.assertAlmostEqual(lines[1]['value'], 17.5 - 10, places=2)
        # In pounds it is the odd values part's card now, not the loss page's.
        self.assertAlmostEqual(self.kpi(odd, 'under_cost')['value'], 16.5 - EX_TAX + 7.5, places=2)
        cost = {r['name'] for r in self.section(self.page('odd', period='last_month'), 'cost')['rows']}
        self.assertFalse(cost & {r['item'] for r in lines}, "a line is a loss or a wrong cost, never both")
        self.assertNotIn('under_cost', [k['key'] for k in self.page('loss', period='last_month')['kpis']])

    # ------------------------------------------------------------------ discounts (R28, R17, C7, D2)

    def test_offers_are_counted_apart_and_never_put_on_a_cashier(self):
        page = self.page('discounts')
        # Under the price: Reva 2 x 21 by 63 and tea 2 x 4 by 27, each one till in one branch,
        # and pasta 5 in each branch, an offer.
        values = {k: self.kpi(page, k)['value'] for k in ('lost', 'offers', 'cashier')}
        self.assertEqual(values, {'lost': 60.0, 'offers': 10.0, 'cashier': 50.0})
        self.assert_adds_up(self.kpi(page, 'offers')['drill'], 10.0)
        self.assert_adds_up(self.kpi(page, 'cashier')['drill'], 50.0)
        rows = {r['name']: r for r in self.section(page, 'cashiers')['rows']}
        self.assertEqual({n: (r['below'], r['lost'], r['share']) for n, r in rows.items()},
                         {'مريم حسن': (1, 42.0, 84.0), 'محمد ربيع': (1, 8.0, 16.0)})
        self.assert_adds_up(rows['محمد ربيع']['drill'], 8.0)
        points = {r['name']: r['offer'] for r in self.section(page, 'points')['rows']}
        self.assertEqual(points, {'ريفا بطاطس درجة تانيه': False, 'شاي': False, 'مكرونة': True})

    def test_the_discount_rate_is_what_was_given_up_out_of_what_it_was_worth(self):
        Sales = self.env['retail.smart.sales']
        with Sales._cursor() as cur:
            p = Sales._period(cur, {'period': 'month'})
            gross = Sales._store_totals(cur, p['start'], p['end'], None)
        worth = sum(v['gross'] for v in gross.values()) + 60
        rate = self.kpi(self.page('discounts'), 'discount_rate')
        self.assertEqual(rate['value'], round(60 / worth * 100, 2))
        self.assertIn(f'{10 / worth * 100:.1f}%', rate['sub'])
        self.assertIn(f'{50 / worth * 100:.1f}%', rate['sub'])
        # The owner's card and the summary's are the same figure, and open the discounts page.
        owner = self.page('owner')
        self.assertEqual(self.kpi(owner, 'discount_rate')['value'], rate['value'])
        self.assertEqual(self.kpi(owner, 'discount_rate')['page'], 'discounts')
        self.assertEqual(self.kpi(self.page('owner'), 'discount_rate')['value'], rate['value'])
        # Giza gave up the pasta offer's 5 and the tea's 8 out of its own sales.
        giza = next(r for r in self.section(owner, 'branches')['rows'] if r['name'] == 'الجيزة')
        self.assertEqual(giza['discount_pct'], round(13 / (gross[3]['gross'] + 13) * 100, 2))

    def test_no_card_says_money_is_lost(self):
        """The owner: nothing in the system speaks of money being lost or at risk; a
        balance below zero is goods that sell, never money."""
        owner = self.page('owner')
        self.assertNotIn('at_risk', {k['key'] for k in owner['kpis']})
        self.assertNotIn('below zero', ' '.join(k.get('sub') or '' for k in owner['kpis'] if k['key'] != 'stock'))

    def test_gross_profit_is_the_recorded_margin_in_pounds(self):
        Sales = self.env['retail.smart.sales']
        with Sales._cursor() as cur:
            p = Sales._period(cur, {'period': 'month'})
            margins = Sales._margins(cur, p['start'], p['end'], None)
        profit = self.kpi(self.page('owner'), 'profit')
        self.assertEqual(profit['value'], round(sum(m['ex_tax'] - m['cost'] for m in margins.values()), 2))
        self.assertEqual(profit['page'], 'profit')

    def test_the_owner_s_branch_table_carries_the_scorecard(self):
        page = self.page('owner')
        branches = self.section(page, 'branches')['rows']
        self.assertEqual([r['rank'] for r in branches], list(range(1, len(branches) + 1)))
        self.assertEqual([r['net'] for r in branches], sorted((r['net'] for r in branches), reverse=True))
        self.assertNotIn('scorecard', [s['key'] for s in page['sections']])
        # Giza: a growth far under the chain's same branches, an average invoice of 59 against 98, and
        # 74 days of stock, past 60. Each cell coloured once, and the red figures are the red cells.
        for row in branches:
            self.assertEqual(row['flags'], sum(1 for t in row['tones'].values() if t == 'bad'))
        giza = next(r for r in branches if r['name'] == 'الجيزة')
        self.assertEqual(giza['flags'], max(r['flags'] for r in branches))
        self.assertEqual(giza['flags'], 3)
        self.assertEqual(giza['drills'].get('growth', 'the row'), 'the row')
        self.assertEqual((giza['tones']['growth'], giza['tones']['ticket'], giza['tones']['cover']),
                         ('bad', 'bad', 'bad'))
        # Zayed holds both items below zero, twice the average branch's one.
        zayed = next(r for r in branches if r['name'] == 'زايد')
        self.assertEqual((zayed['negative'], zayed['tones']['negative']), (2, 'bad'))
        flagged = self.kpi(page, 'flagged')
        self.assertEqual(flagged['value'], 1)
        self.assertIn('الجيزة', flagged['sub'])

    def test_the_printed_scorecard_puts_the_branch_with_most_red_first(self):
        page = self.page('owner', part='scorecard')
        rows = self.section(page, 'scorecard')['rows']
        chain, branches = rows[0], rows[1:]
        self.assertTrue(chain['total_row'])
        self.assertEqual([r['flags'] for r in branches], sorted((r['flags'] for r in branches), reverse=True))
        self.assertEqual((branches[0]['name'], branches[0]['flags']), ('الجيزة', 3))
        self.assertEqual(chain['negative'], 1.0)

    def test_a_chain_offer_stays_one_when_a_single_branch_is_chosen(self):
        page = self.page('discounts', branch_ids=self.giza().ids)
        self.assertEqual((self.kpi(page, 'offers')['value'], self.kpi(page, 'cashier')['value']), (5.0, 8.0))
        self.assert_adds_up(self.kpi(page, 'offers')['drill'], 5.0)
        pasta = next(r for r in self.section(page, 'points')['rows'] if r['name'] == 'مكرونة')
        self.assertEqual((pasta['offer'], pasta['branches']), (True, 2))

    # ------------------------------------------------------------------ returns and loss (R22, U16, U2)

    def test_an_account_s_sales_open_its_sales_not_its_returns(self):
        page = self.page('returns')
        maryam = next(r for r in self.section(page, 'cashiers')['rows'] if r['name'] == 'مريم حسن')
        self.assert_adds_up(maryam['drills']['sales'], maryam['sales'], key='net')
        self.assert_adds_up(maryam['drill'], maryam['returns'], key='net')

    def test_branch_lists_are_joined_with_the_language_s_comma(self):
        # The separator is the reader's language's (core/sections.py, `_comma`): the Arabic one in Arabic.
        self.env['res.lang']._activate_lang('ar_001')
        page = self.env['retail.smart.sales'].with_context(lang='ar_001').get_page('discounts', {'period': 'month'})
        # Maryam rang up sales in Zayed, Giza and the unlinked store.
        maryam = next(r for r in self.section(page, 'cashiers')['rows'] if r['name'] == 'مريم حسن')
        self.assertEqual(maryam['branches'].count('، '), 2)
        self.assertNotIn(', ', maryam['branches'])

    def test_a_count_short_in_one_branch_is_not_hidden_by_one_over_in_another(self):
        count = self.kpi(self.page('loss'), 'count')
        # Giza's count came out 35 short and Zayed's 30 over: the card nets them to -5, and says both.
        self.assertEqual(count['value'], -5.0)
        self.assertIn('35', count['sub'])
        self.assertIn('30', count['sub'])


@tagged('post_install', '-at_install')
class TestAPackCostThatCanBeRight(SalesMirrorCase):
    """Labneh (813) at 10 on 20 August: three at its own cost of 6, one carrying the cost of two (12,
    under 1.9 times its price, a sale below a cost that can be right) and one with no cost at all."""

    DAY = date(2026, 8, 20)

    @classmethod
    def _fill(cls):
        super()._fill()
        cnx = psycopg2.connect(cls.dsn)
        cur = cnx.cursor()
        cur.execute("INSERT INTO item (item_id, name, sector_id, dept_id) VALUES (813, 'لبنة', 2, 31)")
        for sth, cost in ((1020, 6), (1021, 6), (1022, 6), (1023, 12), (1024, 0)):
            sell(cur, cls.sink, sth, cls.DAY, 2, 813, 1, 10, cost)
        cnx.commit()
        cnx.close()

    def test_a_line_in_the_margin_is_not_divided_again(self):
        page = self.page('odd', part='cost', period='custom', date_from=self.DAY.isoformat(),
                         date_to=self.DAY.isoformat())
        row = next(r for r in self.section(page, 'cost')['rows'] if r['name'] == 'لبنة')
        # Recorded: 3 × (10 - 6) + (10 - 12). The line of 12 is already in it, a loss; the line with no
        # cost has no pack to divide, so the margin if corrected is the same.
        self.assertEqual(row['recorded'], 10.0)
        self.assertEqual(row['corrected'], 10.0, "a line with a cost that can be right was counted twice")
        self.assertEqual(self.kpi(page, 'corrected')['value'], self.kpi(page, 'recorded')['value'])
