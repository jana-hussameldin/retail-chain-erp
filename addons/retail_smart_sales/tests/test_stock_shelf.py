"""Stock read the way the shop works: the speed of an item over
the days it was on the shelf, and the items out for the whole speed window still on the reorder page,
in a group of their own.

The made-up chain of tests/common.py (the last whole day 3 October, the speed window 20 September to
3 October) and four more items:

    olive oil (950) Zayed: 30 received on 29 September, 10 sold on the 30th and 10 on 2 October, 10
                     left: 20 over the 5 days it was on the shelf, 4 a day, gone in 2.5 days -- not
                     20 over 14, which would leave it 7 days and off the list
    coffee (951) Giza: 28 received on 1 August, 7 sold on 25, 28 and 31 August and 2 September,
                     none left since: out for the whole window. Its last 14 days on the shelf sold
                     the 28, 2 a day at 50, though it sat 24 days before them
    cocoa (952) Giza: sold on 20 June, none left: out longer than the 90 days looked back
    yeast (953) Zayed: 2 sold at 30 on 25 September, never received, 2 below zero: one day on the
                     shelf, read as SPEED_MIN_DAYS
"""
from datetime import date, datetime, timedelta

import psycopg2

from odoo.tests import tagged

from .common import LAST, SalesMirrorCase
from .test_core import sell

OIL, COFFEE, COCOA, YEAST = 950, 951, 952, 953


def _at(day):
    return datetime.combine(day, datetime.min.time())


@tagged('post_install', '-at_install')
class TestStockShelf(SalesMirrorCase):

    @classmethod
    def _fill(cls):
        super()._fill()
        cnx = psycopg2.connect(cls.dsn)
        cur = cnx.cursor()
        cur.execute("INSERT INTO item (item_id, name, sector_id, dept_id) VALUES "
                    "(950, 'زيت زيتون', 2, 31), (951, 'بن محوج', 2, 31), (952, 'كاكاو', 2, 31), (953, 'خميرة', 2, 31)")
        sales = [  # sth, day, store, item, qty, price, cost
            (9501, date(2026, 9, 30), 2, OIL, 10, 60, 40), (9502, date(2026, 10, 2), 2, OIL, 10, 60, 40),
            (9511, date(2026, 8, 25), 3, COFFEE, 7, 50, 30), (9512, date(2026, 8, 28), 3, COFFEE, 7, 50, 30),
            (9513, date(2026, 8, 31), 3, COFFEE, 7, 50, 30), (9514, date(2026, 9, 2), 3, COFFEE, 7, 50, 30),
            (9521, date(2026, 6, 20), 3, COCOA, 5, 20, 10),
            (9531, date(2026, 9, 25), 2, YEAST, 2, 30, 5),
        ]
        for sth, day, sto, item, qty, price, cost in sales:
            sell(cur, cls.sink, sth, day, sto, item, qty, price, cost)
        for sth, day, sto, item, qty in ((9590, date(2026, 9, 29), 2, OIL, 30), (9591, date(2026, 8, 1), 3, COFFEE, 28)):
            cur.execute("INSERT INTO stock_doc (month, sth_id, doc_type, status, sto_id, supp_id, doc_no, doc_at, "
                        "doc_day, entered_at, net_value) VALUES (%s, %s, 2, 1, %s, 40, %s, %s, %s, %s, %s)",
                        (f'{day:%y_%m}', sth, sto, f'P{sth}', _at(day), day, _at(day), qty * 30))
            cur.execute("INSERT INTO stock_doc_line (month, sth_id, line_no, doc_day, sto_id, doc_type, item_id, "
                        "unit_id, qty, price, cost, net_value) VALUES (%s, %s, 1, %s, %s, 2, %s, 1, %s, 30, 30, %s)",
                        (f'{day:%y_%m}', sth, day, sto, item, qty, qty * 30))
            cur.execute("DELETE FROM stock_doc_day_store WHERE doc_day = %s AND sto_id = %s", (day, sto))
            cur.execute(cls.sink._DOC_SUMMARY, (day, sto, day, sto))
        stock = [  # store, item, balance, cost, last sale, last purchase
            (2, OIL, 10, 40, date(2026, 10, 2), date(2026, 9, 29)),
            (3, COFFEE, 0, 30, date(2026, 9, 2), date(2026, 8, 1)),
            (3, COCOA, 0, 10, date(2026, 6, 20), None),
            (2, YEAST, -2, 5, date(2026, 9, 25), None),
        ]
        for sto, item, balance, cost, last_sale, last_pur in stock:
            cur.execute("INSERT INTO stock_item (sto_id, item_id, balance, avg_cost, last_sale_at, last_pur_at) "
                        "VALUES (%s, %s, %s, %s, %s, %s)",
                        (sto, item, balance, cost, _at(last_sale), last_pur and _at(last_pur)))
        cur.execute("DELETE FROM stock_day_store WHERE snap_day = %s", (LAST,))
        cur.execute(cls.sink._STOCK_DAY_SUMMARY, (LAST,))
        cnx.commit()
        cnx.close()

    def _rows(self, page, key):
        return {r['item_id']: r for r in self.section(page, key)['rows']}

    def test_the_speed_is_read_over_the_days_on_the_shelf(self):
        page = self.page('reorder')
        rows = self._rows(page, 'reorder')
        # The olive oil sold 20 over the 5 days since it came in: 4 a day, its 10 gone in 2.5 days.
        oil = rows[OIL]
        self.assertEqual((oil['per_day'], oil['days_left'], oil['value_a_day'], oil['tone']), (4.0, 2.5, 240.0, 'warn'))
        # The yeast was on the shelf the one day it sold: read over SPEED_MIN_DAYS, not over one.
        yeast = rows[YEAST]
        self.assertEqual((yeast['per_day'], yeast['value_a_day'], yeast['tone']), (round(2 / 3, 1), 20.0, 'bad'))
        # What the one item out sold a day on the shelf.
        self.assertEqual(self.kpi(page, 'lost')['value'], 20.0)
        self.assertIn('on the shelf', self.section(page, 'reorder')['sub'])

    def test_out_for_the_whole_window_is_listed_apart_at_its_speed_before(self):
        page = self.page('reorder')
        group = self._rows(page, 'long_out')
        # The coffee, at its last 14 days on the shelf: 28 sold, 2 a day at 100 EGP; out since the day
        # after its last sale. The cocoa ran out before the 90 days looked back.
        self.assertEqual(set(group), {COFFEE})
        coffee = group[COFFEE]
        self.assertEqual((coffee['name'], coffee['per_day'], coffee['value_a_day'], coffee['out_since'],
                          coffee['balance'], coffee['tone']),
                         ('الجيزة', 2.0, 100.0, '2026-09-03', 0.0, 'bad'))
        self.assertNotIn(COFFEE, self._rows(page, 'reorder'))
        self.assertEqual(self.section(page, 'long_out')['title'], 'Out more than 14 days and still asked for')
        # Its card counts them, and opens exactly them.
        card = self.kpi(page, 'long_out')
        self.assertEqual((card['value'], card['tone']), (1, 'bad'))
        self.assertIn('100', card['sub'])
        opened = self.drill(card['drill'])
        self.assertEqual(opened['total'], card['value'])
        self.assertEqual([(r['item_id'], r['name'], r['per_day'], r['value_a_day'], r['out_since']) for r in opened['rows']],
                         [(r['item_id'], r['name'], r['per_day'], r['value_a_day'], r['out_since'])
                          for r in self.section(page, 'long_out')['rows']])
        self.assertEqual([c[0] for c in opened['columns']], [c[0] for c in self.section(page, 'long_out')['columns']])
        # Zayed alone holds none of it.
        zayed = self.page('reorder', branch_ids=[self.env['retail.sales.store'].search(
            [('sto_id', '=', 2)]).department_id.id])
        self.assertEqual(self.kpi(zayed, 'long_out')['value'], 0)
        # The advisor says it, and opens the same list.
        note = next(n for n in self.section(page, 'advice')['items'] if 'more than 14 days' in n['text'])
        self.assertIn('100', note['text'])
        self.assertEqual(note['drill'], card['drill'])
