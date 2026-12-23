"""The sales, items, our products, forecast and loyalty pages against the made-up chain of
tests/common.py: net sales that take the returns off, growth over the same branches only and never
over a day still being sold, the days of sales the stock page shows, a payment neither cash nor card,
our share of the True5 category, offers told from cashiers' discounts per price point, the forecast
a day against a day, a refunded receipt, and every cell opening the rows of its own figure."""
import re
from datetime import date, timedelta
from decimal import Decimal
from unittest.mock import patch

import psycopg2

from odoo.exceptions import AccessError
from odoo.tests import new_test_user, tagged

from odoo.addons.retail_smart_sales.models.core.sections import _drill, _pct

from .common import D_OCT, LAST, SalesMirrorCase
from .test_core import sell

D_SEP2, D_SEP4, D_SEP20, D_SEP30 = date(2026, 9, 2), date(2026, 9, 4), date(2026, 9, 20), date(2026, 9, 30)
D_OCT1, D_OCT2 = date(2026, 10, 1), date(2026, 10, 2)


def rebuild(cur, sink, day, sto):
    for table in ('sales_day_store', 'sales_day_hour', 'sales_day_item', 'sales_day_unit'):
        cur.execute(f"DELETE FROM {table} WHERE business_day = %s AND sto_id = %s", (day, sto))
    for sql in sink._SUMMARIES:
        cur.execute(sql, (day, sto) * (sql.count('%s') // 2))


class G3Case(SalesMirrorCase):

    @classmethod
    def _more(cls, cur):
        """The rows a class adds to the made-up chain."""

    @classmethod
    def _fill(cls):
        super()._fill()
        cnx = psycopg2.connect(cls.dsn)
        cls._more(cnx.cursor())
        cnx.commit()
        cnx.close()

    def built(self, name, **filters):
        """The page as its method builds it, before get_page puts the advisor on it."""
        Sales = self.env['retail.smart.sales']
        with Sales._cursor() as cur:
            p = Sales._period(cur, {'period': 'month', **filters})
            return getattr(Sales, '_page_' + name)(cur, p, None, Sales._store_names(cur))

    def total(self, drill, key='net'):
        return sum(r[key] or 0 for r in self.drill(drill)['rows'])

    @staticmethod
    def row(rows, **match):
        return next(r for r in rows if all(r.get(k) == v for k, v in match.items()))


@tagged('post_install', '-at_install')
class TestG3Pages(G3Case):
    """The made-up chain as it is, but for the Reva receipt of 3 October (invoice 7), refunded
    at the till since."""

    @classmethod
    def _more(cls, cur):
        cur.execute("UPDATE invoice SET status = 99 WHERE sth_id = 7")

    def test_most_asked_for_takes_the_returns_off_as_its_drill_does(self):
        # R4: sugar sold 120 + 30 in two invoices and 10 came back at store 2.
        page = self.page('items')
        sugar = self.row(self.section(page, 'by_demand')['rows'], name='سكر')
        self.assertEqual((sugar['invoices'], sugar['net']), (2, 140.0))
        self.assertAlmostEqual(self.total(sugar['drill']), 140.0, places=2)
        food = self.row(self.section(page, 'dept_demand')['rows'], name='طعام')
        self.assertEqual((food['invoices'], food['net']), (2, 140.0))
        self.assertAlmostEqual(self.total(food['drill']), 140.0, places=2)
        by_value = self.row(self.section(page, 'by_value')['rows'], name='سكر')
        self.assertEqual(by_value['net'], sugar['net'])

    def test_the_owner_card_counts_days_of_stock_as_the_stock_page_does(self):
        # R46: 1,770 at cost on the shelf; a day's sales cost 258 at store 2, 49 at store 3 and 24
        # at store 9 over the last 30 complete days, on the lines with a real cost, a sale below its
        # cost among them (TestCoreSql), whatever the period chosen.
        covers = set()
        for period in ('today', 'month', 'last_month'):
            sub = self.kpi(self.page('owner', period=period), 'stock')['sub']
            covers.add(int(re.search(r'\d+', sub).group()))
        self.assertEqual(covers, {round(1770 / (258 + 49 + 24))})

    def test_sector_growth_counts_the_same_branches_only(self):
        # R27/R18: store 9 first sold on 3 October. Food sold 110 at store 2 and 30 at store 9,
        # against 150 at stores 2 and 3 on 1-3 September.
        sectors = self.section(self.page('departments'), 'sectors')['rows']
        food = self.row(sectors, name='غذائي')
        self.assertEqual(food['net'], 140.0)
        self.assertEqual(food['growth'], _pct(110, 150))

    def test_the_days_compared_on_the_summary_open_those_days(self):
        # R22: store 2 sold 100 on 1-3 September; a change has no rows of its own.
        rows = self.section(self.page('owner'), 'growth')['rows']
        zayed = self.row(rows, name='زايد')
        self.assertEqual(zayed['before'], 100.0)
        self.assertAlmostEqual(self.total(zayed['drills']['before']), 100.0, places=2)
        self.assertAlmostEqual(self.total(zayed['drill']), zayed['now'], places=0)
        self.assertEqual({k: zayed['drills'][k] for k in ('change', 'of_change', 'invoices')},
                         {'change': None, 'of_change': None, 'invoices': None})

    def test_a_refunded_receipt_says_so_in_its_match(self):
        # R36: invoice 7 matches on number and amount, and was refunded; invoice 9 was not.
        Sales = self.env['retail.smart.sales']
        refunded = Sales.check_invoice({'day': D_OCT.isoformat(), 'doc_no': '7', 'amount': 168})['rows'][0]
        kept = Sales.check_invoice({'day': D_OCT.isoformat(), 'doc_no': '9', 'amount': 105})['rows'][0]
        self.assertEqual((refunded['doc_no'], refunded['tone']), ('7', 'warn'))
        self.assertEqual((kept['doc_no'], kept['tone']), ('9', 'good'))
        self.assertIn(kept['match'], refunded['match'])
        self.assertNotEqual(refunded['match'], kept['match'])

    def test_the_advisor_page_is_zaki(self):
        # D5.
        advice = self.section(self.page('advisor'), 'advice')
        self.assertEqual(advice['title'], self.env._("Zaki, the smart advisor"))


@tagged('post_install', '-at_install')
class TestG3Today(G3Case):
    """Store 2 also sold 200 of sugar and a Reva at 145 on 4 September, and a Reva at 105
    on the 4th of October, the day still open: 'today' is 4 October, compared with 4 September."""

    @classmethod
    def _more(cls, cur):
        sell(cur, cls.sink, 950, D_SEP4, 2, 500, 20, 10, 8)
        sell(cur, cls.sink, 951, D_SEP4, 2, 22773, 1, 145, 90)
        sell(cur, cls.sink, 952, LAST, 2, 22773, 1, 105, 90)

    def test_a_day_still_being_sold_is_not_compared(self):
        # R20/R25: 1,105 so far, a day not over: never set against a whole day, here 27 September, the
        # same weekday a week before, which sold nothing.
        owner = self.page('owner', period='today')
        self.assertTrue(owner['partial'])
        self.assertEqual(self.kpi(owner, 'net')['value'], 1105.0)
        for key in ('net', 'invoices', 'ticket'):
            self.assertIsNone(self.kpi(owner, key)['delta'], key)
            self.assertIn(LAST.isoformat(), self.kpi(owner, key)['sub'])
        self.assertIsNone(self.kpi(owner, 'lfl')['value'])
        self.assertEqual([r['growth'] for r in self.section(owner, 'branches')['rows']], [None])

        sectors = self.section(self.page('departments', period='today'), 'sectors')
        self.assertEqual([r['growth'] for r in sectors['rows']], [None, None])
        self.assertIn(LAST.isoformat(), sectors['sub'])

        own = self.page('own', period='today')
        self.assertEqual([k['delta'] for k in own['kpis'] if k['key'] == 'own' or k['key'].startswith('brand_')],
                         [None, None, None])
        self.assertEqual([r['growth'] for r in self.section(own, 'branches')['rows']], [None])

        summary = self.section(self.page('owner', period='today'), 'growth')
        zayed = self.row(summary['rows'], name='زايد')
        self.assertEqual((zayed['now'], zayed['before']), (1105.0, 0.0))
        self.assertEqual((zayed['change'], zayed['of_change'], zayed['invoices'], zayed['tone']),
                         (None, None, None, None))

    def test_a_whole_period_is_still_compared(self):
        owner = self.page('owner')
        self.assertFalse(owner['partial'])
        self.assertEqual(self.kpi(owner, 'net')['delta'], _pct(413, 150))


@tagged('post_install', '-at_install')
class TestG3Payments(G3Case):
    """Store 3 sold 60 paid by card and 40 paid another way (a voucher) on 2 October."""

    @classmethod
    def _more(cls, cur):
        sell(cur, cls.sink, 960, D_OCT2, 3, 500, 6, 10, 8)
        sell(cur, cls.sink, 961, D_OCT2, 3, 500, 4, 10, 8)
        cur.execute("UPDATE payment SET pay_type = 1 WHERE sth_id = 960")
        cur.execute("UPDATE payment SET pay_type = 7 WHERE sth_id = 961")
        rebuild(cur, cls.sink, D_OCT2, 3)

    def test_the_card_share_counts_every_way_of_paying(self):
        # 413 in cash, 60 by card and 40 otherwise on 1-3 October; at store 3, 105 in cash.
        owner = self.page('owner')
        self.assertEqual(self.kpi(owner, 'card')['value'], round(60 / 513 * 100, 2))
        giza = self.row(self.section(owner, 'branches')['rows'], name='الجيزة')
        self.assertEqual(giza['card_pct'], round(60 / 205 * 100, 2))


@tagged('post_install', '-at_install')
class TestG3Own(G3Case):
    """Our products as a maker sees them, on True5's categories (owner, D4).

    Reva (22773) stands on «بطاطس مجمدة» (300) beside another maker's fries (801); peas (802)
    share its department but stand on another shelf (320). Kheir El Reef's beans (800) are alone
    on theirs (310). On 2 September store 2 sold a Reva at 145, two fries at 80 and a Khairat
    Baladna at 50. On 3 October store 2 sold a Kheir El Reef and a fries, store 3 520 peas at 40,
    and store 9 -- new that day -- a Reva at 105."""

    @classmethod
    def _more(cls, cur):
        cur.execute("INSERT INTO item (item_id, name, sector_id, dept_id, category_id) VALUES "
                    "(800, 'خير الريف فول', 2, 31, 310), (801, 'بطاطس فارم فريتس', 1, 30, 300), "
                    "(802, 'بسلة مجمدة', 1, 30, 320)")
        cur.execute("UPDATE item SET category_id = 300 WHERE item_id = 22773")
        cur.execute("INSERT INTO item_class VALUES ('category', 300, '300', 'بطاطس مجمدة'), "
                    "('category', 310, '310', 'فول'), ('category', 320, '320', 'خضار مجمد')")
        cur.execute("INSERT INTO item_price (cip_id, item_id, unit_id, price, price_date, sto_id) VALUES "
                    "(30, 800, 1, 50, '2026-08-01', 0), (31, 801, 1, 80, '2026-08-01', 0), "
                    "(32, 802, 1, 40, '2026-08-01', 0)")
        for sth, day, sto, item, qty, price, cost in [
                (920, D_SEP2, 2, 22773, 1, 145, 90), (921, D_SEP2, 2, 801, 2, 80, 60), (922, D_SEP2, 2, 800, 1, 50, 30),
                (923, D_OCT, 2, 800, 1, 50, 30), (924, D_OCT, 2, 801, 1, 80, 60), (925, D_OCT, 3, 802, 520, 40, 25),
                (926, D_OCT, 9, 22773, 1, 105, 90)]:
            sell(cur, cls.sink, sth, day, sto, item, qty, price, cost)

    def test_our_share_is_of_the_category_the_others_stand_on(self):
        # D4/C9: Reva 168 + 105 + 105 of the category's 458 (80 of fries), against 145 of 305
        # on 1-3 September. The peas are another shelf; the beans' shelf holds only ours.
        rows = self.section(self.built('own'), 'shares')['rows']
        self.assertEqual([(r['brand'], r['category']) for r in rows], [('Reva', 'بطاطس مجمدة')])
        share = rows[0]
        self.assertEqual((share['ours'], share['category_sales']), (378.0, 458.0))
        self.assertEqual((share['share'], share['share_prev'], share['tone']),
                         (round(378 / 458 * 100, 2), round(145 / 305 * 100, 2), 'good'))
        self.assertAlmostEqual(self.total(share['drills']['category_sales']), 458.0, places=2)
        self.assertAlmostEqual(self.total(share['drills']['ours']), 378.0, places=2)
        self.assertIs(share['drill'], share['drills']['ours'])

    def test_brand_growth_counts_the_same_branches_only(self):
        # R27/R18/C10: Reva's 105 at the new store 9 is in its sales, not in its growth.
        page = self.built('own')
        brands = {k['label']: k for k in page['kpis'] if k['key'].startswith('brand_')}
        self.assertEqual((brands['Reva']['value'], brands['Reva']['delta']), (378.0, _pct(273, 145)))
        self.assertEqual(brands['Kheir El Reef']['delta'], 0.0)
        own = self.kpi(page, 'own')
        self.assertEqual((own['value'], own['delta']), (428.0, _pct(273 + 50, 145 + 50)))
        branches = self.section(page, 'branches')['rows']
        new = next(r for r in branches if 'مخزن جديد' in r['name'])
        self.assertIsNone(new['growth'])
        self.assertTrue(new['badges'].get('growth'))
        self.assertEqual(self.row(branches, name='زايد')['growth'], _pct(218, 195))

    def test_each_brand_cell_opens_that_brand_in_that_branch(self):
        # R22: store 2's 218 of ours is 168 of Reva and 50 of Kheir El Reef.
        page = self.built('own')
        zayed = self.row(self.section(page, 'branches')['rows'], name='زايد')
        brands = {k['label']: k['key'] for k in page['kpis'] if k['key'].startswith('brand_')}
        self.assertEqual((zayed['net'], zayed[brands['Reva']], zayed[brands['Kheir El Reef']]),
                         (218.0, 168.0, 50.0))
        for name in ('Reva', 'Kheir El Reef'):
            key = brands[name]
            self.assertAlmostEqual(self.total(zayed['drills'][key]), zayed[key], places=2)
        self.assertEqual((zayed['drills']['growth'], zayed['drills']['opportunity']), (None, None))

    def test_the_chance_at_the_chains_share_is_worked_out_before_rounding(self):
        # Ours are 428 of the chain's 21,448; at store 3, 105 of 20,905. The two shares rounded to
        # the hundredth of a point would make it 314.
        giza = self.row(self.section(self.built('own'), 'branches')['rows'], name='الجيزة')
        chain, store = Decimal(21448), Decimal(20905)
        self.assertEqual(giza['opportunity'], round(float((428 / chain - 105 / store) * store)))
        self.assertEqual(giza['opportunity'], 312.0)


@tagged('post_install', '-at_install')
class TestG3OwnPrices(G3Case):
    """Reva at 95 on 2 October by two cashiers in two branches, an offer, beside the made-up
    chain's two at 84 by one cashier: one product, both. And Reva crisps (803) at 20 until 1
    October and 25 from the 2nd, sold ten at each day's price."""

    @classmethod
    def _more(cls, cur):
        cur.execute("INSERT INTO cashier VALUES (64, 'هبة'), (65, 'كريم')")
        cur.execute("INSERT INTO item (item_id, name, sector_id, dept_id) VALUES (803, 'ريفا شيبسي', 1, 30)")
        cur.execute("INSERT INTO item_price (cip_id, item_id, unit_id, price, price_date, sto_id) VALUES "
                    "(40, 803, 1, 20, '2026-08-01', 0), (41, 803, 1, 25, '2026-10-02', 0)")
        sell(cur, cls.sink, 930, D_OCT2, 2, 22773, 1, 95, 90, cashier=64)
        sell(cur, cls.sink, 931, D_OCT2, 3, 22773, 1, 95, 90, cashier=65)
        sell(cur, cls.sink, 932, D_OCT1, 2, 803, 10, 20, 12)
        sell(cur, cls.sink, 933, D_OCT, 2, 803, 10, 25, 12)

    def test_an_offer_and_a_cashiers_discount_on_one_product_are_two_rows(self):
        # R45/D2: per price point, as the discounts page: 84 is one cashier's (42 given up), 95 an
        # offer (20). Four Reva lines in all.
        page = self.page('own')
        prices = [r for r in self.section(page, 'prices')['rows'] if r['item_id'] == 22773]
        self.assertEqual(sorted((r['tone'], r['below'], r['lost'], r['cashiers'], r['branches'], r['of_lines'])
                                for r in prices if r['tone']),
                         [('warn', 1, 42.0, 1, 1, 25.0)])
        offer = next(r for r in prices if not r['tone'])
        self.assertEqual((offer['below'], offer['lost'], offer['cashiers'], offer['branches'], offer['of_lines']),
                         (2, 20.0, 2, 2, 50.0))
        discount = next(r for r in prices if r['tone'])
        points = self.drill(discount['drill'])
        self.assertEqual([(r['paid'], r['lines'], r['lost']) for r in points['rows']], [(84.0, 1, 42.0)])
        self.assertAlmostEqual(self.total(points['rows'][0]['drill'], 'value'), 42.0, places=2)
        points = self.drill(offer['drill'])
        self.assertEqual([(r['paid'], r['lines'], r['lost'], r['cashiers'], r['branches']) for r in points['rows']],
                         [(95.0, 2, 20.0, 2, 2)])
        # The advisor blames the cashier's part only, and opens it.
        notes = [n for n in self.section(page, 'advice')['items'] if 'under the price of the day' in n['text']]
        self.assertEqual([(n['tone'], n['impact']) for n in notes], [('bad', 42.0)])
        self.assertAlmostEqual(self.total(notes[0]['drill'], 'value'), 42.0, places=2)

    def test_a_price_rise_inside_the_period_is_not_sold_under_the_price(self):
        # R47/U33: the crisps sold at 22.50 on average against 25 today, every line at its day's
        # price. Reva's red is its cashier's discount.
        page = self.page('own')
        products = self.section(page, 'products')['rows']
        crisps = self.row(products, item_id=803)
        self.assertEqual((crisps['avg_price'], crisps['price_today']), (22.5, 25.0))
        self.assertEqual((crisps['below'], crisps['tone']), (False, None))
        self.assertNotIn(803, [r['item_id'] for r in self.section(page, 'prices')['rows']])
        reva = self.row(products, item_id=22773)
        self.assertEqual((reva['below'], reva['tone']), (True, 'bad'))


@tagged('post_install', '-at_install')
class TestG3Forecast(G3Case):
    """Store 9 first sold on 20 September (50); store 2 also sold 70 on 30 September."""

    @classmethod
    def _more(cls, cur):
        sell(cur, cls.sink, 940, D_SEP20, 9, 500, 5, 10, 8)
        sell(cur, cls.sink, 941, D_SEP30, 2, 500, 7, 10, 8)

    def forecast(self):
        Sales = self.env['retail.smart.sales']
        with Sales._cursor() as cur:
            return Sales._forecast(cur, Sales._period(cur, {'period': 'month'}), None)[0]

    def test_the_month_is_compared_a_day_against_a_day_over_the_same_branches(self):
        # R23: 31 days of October against 30 of September. R27/R18: store 9 opened during
        # September, so it is new and out of the chain's change.
        f = self.forecast()
        page = self.page('forecast')
        rows = self.section(page, 'branches')['rows']
        zayed = self.row(rows, name='زايد')
        self.assertEqual(zayed['vs_last'], _pct(f[2]['forecast'] / 31, f[2]['last_month'] / 30))
        new = next(r for r in rows if 'مخزن جديد' in r['name'])
        self.assertEqual(new['last_month'], 50.0)
        self.assertIsNone(new['vs_last'])
        self.assertTrue(new['badges'].get('vs_last'))
        same = [f[2], f[3]]
        self.assertEqual(self.kpi(page, 'forecast')['delta'],
                         _pct(sum(s['forecast'] for s in same) / 31, sum(s['last_month'] for s in same) / 30))
        self.assertEqual(self.kpi(page, 'forecast')['value'], round(float(sum(s['forecast'] for s in f.values())), 2))

    def test_last_month_opens_last_month(self):
        # R22: store 2 sold 100 + 300 + 70 in September; the days left have no rows yet.
        zayed = self.row(self.section(self.page('forecast'), 'branches')['rows'], name='زايد')
        self.assertEqual(zayed['last_month'], 470.0)
        self.assertAlmostEqual(self.total(zayed['drills']['last_month']), 470.0, places=2)
        self.assertIsNone(zayed['drills']['forecast'])

    def test_a_day_last_month_did_not_have_is_left_empty(self):
        # R23: 31 October has no day in September, where 30 September would be drawn twice.
        bars = {b['label']: b for b in self.section(self.page('forecast'), 'month')['rows']}
        self.assertEqual((bars['30']['prev'], bars['31']['prev'], bars['01']['prev']), (70.0, 0, 150.0))


@tagged('post_install', '-at_install')
class TestH4DeptUnits(G3Case):
    """Vegetables sell by the kilo: tomatoes 12.5 kg in Zayed and 7.5 in Giza in September, 10 kg in
    Zayed in August, and lettuce 3 pieces in Zayed. Zayed already sold in July, so it is a branch
    of the days compared; Giza is not."""

    @classmethod
    def _more(cls, cur):
        cur.execute("INSERT INTO unit VALUES (2, 'كيلو')")
        cur.execute("INSERT INTO item (item_id, name, sector_id, dept_id) VALUES "
                    "(800, 'طماطم', 2, 32), (801, 'خس', 2, 32)")
        cur.execute("INSERT INTO item_class VALUES ('dept', 32, '32', 'خضار')")
        sell(cur, cls.sink, 3000, date(2026, 7, 31), 2, 500, 1, 10, 8)
        sell(cur, cls.sink, 3001, date(2026, 8, 10), 2, 800, Decimal('10'), 8, 5, unit=2)
        sell(cur, cls.sink, 3002, D_SEP20, 2, 800, Decimal('12.5'), 8, 5, unit=2)
        sell(cur, cls.sink, 3003, D_SEP30, 3, 800, Decimal('7.5'), 8, 5, unit=2)
        sell(cur, cls.sink, 3004, D_SEP20, 2, 801, 3, 5, 3)

    def units_table(self, page='departments', key='dept_units'):
        return self.section(self.page(page, period='last_month'), key)

    def test_each_unit_has_its_column_and_the_level_reads_the_main_one(self):
        table = self.units_table()
        labels = [c[1] for c in table['columns']]
        self.assertIn('كيلو', labels)
        self.assertIn('قطعة', labels)
        rows = {r['name']: r for r in table['rows']}
        veg = rows['خضار']
        self.assertEqual((veg['u2'], veg['u1'], veg['main']), (20.0, 3.0, 'كيلو'))
        # 20 kilos over the 30 days of September, and Zayed's 12.5 against its 10 of August: Giza
        # did not sell then and is left out of the growth.
        self.assertEqual((veg['per_day'], veg['per_day_unit']), (0.7, 'كيلو'))
        self.assertEqual(veg['growth'], 25.0)
        self.assertEqual(veg['net'], 175.0)

    def test_the_total_adds_up_within_a_unit_only(self):
        rows = self.units_table()['rows']
        total = rows[-1]
        self.assertTrue(total['total_row'])
        self.assertEqual(total['u2'], 20.0)
        self.assertEqual(total['u1'], round(sum(r['u1'] or 0 for r in rows[:-1]), 1))
        self.assertIsNone(total.get('main'))

    def test_a_cell_opens_the_department_s_items_in_that_unit(self):
        veg = next(r for r in self.units_table()['rows'] if r['name'] == 'خضار')
        kilos = self.drill(veg['drills']['u2'])['rows']
        self.assertEqual([(r['item'], r['qty']) for r in kilos], [('طماطم', 20.0)])
        self.assertEqual([r['item'] for r in self.drill(veg['drills']['u1'])['rows']], ['خس'])

    def test_zaki_speaks_when_the_price_holds_up_fewer_kilos(self):
        Sales = self.env['retail.smart.sales']

        def advise(growth, value_growth):
            row = {'name': 'خضار', 'main': 'كيلو', 'growth': growth, 'value_growth': value_growth, 'net': 1000.0,
                   'drill': None}
            return Sales._advise_dept_units({'partial': False, 'kpis': [],
                                             'sections': [{'key': 'dept_units', 'rows': [row]}]})

        # 20% fewer kilos while the pounds fell 2%: the price holds the figure up.
        note = advise(-20.0, -2.0)
        self.assertEqual(len(note), 1)
        self.assertIn('-20', note[0]['text'])
        # Both fell together: the sectors' note says it already; and a small fall says nothing.
        self.assertEqual(advise(-20.0, -18.0), [])
        self.assertEqual(advise(-5.0, 10.0), [])

    def test_the_departments_page_opens_on_its_totals_and_the_branches_ranked(self):
        page = self.page('departments', period='last_month')
        kpis = {k['key']: k for k in page['kpis']}
        self.assertEqual(kpis['qty_u2']['value'], 20.0)
        self.assertEqual(kpis['qty_u2']['label'], 'كيلو')
        self.assertIn('discount_rate', kpis)
        self.assertAlmostEqual(kpis['net']['value'], sum(r['net'] for r in self.section(page, 'ranking')['rows']), 0)
        ranking = self.section(page, 'ranking')['rows']
        self.assertEqual([r['rank'] for r in ranking], list(range(1, len(ranking) + 1)))
        self.assertEqual([r['net'] for r in ranking], sorted((r['net'] for r in ranking), reverse=True))
        self.assertEqual((ranking[0]['tone'], ranking[-1]['tone'], ranking[0]['gap']), ('good', 'bad', None))
        self.assertEqual(ranking[1]['gap'], ranking[1]['net'] - ranking[0]['net'])

    def test_our_products_name_their_top_branch_and_lay_out_every_branch(self):
        # October: Reva sold 2 at 84 in Zayed and 1 at 105 in Giza.
        page = self.page('own')
        top = self.kpi(page, 'top_branch')
        self.assertEqual((top['value'], top['kind']), ('زايد', 'text'))
        matrix = self.section(page, 'own_matrix')
        reva = next(r for r in matrix['rows'] if 'ريفا' in r['label'])
        cells = dict(zip((c['label'] for c in matrix['cols']), reva['cells']))
        self.assertEqual((cells['زايد'], cells['الجيزة']), (168.0, 105.0))
        self.assertEqual(reva['branches'], 2)
        # 84 against the day's 105: a cashier's 20% off, with what it did.
        ours = self.section(page, 'own_discounts')['rows']
        self.assertEqual([(r['off'], r['kind']) for r in ours if 'ريفا' in r['name']], [(20.0, "A cashier's discount")])
        self.assertIn('own_movers', [s['key'] for s in page['sections']])

    def test_quantities_and_our_products_carry_it_too(self):
        self.assertEqual(self.units_table('departments')['rows'][-1]['u2'], 20.0)
        own = self.units_table('own', 'own_units')
        self.assertEqual({r['name'] for r in own['rows'] if not r.get('total_row')} - {'مجمد'}, set())


@tagged('post_install', '-at_install')
class TestH7Marketing(G3Case):
    """September against August, Zayed the one branch already selling on 1 August. Juice (20 a day's
    price) sold one a day from the 6th to the 19th, then went on offer at 15 on the 20th and 21st in
    both branches: ten in two days. Biscuits (10) sold 28 on the 10th and went on offer at 8 on the
    22nd: two that day, no more than before. Oil sold 2 at 50 in August and 1 at 45 in September, rung
    up by one cashier in one branch."""

    @classmethod
    def _more(cls, cur):
        cur.execute("INSERT INTO item (item_id, name, sector_id, dept_id) VALUES "
                    "(900, 'عصير', 2, 31), (901, 'بسكويت', 2, 31)")
        cur.execute("INSERT INTO item_price (cip_id, item_id, unit_id, price, price_date, sto_id) VALUES "
                    "(100, 900, 1, 20, '2026-08-01', 0), (101, 901, 1, 10, '2026-08-01', 0), "
                    "(102, 600, 1, 50, '2026-07-01', 0)")
        sell(cur, cls.sink, 4000, date(2026, 7, 31), 2, 500, 1, 10, 8)
        sell(cur, cls.sink, 4001, date(2026, 8, 10), 2, 901, 5, 10, 7)
        sell(cur, cls.sink, 4002, date(2026, 8, 10), 2, 600, 2, 50, 40)
        for n in range(14):
            sell(cur, cls.sink, 4010 + n, date(2026, 9, 6 + n), 2, 900, 1, 20, 12)
        sell(cur, cls.sink, 4030, date(2026, 9, 20), 2, 900, 6, 15, 12)
        sell(cur, cls.sink, 4031, date(2026, 9, 21), 3, 900, 4, 15, 12)
        # Biscuits, two a day in the fortnight before their offer: a real base to read its lift on.
        for n in range(14):
            sell(cur, cls.sink, 4800 + n, date(2026, 9, 8 + n), 2, 901, 2, 10, 7)
        sell(cur, cls.sink, 4041, date(2026, 9, 22), 2, 901, 1, 8, 7)
        sell(cur, cls.sink, 4042, date(2026, 9, 22), 3, 901, 1, 8, 7)
        # Oil (50) rung up once at 45 by one cashier in one branch: a cashier's own discount.
        sell(cur, cls.sink, 4050, date(2026, 9, 25), 2, 600, 1, 45, 40)
        # Crisps (10): one a day from 14 to 27 September, then on offer at 8 in both branches from the
        # 28th to the backup's last day, one a day in each.
        cur.execute("INSERT INTO item (item_id, name, sector_id, dept_id) VALUES (902, 'شيبسي', 2, 31)")
        cur.execute("INSERT INTO item_price (cip_id, item_id, unit_id, price, price_date, sto_id) VALUES "
                    "(103, 902, 1, 10, '2026-08-01', 0)")
        for n in range(14):
            sell(cur, cls.sink, 4100 + n, date(2026, 9, 14 + n), 2, 902, 1, 10, 6)
        for n in range(7):
            day = date(2026, 9, 28) + timedelta(days=n)
            sell(cur, cls.sink, 4200 + n, day, 2, 902, 1, 8, 6)
            sell(cur, cls.sink, 4300 + n, day, 3, 902, 1, 8, 6)
        # Cheese (30): at 25 in both branches on 1 and 2 October, back at 30 on the 3rd. Milk (20):
        # at 16 in both branches from the 1st to the last day, and one of them also sells it at 20 on the
        # 3rd, a branch outside the offer that day.
        cur.execute("INSERT INTO item (item_id, name, sector_id, dept_id) VALUES "
                    "(903, 'جبنة', 2, 31), (904, 'لبن', 2, 31)")
        cur.execute("INSERT INTO item_price (cip_id, item_id, unit_id, price, price_date, sto_id) VALUES "
                    "(104, 903, 1, 30, '2026-08-01', 0), (105, 904, 1, 20, '2026-08-01', 0)")
        for n in range(2):
            sell(cur, cls.sink, 4400 + n, date(2026, 10, 1 + n), 2, 903, 1, 25, 20)
            sell(cur, cls.sink, 4410 + n, date(2026, 10, 1 + n), 3, 903, 1, 25, 20)
        sell(cur, cls.sink, 4420, date(2026, 10, 3), 2, 903, 1, 30, 20)
        for n in range(4):
            sell(cur, cls.sink, 4500 + n, date(2026, 10, 1 + n), 2, 904, 1, 16, 12)
            sell(cur, cls.sink, 4510 + n, date(2026, 10, 1 + n), 3, 904, 1, 16, 12)
        sell(cur, cls.sink, 4520, date(2026, 10, 3), 3, 904, 1, 20, 12)
        # Rice: 25 on the shelf in one branch, 27 in the other.
        cur.execute("INSERT INTO item (item_id, name, sector_id, dept_id) VALUES (905, 'أرز', 2, 31)")
        cur.execute("INSERT INTO item_price (cip_id, item_id, unit_id, price, price_date, sto_id) VALUES "
                    "(106, 905, 1, 25, '2026-08-01', 0)")
        sell(cur, cls.sink, 4600, date(2026, 10, 2), 2, 905, 1, 25, 20)
        sell(cur, cls.sink, 4610, date(2026, 10, 2), 3, 905, 1, 27, 20)
        # Tea: 40 for the chain, 35 as store 3's own price since September, sold at it there. Coffee:
        # 50 for the chain, 45 as store 3's own, then the chain's 55 from 2 October, newer than it.
        cur.execute("INSERT INTO item (item_id, name, sector_id, dept_id) VALUES (906, 'شاي', 2, 31), (907, 'قهوة', 2, 31)")
        cur.execute("INSERT INTO item_price (cip_id, item_id, unit_id, price, price_date, sto_id) VALUES "
                    "(107, 906, 1, 40, '2026-08-01', 0), (108, 906, 1, 35, '2026-09-01', 3), "
                    "(109, 907, 1, 50, '2026-08-01', 0), (110, 907, 1, 45, '2026-09-01', 3), "
                    "(111, 907, 1, 55, '2026-10-02', 0)")
        sell(cur, cls.sink, 4700, date(2026, 10, 2), 3, 906, 1, 35, 30)
        sell(cur, cls.sink, 4701, date(2026, 10, 2), 2, 906, 1, 40, 30)
        sell(cur, cls.sink, 4710, date(2026, 10, 3), 3, 907, 1, 45, 40)

    def test_a_discount_is_followed_from_the_day_it_began_to_today(self):
        # October chosen: the crisps' offer began on 28 September and is still on.
        page = self.page('discounts')
        crisps = next(r for r in self.section(page, 'offers')['rows'] if r['name'] == 'شيبسي')
        self.assertEqual((crisps['off'], crisps['from'], crisps['to'], crisps['days'], crisps['is_running']),
                         (20.0, '2026-09-28', LAST.isoformat(), 7, True))
        # Fourteen at 8 since it began, 112 EGP; two a day against one a day before; 16 EGP a day
        # against 10.
        self.assertEqual((crisps['qty_at'], crisps['value_at'], crisps['per_day'], crisps['per_day_before']),
                         (14.0, 112.0, 2.0, 1.0))
        self.assertEqual((crisps['lift'], crisps['value_lift'], crisps['given']), (100.0, 60.0, 28.0))
        self.assertEqual(sum(r['qty'] for r in self.drill(crisps['drills']['qty_at'])['rows']), 14.0)
        self.assertEqual(self.kpi(page, 'running')['value'],
                         sum(1 for r in self.section(page, 'offers')['rows'] if r['is_running']))
        # The cleaner card: the price after large, the one before struck through, two figures, and
        # what it sold since among four facts.
        cards = self.section(page, 'offers')['cards']
        self.assertEqual(cards['price'], {'now': 'paid', 'was': 'list_price'})
        self.assertEqual([c[0] for c in cards['big']], ['off', 'lift'])
        self.assertIn('value_at', [c[0] for c in cards['facts']])

    def test_a_discount_ends_the_day_its_price_comes_back(self):
        page = self.page('discounts')
        running = {r['name'] for r in self.section(page, 'offers')['rows']}
        ended = {r['name']: r for r in self.section(page, 'offers_ended')['rows']}
        cheese = ended['جبنة']
        self.assertEqual((cheese['from'], cheese['to'], cheese['is_running']), ('2026-10-01', '2026-10-02', False))
        self.assertIn('2026-10-03', cheese['running'])
        self.assertNotIn('جبنة', running)
        # Sold at 20 in one branch on the 3rd while still at 16 in both: the offer goes on.
        self.assertIn('لبن', running)

    def test_an_item_priced_differently_by_branch_shows(self):
        rows = {r['name']: r for r in self.section(self.page('items'), 'branch_prices')['rows']}
        rice = rows['أرز']
        self.assertEqual((rice['low'], rice['high'], rice['gap']), (25.0, 27.0, 8.0))
        self.assertNotEqual(rice['low_branch'], rice['high_branch'])
        # Crisps are on offer at 8 in both: one price, and an offer is no shelf price.
        self.assertNotIn('شيبسي', rows)
        self.assertTrue(self.drill(rice['drill'])['rows'])

    def test_a_branch_own_price_is_its_price_not_a_discount(self):
        page = self.page('discounts')
        under = {r['name'] for key in ('offers', 'offers_ended') for r in self.section(page, key)['rows']}
        self.assertNotIn('شاي', under)
        # The chain's newer price wins over the branch's older one.
        self.assertIn('قهوة', under)
        tea = self.drill(_drill('item', item_id=906, stores=None, start='2026-10-01', end='2026-10-03'))['rows']
        self.assertEqual(sorted(r['price_today'] for r in tea), [35.0, 40.0])

    def test_an_item_found_by_search_opens_over_the_pages_days(self):
        # A result once carried the item alone, and its click raised KeyError 'start'.
        Sales = self.env['retail.smart.sales']
        found = Sales.search_items('شاي', {'period': 'month', 'branch_ids': []})
        drill = next(r['drill'] for g in found['groups'] if g['kind'] == 'name' for r in g['rows'])
        page = self.page('items')
        self.assertEqual((drill['params']['start'], drill['params']['end']),
                         (page['period']['start'], page['period']['end']))
        self.assertTrue(self.drill(drill)['rows'])

    def test_an_item_found_says_its_price_today_and_when_the_branches_charge_two(self):
        found = self.env['retail.smart.sales'].search_items('شاي', {'period': 'month', 'branch_ids': []})
        tea = next(r for g in found['groups'] for r in g['rows'] if r.get('item_id') == 906)
        # The chain's 40, and a branch's own 35 that is newer: the same item at two prices today.
        self.assertEqual((tea['price'], tea['price_low'], tea['price_high']), (40.0, 35.0, 40.0))
        # And the item opened says the same at its head, with the branch that sold it most.
        facts = {f['key']: f for f in self.drill(tea['drill'])['facts']}
        self.assertEqual(facts['price_today']['value'], 40.0)
        self.assertTrue(facts['price_today']['flag'])
        self.assertGreater(facts['net']['value'], 0)
        self.assertTrue(facts['best_branch']['value'])

    def test_a_branch_at_a_glance_names_the_items_at_a_price_of_its_own(self):
        branch = self.drill(_drill('branch', sto_id=3, start='2026-10-01', end='2026-10-03'))
        facts = {f['key']: f for f in branch['facts']}
        self.assertTrue(facts['rank']['value'])
        self.assertEqual(facts['unrecorded']['kind'], 'int')
        own = {r['name']: r for r in branch['extra'][1]['rows']}
        self.assertEqual((own['شاي']['price_today'], own['شاي']['chain_price']), (35.0, 40.0))
        self.assertEqual(own['شاي']['pills'], {'price_today': 'Two prices'})
        self.assertTrue(branch['zaki'])
        # Every item opens its own analysis in this branch.
        self.assertEqual(own['شاي']['drill']['params']['stores'], [3])

    def test_the_best_follow_the_period_chosen(self):
        for period in ('week', 'month', 'last_month'):
            with self.subTest(period=period):
                page = self.page('best', period=period)
                self.assertEqual([t['id'] for t in page['tabs']], ['items', 'depts', 'branches', 'own'])
                items = self.section(page, 'best_items')['rows']
                nets = [r['net'] for r in items]
                self.assertEqual(nets, sorted(nets, reverse=True))
                if items:
                    self.assertEqual(self.kpi(page, 'best_item')['value'], items[0]['name'])
                branches = self.section(page, 'best_branches')['rows']
                self.assertEqual([r['rank'] for r in branches], list(range(1, len(branches) + 1)))
                for row in branches:
                    self.assertEqual(row['drill']['kind'], 'branch')
        tea = next(r for r in self.section(self.page('best'), 'best_items')['rows'] if r['name'] == 'شاي')
        self.assertEqual(tea['pills'], {'price_today': 'Two prices'})

    def test_a_price_true5_changed_is_listed_against_the_one_before(self):
        rows = self.section(self.page('items'), 'price_changes')['rows']
        coffee = next(r for r in rows if r['name'] == 'قهوة' and r['where'] == 'The whole chain')
        self.assertEqual((coffee['before'], coffee['now'], coffee['day']), (50.0, 55.0, '2026-10-02'))
        self.assertEqual(coffee['drill']['kind'], 'item_prices')

    def test_an_offer_is_its_sales_against_the_usual_in_as_many_days(self):
        # Sales only, «زادت كام في المية», and no money below zero. September: the juice and the
        # biscuits' offers.
        page = self.page('discounts', period='last_month')
        rows = {r['name']: r for r in self.section(page, 'offer_results')['rows']}
        juice = rows['عصير']
        # 14 days before at one a day for 20: 40 in two days. Ten at 15 on the offer's two: 150.
        self.assertEqual((juice['usual_sales'], juice['sales'], juice['usual_units'], juice['units']),
                         (40.0, 150.0, 2.0, 10.0))
        self.assertEqual((juice['growth'], juice['units_growth'], juice['tone']), (275.0, 400.0, 'good'))
        self.assertIn('275', juice['verdict'])
        # Over on the 21st: the fourteen days after it are not all there yet.
        self.assertIsNone(juice['after'])
        self.assertIn('14', juice['badges']['after_word'])
        self.assertEqual((juice['started'], juice['ended'], juice['length']), ('20-09-2026', '21-09-2026', 'two days'))
        self.assertEqual(juice['growth_word'], 'up 275%')
        biscuits = rows['بسكويت']
        # Two a day at 10 before: 20 a day. Two on its day at 8: 16, as many units, 20% less in pounds.
        self.assertEqual((biscuits['usual_sales'], biscuits['sales'], biscuits['units_growth'], biscuits['growth'],
                          biscuits['tone']), (20.0, 16.0, 0.0, -20.0, 'warn'))
        # A fall said in words, never a figure below zero.
        self.assertEqual((biscuits['growth_word'], biscuits['length']), ('down 20%', 'one day'))
        self.assertIn('20', biscuits['verdict'])
        # No money below zero anywhere on the cards: the pounds are what sold.
        self.assertTrue(all(r['usual_sales'] >= 0 and r['sales'] >= 0 for r in rows.values()))
        self.assertNotIn('signed_amount', [c[2] for c in self.section(page, 'offer_results')['columns']])
        # The juice and the crisps sold more, the biscuits less; the biggest change in pounds first.
        card = self.kpi(page, 'offers_result')
        self.assertEqual(card['value'], sum(1 for r in rows.values() if r['growth'] and r['growth'] > 0))
        self.assertIn(str(sum(1 for r in rows.values() if r['growth'] and r['growth'] < 0)), card['sub'])
        self.assertEqual(self.section(page, 'offer_results')['rows'][0]['name'], 'عصير', "the biggest change first")
        fell = [n for n in self.section(page, 'advice')['items'] if n.get('key') == 'offers_result']
        self.assertEqual(len(fell), 1)
        self.assertIn('بسكويت', fell[0]['text'])
        # The row opens what the item sold on the offer's days.
        self.assertEqual(self.total(juice['drill'], 'qty'), 10.0)
        # Two prices of one item at the same time are one offer, measured once.
        from odoo.addons.retail_smart_sales.models.features.promo import _one_a_unit
        run = {'item_id': 1, 'unit_id': 1, 'from': '2026-09-01', 'to': '2026-09-05', 'days': 5, 'qty_at': 5.0, 'off': 5.0,
               'is_running': False, 'running': 'ended'}
        merged = _one_a_unit([run, {**run, 'from': '2026-09-03', 'to': '2026-09-08', 'qty_at': 9.0, 'off': 10.0},
                              {**run, 'from': '2026-09-20', 'to': '2026-09-21', 'days': 2}, {**run, 'unit_id': 2}])
        self.assertEqual([(m['unit_id'], m['from'], m['to'], m['days'], m['off']) for m in merged],
                         [(1, '2026-09-01', '2026-09-08', 8, 10.0), (1, '2026-09-20', '2026-09-21', 2, 5.0),
                          (2, '2026-09-01', '2026-09-05', 5, 5.0)])

        # Once the fourteen days after are closed, they come in: nothing sold after either.
        Sales = type(self.env['retail.smart.sales'])
        later = date(2026, 10, 30)
        with patch.object(Sales, '_last_days', staticmethod(lambda cur: (later, later))):
            self.env.registry.clear_cache()
            after = {r['name']: r for r in self.section(self.page('discounts', period='last_month'),
                                                         'offer_results')['rows']}
        self.env.registry.clear_cache()
        self.assertEqual((after['عصير']['after'], after['بسكويت']['after']), (-100.0, -100.0))
        self.assertEqual(after['عصير']['after_word'], 'down 100%')
        self.assertEqual(after['عصير']['badges'], {})

        # Sales only, so marketing, who run the offers, see what they sold too.
        marketing = new_test_user(self.env, login='gss_offer_results',
                                  groups='base.group_user,retail_smart_sales.group_marketing')
        theirs = self.env['retail.smart.sales'].with_user(marketing).get_page('discounts', {'period': 'last_month'})
        self.assertIn('offer_results', [s['key'] for s in theirs['sections']])
        self.assertIn('offers_result', [k['key'] for k in theirs['kpis']])

    def test_movers_rank_by_pounds_on_the_same_branches(self):
        page = self.page('items', period='last_month')
        up = self.section(page, 'up')['rows']
        self.assertEqual([r['name'] for r in up[:3]], ['سكر', 'عصير', 'بسكويت'])
        biscuits = up[2]
        # Zayed alone: 29 against 5, 288 against 50; Giza's sales are not compared.
        self.assertEqual((biscuits['qty'], biscuits['qty_prev'], biscuits['qty_growth'], biscuits['change']),
                         (29.0, 5.0, 480.0, 238.0))
        self.assertEqual(up[1]['badges'], {'qty_growth': 'New'})
        oil = self.section(page, 'down')['rows'][0]
        # Two at 50 in August against one at 45 in September.
        self.assertEqual((oil['name'], oil['change'], oil['qty_growth']), ('زيت عباد', -55.0, -50.0))
        self.assertEqual(sum(r['qty'] for r in self.drill(oil['drills']['qty_prev'])['rows']), 2.0)

    def test_an_offer_is_a_day_on_offer_against_a_day_before(self):
        page = self.page('discounts', period='last_month')
        rows = {r['name']: r for key in ('offers', 'offers_ended') for r in self.section(page, key)['rows']}
        juice = rows['عصير']
        # Ten in two days on offer, against one a day in the fourteen days before.
        self.assertEqual((juice['days'], juice['per_day'], juice['per_day_before'], juice['lift'], juice['extra']),
                         (2, 5.0, 1.0, 400.0, 8.0))
        self.assertEqual((juice['given'], juice['tone']), (50.0, 'good'))
        # Read on its own from the price: 25% off since the 20th, over before the backup's last day.
        self.assertEqual((juice['off'], juice['from'], juice['kind'], juice['is_running']),
                         (25.0, '2026-09-20', "A branch's offer", False))
        self.assertIn('2026-09-21', juice['running'])
        oil = rows['زيت عباد']
        self.assertEqual((oil['off'], oil['kind'], oil['tone']), (10.0, "A cashier's discount", 'warn'))
        # On the discounts page the offers' count of cashiers' discounts sits beside that page's own
        # money of them, under the part's name (core/compose.py).
        self.assertEqual(self.kpi(page, 'offers_cashier')['value'], 1)
        biscuits = rows['بسكويت']
        self.assertEqual((biscuits['per_day'], biscuits['per_day_before'], biscuits['lift'], biscuits['tone']),
                         (2.0, 2.0, 0.0, 'bad'))
        self.assertEqual(self.kpi(page, 'flat')['value'], 1)
        # The page's notes are its two parts' together: the offers' own says what the flat offer cost.
        advice = [n for n in self.section(page, 'advice')['items'] if 'offers' in n['text'] and 'no more' in n['text']]
        self.assertIn('4', advice[0]['text'])
        self.assertEqual(juice['qty_before'], 14.0)
        self.assertEqual(sum(r['qty'] for r in self.drill(juice['drills']['qty_before'])['rows']), 14.0)
        # With too few days sold before there is no base to read a lift on: none, and it says why.
        with patch('odoo.addons.retail_smart_sales.models.features.items.LIFT_MIN_DAYS', 15):
            self.env.registry.clear_cache()
            thin = next(r for r in self.section(self.page('discounts', period='custom', date_from='2026-09-15',
                                                          date_to='2026-09-30'), 'offers_ended')['rows']
                        if r['name'] == 'عصير')
        self.assertEqual((thin['lift'], thin['value_lift'], thin['per_day_before']), (None, None, 1.0))
        self.assertIn('14', thin['badges']['lift'])
        self.assertEqual(sum(r['qty'] for r in self.drill(juice['drills']['qty_at'])['rows']), 10.0)


@tagged('post_install', '-at_install')
class TestExcludedItems(G3Case):
    """A bag rung up on most invoices topped the items most asked for, paired with everything in the
    basket and added a line to every invoice. The
    made-up chain with a bag at 1 EGP (950) on the four sale invoices of 3 October, oil beside the sugar
    of invoice 6 and the Reva of invoice 7, and three more names the suggestion finds: a delivery
    fee typed with two spaces, garbage bags (goods) and a cloth bag spelled with a ha."""

    @classmethod
    def _more(cls, cur):
        cur.execute("INSERT INTO item (item_id, name, sector_id, dept_id) VALUES "
                    "(950, 'كيس بلاستيك', 2, 31), (951, 'رسوم  توصيل', 2, 31), (952, 'اكياس قمامة', 2, 31), "
                    "(953, 'شنطه قماش', 2, 31)")
        for sth, sto, line_no, item, price in [(6, 2, 2, 950, 1), (7, 2, 2, 950, 1), (9, 3, 2, 950, 1),
                                               (10, 9, 2, 950, 1), (6, 2, 3, 600, 45), (7, 2, 3, 600, 45)]:
            cur.execute("INSERT INTO invoice_line (month, sth_id, line_no, business_day, sto_id, doc_type, item_id, "
                        "unit_id, qty, unit_factor, price, cost, net_value) "
                        "VALUES ('26_10', %s, %s, %s, %s, 51, %s, 1, 1, 1, %s, %s, %s)",
                        (sth, line_no, D_OCT, sto, item, price, price / 2, price))
        for sto in (2, 3, 9):
            rebuild(cur, cls.sink, D_OCT, sto)

    def figures(self, page):
        found = self.page(page)
        if page == 'basket':
            return {(r['first'], r['second']) for r in self.section(found, 'pairs')['rows']}
        return found

    @staticmethod
    def asked_note(notes):
        return [n['text'] for n in notes if 'must never run out' in n['text']]

    def test_an_excluded_bag_leaves_the_items_asked_for_the_basket_and_the_lines_only(self):
        items = self.figures('items')
        net = self.kpi(self.page('owner'), 'net')['value']
        asked = {r['name']: r['invoices'] for r in self.section(items, 'by_demand')['rows']}
        self.assertEqual(asked['كيس بلاستيك'], 4)
        # Ten lines on four invoices; the bag pairs with all three goods.
        self.assertEqual((self.kpi(items, 'invoices')['value'], self.kpi(items, 'lines')['value']), (4, 2.5))
        self.assertEqual(len(self.figures('basket')), 5)
        self.assertIn('كيس بلاستيك', self.asked_note(self.section(self.page('advisor'), 'advice')['items'])[0])

        self.env['retail.sales.excluded.item'].create({'item_id': 950, 'name': 'كيس بلاستيك'})
        items = self.figures('items')
        demand = self.section(items, 'by_demand')
        self.assertEqual({r['name']: r['invoices'] for r in demand['rows']},
                         {name: n for name, n in asked.items() if name != 'كيس بلاستيك'})
        self.assertIn('1 excluded items', demand['sub'])
        # Six lines of goods on the same four invoices.
        self.assertEqual((self.kpi(items, 'invoices')['value'], self.kpi(items, 'lines')['value']), (4, 1.5))
        self.assertEqual(self.figures('basket'), {('سكر', 'زيت عباد'), ('زيت عباد', 'ريفا بطاطس درجة تانيه')})
        # Zaki's note on the item that must never run out, on its page and on the advisor's: the kept
        # pages and notes are worked out again for the new list.
        for notes in (self.section(items, 'advice')['items'], self.section(self.page('advisor'), 'advice')['items']):
            self.assertTrue(self.asked_note(notes))
            self.assertNotIn('كيس بلاستيك', self.asked_note(notes)[0])
        # Nowhere else: the best sellers by value and the net sales still count it.
        self.assertIn('كيس بلاستيك', {r['name'] for r in self.section(items, 'by_value')['rows']})
        self.assertEqual(self.kpi(self.page('owner'), 'net')['value'], net)
        # The senior management read the pages without the list, which is the administrator's.
        ceo = new_test_user(self.env, login='gss_excluded_ceo', groups='base.group_user,ar_hr.group_ceo')
        theirs = self.env['retail.smart.sales'].with_user(ceo).get_page('items', {'period': 'month'})
        self.assertNotIn('كيس بلاستيك', {r['name'] for r in self.section(theirs, 'by_demand')['rows']})
        with self.assertRaises(AccessError):
            self.env['retail.sales.excluded.item'].with_user(ceo).search([])

    def test_the_names_suggest_what_to_exclude_and_the_list_decides(self):
        Excluded = self.env['retail.sales.excluded.item']
        action = Excluded.action_suggest_from_names()
        self.assertEqual(sorted(Excluded.search([]).mapped('item_id')), [950, 951, 952, 953])
        self.assertEqual(Excluded.search([('item_id', '=', 951)]).name, 'رسوم  توصيل')
        self.assertIn('4 items added', action['params']['message'])
        # The garbage bags are goods: archived, they count again and are not suggested again.
        Excluded.search([('item_id', '=', 952)]).active = False
        self.assertIn('0 items added', Excluded.action_suggest_from_names()['params']['message'])
        self.assertEqual(sorted(Excluded.search([]).mapped('item_id')), [950, 951, 953])
        self.assertNotIn(952, self.env['retail.smart.sales']._excluded_items())
        # Taken off the list, an item is suggested again.
        Excluded.search([('item_id', '=', 951)]).unlink()
        Excluded.action_suggest_from_names()
        self.assertIn(951, Excluded.search([]).mapped('item_id'))
