"""Money, balance and profit: and
.

A balance is a quantity and the stock its money: a balance below zero adds nothing to any figure of
money, on any page, and opens as items to settle with no money in them. The margin is the sale
lines' own -- sales before tax less each line's cost -- on the lines with a real cost, a sale below
its cost included; a line whose cost is none or a pack's is counted apart as a
missing cost. The made-up chain of
tests/common.py, plus oil 1,000 below zero at Giza at an average cost of 50: 50,000 that must never
show. test_acceptance takes every figure of every page apart against what it opens, this new card
and these new columns with them.
"""
from datetime import datetime

import psycopg2

from odoo.tests import tagged

from odoo.addons.retail_smart_sales.models.core.model import PAGES

from .common import D_OCT, LAST, SalesMirrorCase

MONEY = {'amount', 'money', 'signed_amount', 'signed_money'}
OIL_AT_GIZA = (3, 600)


@tagged('post_install', '-at_install')
class TestMoney(SalesMirrorCase):

    @classmethod
    def _fill(cls):
        super()._fill()
        cnx = psycopg2.connect(cls.dsn)
        cur = cnx.cursor()
        cur.execute("INSERT INTO stock_item (sto_id, item_id, balance, avg_cost, last_sale_at) "
                    "VALUES (%s, %s, -1000, 50, %s)", (*OIL_AT_GIZA, datetime.combine(D_OCT, datetime.min.time())))
        cls._stock_day(cur)
        cnx.commit()
        cnx.close()

    @classmethod
    def _stock_day(cls, cur):
        cur.execute("DELETE FROM stock_day_store WHERE snap_day = %s", (LAST,))
        cur.execute(cls.sink._STOCK_DAY_SUMMARY, (LAST,))

    def _mirror(self, sql, args):
        """Changes the mirror for the rest of one test: the mirror is committed, so it is put back by
        the caller's own `finally`."""
        cnx = psycopg2.connect(self.dsn)
        cur = cnx.cursor()
        cur.execute(sql, args)
        self._stock_day(cur)
        cnx.commit()
        cnx.close()

    @staticmethod
    def _money(page):
        """Every figure of money on a page, by where it stands."""
        found = {}
        for kpi in page['kpis']:
            if kpi['kind'] in MONEY:
                found['kpi', kpi['key']] = kpi['value']
        for section in page['sections']:
            key, rows = section['key'], section.get('rows') or []
            if section['kind'] == 'table':
                money = [c[0] for c in section['columns'] if c[2] in MONEY]
                for n, row in enumerate(rows):
                    found.update({(key, n, column): row.get(column) for column in money})
            elif section['kind'] == 'matrix':
                money = [c[0] for c in section.get('extra') or [] if c[2] in MONEY]
                for n, row in enumerate(rows):
                    if section['value_kind'] in MONEY:
                        found[key, n] = (tuple(row['cells']), row.get('total'))
                    found.update({(key, n, column): row.get(column) for column in money})
            elif section.get('value_kind') in MONEY or section.get('figure_kind') in MONEY:
                for n, row in enumerate(rows):
                    found[key, n] = (row.get('value'), row.get('now'), row.get('prev'), row.get('figure'))
        return found

    # ------------------------------------------------------------------ a balance below zero is not money

    def test_a_balance_below_zero_adds_no_money_to_any_page(self):
        below = {name: self._money(self.page(name)) for name in PAGES}
        try:
            self._mirror("UPDATE stock_item SET balance = 0 WHERE sto_id = %s AND item_id = %s", OIL_AT_GIZA)
            at_zero = {name: self._money(self.page(name)) for name in PAGES}
        finally:
            self._mirror("UPDATE stock_item SET balance = -1000 WHERE sto_id = %s AND item_id = %s", OIL_AT_GIZA)
        for name in PAGES:
            with self.subTest(page=name):
                self.assertEqual(below[name], at_zero[name])
        # The stock is what is above zero only: 1,770, the 50,000 below zero in none of it.
        stock = self.page('stock')
        self.assertEqual(self.kpi(stock, 'value')['value'], 1770.0)
        self.assertEqual(self.kpi(self.page('owner'), 'stock')['value'], 1770.0)
        listed = self.drill(self.kpi(stock, 'value')['drill'])
        self.assertAlmostEqual(sum(r['value'] for r in listed['rows']), 1770.0, places=2)
        giza = next(r for r in self.section(stock, 'stock')['rows'] if r['name'] == 'الجيزة')
        self.assertEqual((giza['negative'], self.drill(giza['drills']['negative'])['total']), (1, 1))

    def test_below_zero_is_items_and_quantities_never_money(self):
        page = self.page('negatives')
        # Reva 3 below zero at Zayed and the oil 1,000 below at Giza: two items to settle.
        items = self.kpi(page, 'items')
        self.assertEqual([(k['key'], k['kind'], k['value']) for k in page['kpis']], [('items', 'int', 2)])
        # The one sum on the page is what each item sold for, money that came in; the balance below
        # zero is never money.
        self.assertEqual({where[2] for where in self._money(page)}, {'sold'})
        top = self.section(page, 'top')['rows']
        # A quantity written as one, never money's two decimals, and what it sold for beside it, a
        # sum that came in.
        self.assertEqual({(r['item'], r['balance']) for r in top}, {('زيت عباد', '\u200e-1,000'),
                                                                    ('ريفا بطاطس درجة تانيه', '\u200e-3')})
        self.assertTrue(all(r['sold'] >= 0 for r in top))
        kinds = {c[0]: c[2] for c in self.section(page, 'top')['columns']}
        self.assertEqual((kinds['balance'], kinds['sold']), ('text', 'amount'))
        # Branch under branch: every branch's rows together.
        started = []
        for row in top:
            if not started or started[-1] != row['name']:
                self.assertNotIn(row['name'], started, "a branch's rows are together")
                started.append(row['name'])
        # On paper, every one of them: the printed report asks for them all.
        every = self.section(self.page('negatives', every=True), 'top')
        self.assertEqual(len(every['rows']), 2)
        self.assertNotIn('largest', every['sub'])
        opened = self.drill(items['drill'])
        self.assertEqual(opened['total'], 2)
        self.assertFalse({'value', 'avg_cost'} & {c[0] for c in opened['columns']})
        self.assertFalse({'value', 'avg_cost'} & {k for r in opened['rows'] for k in r})
        self.assertNotIn('at cost', opened['title'])
        # The history counts the items below zero, not their value.
        history = self.section(page, 'history')
        self.assertEqual((history['value_kind'], history['rows'][-1]['now']), ('int', 2))
        # Nor are they a loss anywhere.
        self.assertNotIn('at_risk', {k['key'] for k in self.page('owner')['kpis']})
        loss = self.page('loss')
        self.assertEqual((self.kpi(loss, 'negative')['kind'], self.kpi(loss, 'negative')['value']), ('int', 2))
        self.assertEqual(dict((c[0], c[2]) for c in self.section(loss, 'branches')['columns'])['negative'], 'int')

    # ------------------------------------------------------------------ the margin is the lines' own

    def test_the_margin_is_the_lines_own_on_a_real_cost(self):
        page = self.page('profit')
        # October to the last whole day: sugar 120 at Zayed (cost 96) less the one sugar it took back
        # (10, cost 8), and 30 at the new store (24), Reva 105 at Giza (90) -- and Reva's two
        # at 84 at Zayed costing 90 each: a sale below cost, 12 taken off the margin, no longer a
        # missing cost left out of it. The returns are taken off the margin.
        self.assertEqual(self.kpi(page, 'ex_tax')['value'], 413.0)
        self.assertEqual(self.kpi(page, 'margin')['value'], 31.0)
        self.assertIn(f'{31 / 413 * 100:.1f}%', self.kpi(page, 'margin')['sub'])
        missing = self.kpi(page, 'cost_missing')
        self.assertEqual((missing['value'], self.kpi(page, 'bad')['value']), (0.0, 0.0))
        self.assertEqual(self.drill(missing['drill'])['total'], 0)
        # Each opens the lines it adds up: the margin its lines with a real cost through the
        # departments, Reva's 15 at Giza less its 12 under the cost at Zayed.
        depts = self.drill(self.kpi(page, 'margin')['drill'])['rows']
        self.assertEqual(round(sum(d['margin'] for d in depts), 2), 31.0)
        frozen = next(d for d in depts if d['name'] == 'مجمد')
        self.assertEqual((frozen['ex_tax'], frozen['cost'], frozen['margin_pct']),
                         (273.0, 270.0, round(3 / 273 * 100, 2)))
        reva = self.drill(frozen['drill'])['rows'][0]
        margin_lines = self.drill(reva['drills']['margin'])
        self.assertEqual((margin_lines['total'], sum(r['value'] for r in margin_lines['rows'])), (2, 3.0))
        # A cost that cannot be right is still counted apart: September's cheese at a carton's cost,
        # 120 on a price of 10, its 10 of sales before tax out of the margin and opened by its line.
        missing = self.kpi(self.page('profit', period='last_month'), 'cost_missing')
        self.assertEqual(missing['value'], 10.0)
        lines = self.drill(missing['drill'])
        self.assertEqual((lines['total'], sum(r['value'] for r in lines['rows'])), (1, 10.0))
        # The same margin wherever it shows: the owner's card and gross profit, the departments, the
        # waterfall.
        owner = self.page('owner')
        self.assertEqual(self.kpi(owner, 'margin')['value'], round(31 / 413 * 100, 2))
        self.assertEqual(self.kpi(owner, 'profit')['value'], 31.0)
        departments = {r['label']: r for r in self.section(self.page('departments'), 'departments')['rows']}
        self.assertEqual(departments['مجمد']['margin_pct'], round(3 / 273 * 100, 2))
        steps = {r['key']: r['value'] for r in self.section(page, 'waterfall')['rows']}
        self.assertEqual(steps, {'ex_tax': 413.0, 'cost': 382.0, 'margin': 31.0})

    def test_the_stock_s_average_cost_is_never_in_the_margin(self):
        def margins():
            return {(name, key): self.kpi(self.page(name), key)['value']
                    for name, key in (('profit', 'margin'), ('profit', 'cost_missing'), ('owner', 'margin'),
                                      ('owner', 'profit'), ('own', 'margin'))}
        before = margins()
        try:
            self._mirror("UPDATE stock_item SET avg_cost = avg_cost * 7 + 1 WHERE avg_cost IS NOT NULL", ())
            after = margins()
        finally:
            self._mirror("UPDATE stock_item SET avg_cost = (avg_cost - 1) / 7 WHERE avg_cost IS NOT NULL", ())
        self.assertEqual(before, after)
