"""The audit of, fixed (owner's decisions the same day): every profit, margin and cost
figure without VAT, the discounts read before tax on both sides, the returns taken off the margin, a
day complete only once every branch closed it, a single day set against the same weekday a week
before, a count typed wrong kept out of the cash short and over, and the drills that crashed or
could not add up.

The made-up chain of tests/common.py, plus tea, a 14% item whose True5 cost carries the VAT paid on
it (54.72 = 48 × 1.14 against a price of 50 before tax):

    3 Oct Zayed sells two tea, its till counted 1,140 for 114 (a digit too many); Giza sells one
            tea at 48 before tax, 2 off the price of the day; Zayed takes one tea back; Zayed sells
            an item the item list does not hold
    1 Sep a Giza shift opened and never closed, with one sugar on it
    tea's own price at Zayed was saved without a price on 2 October

TestCostVatMeasured, a chain of its own, measures the VAT in True5's cost on the purchases and reads every cost without it at the ratio found.
"""
import json
import re
from datetime import date, datetime, time, timedelta
from unittest.mock import patch

import psycopg2

from odoo.exceptions import UserError
from odoo.tests import tagged

from odoo.addons.retail_smart_sales.models.core import sql

from .common import D_MID, D_OCT, D_SEP, LAST, SalesMirrorCase

TEA, NOWHERE = 900, 999
TEA_COST = 54.72            # 48 without VAT


def _line(cur, sth, day, sto, doc_type, item, qty, price, cost, disc, tax, ps, calc=None, actual=None,
          status=1):
    """One invoice of one line on a shift of its own."""
    month = f'{day:%y_%m}'
    net = round(qty * price - disc + tax, 5)
    cash = -net if doc_type == 17 else net
    cur.execute("INSERT INTO shift (ps_id, safe_id, start_at, status, business_day, calc_cash, actual_cash) "
                "VALUES (%s, 1, %s, %s, %s, %s, %s)", (ps, datetime.combine(day, time(8)), status, day,
                                                        cash if calc is None else calc,
                                                        cash if actual is None else actual))
    cur.execute("INSERT INTO invoice (month, sth_id, doc_type, status, sto_id, ps_id, cashier_id, doc_no, sold_at, "
                "business_day, total_value, net_value, line_disc, line_tax) "
                "VALUES (%s, %s, %s, 1, %s, %s, 63, %s, %s, %s, %s, %s, %s, %s)",
                (month, sth, doc_type, sto, ps, str(sth), datetime.combine(day, time(15)), day, net - tax, net,
                 disc, tax))
    cur.execute("INSERT INTO invoice_line (month, sth_id, line_no, business_day, sto_id, doc_type, item_id, unit_id, "
                "qty, unit_factor, price, cost, disc_value, tax_value, net_value) "
                "VALUES (%s, %s, 1, %s, %s, %s, %s, 1, %s, 1, %s, %s, %s, %s, %s)",
                (month, sth, day, sto, doc_type, item, qty, price, cost, disc, tax, net))
    cur.execute("INSERT INTO payment VALUES (%s, %s, 1, %s, %s, %s, 0, %s)", (month, sth, day, sto, doc_type, cash))


@tagged('post_install', '-at_install')
class TestAuditFixes(SalesMirrorCase):

    @classmethod
    def _fill(cls):
        super()._fill()
        cnx = psycopg2.connect(cls.dsn)
        cur = cnx.cursor()
        cur.execute("INSERT INTO item_class VALUES ('tax', 1, '0', 'معفي'), ('tax', 3, '14', '14%')")
        cur.execute("INSERT INTO item (item_id, name, sector_id, dept_id, tax_id) VALUES (%s, 'شاي', 2, 31, 3)", (TEA,))
        cur.execute("UPDATE item SET tax_id = 1 WHERE item_id = 500")
        cur.execute("INSERT INTO item_price (cip_id, item_id, unit_id, price, price_date, sto_id) VALUES "
                    "(90, %s, 1, 50, '2026-08-01', 0), (91, %s, 1, NULL, '2026-10-02', 2)", (TEA, TEA))
        _line(cur, 901, D_OCT, 2, 51, TEA, 2, 50, TEA_COST, 0, 14, 901, calc=114, actual=1140)
        _line(cur, 902, D_OCT, 3, 51, TEA, 1, 50, TEA_COST, 2, 6.72, 902)
        _line(cur, 903, D_OCT, 2, 17, TEA, 1, 50, TEA_COST, 0, 7, 903)
        _line(cur, 904, D_OCT, 2, 51, NOWHERE, 1, 10, 8, 0, 0, 904)
        _line(cur, 905, D_SEP, 3, 51, 500, 1, 10, 8, 0, 0, 905, status=2)
        for day, sto in ((D_OCT, 2), (D_OCT, 3), (D_SEP, 3)):
            for table in ('sales_day_store', 'sales_day_hour', 'sales_day_item', 'sales_day_unit'):
                cur.execute(f"DELETE FROM {table} WHERE business_day = %s AND sto_id = %s", (day, sto))
            for statement in cls.sink._SUMMARIES:
                cur.execute(statement, (day, sto) * (statement.count('%s') // 2))
        cur.execute("INSERT INTO stock_item (sto_id, item_id, balance, avg_cost, last_sale_at) VALUES (2, %s, 10, %s, %s)",
                    (TEA, TEA_COST, datetime.combine(D_OCT, time())))
        cur.execute("DELETE FROM stock_day_store WHERE snap_day = %s", (LAST,))
        cur.execute(cls.sink._STOCK_DAY_SUMMARY, (LAST,))
        cnx.commit()
        cnx.close()

    def _mirror(self, statement, args=()):
        cnx = psycopg2.connect(self.dsn)
        cnx.cursor().execute(statement, args)
        cnx.commit()
        cnx.close()

    def _tea(self, **filters):
        sales = self.env['retail.smart.sales']
        with sales._cursor() as cur:
            p = sales._period(cur, {'period': 'month', **filters})
            return sales._margins(cur, p['start'], p['end'], None, group='l.item_id', item_ids=[TEA])[TEA]

    # ------------------------------------------------------------------ cost without VAT

    def test_a_taxed_items_cost_is_read_without_its_vat(self):
        tea = self._tea()
        # 2 sold and 1 at 48 before tax, 1 taken back: 100 + 48 - 50 before tax, cost 48 a piece.
        self.assertAlmostEqual(tea['ex_tax'], 98, places=2)
        self.assertAlmostEqual(tea['cost'], 96, places=2)
        self.assertAlmostEqual(tea['margin'], 2, places=2)
        self.assertEqual(tea['bad'], 0, "a VAT-inclusive cost above the price before tax is a real cost")
        self.assertAlmostEqual(tea['cost_vat'], 2 * TEA_COST, places=2)
        self.assertAlmostEqual(tea['sales_vat'], 114 + 54.72 - 57, places=2)

    def test_the_vat_rate_is_one_switch(self):
        with patch.object(sql, 'COST_INCLUDES_VAT', False):
            self.assertEqual(sql.without_vat('l.cost', '0.14'), '(l.cost)')
        cost = sql.without_vat('114', '0.14')
        # Nothing measured for a rate: 1 + the rate, as the statement is written.
        self.assertEqual(sql.cost_vat_measured(cost, {}), cost)
        self.assertEqual(sql.cost_vat_measured(cost, {0.05: 1.048}).count('ELSE 1 + (0.14)'), 1)
        sales = self.env['retail.smart.sales']
        with sales._cursor() as cur:
            self.assertEqual(cur._cost_vat(), {}, "tea alone at 14%, and no purchase of it: too few to measure")
            cur.execute(f"SELECT {cost}")
            self.assertAlmostEqual(cur.fetchone()[0], 100, places=4)
            cur.execute(f"SELECT {sql.cost_vat_measured(cost, {0.14: 1.12})}")
            self.assertAlmostEqual(cur.fetchone()[0], 114 / 1.12, places=4)

    def test_the_margin_drill_shows_the_rate_and_the_figures_with_vat(self):
        profit = self.page('profit')
        vat = self.section(profit, 'vat')
        row = next(r for r in vat['rows'] if '14' in r['name'])
        found = self.drill(row['drill'])
        tea = next(r for r in found['rows'] if r['item'] == 'شاي')
        self.assertEqual(tea['vat_rate'], 14)
        self.assertAlmostEqual(tea['cost_vat'], 2 * TEA_COST, places=2)
        self.assertIn(en("without VAT"), self.kpi(profit, 'margin')['sub'])
        lines = self.drill(tea['drills']['margin'])
        self.assertAlmostEqual(sum(r['value'] for r in lines['rows']), tea['margin'], places=2)
        self.assertTrue(any(r['badges'].get('qty') for r in lines['rows']), "the returned tea is listed, taken off")

    def test_a_taxed_item_under_its_vat_inclusive_cost_is_not_sold_below_cost(self):
        odd = self.page('odd', part='odd')
        found = self.drill(self.kpi(odd, 'below_cost')['drill'])
        self.assertFalse([r for r in found['rows'] if r['item'] == 'شاي'])
        review = self.page('owner', part='review')
        self.assertEqual(self.kpi(review, 'under_cost')['value'], 1,
                         "Reva at 84 for a cost of 90 is under its cost; the tea, at 48 for 50, is not")

    def test_stock_is_valued_without_vat(self):
        stock = self.page('stock')
        found = self.drill(self.kpi(stock, 'value')['drill'])
        tea = next(r for r in found['rows'] if r['item'] == 'شاي')
        self.assertAlmostEqual(tea['value'], 10 * 48, places=2)
        self.assertAlmostEqual(tea['avg_cost'], TEA_COST, places=2)

    # ------------------------------------------------------------------ a sale below its cost

    def test_only_a_missing_cost_or_a_packs_cost_cannot_be_right(self):
        """: a cost above the price is a sale below cost,
        unless it is a pack's, PACK_COST_TIMES the price or more."""
        sales = self.env['retail.smart.sales']
        with sales._cursor() as cur:
            for cost, price, bad in ((0, 10, True), (None, 10, True), (8, 10, False), (10.7, 10, False),
                                     (15, 10, False), (18.9, 10, False), (19, 10, True), (120, 10, True)):
                cur.execute(f"SELECT {sql.BAD_COST}, {sql.REAL_COST} FROM (SELECT %s::numeric AS cost, "
                            "%s::numeric AS price, NULL::numeric AS tax_value, NULL::numeric AS head_tax, "
                            "10::numeric AS net_value) l, (SELECT NULL::numeric AS vat_rate) l_vat", (cost, price))
                self.assertEqual(cur.fetchone(), (bad, not bad), (cost, price))

    def test_a_sale_below_a_cost_that_can_be_right_takes_the_margin_down(self):
        """Reva, 2 at 84 at Zayed on 3 October for a cost of 90, was left out of the margin as a cost
        that cannot be right: the margin read Giza's one at 105 alone, 15."""
        sales = self.env['retail.smart.sales']
        period = {'start': '2026-10-01', 'end': D_OCT.isoformat()}
        with sales._cursor() as cur:
            reva = sales._margins(cur, date(2026, 10, 1), D_OCT, None, group='l.item_id',
                                      item_ids=[22773])[22773]
        self.assertEqual(reva['bad'], 0)
        self.assertAlmostEqual(reva['ex_tax'], 2 * 84 + 105, places=2)
        self.assertAlmostEqual(reva['cost'], 3 * 90, places=2)
        self.assertAlmostEqual(reva['margin'], 3, places=2, msg="15 at Giza, less 12 under the cost at Zayed")
        lines = sales.drill('lines', {'kind': 'margin', 'item_id': 22773, **period})
        self.assertAlmostEqual(sum(r['value'] for r in lines['rows']), reva['margin'], places=2)
        self.assertEqual(sorted(round(r['value'], 2) for r in lines['rows']), [-12, 15])
        self.assertEqual(dict((c[0], c[2]) for c in lines['columns'])['value'], 'signed_money',
                         "a line's margin below zero is a difference, never money below zero")
        # The same line is a sale below cost, and not a cost that cannot be right: never both.
        below = sales.drill('lines', {'kind': 'below_cost', 'item_id': 22773, **period})
        self.assertEqual(below['total'], 1)
        self.assertAlmostEqual(below['rows'][0]['value'], 12, places=2)
        self.assertEqual(sales.drill('lines', {'kind': 'bad_cost', 'item_id': 22773, **period})['total'], 0)

    def test_a_packs_cost_on_a_piece_is_still_left_out(self):
        """The cheese Giza sold on 15 September at a carton's cost, 120 on a price of 10: a cost that
        cannot be right, out of the margin and on the cost page, never a sale 110 under its cost."""
        sales = self.env['retail.smart.sales']
        period = {'start': D_MID.isoformat(), 'end': D_MID.isoformat()}
        with sales._cursor() as cur:
            cheese = sales._margins(cur, D_MID, D_MID, None, group='l.item_id', item_ids=[700])[700]
        self.assertEqual(cheese['bad'], 1)
        self.assertAlmostEqual(cheese['cost_missing'], 10, places=2)
        self.assertAlmostEqual(cheese['margin'], 2, places=2, msg="its other line, at its own cost of 8")
        self.assertEqual(sales.drill('lines', {'kind': 'below_cost', 'item_id': 700, **period})['total'], 0)
        self.assertEqual(sales.drill('lines', {'kind': 'bad_cost', 'item_id': 700, **period})['total'], 1)
        cost = self.page('odd', part='cost', period='custom', date_from=period['start'], date_to=period['end'])
        row = next(r for r in self.section(cost, 'cost')['rows'] if r['name'] == 'جبنة شيدر كرتونة')
        self.assertIn('pack', row['reading'])

    # ------------------------------------------------------------------ discounts and returns

    def test_a_discount_on_a_taxed_item_is_seen(self):
        discounts = self.page('discounts')
        found = self.drill(self.kpi(discounts, 'cashier')['drill'])
        tea = [r for r in found['rows'] if r['item'] == 'شاي']
        self.assertEqual(len(tea), 1, "48 before tax against 50 is under the price of the day, VAT or not")
        self.assertAlmostEqual(tea[0]['value'], 2, places=2)
        self.assertNotIn('in it already', self.kpi(discounts, 'discount_rate')['hint'])

    def test_a_price_saved_later_the_same_day_leaves_the_mornings_sales_alone(self):
        """Review a price held from the start of its day, so a price cut at 18:00 read the
        afternoon's sales at the old price as no discount at all. Tea was sold at 15:00 under its 50."""
        self._mirror("INSERT INTO item_price (cip_id, item_id, unit_id, price, price_date, sto_id) VALUES "
                     "(92, %s, 1, 48, %s, 0)", (TEA, datetime.combine(D_OCT, time(18))))
        self.addCleanup(self._mirror, "DELETE FROM item_price WHERE cip_id = 92")
        self.env['retail.smart.sales.page.cache'].sudo().search([]).unlink()
        found = self.drill(self.kpi(self.page('discounts'), 'cashier')['drill'])
        self.assertEqual([r['item'] for r in found['rows'] if r['item'] == 'شاي'], ['شاي'])

    def test_a_price_row_with_no_price_keeps_the_one_before(self):
        """A row saved with no price, chain-wide on the morning of the sale, is no price: the line keeps
        the 50 before it and its discount is still seen."""
        self._mirror("INSERT INTO item_price (cip_id, item_id, unit_id, price, price_date, sto_id) VALUES "
                     "(93, %s, 1, NULL, %s, 0)", (TEA, datetime.combine(D_OCT, time(7))))
        self.addCleanup(self._mirror, "DELETE FROM item_price WHERE cip_id = 93")
        self.env['retail.smart.sales.page.cache'].sudo().search([]).unlink()
        found = self.drill(self.kpi(self.page('discounts'), 'cashier')['drill'])
        self.assertEqual([r['item'] for r in found['rows'] if r['item'] == 'شاي'], ['شاي'])

    def test_a_small_discount_on_a_cheap_item_is_seen(self):
        """0.45 off a 4 EGP item is 11% and was never seen under the flat 0.5. The
        margin is 2% of the price on a cheap item, still 0.5 on a dear one."""
        sales = self.env['retail.smart.sales']
        with sales._cursor() as cur:
            for paid, price, below in ((3.55, 4, True), (3.95, 4, False), (99.6, 100, False), (99.4, 100, True)):
                cur.execute(f"SELECT {sql.below_price()} FROM (SELECT %(paid)s::numeric AS paid, "
                            "%(price)s::numeric AS list_price) x", {'paid': paid, 'price': price, 'tol': sql.PRICE_TOLERANCE})
                self.assertEqual(cur.fetchone()[0], below, (paid, price))

    def test_the_owners_discount_rate_reads_both_prices_before_tax(self):
        owner = self.page('owner', part='owner')
        discounts = self.page('discounts', part='discounts')
        self.assertEqual(self.kpi(owner, 'discount_rate')['value'], self.kpi(discounts, 'discount_rate')['value'])

    # ------------------------------------------------------------------ days and comparisons

    def test_a_day_is_complete_only_once_every_branch_closed_it(self):
        sales = self.env['retail.smart.sales']
        with sales._cursor() as cur:
            self.assertEqual(sales._last_days(cur), (LAST, LAST - timedelta(days=1)))
        self._mirror("INSERT INTO shift (ps_id, safe_id, start_at, status, business_day) VALUES (990, 2, %s, 2, %s)",
                     (datetime.combine(D_OCT, time(9)), D_OCT))
        try:
            with sales._cursor() as cur:
                self.assertEqual(sales._last_days(cur), (LAST, D_OCT - timedelta(days=1)),
                                 "a shift still open in one branch holds the day back for the chain")
                p = sales._period(cur, {'period': 'yesterday'})
            self.assertTrue(p['partial'], "yesterday with a shift still open is not compared")
        finally:
            self._mirror("DELETE FROM shift WHERE ps_id = 990")

    def test_a_shift_never_closed_is_named_and_holds_no_day_back(self):
        sales = self.env['retail.smart.sales']
        with sales._cursor() as cur:
            stuck = sales._stuck_shifts(cur)
            self.assertEqual([day for _name, day in stuck], [D_SEP])
            self.assertEqual(sales._last_days(cur)[1], LAST - timedelta(days=1))
        fresh = self.page('owner')['freshness']
        self.assertIn('01/09', fresh['stuck_note'])

    def test_a_branch_day_the_agent_held_back_is_named_on_the_band(self):
        """A day and branch held back for an invoice True5 must correct (pos_sync_agent) is short in
        every figure: the band says so until a later run writes it."""
        sales = self.env['retail.smart.sales']
        with sales._cursor() as cur:
            self.assertIsNone(sales._freshness(cur)['held_note'])
        checks = [{'name': 'sale payments = sale net', 'hard': True, 'total': 6, 'ok': 5, 'passed': False,
                   'error': '', 'documents': [{'month': '26_10', 'sth_id': 6, 'doc_no': 'P6', 'sto_id': 2,
                                               'net': '12.00', 'against': '10.00', 'day': '2026-10-04'}]}]
        self.addCleanup(self._mirror, "INSERT INTO sync_run (status, finished_at) VALUES ('ok', now())")
        self._mirror("INSERT INTO sync_run (status, finished_at, checks) VALUES ('ok', now(), %s::jsonb)",
                     (json.dumps(checks),))
        with sales._cursor() as cur:
            branch = sales._store_names(cur)[2]
            note = sales._freshness(cur)['held_note']
        for said in (branch, '04/10', 'P6'):
            self.assertIn(said, note)

    def test_one_day_is_set_against_the_same_weekday_a_week_before(self):
        sales = self.env['retail.smart.sales']
        with sales._cursor() as cur:
            p = sales._period(cur, {'period': 'custom', 'date_from': '2026-10-03', 'date_to': '2026-10-03'})
        self.assertEqual((p['prev_start'], p['prev_end']), (date(2026, 9, 26), date(2026, 9, 26)))
        self.assertEqual(p['prev_start'].weekday(), p['start'].weekday())

    def test_the_profit_change_reads_the_same_branches(self):
        owner = self.page('owner', part='owner', period='custom', date_from='2026-10-01', date_to='2026-10-03')
        self.assertIn(en("same branches"), self.kpi(owner, 'profit')['sub'])

    def test_the_month_close_card_says_the_same_branches_change(self):
        owner = self.page('owner', part='owner')
        forecast = self.page('forecast')
        self.assertEqual(self.kpi(owner, 'month_close')['delta'], self.kpi(forecast, 'forecast')['delta'])

    def test_days_of_stock_read_only_lines_with_a_real_cost(self):
        sales = self.env['retail.smart.sales']
        with sales._cursor() as cur:
            p = sales._period(cur, {'period': 'month'})
            cost = sales._cost_a_day(cur, p, [3])[3]
        # Giza's real costs over its days: the cheese at its own cost, the sugar, Reva, and the
        # tea at 48; the cheese at a carton's cost (120 a piece) is not in it.
        self.assertLess(cost, 120)

    def test_net_sales_open_their_parts_down_to_the_invoice_lines(self):
        owner = self.page('owner', part='owner')
        net = self.kpi(owner, 'net')
        branches = self.drill(net['drill'])
        self.assertAlmostEqual(sum(r['net'] for r in branches['rows']), net['value'], places=2)
        for row in branches['rows']:
            # at list price before tax − discounts + VAT − returns + rounding = net, to the piastre
            self.assertAlmostEqual(row['list_ex'] - row['discount'] + row['vat'] - row['returns'] + row['rounding'],
                                   row['net'], places=2, msg=row['branch'])
            for day in self.drill(row['drill'])['rows']:
                self.assertAlmostEqual(day['list_ex'] - day['discount'] + day['vat'] - day['returns']
                                       + day['rounding'], day['net'], places=2)
        zayed = next(r for r in branches['rows'] if r['branch'] == 'زايد')
        self.assertAlmostEqual(zayed['vat'], 14, places=2)       # the two tea's VAT, the returned one's apart
        invoice = self.env['retail.smart.sales'].drill('invoice', {'month': f'{D_OCT:%y_%m}', 'sth_id': 901})
        for line in invoice['rows']:
            self.assertAlmostEqual(line['gross'] - line['discount'], line['ex_tax'], places=2)
            self.assertAlmostEqual(line['ex_tax'] + line['vat'], line['net'], places=2)

    def test_margin_opens_sold_less_returned(self):
        found = self.drill(self.kpi(self.page('profit'), 'margin')['drill'])
        for row in found['rows']:
            self.assertAlmostEqual(row['sold_ex'] - row['returned_ex'], row['ex_tax'], places=2)

    # ------------------------------------------------------------------ cash

    def test_a_count_a_digit_short_is_typed_wrong_not_short(self):
        """A digit too few, or two, is typed wrong as a digit too many is."""
        sales = self.env['retail.smart.sales']
        cases = ((7540, 754, 'typo'), (7540, 75.4, 'typo'), (7540, 760, 'typo'), (7540, 75720, 'typo'),
                 (114, 1140, 'typo'), (7540, 600, 'short'), (7540, 5000, 'short'), (900, 90, 'short'),
                 (7540, 7600, 'over'))
        with sales._cursor() as cur:
            for calc, actual, kind in cases:
                cur.execute(f"SELECT {sql.CASH_MISTYPED}, {sql.CASH_SHORT}, {sql.CASH_OVER} FROM "
                            "(SELECT %s::numeric AS calc_cash, %s::numeric AS actual_cash) s", (calc, actual))
                self.assertEqual(cur.fetchone(), (kind == 'typo', kind == 'short', kind == 'over'), (calc, actual))
        # Giza's till on 2 October, 7,540 on the system and 754 counted: the page, its table and the
        # shifts it opens all read it typed wrong, and short by nothing.
        day = D_OCT - timedelta(days=1)
        cnx = psycopg2.connect(self.dsn)
        _line(cnx.cursor(), 906, day, 3, 51, 500, 754, 10, 8, 0, 0, 906, calc=7540, actual=754)
        cnx.commit()
        cnx.close()
        for table, key in (('payment', 'sth_id'), ('invoice_line', 'sth_id'), ('invoice', 'sth_id'),
                           ('shift', 'ps_id')):
            self.addCleanup(self._mirror, f"DELETE FROM {table} WHERE {key} = 906")
        self.env['retail.smart.sales.page.cache'].sudo().search([]).unlink()
        loss = self.page('loss', period='custom', date_from=day.isoformat(), date_to=day.isoformat())
        self.assertEqual(self.kpi(loss, 'cash_typo')['value'], 1)
        self.assertEqual(self.kpi(loss, 'cash_short')['value'], 0, "754 for 7,540 is not 6,786 short")
        giza = next(r for r in self.section(loss, 'cash')['rows'] if r['typo'])
        self.assertEqual((giza['short'], giza['over']), (0, 0))
        typed = self.drill(self.kpi(loss, 'cash_typo')['drill'])
        self.assertEqual(typed['total'], 1)
        self.assertEqual(typed['rows'][0]['badges'].get('counted'), en("typed wrong?"))
        self.assertEqual(self.drill(self.kpi(loss, 'cash_short')['drill'])['total'], 0)

    def test_a_count_typed_wrong_is_neither_short_nor_over(self):
        loss = self.page('loss', period='custom', date_from='2026-10-03', date_to='2026-10-03')
        self.assertEqual(self.kpi(loss, 'cash_typo')['value'], 1)
        zayed = next(r for r in self.section(loss, 'cash')['rows'] if r['typo'])
        self.assertEqual(zayed['over'], 0, "1,140 counted for 114 is a digit too many, not 1,026 over")
        found = self.drill(self.kpi(loss, 'cash_typo')['drill'])
        self.assertEqual(found['total'], 1)
        self.assertEqual(found['rows'][0]['badges'].get('counted'), en("typed wrong?"))

    # ------------------------------------------------------------------ drills

    def test_a_price_saved_without_a_price_opens_the_item_and_the_branch(self):
        period = {'start': '2026-10-01', 'end': LAST.isoformat()}
        item = self.env['retail.smart.sales'].drill('item', {'item_id': TEA, **period})
        self.assertTrue(item['rows'])
        branch = self.env['retail.smart.sales'].drill('branch', {'sto_id': 2, **period})
        self.assertTrue(branch['rows'])

    def test_the_family_rows_read_the_branches_the_item_was_opened_for(self):
        sales = self.env['retail.smart.sales']
        members = [{'item_id': 500, 'is_pack': False, 'factor': 1, 'match': 'barcode'},
                   {'item_id': 600, 'is_pack': True, 'factor': 12, 'match': 'barcode'}]
        with patch.object(type(sales), '_family_of', lambda self, cur, item: (1, members)):
            with sales._cursor() as cur:
                section = sales._item_family_section(cur, 500, D_SEP, LAST, [3], {})
        sugar = next(r for r in section['rows'] if r['item'] == 'سكر')
        # Giza alone: its sugar, not Zayed's.
        self.assertEqual(sugar['sales'], 5 * 10 + 10)

    def test_no_department_opens_every_line_it_counts(self):
        period = {'start': '2026-10-01', 'end': LAST.isoformat()}
        depts = self.env['retail.smart.sales'].drill('margin_depts', {'stores': [2], **period})
        none = next(r for r in depts['rows'] if r['name'] == en("No department"))
        items = self.drill(none['drill'])
        self.assertAlmostEqual(sum(r['margin'] for r in items['rows']), none['margin'], places=2)

    def test_a_printed_list_prints_columns_it_has(self):
        # Portrait paper: each wide list names the columns it prints, and every one of them is a column
        # the list has; the screen keeps them all.
        sales = self.env['retail.smart.sales']
        period = {'start': '2026-10-01', 'end': LAST.isoformat()}
        found = [sales.drill('lines', {'kind': 'all', **period}), sales.drill('invoices', period),
                 sales.drill('invoice', {'month': f'{D_OCT:%y_%m}', 'sth_id': 901}),
                 sales.drill('item', {'item_id': TEA, **period}), sales.drill('margin_depts', {'stores': [2], **period})]
        for result in found:
            keys = {c[0] for c in result['columns']}
            # Only the columns a list has some of the time: the item when several are merged in it, the
            # item's own figures when an item narrows the invoices, the name of a department or an item.
            self.assertLessEqual(set(result['print']) - keys, {'item', 'name', 'item_qty', 'item_net'},
                                 result['title'])
            self.assertGreaterEqual(len(set(result['print']) & keys), 5, result['title'])
            self.assertLess(len(set(result['print']) & keys), len(keys), result['title'])

    def test_a_list_too_long_to_read_is_said_in_words(self):
        sales = self.env['retail.smart.sales']

        def cancelled(*args, **kwargs):
            raise psycopg2.extensions.QueryCanceledError("canceling statement due to statement timeout")

        with patch.object(type(sales), '_drill_lines', cancelled), self.assertRaises(UserError):
            sales.drill('lines', {'start': '2026-10-01', 'end': LAST.isoformat()})

    def test_bad_parameters_are_refused_in_words(self):
        sales = self.env['retail.smart.sales']
        period = {'start': '2026-10-01', 'end': LAST.isoformat()}
        with self.assertRaises(UserError):
            sales.drill('unit_items', {'unit_id': 'x', **period})
        with self.assertRaises(UserError):
            sales.drill('item_points', {'item_id': TEA, **period})
        self.assertTrue(sales.drill('lines', {'kind': 'all', **period}, offset=-5)['rows'])
        self.assertFalse(sales._flag_param({'offer': 'false'}, 'offer'))
        self.assertTrue(sales._flag_param({'offer': True}, 'offer'))

    def test_the_competitor_prices_come_a_page_at_a_time(self):
        found = self.env['retail.smart.sales'].drill('market_prices', {})
        self.assertEqual(found['page'], sql.DRILL_PAGE)

    def test_the_advice_is_kept_apart_when_a_store_changes_kind(self):
        sales = self.env['retail.smart.sales']
        self.env.registry.clear_cache()
        calls = []
        original = type(sales)._advised

        def counted(self, *args, **kwargs):
            calls.append(1)
            return original(self, *args, **kwargs)

        with patch.object(type(sales), '_advised', counted):
            with sales._cursor() as cur:
                p = sales._period(cur, {'period': 'month'})
                names = sales._store_names(cur)
                sales._advice(cur, p, None, names)
                sales._advice(cur, p, None, names)
                self.env['retail.sales.store'].search([('sto_id', '=', 3)]).write({'kind': 'other'})
                sales._advice(cur, p, None, names)
        self.assertEqual(len(calls), 2, "the same setup reads the kept notes; a store kind changed reads anew")

    def test_the_advice_is_kept_apart_for_each_compared_window(self):
        # The week and a custom range of the same 7 days are compared with other days: the 7 just
        # before, and the same days a month back. Their notes say so, and are not each other's.
        sales = self.env['retail.smart.sales']
        self.env.registry.clear_cache()
        calls = []
        original = type(sales)._advised

        def counted(self, *args, **kwargs):
            calls.append(1)
            return original(self, *args, **kwargs)

        with patch.object(type(sales), '_advised', counted):
            with sales._cursor() as cur:
                week = sales._period(cur, {'period': 'week'})
                custom = sales._period(cur, {'period': 'custom', 'date_from': week['start'].isoformat(),
                                             'date_to': week['end'].isoformat()})
                self.assertEqual((week['start'], week['end']), (custom['start'], custom['end']))
                self.assertNotEqual(week['prev_end'], custom['prev_end'])
                names = sales._store_names(cur)
                sales._advice(cur, week, None, names)
                sales._advice(cur, custom, None, names)
        self.assertEqual(len(calls), 2, "the week's notes were served for the same days compared a month back")

    def test_the_families_are_kept_apart_when_a_merge_is_approved(self):
        sales = self.env['retail.smart.sales']
        self.env.registry.clear_cache()
        built = []
        with patch('odoo.addons.retail_smart_sales.models.core.model.build_families',
                   lambda cur: built.append(1) or {}):
            sales._families_until_next_sync((1, 'ok', None), ())
            sales._families_until_next_sync((1, 'ok', None), ())
            sales._families_until_next_sync((1, 'ok', None), ((600, 500),))
        self.assertEqual(len(built), 2)


    # ------------------------------------------------------------------ Zaki

    @staticmethod
    def _added(steps):
        total = 0
        for step in steps[:-1]:
            total += -step['value'] if step['sign'] == '−' else step['value']
        return total

    def test_zaki_says_whether_today_and_yesterday_are_complete(self):
        trust = self.page('owner')['freshness']['trust']
        # The backup's last day still has a shift open; the day before is closed everywhere.
        self.assertFalse(trust['today'])
        self.assertTrue(trust['yesterday'])
        self.assertIn(en("still partial"), trust['note'])
        shifts = self.drill(trust['drill'])
        self.assertEqual(len(shifts['rows']), trust['count'],
                         "the button opens the shifts the sentence counts, not the one left open for weeks")
        self.assertNotIn(D_SEP.isoformat(), [r['day'] for r in shifts['rows']])

    def test_a_money_card_takes_itself_apart_to_the_piastre(self):
        owner = self.page('owner', part='owner')
        for key in ('net', 'profit'):
            card = self.kpi(owner, key)
            steps = card['steps']
            self.assertEqual(steps[-1]['sign'], '=')
            self.assertAlmostEqual(steps[-1]['value'], card['value'], delta=1, msg=key)
            self.assertAlmostEqual(self._added(steps), steps[-1]['value'], places=2, msg=key)
            for step in steps:
                if step['drill']:
                    self.drill(step['drill'])       # each step opens its rows

    def test_the_net_steps_of_a_single_day_and_branch_add_up(self):
        sales = self.env['retail.smart.sales']
        with sales._cursor() as cur:
            totals = sales._store_totals(cur, D_OCT, D_OCT, [2])
            steps = sales._net_steps(cur, D_OCT, D_OCT, [2], totals)
        self.assertAlmostEqual(self._added(steps), totals[2]['net'], places=2)
        returns = next(s for s in steps if s['drill'] and s['drill']['params'].get('doc_type') == 17)
        self.assertGreater(returns['value'], 0, "Zayed's returns are a step of their own, taken off")

    def test_zaki_warns_of_an_item_sold_at_an_old_price(self):
        # Tea's chain price went up to 55 on 1 October; Giza still rang it up at 50 on the 3rd.
        self._mirror("INSERT INTO item_price (cip_id, item_id, unit_id, price, price_date, sto_id) "
                     "VALUES (92, %s, 1, 55, '2026-10-01', 0)", (TEA,))
        try:
            sales = self.env['retail.smart.sales']
            with sales._cursor() as cur:
                names = sales._store_names(cur)
                alerts = sales._alert_old_prices(cur, D_OCT, None, names)
                item = sales.drill('item', {'item_id': TEA, 'start': '2026-10-01', 'end': '2026-10-03'})
            tea = next(a for a in alerts if a['key'].startswith(f'old_price:{TEA}:'))
            self.assertIn(names[3], tea['text'])
            self.assertNotIn(names[2], tea['text'], "Zayed's own price was saved without one: not an old price")
            self.assertAlmostEqual(tea['amount'], 5, places=2)          # one tea, 5 under today's price
            self.assertEqual(tea['drill']['kind'], 'item')
            giza = next(r for r in item['rows'] if r['branch'] == names[3])
            self.assertEqual(giza['tags']['price_status'], 'bad')
            self.assertIn('50', giza['price_status'])
            self.assertEqual([o['branch'] for o in item['price_track']['old']], [names[3]])
            self.assertTrue(any(a['tone'] == 'bad' for a in item['alerts']))
        finally:
            self._mirror("DELETE FROM item_price WHERE cip_id = 92")

    def test_zaki_warns_of_items_sold_under_their_cost(self):
        sales = self.env['retail.smart.sales']
        with sales._cursor() as cur:
            alerts = sales._alert_below_cost(cur, D_OCT, None)
        # Reva at 84 a piece against a cost of 90 at Zayed.
        self.assertEqual(len(alerts), 1)
        self.assertGreaterEqual(alerts[0]['amount'], 12)
        lines = self.drill(alerts[0]['drill'])
        self.assertTrue(lines['rows'], "the alert opens the lines it counts")

    def test_zaki_warns_of_items_selling_below_zero_as_a_quantity(self):
        self._mirror("INSERT INTO stock_item (sto_id, item_id, balance, avg_cost, last_sale_at) VALUES (3, %s, -3, %s, %s)",
                     (TEA, TEA_COST, datetime.combine(D_OCT, time(12))))
        try:
            sales = self.env['retail.smart.sales']
            with sales._cursor() as cur:
                alerts = sales._alert_negative_selling(cur, D_OCT, None)
            self.assertEqual(alerts[0]['tone'], 'warn')
            self.assertEqual(alerts[0]['amount'], 0, "a balance below zero is never money")
            rows = self.drill(alerts[0]['drill'])['rows']
            self.assertTrue(rows)
            self.assertTrue(all((r['balance'] or 0) < 0 for r in rows))
        finally:
            self._mirror("DELETE FROM stock_item WHERE sto_id = 3 AND item_id = %s AND balance < 0", (TEA,))

    def test_zaki_says_why_a_branch_is_down(self):
        sales = self.env['retail.smart.sales']
        week = {D_OCT: {2: {'net': 600.0, 'invoices': 10}}, D_OCT - timedelta(days=7): {2: {'net': 1000.0, 'invoices': 10}}}
        with patch.object(type(sales), '_store_totals', lambda self, cur, start, end, stores: week[start]):
            with sales._cursor() as cur:
                smaller = sales._alert_branch_drops(cur, D_OCT, None, {2: 'زايد'})
            week[D_OCT][2] = {'net': 600.0, 'invoices': 6}
            with sales._cursor() as cur:
                fewer = sales._alert_branch_drops(cur, D_OCT, None, {2: 'زايد'})
            week[D_OCT][2] = {'net': 800.0, 'invoices': 10}
            with sales._cursor() as cur:
                small_fall = sales._alert_branch_drops(cur, D_OCT, None, {2: 'زايد'})
        plain = lambda alert: re.sub('[\u2066-\u2069]', '', alert['text'])   # noqa: E731
        self.assertIn(en("average invoice (60 against 100 EGP)"), plain(smaller[0]))
        self.assertAlmostEqual(smaller[0]['amount'], 400)
        self.assertIn(en("number of invoices (6 against 10)"), plain(fewer[0]))
        self.assertEqual(small_fall, [], "20% down is under the 25% Zaki speaks at")
        week[D_OCT][2] = {'net': 100.0, 'invoices': 2}
        self._mirror("INSERT INTO shift (ps_id, safe_id, start_at, status, business_day) VALUES (991, 2, %s, 2, %s)",
                     (datetime.combine(D_OCT, time(9)), D_OCT))
        self._mirror("INSERT INTO invoice (month, sth_id, doc_type, status, sto_id, ps_id, cashier_id, doc_no, sold_at, "
                     "business_day, total_value, net_value) VALUES (%s, 991, 51, 1, 2, 991, 63, '991', %s, %s, 1, 1)",
                     (f'{D_OCT:%y_%m}', datetime.combine(D_OCT, time(10)), D_OCT))
        try:
            with patch.object(type(sales), '_store_totals', lambda self, cur, start, end, stores: week[start]):
                with sales._cursor() as cur:
                    held = sales._alert_branch_drops(cur, D_OCT, None, {2: 'زايد'})
            self.assertEqual(held, [], "a branch whose shift of the day is still open has not totalled it")
        finally:
            self._mirror("DELETE FROM invoice WHERE sth_id = 991")
            self._mirror("DELETE FROM shift WHERE ps_id = 991")

    def test_the_alerts_come_the_money_first_each_with_its_own_key(self):
        alerts = self.env['retail.smart.sales'].get_alerts({})
        self.assertTrue(alerts)
        amounts = [a['amount'] or 0 for a in alerts]
        self.assertEqual(amounts, sorted(amounts, reverse=True))
        self.assertEqual(len({a['key'] for a in alerts}), len(alerts))
        for alert in alerts:
            self.assertGreaterEqual(alert['amount'] or 0, 0, "no money below zero")

    def test_the_item_drill_shows_its_facts_bars_and_tags(self):
        item = self.env['retail.smart.sales'].drill('item', {'item_id': TEA, 'start': '2026-10-01',
                                                                 'end': '2026-10-04'})
        facts = {f['key']: f for f in item['facts']}
        self.assertLessEqual({'price_today', 'net', 'qty', 'margin', 'avg_price', 'best_branch', 'balance'}, set(facts))
        self.assertIn(en("a quantity, not money"), facts['balance']['label'])
        self.assertAlmostEqual(sum(b['value'] for b in item['bars']), facts['net']['value'], delta=1)
        for row in item['rows']:
            self.assertIn('margin_pct', row)
            self.assertIn('per_day', row)


TAXED = range(1000, 1020)       # 20 items at 14%, bought at 1.12 of their price before tax
FIVE = range(1100, 1103)        # 3 items at 5%: too few to measure
OLD = range(1200, 1225)         # 25 more at 14%, bought at their price 120 days before the newest purchase


@tagged('post_install', '-at_install')
class TestCostVatMeasured(SalesMirrorCase):
    """The VAT in True5's cost, measured on the purchases, on the chain of tests/common.py plus:

        purchases the TAXED items, each in the 30 days to 3 October at 1.12 of its price (the first
                    twice more, at 1.12 and at 1.5, a line typed wrong), the FIVE items at 1.048, and
                    the OLD items at their price on 5 June, outside the 90 days read
        3 Oct Zayed sells the first TAXED item at 60 before tax for a cost of 56 with VAT, and the
                    first FIVE item at 30 for 21
        stock Zayed holds 10 of the first TAXED item at an average cost of 56
    """

    @classmethod
    def _fill(cls):
        super()._fill()
        cnx = psycopg2.connect(cls.dsn)
        cur = cnx.cursor()
        cur.execute("INSERT INTO item_class VALUES ('tax', 2, '5', '5%'), ('tax', 3, '14', '14%')")
        bought = [(item, 3, D_OCT - timedelta(days=n % 30), 1.12) for n, item in enumerate(TAXED)]
        bought += [(TAXED[0], 3, D_OCT - timedelta(days=2), 1.12),
                   (TAXED[0], 3, D_OCT - timedelta(days=1), 1.5)]
        bought += [(item, 2, D_OCT - timedelta(days=n), 1.048) for n, item in enumerate(FIVE)]
        bought += [(item, 3, D_OCT - timedelta(days=120), 1) for item in OLD]
        for sth, (item, tax, day, ratio) in enumerate(bought, 3000):
            cur.execute("INSERT INTO item (item_id, name, sector_id, dept_id, tax_id) VALUES (%s, %s, 2, 31, %s) "
                        "ON CONFLICT DO NOTHING", (item, f'صنف {item}', tax))
            price = 10 + item % 100
            cur.execute("INSERT INTO stock_doc (month, sth_id, doc_type, status, sto_id, supp_id, doc_no, doc_at, doc_day, "
                        "entered_at, net_value) VALUES (%s, %s, 2, 1, 9, 40, %s, %s, %s, %s, %s)",
                        (f'{day:%y_%m}', sth, f'P{sth}', datetime.combine(day, time()), day,
                         datetime.combine(day, time()), price * 10))
            cur.execute("INSERT INTO stock_doc_line (month, sth_id, line_no, doc_day, sto_id, doc_type, item_id, unit_id, "
                        "qty, price, cost, net_value) VALUES (%s, %s, 1, %s, 9, 2, %s, 1, 10, %s, %s, %s)",
                        (f'{day:%y_%m}', sth, day, item, price, round(price * ratio, 5), price * 10))
        cur.execute("SELECT DISTINCT doc_day FROM stock_doc WHERE sto_id = 9")
        for (day,) in cur.fetchall():
            cur.execute(cls.sink._DOC_SUMMARY, (day, 9, day, 9))
        _line(cur, 3901, D_OCT, 2, 51, TAXED[0], 1, 60, 56, 0, 8.4, 3901)
        _line(cur, 3902, D_OCT, 2, 51, FIVE[0], 1, 30, 21, 0, 1.5, 3902)
        for table in ('sales_day_store', 'sales_day_hour', 'sales_day_item', 'sales_day_unit'):
            cur.execute(f"DELETE FROM {table} WHERE business_day = %s AND sto_id = 2", (D_OCT,))
        for statement in cls.sink._SUMMARIES:
            cur.execute(statement, (D_OCT, 2) * (statement.count('%s') // 2))
        cur.execute("INSERT INTO stock_item (sto_id, item_id, balance, avg_cost, last_sale_at) VALUES (2, %s, 10, 56, %s)",
                    (TAXED[0], datetime.combine(D_OCT, time())))
        cur.execute("DELETE FROM stock_day_store WHERE snap_day = %s", (LAST,))
        cur.execute(cls.sink._STOCK_DAY_SUMMARY, (LAST,))
        cnx.commit()
        cnx.close()

    def _mirror(self, statement, args=()):
        cnx = psycopg2.connect(self.dsn)
        cnx.cursor().execute(statement, args)
        cnx.commit()
        cnx.close()

    def _measured(self):
        with self.env['retail.smart.sales']._cursor() as cur:
            return cur._cost_vat()

    def test_the_vat_in_the_cost_is_measured_on_the_purchases(self):
        measured = self._measured()
        # The median of the items: the one line typed at 1.5 moves nothing, and the 25 items bought at
        # their price 120 days back are outside the days read (read, the median would be 1).
        self.assertAlmostEqual(measured[0.14], 1.12, places=4)
        self.assertNotIn(0.05, measured, "three items bought at 5%: too few, 1.05 it stays")
        self.assertNotIn(0, measured, "no exempt item bought")

    def test_a_cost_comes_off_at_the_ratio_of_its_rate(self):
        sales = self.env['retail.smart.sales']
        with sales._cursor() as cur:
            p = sales._period(cur, {'period': 'month'})
            margins = sales._margins(cur, p['start'], p['end'], None, group='l.item_id',
                                     item_ids=[TAXED[0], FIVE[0]])
            cur.execute(f"SELECT {sql.STOCK_VALUE} FROM stock_item {sql.STOCK_VAT} WHERE item_id = %s", (TAXED[0],))
            stock = cur.fetchone()[0]
        self.assertAlmostEqual(margins[TAXED[0]]['cost'], 50, places=2, msg="56 ÷ 1.12 as measured, not ÷ 1.14")
        self.assertAlmostEqual(margins[TAXED[0]]['margin'], 10, places=2)
        self.assertAlmostEqual(margins[TAXED[0]]['cost_vat'], 56, places=2)
        self.assertAlmostEqual(margins[FIVE[0]]['cost'], 20, places=2, msg="21 ÷ 1.05: too few bought to measure")
        self.assertAlmostEqual(stock, 500, places=2, msg="the stock's average cost comes off at the same ratio")
        # The margin drill's lines read the same cost as the margin they add up to.
        lines = sales.drill('lines', {'kind': 'margin', 'item_id': TAXED[0], 'start': p['start'].isoformat(),
                                      'end': p['end'].isoformat()})
        self.assertAlmostEqual(lines['rows'][0]['cost'], 50, places=2)
        self.assertAlmostEqual(lines['rows'][0]['value'], 10, places=2)

    def test_the_ratio_is_measured_once_a_sync(self):
        self.assertAlmostEqual(self._measured()[0.14], 1.12, places=4)
        taxed = f"item_id BETWEEN {TAXED[0]} AND {TAXED[-1]} AND cost < price * 1.2"
        self._mirror(f"UPDATE stock_doc_line SET cost = price * 1.14 WHERE {taxed}")
        self.addCleanup(self._mirror, "INSERT INTO sync_run (status, finished_at) VALUES ('ok', now())")
        self.addCleanup(self._mirror, f"UPDATE stock_doc_line SET cost = round(price * 1.12, 5) WHERE {taxed}")
        self.assertAlmostEqual(self._measured()[0.14], 1.12, places=4,
                               msg="the same sync: as it was measured, by every page and worker after it")
        self._mirror("INSERT INTO sync_run (status, finished_at) VALUES ('ok', now())")
        self.assertAlmostEqual(self._measured()[0.14], 1.14, places=4, msg="the next sync measures again")


def en(text):
    """The English source of a label, as the tests read the pages in English."""
    return text
