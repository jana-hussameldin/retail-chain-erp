"""The audit of, fixed: a shift filed under a day that has not happened no longer becomes
the mirror's "today", two merged items are each priced from their own True5 prices, an item named by
two approved merges takes the one still found and decided last, and a PDF price grouped in thousands
is read whole.

On the made-up chain of tests/common.py, whose backup ends on 4 October with a shift still open.
"""
from datetime import date, datetime, timedelta
from decimal import Decimal
from unittest.mock import patch

import psycopg2

from odoo import Command
from odoo.tests import tagged
from odoo.tests.common import TransactionCase

from ..models.core import price_file
from ..models.core.sql import PRICE_TOLERANCE
from .common import D_OCT, D_SEP, LAST, SalesMirrorCase
from .test_core import sell

FUTURE = date(2099, 3, 5)
MAIN, TWIN = 9800, 9801


@tagged('post_install', '-at_install')
class TestAFutureDay(SalesMirrorCase):
    """A till whose clock ran ahead files one shift under a day years away. The agent mirrors it
    (its check of the shift start is a soft one), and a bare max(business_day) made it "today"."""

    @classmethod
    def _fill(cls):
        super()._fill()
        cnx = psycopg2.connect(cls.dsn)
        sell(cnx.cursor(), cls.sink, 9990, FUTURE, 2, 500, 1, 10, 8)
        cnx.commit()
        cnx.close()

    def test_the_last_day_is_never_after_today(self):
        sales = self.env['retail.smart.sales']
        with sales._cursor() as cur:
            self.assertEqual(sales._last_days(cur), (LAST, LAST - timedelta(days=1)),
                             "a day that has not happened became the mirror's last day")
            self.assertEqual(sales._period(cur, {'period': 'today'})['start'], LAST)
            self.assertEqual(sales._stuck_shifts(cur), [],
                             "the backup's own open shift was named as never closed")
        self.assertEqual(sales._complete_through(), LAST - timedelta(days=1),
                         "the watch would stamp the future day as told")


@tagged('post_install', '-at_install')
class TestMergedItemsKeepTheirPrices(SalesMirrorCase):
    """Two items of one name merged, each charged its own True5 price: the twin at 50 since January,
    the main at 55 since June. Each sold at its own price is no discount."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cnx = psycopg2.connect(cls.dsn)
        cur = cnx.cursor()
        cur.execute("INSERT INTO item (item_id, name, sector_id, dept_id) VALUES "
                    "(%s, 'زيت عافية 1 لتر', 2, 31), (%s, 'زيت عافية 1 لتر', 2, 31)", (MAIN, TWIN))
        cur.execute("INSERT INTO item_price (cip_id, item_id, unit_id, price, price_date, sto_id) VALUES "
                    "(9800, %s, 1, 55, '2026-06-01', 0), (9801, %s, 1, 50, '2026-01-01', 0)", (MAIN, TWIN))
        sell(cur, cls.sink, 9800, D_OCT, 2, MAIN, 1, 55, 40)
        sell(cur, cls.sink, 9801, D_OCT, 3, TWIN, 2, 50, 40)
        cnx.commit()
        cnx.close()
        cls.env['retail.sales.merge'].create({
            'key': f'{MAIN},{TWIN}', 'name': 'زيت عافية 1 لتر', 'main_item_id': MAIN, 'state': 'approved',
            'member_ids': [Command.create({'item_id': MAIN}), Command.create({'item_id': TWIN})]})

    def _lines(self):
        Sales = self.env['retail.smart.sales']
        with Sales._cursor() as cur:
            cur.execute(f"""
                WITH {Sales._day_priced(None, points=True)}
                SELECT item_id, round(paid, 2), list_price, offer FROM classified
                WHERE item_id = %(item)s ORDER BY 2""",
                        {'start': D_SEP, 'end': D_OCT, 'tol': PRICE_TOLERANCE, 'stores': None, 'item': MAIN})
            return [(item, float(paid), float(price), offer) for item, paid, price, offer in cur.fetchall()]

    def test_each_merged_item_is_priced_from_its_own_prices(self):
        self.assertEqual(self._lines(), [(MAIN, 50.0, 50.0, None), (MAIN, 55.0, 55.0, None)],
                         "the twin sold at its own 50 was read against the main's 55, as a discount")

    def test_a_drill_on_the_merged_item_still_finds_both_prices(self):
        drill = self.drill({'kind': 'item_prices', 'params': {
            'item_id': MAIN, 'unit_id': 1, 'only_below': True,
            'start': D_OCT.isoformat(), 'end': D_OCT.isoformat()}})
        self.assertEqual(drill['total'], 0, "a price of its own read as sold under the price")

    def test_zaki_reads_each_merged_item_against_its_own_price_today(self):
        Sales = self.env['retail.smart.sales']
        with Sales._cursor() as cur:
            self.assertNotIn((MAIN, 1), Sales._old_prices(cur, D_OCT, None),
                             "the twin sold at its own 50 was called the main's old price")
        # The twin's own price raised to 52 in September: its 50 on 3 October is an old price.
        cnx = psycopg2.connect(self.dsn)
        cnx.autocommit = True
        self.addCleanup(cnx.close)
        cnx.cursor().execute("INSERT INTO item_price (cip_id, item_id, unit_id, price, price_date, sto_id) "
                             "VALUES (9802, %s, 1, 52, '2026-09-01', 0)", (TWIN,))
        self.addCleanup(cnx.cursor().execute, "DELETE FROM item_price WHERE cip_id = 9802")
        with Sales._cursor() as cur:
            found = Sales._old_prices(cur, D_OCT, None)
        self.assertEqual(found[(MAIN, 1)]['new'], 52.0)
        self.assertEqual(found[(MAIN, 1)]['branches'], {3: [50.0, 2.0]})


@tagged('post_install', '-at_install')
class TestOverlappingMerges(TransactionCase):
    """Two approved merges naming the same items: the one still found, then the one decided last."""

    def _merge(self, items, main, found=True, on='2026-10-20 09:00:00'):
        return self.env['retail.sales.merge'].create({
            'key': ','.join(map(str, sorted(items))), 'name': 'زيت', 'main_item_id': main, 'state': 'approved',
            'still_found': found, 'decided_by': self.env.uid, 'decided_on': on,
            'member_ids': [Command.create({'item_id': i}) for i in items]})

    def _map(self, *items):
        # The database may hold real merges; look only at this test's items.
        found = self.env['retail.sales.merge']._merge_map()
        return {i: found[i] for i in items if i in found}

    def test_the_superset_approved_later_is_applied(self):
        self._merge([701, 702], 701, found=False, on='2026-10-01 09:00:00')
        self._merge([701, 702, 703], 703)

        self.assertEqual(self._map(701, 702, 703), {701: 703, 702: 703, 703: 703},
                         "the old merge no longer found overrode the one approved over it")

    def test_a_main_merged_away_is_followed_to_the_end(self):
        self._merge([711, 713], 713)
        self._merge([711, 712], 711, found=False, on='2026-10-01 09:00:00')

        self.assertEqual(self._map(711, 712, 713), {711: 713, 712: 713, 713: 713},
                         "an item was shown as one hidden from the item list")

    def test_a_merge_no_longer_found_still_counts_alone(self):
        self._merge([721, 722], 721, found=False)

        self.assertEqual(self._map(721, 722), {721: 721, 722: 721})


@tagged('post_install', '-at_install')
class TestPdfThousands(TransactionCase):
    """A PDF list without a header of known names, read line by line."""

    def _rows(self, lines):
        with patch.object(price_file, '_pdf_lines', lambda content: lines):
            return price_file._pdf_rows(b'')

    def test_a_price_grouped_in_thousands_is_read_whole(self):
        rows = self._rows(['زيت عافية كرتونة 1,250.00', 'سمنة كرتونة 2,400', 'سكر 1 كيلو 12,50'])

        self.assertEqual([row[0] for row in rows], ['زيت عافية كرتونة', 'سمنة كرتونة', 'سكر 1 كيلو'])
        self.assertEqual([price_file.price_of(row[1]) for row in rows],
                         [Decimal('1250.00'), Decimal('2400.00'), Decimal('12.50')],
                         "1,250.00 was read as 250")

    def test_a_barcode_and_a_plain_price_are_read_as_before(self):
        rows = self._rows(['Crystal oil 1 L    89.95    6223000410028'])

        self.assertEqual(rows, [['Crystal oil 1 L', '89.95', '6223000410028']])
