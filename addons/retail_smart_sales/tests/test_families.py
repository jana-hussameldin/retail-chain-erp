"""Test product families: grouping packs and pieces, and the stagnant page's handling of them."""
from datetime import date, datetime, timedelta
from decimal import Decimal
from unittest.mock import patch

import psycopg2

from odoo.exceptions import UserError

from .common import D_OCT, LAST, SalesMirrorCase


class TestFamilies(SalesMirrorCase):
    """The grouping logic and the stagnant page's pack detection."""

    @classmethod
    def _fill_family_data(cls):
        """Add a carton/piece pair: same barcode prefix, different unit factors.

        item 800 = بسكويت قطعة (piece, unit_factor 1, barcode 6221001234561)
        item 801 = بسكويت كرتونة (carton of 12, unit_factor 12, barcode 6221001234562)

        The piece sells recently, the carton does not: the carton is stagnant by itself but
        its family sold.
        """
        cnx = psycopg2.connect(cls.dsn)
        cur = cnx.cursor()
        cur.execute("INSERT INTO item (item_id, name, sector_id, dept_id) VALUES "
                    "(800, 'بسكويت شوكولاتة قطعة', 2, 31), (801, 'بسكويت شوكولاتة كرتونة', 2, 31)")
        cur.execute("INSERT INTO item_code (ic_id, item_id, code, code_type, unit_id, unit_factor) VALUES "
                    "(10, 800, '6221001234561', 0, 1, 1), (11, 801, '6221001234562', 0, 1, 12)")
        # Piece sold 2 days ago, carton not sold for 60 days.
        carton_last = LAST - timedelta(days=60)
        cur.execute("INSERT INTO stock_item (sto_id, item_id, balance, avg_cost, last_sale_at) VALUES "
                    "(%s, %s, %s, %s, %s), (%s, %s, %s, %s, %s)",
                    (2, 800, 20, 5, datetime.combine(LAST - timedelta(days=1), datetime.min.time()),
                     2, 801, 3, 55, datetime.combine(carton_last, datetime.min.time())))
        # The same carton in store 3, where no piece sold: stagnant there.
        cur.execute("INSERT INTO stock_item (sto_id, item_id, balance, avg_cost, last_sale_at) VALUES (3, 801, 2, 55, %s)",
                    (datetime.combine(carton_last, datetime.min.time()),))
        # Record piece sales in the recent window.
        sold_day = LAST - timedelta(days=1)
        month = f'{sold_day:%y_%m}'
        sth = 100
        sold_at = datetime.combine(sold_day, datetime.min.time()) + timedelta(hours=10)
        net = Decimal('50')
        cur.execute("INSERT INTO shift (ps_id, safe_id, start_at, status, business_day, calc_cash, actual_cash) "
                    "VALUES (%s, 1, %s, 1, %s, %s, %s)", (sth, sold_at, sold_day, net, net))
        cur.execute("INSERT INTO invoice (month, sth_id, doc_type, status, sto_id, ps_id, cashier_id, doc_no, "
                    "sold_at, business_day, total_value, net_value) "
                    "VALUES (%s, %s, 51, 1, 2, %s, 63, %s, %s, %s, %s, %s)",
                    (month, sth, sth, str(sth), sold_at, sold_day, net, net))
        cur.execute("INSERT INTO invoice_line (month, sth_id, line_no, business_day, sto_id, doc_type, item_id, "
                    "unit_id, qty, unit_factor, price, cost, net_value) "
                    "VALUES (%s, %s, 1, %s, 2, 51, 800, 1, 10, 1, 5, 3, %s)",
                    (month, sth, sold_day, net))
        # A family matched by name alone: the codes are too short to share a barcode prefix. The
        # piece sold on the same receipt; the carton of 6 has not sold for 60 days in store 2. The
        # owner's own case: the cartons were opened and sold a piece at a time, nobody typed the
        # opening in, so the piece is 12 below zero and 5 cartons still stand.
        cur.execute("INSERT INTO item (item_id, name, sector_id, dept_id) VALUES "
                    "(810, 'عصير برتقال طبيعي قطعة', 2, 31), (811, 'عصير برتقال طبيعي كرتونة', 2, 31)")
        cur.execute("INSERT INTO item_code (ic_id, item_id, code, code_type, unit_id, unit_factor) VALUES "
                    "(12, 810, '81001', 0, 1, 1), (13, 811, '81002', 0, 1, 6)")
        cur.execute("INSERT INTO stock_item (sto_id, item_id, balance, avg_cost, last_sale_at) VALUES "
                    "(2, 811, 5, 30, %s), (2, 810, -12, 5, %s)",
                    (datetime.combine(carton_last, datetime.min.time()),
                     datetime.combine(LAST - timedelta(days=1), datetime.min.time())))
        cur.execute("INSERT INTO invoice_line (month, sth_id, line_no, business_day, sto_id, doc_type, item_id, "
                    "unit_id, qty, unit_factor, price, cost, net_value) "
                    "VALUES (%s, %s, 2, %s, 2, 51, 810, 1, 2, 1, 10, 6, 20)",
                    (month, sth, sold_day))
        # Three cuts of meat, all "بلدي وزن", all sold by weight with no pack: not a family, and
        # neither are a maker's two products sharing a barcode prefix.
        cur.execute("INSERT INTO item (item_id, name, sector_id, dept_id) VALUES "
                    "(9820, 'لحم بوش بلدي وزن', 2, 31), (9821, 'كبدة بلدي وزن', 2, 31), (9822, 'كفتة بلدي وزن', 2, 31), "
                    "(9830, 'شاي أخضر نعناع', 2, 31), (9831, 'شاي أحمر فتلة', 2, 31)")
        cur.execute("INSERT INTO item_code (ic_id, item_id, code, code_type, unit_id, unit_factor) VALUES "
                    "(920, 9820, '002001', 0, 1, 1), (921, 9821, '002005', 0, 1, 1), (922, 9822, '002007', 0, 1, 1), "
                    "(923, 9830, '6224000000011', 0, 1, 1), (924, 9831, '6224000000028', 0, 1, 12)")
        # The owner's milk: a litre and the carton of six, True5's unit factor 1 on both.
        cur.execute("INSERT INTO item (item_id, name, sector_id, dept_id) VALUES "
                    "(830, 'لبن جهينة لتر', 2, 31), (831, 'لبن جهينة لتر × 6', 2, 31), (832, 'مناديل فاين', 2, 31), "
                    "(833, 'مناديل فاين كرتونة', 2, 31)")
        cur.execute("INSERT INTO item_code (ic_id, item_id, code, code_type, unit_id, unit_factor) VALUES "
                    "(30, 830, '83001', 0, 1, 1), (31, 831, '83002', 0, 1, 1), (32, 832, '83201', 0, 1, 1), "
                    "(33, 833, '83202', 0, 1, 1)")
        # Today's prices of the juice: 10 a piece, the carton of 6 at 78 on the chain (13 a piece, 30%
        # dearer than loose: the price does not confirm the count) and at 64 in store 2 since later.
        cur.execute("INSERT INTO item_price (cip_id, item_id, unit_id, price, price_date, sto_id) VALUES "
                    "(810, 810, 1, 10, '2026-10-01', 0), (811, 811, 1, 78, '2026-10-01', 0), "
                    "(812, 811, 1, 64, '2026-10-05', 2)")
        # A pasta and its bag of 20, matched by name, whose price confirms the count: 10 a piece, the bag
        # at 190 (9.5 a piece, 5% cheaper). A 100% match.
        cur.execute("INSERT INTO item (item_id, name, sector_id, dept_id) VALUES "
                    "(840, 'مكرونة الملكة 400 جم', 2, 31), (841, 'مكرونة الملكة 400 جم × 20', 2, 31)")
        cur.execute("INSERT INTO item_code (ic_id, item_id, code, code_type, unit_id, unit_factor) VALUES "
                    "(40, 840, '84001', 0, 1, 1), (41, 841, '84002', 0, 1, 1)")
        cur.execute("INSERT INTO item_price (cip_id, item_id, unit_id, price, price_date, sto_id) VALUES "
                    "(840, 840, 1, 10, '2026-10-01', 0), (841, 841, 1, 190, '2026-10-01', 0)")
        for table in ('sales_day_store', 'sales_day_hour', 'sales_day_item', 'sales_day_unit'):
            cur.execute(f"DELETE FROM {table} WHERE business_day = %s AND sto_id = %s", (sold_day, 2))
        for sql in cls.sink._SUMMARIES:
            cur.execute(sql, (sold_day, 2) * (sql.count('%s') // 2))
        cur.execute("DELETE FROM stock_day_store WHERE snap_day = %s", (LAST,))
        cur.execute(cls.sink._STOCK_DAY_SUMMARY, (LAST,))
        cnx.commit()
        cnx.close()

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls._fill_family_data()

    def test_barcode_prefix_groups_items(self):
        """Items sharing 8-digit barcode prefix land in the same family."""
        from odoo.addons.retail_smart_sales.models.core.families import build_families
        with self.env['retail.smart.sales']._cursor() as cur:
            families = build_families(cur)
        # Find the family containing item 800 and 801.
        found = None
        for fid, members in families.items():
            ids = {m['item_id'] for m in members}
            if 800 in ids and 801 in ids:
                found = members
                break
        self.assertIsNotNone(found, "Items 800 and 801 should be in the same family")
        by_id = {m['item_id']: m for m in found}
        # The carton (factor 12) is the pack.
        self.assertTrue(by_id[801]['is_pack'])
        self.assertEqual(by_id[801]['factor'], 12)
        self.assertFalse(by_id[800]['is_pack'])

    def test_a_family_is_one_name_in_two_pack_sizes(self):
        """Items sharing words but no pack are no family, and neither are two products of one maker
        whose barcodes share a prefix: only the same name, once the packing words are out, in two
        pack sizes."""
        from odoo.addons.retail_smart_sales.models.core.families import build_families
        with self.env['retail.smart.sales']._cursor() as cur:
            families = build_families(cur)
        grouped = {m['item_id'] for members in families.values() for m in members}
        self.assertFalse({9820, 9821, 9822} & grouped)
        self.assertFalse({9830, 9831} & grouped)
        self.assertTrue({800, 801, 810, 811} <= grouped)

    def test_the_pack_is_read_from_the_name(self):
        """True5's unit factor is 1 for every item, so the pieces are read from the name as the buyers
        type it."""
        from ..models.core.families import read_pack
        for name, product, pieces in (
            ('لبن جهينة لتر', 'لبن جهينه لتر', 1),
            ('لبن جهينة لتر × 6', 'لبن جهينه لتر', 6),
            ('لبن جهينة 1 لتر*6', 'لبن جهينه لتر', 6),
            ('لبن جهينة 6x1 لتر', 'لبن جهينه لتر', 6),
            ('بيمبو بسكويت 7 جم كرتونة 7×16', 'بيمبو بسكويت 7 جم', 112),
            ('شيبسي ملح (24+2)×12', 'شيبسي ملح', 312),
            ('عصير مانجو 235 مل 24*12', 'عصير مانجو 235 مل', 288),
            ('عصير ٦ × ٢٠٠ مل', 'عصير 200 مل', 6),
            ('صابون لوكس 120 جم دستة', 'صابون لوكس 120 جم', 12),
            ('بيبسي كانز 330مل كرتونه 24', 'بيبسي كانز 330 مل', 24),
            ('مناديل فاين كرتونة', 'مناديل فاين', None),
            ('كبدة بلدي وزن', 'كبده بلدي', 1),
            ('شاي box 12', 'شاي', 12),
            ('عصير كرتونة 0', 'عصير', None),
            ('رول اكياس قمامة 60*70سم', 'رول اكياس قمامه 60·70 سم', 1),
            ('رول قمامه 70*90', 'رول قمامه 70 90', 1),
            ('عصير كرتونة 6221001234561', 'عصير', None),
        ):
            got = read_pack(name)
            self.assertEqual((got[0], got[1]), (product, pieces), name)

    def test_no_family_of_packs_none_holds_another_nor_of_weighed_items(self):
        """Diapers of 24×4 and 58×3 are two packs, neither a piece of the other; potatoes by weight
        and their tray are weighed, never opened from a carton."""
        from ..models.core.families import sold_loose
        self.assertTrue(sold_loose('بطاطس وزن'))
        self.assertFalse(sold_loose('لبن جهينة لتر'))
        # Weighed by its name glued to the next word, by its department or by True5's unit.
        self.assertTrue(sold_loose('لانشون سلامي بقري وزن/المراعي'))
        self.assertTrue(sold_loose('جبنة رومي', 'بقالة وزن'))
        self.assertTrue(sold_loose('جبنة رومي', None, 'كيلو'))
        self.assertFalse(sold_loose('جبنة رومي 250 جم', 'ألبان', 'قطعة'))

        class Cursor:
            rows = [(1, 'حفاضة مقاس 5 24*4', 1, '11', 1, 'منظفات', 'قطعة'),
                    (2, 'حفاضة مقاس 5 58*3', 1, '12', 1, 'منظفات', 'قطعة'),
                    (3, 'بطاطس وزن', 1, '13', 1, 'خضروات', 'قطعة'), (4, 'بطاطس طبق', 1, '14', 1, 'خضروات', 'قطعة'),
                    (5, 'لبن جهينة لتر', 1, '15', 1, 'ألبان', 'قطعة'),
                    (6, 'لبن جهينة لتر × 6', 1, '16', 1, 'ألبان', 'قطعة'),
                    (7, 'جبنة رومي', 2, '17', 1, 'بقالة وزن', 'قطعة'), (8, 'جبنة رومي علبة', 2, '18', 1, 'بقالة وزن', 'قطعة'),
                    (9, 'كبدة بلدي', 3, '19', 1, 'لحوم', 'وزن'), (10, 'كبدة بلدي طبق', 3, '20', 1, 'لحوم', 'قطعة')]

            def execute(self, *args):
                pass

            def fetchall(self):
                return self.rows

        from ..models.core.families import build_families
        grouped = [sorted(m['item_id'] for m in members) for members in build_families(Cursor()).values()]
        self.assertEqual(grouped, [[5, 6]])

    def test_the_milk_and_its_carton_of_six_are_one_family(self):
        from odoo.addons.retail_smart_sales.models.core.families import build_families
        with self.env['retail.smart.sales']._cursor() as cur:
            families = build_families(cur)
        milk = next(members for members in families.values() if {m['item_id'] for m in members} == {830, 831})
        by_id = {m['item_id']: m for m in milk}
        self.assertEqual((by_id[831]['is_pack'], by_id[831]['factor'], by_id[831]['match']), (True, 6, 'name'))
        self.assertEqual((by_id[830]['is_pack'], by_id[830]['factor']), (False, 1))
        tissues = next(members for members in families.values() if {m['item_id'] for m in members} == {832, 833})
        self.assertEqual({m['item_id']: m['factor'] for m in tissues}, {832: 1, 833: 0})

    def test_a_carton_with_its_pieces_in_its_store_is_not_stagnant(self):
        """A carton held with its pieces in one store is one stock with them, in pieces, sold when they
        sold: not stagnant there, on the card and in what the card opens; in a store holding the
        carton alone, it still is."""
        from ..models.core.sections import _drill
        page = self.env['retail.smart.sales'].get_page('stagnant', {'period': 'month'})
        self.assertNotIn('sold_by_piece', [k['key'] for k in page['kpis']])
        carton = 'بسكويت شوكولاتة كرتونة'
        for sto, listed in ((2, False), (3, True)):
            rows = self.drill(_drill('stock_items', filter='stagnant', bucket='30', snap=LAST.isoformat(),
                                     stores=[sto]))['rows']
            self.assertEqual(carton in [r['item'] for r in rows], listed, sto)
        thirty = self.kpi(page, 'thirty')
        self.assertAlmostEqual(sum(r['value'] for r in self.drill(thirty['drill'])['rows']), thirty['value'], places=2)

    def test_pieces_below_zero_and_their_cartons_are_one_stock(self):
        """The owner's own case: the juice piece
        at -12 and its 5 cartons of 6 in store 2 are 18 pieces once the family is approved -- not
        below zero, not a stagnant carton, worth what the 18 pieces cost -- on every card and in the
        lists they open."""
        from ..models.core.sections import _drill
        piece, carton = 'عصير برتقال طبيعي قطعة', 'عصير برتقال طبيعي كرتونة'
        self.Families._retail_sync_families()
        # Waiting, they are two items: the piece below zero and the carton stagnant.
        below = self.drill(self.kpi(self.page('negatives'), 'items')['drill'])
        self.assertIn(piece, [r['item'] for r in below['rows']])
        self.assertTrue(self._juice_listed())
        self._juice().action_approve()
        negatives, stock = self.page('negatives'), self.page('stock')
        items = self.kpi(negatives, 'items')
        below = self.drill(items['drill'])
        self.assertNotIn(piece, [r['item'] for r in below['rows']])
        self.assertEqual(items['value'], below['total'])
        self.assertEqual(self.kpi(stock, 'negative')['value'], below['total'])
        self.assertFalse(self._juice_listed())
        # One row, in pieces, at a piece's cost in the carton (30 / 6): 18 × 5.
        [juice] = self.drill(_drill('stock_items', filter='in_stock', stores=[2], item_ids=[811]))['rows']
        self.assertEqual((juice['item'], juice['balance'], juice['value']), (piece, 18.0, 90.0))
        # It says what it adds up, and opens each as True5 holds it.
        self.assertIn(carton, juice['titles']['balance'])
        members = self.drill(juice['drills']['balance'])['rows']
        self.assertEqual(sorted((r['item'], r['balance']) for r in members), sorted([(piece, -12.0), (carton, 5.0)]))
        # The stock card is the rows it opens, the juice at its 90.
        value = self.kpi(stock, 'value')
        opened = self.drill(value['drill'])
        self.assertAlmostEqual(sum(r['value'] for r in opened['rows']), value['value'], places=2)
        self.assertIn(90.0, [r['value'] for r in opened['rows'] if r['item'] == piece])

    def test_item_drill_shows_family(self):
        """Drilling into an item with a family shows the family section."""
        from ..models.core.sections import _drill
        ss = self.env['retail.smart.sales']
        drill_params = _drill('item', item_id=800, start=D_OCT, end=LAST)
        result = ss.drill(drill_params['kind'], drill_params['params'])
        self.assertIn('family', result)
        family = result['family']
        self.assertIsNotNone(family, "Item 800 should have a family section")
        ids_in_family = {r.get('drill', {}).get('params', {}).get('item_id') for r in family['rows']
                         if r.get('drill')}
        self.assertIn(800, ids_in_family)
        self.assertIn(801, ids_in_family)

    def test_no_family_without_item_code(self):
        """When item_code table doesn't exist, families are empty."""
        ss = self.env['retail.smart.sales']
        has = type(ss)._mirror_has
        # The mirror's cursor is read-only, so the table is hidden rather than renamed.
        hidden = staticmethod(lambda cur, table: table != 'item_code' and has(cur, table))
        with patch.object(type(ss), '_mirror_has', hidden):
            with ss._cursor() as cur:
                self.assertEqual(ss._item_families(cur), {})

    # ------------------------------------------------------------------ the decision on a name family
    # A name family counts only once the administrator approved it; a barcode family at once.

    @property
    def Families(self):
        return self.env['retail.sales.family']

    def _family_of(self, item_id):
        ss = self.env['retail.smart.sales']
        with ss._cursor() as cur:
            return ss._family_of(cur, item_id)

    def _juice(self):
        return self.Families.search([('key', '=', '810,811')])

    def _listed(self, carton):
        """Whether `carton` reads stagnant in store 2, where its pieces sold yesterday."""
        from ..models.core.sections import _drill
        rows = self.drill(_drill('stock_items', filter='stagnant', bucket='30', snap=LAST.isoformat(),
                                 stores=[2]))['rows']
        return carton in [r['item'] for r in rows]

    def _biscuit_listed(self):
        return self._listed('بسكويت شوكولاتة كرتونة')

    def _juice_listed(self):
        return self._listed('عصير برتقال طبيعي كرتونة')

    def test_refresh_lists_every_family(self):
        """The refresh puts every family on the list: a name family
        waiting, with its members and their sales, a barcode family approved by nobody."""
        counts = self.Families._retail_sync_families()
        self.assertEqual(counts['new'], 5)
        juice = self._juice()
        self.assertEqual(juice.state, 'pending')
        self.assertEqual(juice.dept, 'طعام')
        piece, carton = juice.member_ids.sorted("factor")
        self.assertEqual((carton.item_id, carton.is_pack, carton.factor, carton.code), (811, True, 6, '81002'))
        self.assertEqual((piece.item_id, piece.is_pack, piece.sales), (810, False, 20.0))
        self.assertEqual(juice.pack_pieces, 6)
        biscuit = self.Families.search([('key', '=', '800,801')])
        self.assertEqual((biscuit.state, biscuit.match, biscuit.decided_by.id), ('approved', 'barcode', False))
        tissues = self.Families.search([('key', '=', '832,833')])
        self.assertTrue(tissues.uncounted)
        # Waiting first, then the most sold.
        self.assertEqual(self.Families.search([])[0].state, 'pending')
        # Found again on the next refresh, not added twice.
        self.assertEqual(self.Families._retail_sync_families(),
                         {'new': 0, 'refreshed': 5, 'gone': 0, 'approved': 0})

    def test_waiting_family_does_not_count(self):
        """Waiting, the carton stays stagnant: only the barcode carton is one stock with its pieces."""
        self.Families._retail_sync_families()
        self.assertFalse(self._biscuit_listed())
        self.assertTrue(self._juice_listed())
        fid, members = self._family_of(811)
        self.assertIsNone(fid)

    def test_approved_family_counts(self):
        """Approved, the carton is sold by the piece on the page and in what it opens, and the
        decision says who took it."""
        self.Families._retail_sync_families()
        self.assertTrue(self._juice_listed())
        self._juice().action_approve()
        self.assertEqual(self._juice().decided_by, self.env.user)
        self.assertFalse(self._juice_listed())
        self.assertFalse(self._biscuit_listed())
        fid, members = self._family_of(811)
        self.assertEqual({m['item_id'] for m in members}, {810, 811})

    def test_rejected_family_never_counts(self):
        self.Families._retail_sync_families()
        juice = self._juice()
        juice.action_approve()
        juice.action_reject()
        self.assertFalse(self._biscuit_listed())
        self.assertTrue(self._juice_listed())
        self.Families._retail_sync_families()
        self.assertEqual(self._juice().state, 'rejected')
        self.assertTrue(self._juice_listed())

    def test_barcode_family_counts_at_once(self):
        """Before any refresh, nothing is on the list and the barcode carton is left out all the same;
        listed, it comes approved and still counts."""
        self.assertFalse(self.Families.search([]))
        self.assertFalse(self._biscuit_listed())
        self.Families._retail_sync_families()
        self.assertFalse(self._biscuit_listed())
        self.Families.search([('key', '=', '800,801')]).action_reject()
        self.assertTrue(self._biscuit_listed())

    def test_the_administrator_corrects_a_family(self):
        """The pieces changed and an item added by hand: the family is his from then on, a refresh
        keeps it, and approved it counts as he left it."""
        self.Families._retail_sync_families()
        tissues = self.Families.search([('key', '=', '832,833')])
        with self.assertRaises(UserError):
            tissues.action_approve()                    # the carton's pieces are not counted yet
        tissues.member_ids.filtered(lambda m: m.item_id == 833).factor = 24
        self.assertTrue(tissues.by_hand)
        self.assertFalse(tissues.uncounted)
        self.assertEqual(tissues.member_ids.filtered(lambda m: m.item_id == 833).how, 'hand')
        tissues.add_item = '83001'
        tissues.action_add_item()
        self.assertIn(830, tissues.member_ids.mapped('item_id'))
        tissues.write({'member_ids': [(2, tissues.member_ids.filtered(lambda m: m.item_id == 830).id)]})
        self.Families._retail_sync_families()
        self.assertEqual(sorted(tissues.member_ids.mapped('item_id')), [832, 833])
        self.assertEqual(tissues.member_ids.filtered(lambda m: m.item_id == 833).factor, 24)
        tissues.action_approve()
        fid, members = self._family_of(833)
        self.assertEqual({m['item_id']: m['is_pack'] for m in members}, {832: False, 833: True})

    def test_an_approved_family_no_longer_found_stops_counting(self):
        """Approved by the old rule and no longer worked out: it hides no carton any more, unless the
        administrator made it by hand."""
        self.Families._retail_sync_families()
        self._juice().action_approve()
        self.assertFalse(self._juice_listed())
        self._juice().with_context(gss_refreshing=True).write({'still_found': False})
        self.assertTrue(self._juice_listed())
        self._juice().with_context(gss_refreshing=True).write({'by_hand': True})
        self.assertFalse(self._juice_listed())

    def test_an_item_is_in_one_approved_family(self):
        self.Families._retail_sync_families()
        juice = self._juice()
        juice.add_item = '6221001234561'                # the biscuit piece, in its approved barcode family
        juice.action_add_item()
        with self.assertRaises(UserError):
            juice.action_approve()

    def test_a_family_no_longer_found_is_dropped_unless_decided(self):
        self.Families._retail_sync_families()
        self._juice().action_reject()
        milk = self.Families.search([('key', '=', '830,831')])
        with patch.object(type(self.env['retail.smart.sales']), '_all_item_families', lambda self, cur: {}):
            counts = self.Families._retail_sync_families()
        self.assertEqual(counts['gone'], 5)
        self.assertFalse(milk.exists())
        self.assertFalse(self._juice().still_found)

    def test_a_name_family_the_price_confirms_is_approved_at_once(self):
        """a name family is a 100% match when every pack says its pieces and today's
        price agrees. The pasta's bag of 20 costs 5% less a piece: approved by OdooBot, saying why. The
        juice's carton costs 30% more a piece, the milk has no price, the tissues' carton is not counted:
        each waits."""
        counts = self.Families._retail_sync_families()
        pasta = self.Families.search([('key', '=', '840,841')])
        self.assertEqual((pasta.match, pasta.state, pasta.decided_by),
                         ('name', 'approved', self.env.ref('base.user_root')))
        self.assertIn('15%', pasta.message_ids[0].body)
        self.assertEqual(counts['approved'], 1)
        self.assertEqual([self.Families.search([('key', '=', key)]).state for key in ('810,811', '830,831', '832,833')],
                         ['pending'] * 3)
        fid, members = self._family_of(841)
        self.assertEqual({m['item_id']: m['is_pack'] for m in members}, {840: False, 841: True})
        # Rejected, it stays so; one changed by hand is the administrator's to approve.
        pasta.action_reject()
        self.Families._retail_sync_families()
        self.assertEqual(pasta.state, 'rejected')
        pasta.action_reset()
        pasta.member_ids.filtered(lambda m: m.item_id == 841).factor = 20
        self.Families._retail_sync_families()
        self.assertEqual(pasta.state, 'pending')

    def test_stamps_are_the_buttons(self):
        self.Families._retail_sync_families()
        with self.assertRaises(UserError):
            self._juice().write({'decided_by': self.env.uid})

    # ------------------------------------------------------------------ the family opened

    def test_each_item_shows_its_price_today_and_a_piece_s(self):
        """Every member's price today, a piece's price in it and how that compares with the piece; a
        branch at another price under it; the cards count the carton dearer than its pieces."""
        self.Families._retail_sync_families()
        juice = self._juice()
        piece, carton = juice.member_ids.sorted("factor")
        self.assertEqual((piece.price, piece.piece_price, piece.vs_piece), (10.0, 10.0, 0.0))
        self.assertEqual((carton.price, carton.piece_price), (78.0, 13.0))
        self.assertAlmostEqual(carton.vs_piece, 30.0)
        self.assertIn('64.00', carton.branch_prices)
        self.assertIn('64.00', carton.price_shown)
        self.assertIn('o_gss_vs_dear', carton.vs_shown)
        self.assertIn('o_gss_share', piece.share_shown)
        self.assertIn('o_gss_tone_warn', juice.summary)
        # An item with no price says so, and the family still opens without the mirror.
        tissues = self.Families.search([('key', '=', '832,833')])
        self.assertFalse(tissues.member_ids[0].price)
        self.env.invalidate_all()
        with patch.object(type(self.env['retail.smart.sales']), '_dsn', lambda self: False):
            self.assertFalse(juice.member_ids.filtered(lambda m: m.item_id == 811).price)
            self.assertIn('o_gss_review_kpi', juice.summary)

    def test_a_weighed_family_shows_the_kilo_and_no_pieces(self):
        """The pack is drawn in the reader's language, never stored in another; an item sold by
        weight is the kilo, holds no pieces and is never «to count»."""
        self.assertFalse(self.Families._fields['packs'].store)
        self.Families._retail_sync_families()
        tissues = self.Families.search([('key', '=', '832,833')])
        self.assertTrue(tissues.uncounted)
        tissues.with_context(gss_refreshing=True).dept = 'بقالة وزن'
        self.assertTrue(all(tissues.member_ids.mapped('weighed')))
        self.assertEqual((tissues.pack_pieces, tissues.uncounted), (0, False))
        self.assertIn('Kilo', tissues.packs)
        self.assertNotIn('Piece', tissues.packs)
