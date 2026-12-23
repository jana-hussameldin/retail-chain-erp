"""Every figure adds up to what it opens, on every page and for every period (R38), on a chain closer
to a real day than tests/common.py alone: receipts of several lines, VAT on some, a discount typed on
a line and one on the whole receipt, a receipt paid partly another way, one returned weeks later
(status 99), a cheese sold by the piece and by the carton, and oil sold at its old price on the day
the new one starts. The made-up chain of tests/common.py, plus:

    12 Sep Zayed, Heba: oil at 28 (its price is 30: two rows saved the same minute, the higher id
             wins), Reva at 145 and Farm Frites fries at 80, in cash
    20 Sep Giza, Heba: two oil, three sugar and a piece of cheese with its VAT, by card; returned
             whole on 2 October, so the sale carries status 99
    25 Sep Zayed, Maryam: two cartons of cheese with their VAT and three pieces of it, by card
    1 Oct Zayed, Heba: oil at 30, Reva at 105 less 5 typed on the line, and a carton of cheese
             with its VAT and 10 off the whole receipt; 200 in cash and 140 another way

The cheese, the one taxed item, is written below at its shelf price with the 14% in it, and stored as
True5 keeps a taxed line (`_receipt`): its price and discounts before the tax, the VAT on top, and its
cost with the VAT paid on it.
    2 Oct oil rises to 35. Zayed, Maryam: two oil at 35, two sugar and two Kheir El Reef beans,
             by card; Giza, Karim: an oil still at 30 and a sugar, in cash
    3 Oct Giza, Maryam: Reva at 100 after 5 off, and fries, by card -- Reva at 100 in two
             branches is an offer;
             Zayed, Heba: four sugar less 15, more than a quarter of the line
    4 Oct Giza, Karim: sugar and oil, on a shift still open
"""
import json
import re
from datetime import date, datetime, time, timedelta

import psycopg2

from odoo import Command
from odoo.tests import tagged

from odoo.addons.retail_smart_sales.models.core.model import DRILLS, PAGES
from odoo.addons.retail_smart_sales.models.core.sql import DRILL_PAGE, RETURN, SALE
from odoo.addons.retail_smart_sales.models.features.changes import PRICE_CHANGES, SUPPLIER_RAISES

from .common import D_OCT, LAST, SalesMirrorCase, fill_market

D_SEP12, D_SEP20, D_SEP25 = date(2026, 9, 12), date(2026, 9, 20), date(2026, 9, 25)
D_OCT1, D_OCT2 = date(2026, 10, 1), date(2026, 10, 2)
TWO_MONTHS = {'period': 'custom', 'date_from': '2026-09-10', 'date_to': D_OCT.isoformat()}
PERIODS = ({'period': 'month'}, {'period': 'last_month'}, {'period': 'today'}, TWO_MONTHS)

# item, unit, qty, price, cost, typed discount, share of the receipt's discount, VAT[, unit factor]
OIL_SEP20, SUGAR_SEP20, CHEESE_SEP20 = (600, 1, 2, 30, 22, 0, 0, 0), (500, 1, 3, 10, 8, 0, 0, 0), \
    (710, 1, 1, 20, 15, 0, 0, 2.45614)
RECEIPTS = [  # sth, day, store, doc type, status, cashier, hour, lines, payments (type, value)
    (106, D_SEP12, 2, SALE, 1, 64, 12, [(600, 1, 1, 28, 22, 0, 0, 0), (22773, 1, 1, 145, 90, 0, 0, 0),
                                        (801, 1, 1, 80, 60, 0, 0, 0)], [(0, 253)]),
    (101, D_SEP20, 3, SALE, 99, 64, 19, [OIL_SEP20, SUGAR_SEP20, CHEESE_SEP20], [(1, 110)]),
    (108, D_SEP25, 2, SALE, 1, 63, 17, [(710, 4, 2, 220, 180, 0, 0, 54.03509, 12), (710, 1, 3, 20, 15, 0, 0, 7.36842)],
     [(1, 500)]),
    (103, D_OCT1, 2, SALE, 1, 64, 10, [(600, 1, 1, 30, 22, 0, 0, 0), (22773, 1, 1, 105, 90, 5, 0, 0),
                                       (710, 4, 1, 220, 180, 0, 10, 25.78947, 12)], [(0, 200), (7, 140)]),
    (102, D_OCT2, 3, RETURN, 1, 64, 10, [OIL_SEP20, SUGAR_SEP20, CHEESE_SEP20], [(0, 110)]),
    (104, D_OCT2, 2, SALE, 1, 63, 20, [(600, 1, 2, 35, 22, 0, 0, 0), (500, 1, 2, 10, 8, 0, 0, 0),
                                       (820, 1, 2, 15, 10, 0, 0, 0)], [(1, 120)]),
    (105, D_OCT2, 3, SALE, 1, 65, 11, [(600, 1, 1, 30, 22, 0, 0, 0), (500, 1, 1, 10, 8, 0, 0, 0)], [(0, 40)]),
    (107, D_OCT, 3, SALE, 1, 63, 9, [(22773, 1, 1, 105, 90, 5, 0, 0), (801, 1, 1, 80, 60, 0, 0, 0)],
     [(1, 180)]),
    (110, D_OCT, 2, SALE, 1, 64, 21, [(500, 1, 4, 10, 8, 15, 0, 0)], [(0, 25)]),
    (109, LAST, 3, SALE, 1, 65, 13, [(500, 1, 2, 10, 8, 0, 0, 0), (600, 1, 1, 35, 22, 0, 0, 0)], [(0, 55)]),
]

COUNT, MONEY, QTY = 'count', 'money', 'qty'
CLASS = {'int': COUNT, 'amount': MONEY, 'money': MONEY, 'signed_money': MONEY, 'signed_amount': MONEY,
         'num': QTY, 'qty': QTY}
# Figures that are not sums of the rows they open, wherever they are: averages and prices, rates and
# ages, and counts of distinct things (branches, cashiers, hours) that the rows they open repeat.
# They must still open, and the list they open must say what it holds.
NOT_SUMS = {'ticket', 'avg_price', 'price_today', 'gap', 'paid', 'list_price', 'price', 'avg_cost',
            'per_hour', 'per_day', 'days_left', 'value_a_day', 'order_level', 'cover', 'lift', 'best_index',
            'worst_index', 'ratio', 'days', 'hours', 'missing', 'sold_in', 'cashiers', 'branches', 'last_price'}
# Where a key that is a sum elsewhere is not (page or drill, section, key): the cards «invoices a
# day» and «lines an invoice», and how many days late a document was typed in.
NOT_SUMS_AT = {('hours', 'kpi', 'invoices'), ('items', 'kpi', 'lines'), ('docs', None, 'late')}
# Lists whose every row is one record -- a store item, a sale line, an invoice line, a shift, a
# document line -- and opens where it belongs (its item, its invoice): its figures are that record's,
# with nothing under them to add up.
RECORD_ROWS = {('stagnant', 'top'), ('negatives', 'top'), ('reorder', 'reorder'), ('reorder', 'long_out'),
               ('own', 'running_out'), 'long_out',
               'stock_items', 'lines', 'offer_lines', 'shifts', 'invoice', 'doc', 'item_moves', 'doc_lines'}
# On a row of the invoices drill, the item columns are its line of the invoice it opens.
RECORD_COLUMNS = {('invoices', 'item_qty'), ('invoices', 'item_net'), ('invoices', 'item_price')}
# What a figure adds up to in the list it opens, when it is not its own key or the list's count.
PRIMARY = {
    MONEY: {'branches': 'net', 'branch_days': 'net', 'invoices': 'net', 'invoice': 'net', 'item': 'net',
            'dept_items': 'net', 'category_items': 'net', 'depts': 'net', 'unit_items': 'net', 'lines': 'value',
            'offer_lines': 'value', 'docs': 'net', 'stock_items': 'value', 'item_points': 'lost',
            'item_prices': 'net', 'margin_items': 'margin', 'margin_depts': 'margin', 'supplier_balances': 'owed',
            'doc_lines': 'net'},
    QTY: {'unit_items': 'qty', 'item': 'qty', 'dept_items': 'qty', 'category_items': 'qty', 'lines': 'qty',
          'item_points': 'qty', 'stock_items': 'balance', 'item_prices': 'qty'},
}
# The column a drill's title sums, when its title says a sum of money.
TITLE_SUMS = {'branches': 'net', 'invoices': 'net', 'invoice': 'net', 'dept_items': 'net', 'category_items': 'net',
              'depts': 'net', 'margin_items': 'margin', 'margin_depts': 'margin', 'lines': 'value',
              'offer_lines': 'value', 'docs': 'net', 'doc': 'net', 'stock_items': 'value', 'item_points': 'lost',
              'supplier_balances': 'owed', 'doc_lines': 'net'}
# The drawings of features/charts.py (core/sections.py `_chart`).
CHARTS = ('curve', 'hbars', 'treemap', 'league', 'rings', 'steps', 'split')
MONEY_IN_TITLE = re.compile('\u2066(-?[\\d,]+\\.\\d\\d)\u2069')


def _receipt(cur, sth, day, sto, doc_type, status, cashier, hour, lines, payments):
    """One invoice of several lines and payments, on a closed shift of its own (open on the backup's
    last day). A line is written at its shelf price, its net what was paid for it: quantity × price
    less both discounts, VAT in. It is stored as True5 keeps it: a taxed line's price and discounts
    before the tax and its cost with the VAT paid on it (rate r: before tax = with it ÷ (1 + r))."""
    month = f'{day:%y_%m}'
    rows = []
    for n, (item, unit, qty, price, cost, disc, head, tax, *factor) in enumerate(lines, 1):
        value = round(qty * price - disc - head, 5)
        k = 1 + (tax / (value - tax) if tax else 0)
        rows.append((n, item, unit, qty, factor[0] if factor else 1, round(price / k, 5), round(cost * k, 5),
                     round(disc / k, 5), round(head / k, 5), tax, value))
    net = sum(r[10] for r in rows)
    sign = -1 if doc_type == RETURN else 1
    cash = sign * sum(value for pay_type, value in payments if pay_type == 0)
    start = datetime.combine(day, time())
    cur.execute("INSERT INTO shift (ps_id, safe_id, start_at, status, business_day, calc_cash, actual_cash) "
                "VALUES (%s, 1, %s, %s, %s, %s, %s)", (sth, start, 2 if day == LAST else 1, day, cash, cash))
    cur.execute("INSERT INTO invoice (month, sth_id, doc_type, status, sto_id, ps_id, cashier_id, doc_no, sold_at, "
                "business_day, total_value, net_value, head_disc, line_disc, line_tax, head_tax) "
                "VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, 0)",
                (month, sth, doc_type, status, sto, sth, cashier, str(sth), start + timedelta(hours=hour), day,
                 net - sum(r[9] for r in rows), net, sum(r[8] for r in rows), sum(r[7] for r in rows),
                 sum(r[9] for r in rows)))
    for n, item, unit, qty, factor, price, cost, disc, head, tax, value in rows:
        cur.execute("INSERT INTO invoice_line (month, sth_id, line_no, business_day, sto_id, doc_type, item_id, "
                    "unit_id, qty, unit_factor, price, cost, disc_value, head_disc, tax_value, head_tax, net_value) "
                    "VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, 0, %s)",
                    (month, sth, n, day, sto, doc_type, item, unit, qty, factor, price, cost, disc, head, tax, value))
    for n, (pay_type, value) in enumerate(payments, 1):
        cur.execute("INSERT INTO payment VALUES (%s, %s, %s, %s, %s, %s, %s, %s)",
                    (month, sth, n, day, sto, doc_type, pay_type, sign * value))


class G8ChainCase(SalesMirrorCase):

    @classmethod
    def _fill(cls):
        super()._fill()
        cnx = psycopg2.connect(cls.dsn)
        cur = cnx.cursor()
        cur.execute("INSERT INTO cashier VALUES (64, 'هبة'), (65, 'كريم')")
        cur.execute("INSERT INTO unit VALUES (4, 'كرتونة')")
        cur.execute("INSERT INTO item (item_id, name, sector_id, dept_id, category_id) VALUES "
                    "(710, 'جبنة رومي', 2, 31, NULL), (801, 'بطاطس فارم فريتس', 1, 30, 300), "
                    "(820, 'خير الريف فول', 2, 31, NULL)")
        cur.execute("UPDATE item SET category_id = 300 WHERE item_id = 22773")
        cur.execute("INSERT INTO item_class VALUES ('category', 300, '300', 'بطاطس مجمدة')")
        cur.execute("INSERT INTO item_price (cip_id, item_id, unit_id, price, price_date, sto_id) VALUES "
                    "(50, 600, 1, 28, '2026-09-01', 0), (51, 600, 1, 30, '2026-09-01', 0), "
                    "(52, 600, 1, 35, '2026-10-02', 0), (53, 710, 1, 17.54386, '2026-08-01', 0), "
                    "(54, 710, 4, 192.98246, '2026-08-01', 0), (55, 801, 1, 80, '2026-08-01', 0), "
                    "(56, 820, 1, 15, '2026-08-01', 0)")
        for receipt in RECEIPTS:
            _receipt(cur, *receipt)
        for day, sto in {(r[1], r[2]) for r in RECEIPTS}:
            for table in ('sales_day_store', 'sales_day_hour', 'sales_day_item', 'sales_day_unit'):
                cur.execute(f"DELETE FROM {table} WHERE business_day = %s AND sto_id = %s", (day, sto))
            for sql in cls.sink._SUMMARIES:
                cur.execute(sql, (day, sto) * (sql.count('%s') // 2))
        cur.execute("UPDATE stock_item SET balance = 7, last_sale_at = %s WHERE sto_id = 2 AND item_id = 600",
                    (datetime.combine(D_OCT2, time()),))
        for sto, item, balance, cost, last in [(3, 600, 4, 22, LAST), (2, 710, 30, 15, D_OCT1),
                                               (2, 801, 5, 60, D_SEP12), (3, 801, 2, 60, D_OCT)]:
            cur.execute("INSERT INTO stock_item (sto_id, item_id, balance, avg_cost, last_sale_at) "
                        "VALUES (%s, %s, %s, %s, %s)", (sto, item, balance, cost, datetime.combine(last, time())))
        cur.execute("DELETE FROM stock_day_store WHERE snap_day = %s", (LAST,))
        cur.execute(cls.sink._STOCK_DAY_SUMMARY, (LAST,))
        # Competitors' shelf prices, linked by barcode: oil dearer than Carrefour's, sugar cheaper than
        # Seoudi's, and Carrefour's Reva seen too long before the backup to compare.
        fill_market(cur, [
            ('carrefour', '06281006666666', 'زيت عباد', '1 لتر', '06281006666666', D_OCT, 32),
            ('seoudi', '06281009876543', 'سكر', '1 كجم', '06281009876543', LAST, '12.50'),
            ('carrefour', '06281001234567', 'ريفا بطاطس', None, '06281001234567', D_SEP20, 100),
        ])
        cnx.commit()
        cnx.close()


class FiguresAddUp:
    """Takes every figure of every page apart, on whatever chain the case filled: each card, table
    cell, matrix cell and row, bar and note opens its drill, each drill's rows open theirs down to
    the invoice, and wherever a figure is a sum -- money, a count, a quantity -- the rows it opens
    add up to it, to the piastre (to the pound in a page's table, which rounds to it). A drill must
    also say what it holds: a title, every column on every row, and the money in its title is what
    its rows add up to."""

    @staticmethod
    def title_value(found, index=0):
        """The money in a drill's title, as the screen prints it."""
        return float(MONEY_IN_TITLE.findall(found['title'])[index].replace(',', ''))

    def take_every_figure_apart(self, periods):
        self.opened, self.kinds, self.checked, self.failures = {}, set(), set(), []
        for filters in periods:
            for name in PAGES:
                self._check_page(name, filters)
        self.assertFalse(self.failures, f"{len(self.failures)} figures:\n" + '\n'.join(self.failures[:80]))

    def _open(self, drill):
        """Every row of a drill, past its first page: (the result, its rows)."""
        key = (drill['kind'], json.dumps(drill['params'], sort_keys=True))
        if key not in self.opened:
            found = self.drill(drill)
            rows = list(found['rows'])
            while len(rows) < (found['total'] or 0) and found.get('page'):
                rows += self.drill(drill, len(rows))['rows']
            self.opened[key] = (found, rows)
            self.kinds.add(drill['kind'])
            self._check_table(drill['kind'], None, found['columns'], rows, f"{drill['kind']} {drill['params']}")
            if not (isinstance(found['title'], str) and found['title'].strip() and found['columns']):
                self.failures.append(f"{drill['kind']} {drill['params']}: says nothing of what it holds")
            # What the title says the list adds up to, it does.
            column = 'item_net' if drill['kind'] == 'invoices' and drill['params'].get('item_id') \
                else TITLE_SUMS.get(drill['kind'])
            if drill['kind'] == 'shifts':
                said = [self.title_value(found, 0), self.title_value(found, 1)]
                summed = [sum(-(r['difference'] or 0) for r in rows if (r['difference'] or 0) < 0),
                          sum(r['difference'] or 0 for r in rows if (r['difference'] or 0) > 0)]
            elif column and MONEY_IN_TITLE.search(found['title']):
                said, summed = [self.title_value(found)], [sum(r.get(column) or 0 for r in rows)]
            else:
                said = summed = []
            if any(abs(s - t) > 0.005 * max(len(rows), 1) + 1e-6 for s, t in zip(said, summed)):
                self.failures.append(f"{drill['kind']} {drill['params']}: its title says {said}, its rows add up "
                                     f"to {summed}")
            for row in rows:
                missing = [col[0] for col in found['columns'] if col[0] not in row]
                if missing:
                    self.failures.append(f"{drill['kind']}: a row without {missing}")
        return self.opened[key]

    def _measure(self, key, kind, drill, found, rows):
        """What the rows a figure opened add up to, in the figure's own terms, or None when the figure
        has nothing to be compared with there."""
        what = CLASS[kind]
        opened, params = drill['kind'], drill['params']
        if opened == 'shifts' and what == MONEY:
            # The shifts list says what its rows came out short and over, in that order.
            return self.title_value(found, 1 if key == 'over' else 0)
        if opened == 'invoices' and params.get('item_id') and key in ('net', 'qty'):
            column = 'item_net' if what == MONEY else 'item_qty'
        elif opened == 'item' and key == 'balance':
            # A branch's balance stands on each unit it sold in: counted once a branch.
            return sum({r['branch']: r['balance'] or 0 for r in rows}.values())
        elif opened == 'negative_trace' and key == 'balance':
            # A balance below zero opens how it came about, which ends on True5's balance itself.
            return next(r['effect'] for r in rows if r['step'] == 'true5')
        elif opened == 'item_points' and key == 'below':
            column = 'lines'
        elif any(col[0] == key and CLASS.get(col[2]) == what for col in found['columns']) \
                and (opened, None, key) not in NOT_SUMS_AT:
            # The list's own column of the same name -- unless there it is not a sum (a receipt's
            # «typed in late» counts receipts, a document's is its days late).
            column = key
        elif what == COUNT:
            return found['total']
        else:
            column = PRIMARY[what].get(opened)
            if column is None:
                return None
        total = sum(r.get(column) or 0 for r in rows)
        # A return opens as itself: the list that showed it against the sales counted it negative.
        return abs(total) if opened == 'invoice' else total

    def _check(self, where, key, kind, value, drill, coarse=False):
        """The figure `value` (of column `key`, number format `kind`) against the drill it opens."""
        if drill is None:
            return
        found, rows = self._open(drill)
        if value is None or CLASS.get(kind) is None or key in NOT_SUMS or (where[0], where[1], key) in NOT_SUMS_AT:
            return
        measure = self._measure(key, kind, drill, found, rows)
        if measure is None:
            self.failures.append(f"{where} {key}={value}: {drill['kind']} has nothing it adds up to")
            return
        self.checked.add(where[0])
        if drill['kind'] == 'invoice':
            value = abs(value)
        # Rows are rounded to the piastre one by one; a page's table rounds to the pound.
        slack = 0.005 * max(len(rows), 1) + 1e-6
        if coarse and any(round(measure, places) == value for places in (0, 1)):
            return
        if abs(measure - value) > slack:
            self.failures.append(f"{where} {key}={value}: {drill['kind']} {drill['params']} adds up to "
                                 f"{round(measure, 3)}")

    def _check_table(self, owner, section, columns, rows, where, coarse=False):
        record = owner in RECORD_ROWS or (owner, section) in RECORD_ROWS
        for row in rows:
            drills = row.get('drills') or {}
            for key, _label, kind in columns:
                drill = drills[key] if key in drills else row.get('drill')
                if record or (owner, key) in RECORD_COLUMNS:
                    if drill:
                        self._open(drill)
                    continue
                self._check((owner, section, where), key, kind, row.get(key), drill, coarse)

    def _check_page(self, name, filters):
        page = self.page(name, **filters)
        where = f"{name} {filters.get('period')}"
        for kpi in page['kpis']:
            # A quantity's card is rounded to the unit (kilos sold read 13, not 12.75).
            self._check((name, 'kpi', where), kpi['key'], kpi['kind'], kpi['value'], kpi.get('drill'),
                        coarse=kpi['kind'] == 'num')
        for section in page['sections']:
            context = (name, section['key'], where)
            if section['kind'] == 'table':
                self._check_table(name, section['key'], section['columns'], section['rows'], where, coarse=True)
            elif section['kind'] == 'matrix':
                for row in section['rows']:
                    # A row's label opens what its total counted; a cell opens its own branch.
                    self._check(context, 'total', section['value_kind'], row.get('total'), row.get('drill'), True)
                    for value, drill in zip(row['cells'], row['cell_drills']):
                        self._check(context, None, section['value_kind'], value, drill, True)
            elif section['kind'] == 'bars':
                for row in section['rows']:
                    self._check(context, None, section['value_kind'], row['now'], row.get('drill'))
            elif section['kind'] in CHARTS:
                # A drawing's figure is its row's value, under the row's key where it has one (the
                # waterfall's steps); a share or days left opens its rows without adding up to them.
                for row in section['rows']:
                    if row.get('not_sum'):
                        self._check(context, None, 'text', None, row.get('drill'))
                    else:
                        self._check(context, row.get('key'), section['value_kind'], row.get('value'),
                                    row.get('drill'), coarse=True)
                    if 'series' in row:
                        self._check(context, None, 'money', round(sum(row['series']), 2), row['series_drill'])
            elif section['kind'] == 'notes':
                for note in section['items']:
                    self._check(context, None, 'text', None, note.get('drill'))
                    if note.get('page') and note['page'] not in PAGES:
                        self.failures.append(f"{where}: a note opens the unknown page {note['page']}")


@tagged('post_install', '-at_install')
class TestG8Acceptance(FiguresAddUp, G8ChainCase):

    def test_every_figure_of_every_page_adds_up_to_what_it_opens(self):
        self.take_every_figure_apart(PERIODS)
        # Every page with a figure that opens something was taken apart, and every drill was reached
        # from a page. The glossary has words, not figures.
        # The match with True5 has figures only for a day the agent wrote a digest of, which this
        # chain has not: test_charts fills one and takes them apart.
        # The decisions are this database's, not the mirror's figures (test_merges).
        quiet = {'advisor', 'reorder', 'glossary', 'match', 'decisions'}
        self.assertEqual(set(PAGES) - self.checked - quiet, set())
        self.assertEqual(set(DRILLS) - self.kinds, set())
        invoices = [json.loads(params) for kind, params in self.opened if kind == 'invoices']
        self.assertTrue(any(p.get('item_id') for p in invoices))
        self.assertTrue(any(p.get('item_ids') for p in invoices))

    # ------------------------------------------------------------------ R15: receipts of several lines

    def test_an_item_in_a_branch_opens_its_own_lines_not_the_whole_receipts(self):
        oil = self.drill({'kind': 'item', 'params': {'item_id': 600, 'stores': None, 'start': TWO_MONTHS['date_from'],
                                                     'end': D_OCT.isoformat()}})
        giza = next(r for r in oil['rows'] if r['branch'] == 'الجيزة')
        # Two oil on a receipt of 110 on 20 September, taken back whole on 2 October, and one on a
        # receipt of 40 the same day.
        self.assertEqual((giza['qty'], giza['net']), (1.0, 30.0))
        found = self.drill(giza['drill'])
        self.assertEqual(self.title_value(found), 30.0)
        self.assertEqual(sorted(r['item_net'] for r in found['rows']), [-60.0, 30.0, 60.0])
        self.assertEqual(sorted(r['net'] for r in found['rows']), [-110.0, 40.0, 110.0])

    def test_a_pair_bought_together_opens_the_receipts_carrying_both(self):
        pairs = self.section(self.page('basket'), 'pairs')['rows']
        # Oil and sugar on Maryam's receipt at Zayed and Karim's at Giza, both on 2 October.
        pair = next(r for r in pairs if (r['first'], r['second']) == ('سكر', 'زيت عباد'))
        self.assertEqual(pair['together'], 2)
        self.assertEqual(self.drill(pair['drill'])['total'], 2)

    def test_a_sale_returned_weeks_later_stays_in_its_month(self):
        # Giza in September: tests/common.py's 50 + 10 + 10 less the 105 taken back, and Heba's 110 of
        # the 20th, returned on 2 October; in October its 105 and the receipts of 40 and 180, less 110.
        def giza(page):
            return next(r for r in self.section(page, 'branches')['rows'] if r['name'] == 'الجيزة')['net']
        self.assertEqual(giza(self.page('owner', period='last_month')), 50 + 10 + 10 - 105 + 110)
        self.assertEqual(giza(self.page('owner')), 105 + 40 + 180 - 110)
        # Refunded, it is no customer's biggest invoice, and a photo of its receipt says so.
        top = self.section(self.page('loyalty', period='last_month'), 'top')['rows']
        self.assertNotIn('101', [r['doc_no'] for r in top if r['name'] == 'الجيزة'])
        found = self.env['retail.smart.sales'].check_invoice({'day': D_SEP20.isoformat(), 'doc_no': '101',
                                                                   'amount': 110})
        self.assertEqual([r['tone'] for r in found['rows']], ['warn'])

    # ------------------------------------------------------------------ R60: tax and typed discounts

    def test_margins_and_below_cost_are_read_before_tax(self):
        own = self.page('own')
        # Ours in October, before tax: Reva 105, 100 and 100, the two at 84, and the beans 30; their
        # cost 90 + 90 + 90 + 180 + 20. The two at 84 cost 90, above their price: a sale below cost, in
        # the margin, no longer a missing cost left out of it.
        ours = 105 + 100 + 100 + 2 * 84 + 30
        self.assertEqual(self.kpi(own, 'margin')['value'], round((ours - 470) / ours * 100, 2))
        # The chain: tests/common.py's 423 with a real cost at a cost of 390, Reva's two at 84
        # among them, and these receipts' lines, the cheese carton before its VAT (210 after the
        # receipt's discount) at its cost without VAT (180); less the returns, Zayed's sugar (10, cost
        # 8) and Heba's receipt of 20 September taken back on 2 October, its cheese before tax.
        sold = 423 + 30 + 100 + (210 - 25.78947) + 70 + 20 + 30 + 30 + 10 + 100 + 80 + 25
        returned = 10 + 60 + 30 + (20 - 2.45614)
        cost = (390 + 22 + 90 + 180 + 44 + 16 + 20 + 22 + 8 + 90 + 60 + 32) - (8 + 44 + 24 + 15)
        chain = sold - returned
        self.assertEqual(own['facts']['chain_margin'], round((chain - cost) / chain * 100, 2))
        # Under its cost: Reva at 84 against 90 (12) and sugar at 6.25 against 8 (7). The cheese
        # carton, 184.21 before tax against a cost of 205.20 with its VAT, is over its cost: 180
        # without it.
        self.assertEqual(self.kpi(self.page('odd'), 'under_cost')['value'], 19.0)
        odd = self.page('odd')
        self.assertEqual(self.kpi(odd, 'below_cost')['value'], 2)
        self.assertFalse([r for r in self.section(odd, 'odd')['rows']
                          if r['drill']['params']['kind'] == 'below_cost' and r['name'] == 'الجيزة'])

    def test_typed_discounts_and_offers_are_two_figures(self):
        page = self.page('discounts')
        # Typed at the till in October: 5 on Reva and 10 off a whole receipt (Heba, 1 October), 5
        # on Reva (Maryam, the 3rd) and 15 on four sugar (Heba, the 3rd).
        # The 10 off the cheese receipt is before tax in True5, 10 ÷ 1.14.
        carton = 10 / 1.14
        discount = self.kpi(page, 'discount')
        self.assertEqual(discount['value'], round(25 + carton, 2))
        self.assertAlmostEqual(sum(r['value'] for r in self.drill(discount['drill'])['rows']), 25 + carton, places=2)
        # Reva at 100 in two branches is an offer, 2 × 5; the 84s, the carton at 210 (before tax
        # 184.21 against 192.98), the oil at 30 on the day it rose to 35 and the sugar at 6.25 are
        # cashiers' own: 42 + 8.77 + 5 + 15. Both prices are read before tax.
        self.assertEqual((self.kpi(page, 'offers')['value'], self.kpi(page, 'cashier')['value']),
                         (10.0, round(62 + carton, 2)))
        heba = next(r for r in self.section(page, 'cashiers')['rows'] if r['name'] == 'هبة')
        self.assertEqual((heba['lost'], heba['discount'], heba['invoices']),
                         (round(15 + carton), round(20 + carton), 2))
        self.assertEqual(self.drill(heba['drills']['invoices'])['total'], 2)

    # ------------------------------------------------------------------ R59: the price of the day

    def test_two_prices_saved_the_same_minute_and_a_sale_on_the_day_a_price_changes(self):
        # 12 September: oil at 28, under the 30 saved the same minute as a 28 with a lower id.
        september = self.page('discounts', period='last_month')
        self.assertEqual(self.kpi(september, 'cashier')['value'], 2.0)
        # 2 October: oil still rung up at 30 the day it rose to 35, once; the day before, at 30, it
        # was its price.
        points = self.section(self.page('discounts'), 'points')['rows']
        oil = [(r['list_price'], r['paid'], r['lines']) for r in points if r['name'] == 'زيت عباد']
        self.assertEqual(oil, [(35.0, 30.0, 1)])


@tagged('post_install', '-at_install')
class TestEveryChangeCounted(SalesMirrorCase):
    """The «Prices changed» and «Purchase prices raised» cards were their tables' lengths, and never
    said more than 60. The made-up chain of tests/common.py, whose Reva went
    from 145 to 105 on 1 October, plus:

    prices 85 items from 10 to 11 on 2 October; tea held twice and merged, both numbers from 10
              to 11 that morning; coffee held twice and merged, at 20 and 30, the 20 raised to 22
    bought 65 items from Pepsico at 8 in September and at 9 on 2 October
    """

    @classmethod
    def _fill(cls):
        super()._fill()
        cnx = psycopg2.connect(cls.dsn)
        cur = cnx.cursor()
        cur.execute("INSERT INTO item (item_id, name, sector_id, dept_id) "
                    "SELECT n, 'صنف ' || n, 2, 31 FROM generate_series(7000, 7084) n")
        cur.execute("INSERT INTO item_price (cip_id, item_id, unit_id, price, price_date, sto_id) "
                    "SELECT 2 * n, n, 1, 10, '2026-08-01'::timestamp, 0 FROM generate_series(7000, 7084) n UNION ALL "
                    "SELECT 2 * n + 1, n, 1, 11, '2026-10-02'::timestamp, 0 FROM generate_series(7000, 7084) n")
        cur.execute("INSERT INTO item (item_id, name, sector_id, dept_id) VALUES "
                    "(960, 'شاي العروسة', 2, 31), (961, 'شاي العروسه', 2, 31), (962, 'بن', 2, 31), (963, 'بن', 2, 31)")
        cur.execute("INSERT INTO item_price (cip_id, item_id, unit_id, price, price_date, sto_id) VALUES "
                    "(9600, 960, 1, 10, '2026-08-01', 0), (9601, 961, 1, 10, '2026-08-01', 0), "
                    "(9602, 960, 1, 11, '2026-10-02 10:00', 0), (9603, 961, 1, 11, '2026-10-02 10:05', 0), "
                    "(9604, 962, 1, 20, '2026-08-01', 0), (9605, 963, 1, 30, '2026-08-02', 0), "
                    "(9606, 962, 1, 22, '2026-10-02', 0)")
        for month, sth, day, price in (('26_09', 7001, date(2026, 9, 5), 8), ('26_10', 7002, D_OCT2, 9)):
            cur.execute("INSERT INTO stock_doc (month, sth_id, doc_type, status, sto_id, supp_id, doc_no, doc_at, "
                        "doc_day, entered_at, net_value) VALUES (%s, %s, 2, 1, 2, 40, %s, %s, %s, %s, %s)",
                        (month, sth, f'P{sth}', day, day, day, 65 * price))
            cur.execute("INSERT INTO stock_doc_line (month, sth_id, line_no, doc_day, sto_id, doc_type, item_id, "
                        "unit_id, qty, price, cost, net_value) "
                        "SELECT %s, %s, n - 6999, %s, 2, 2, n, 1, 1, %s, %s, %s FROM generate_series(7000, 7064) n",
                        (month, sth, day, price, price, price))
            cur.execute(cls.sink._DOC_SUMMARY, (day, 2, day, 2))
        cnx.commit()
        cnx.close()

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        for key, main, members in (('960,961', 960, (960, 961)), ('962,963', 962, (962, 963))):
            cls.env['retail.sales.merge'].create({
                'key': key, 'name': str(main), 'main_item_id': main, 'state': 'approved',
                'member_ids': [Command.create({'item_id': item}) for item in members]})

    def every_row(self, drill):
        found = self.drill(drill)
        rows = list(found['rows'])
        while len(rows) < found['total']:
            more = self.drill(drill, len(rows))['rows']
            self.assertTrue(more, "a page past the last one")
            rows += more
        return found, rows

    def test_prices_changed_counts_every_change_and_opens_them_all(self):
        page = self.page('items')
        card, table = self.kpi(page, 'price_changes'), self.section(page, 'price_changes')
        # Reva, the 85, the tea once and the coffee: 88, of which the table lists the newest 60.
        self.assertEqual(card['value'], 88)
        self.assertEqual(len(table['rows']), PRICE_CHANGES)
        self.assertIn(f'{PRICE_CHANGES} of 88', table['sub'])
        found, rows = self.every_row(card['drill'])
        self.assertEqual((found['total'], len(found['rows']), found['page']), (88, DRILL_PAGE, DRILL_PAGE))
        self.assertEqual(len(rows), card['value'])
        self.assertEqual(len({(r['name'], r['unit'], r['where'], r['day']) for r in rows}), 88, "every change once")
        # The newest first, the table the drill's first rows; Reva the oldest.
        self.assertEqual([r['name'] for r in table['rows']], [r['name'] for r in rows[:PRICE_CHANGES]])
        self.assertEqual((rows[-1]['name'], rows[-1]['before'], rows[-1]['now'], rows[-1]['day']),
                         ('ريفا بطاطس درجة تانيه', 145.0, 105.0, '2026-10-01'))
        # Merged, the tea is one item whose price changed once; the coffee's 20 rose to 22, never
        # read against the other number's 30.
        self.assertEqual([(r['before'], r['now']) for r in rows if r['name'].startswith('شاي')], [(10.0, 11.0)])
        self.assertEqual([(r['before'], r['now']) for r in rows if r['name'] == 'بن'], [(20.0, 22.0)])
        # A row opens every price its item sold at.
        self.assertEqual({r['drill']['kind'] for r in rows}, {'item_prices'})

    def test_purchase_prices_raised_counts_every_raise_and_opens_them_all(self):
        page = self.page('suppliers')
        card, table = self.kpi(page, 'raised'), self.section(page, 'raised')
        self.assertEqual(card['value'], 65)
        self.assertEqual(len(table['rows']), SUPPLIER_RAISES)
        self.assertIn(f'{SUPPLIER_RAISES} of 65', table['sub'])
        found, rows = self.every_row(card['drill'])
        self.assertEqual((found['total'], len(rows)), (65, 65))
        self.assertEqual({(r['before'], r['now'], r['day']) for r in rows}, {(8.0, 9.0, '2026-10-02')})
        self.assertEqual(len({r['name'] for r in rows}), 65)
