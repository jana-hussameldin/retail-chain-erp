"""Zaki, the advisor (advice/engine.py, and the rules beside each page in features/), against the
made-up chain of tests/common.py: every note reads the figure its page shows under the same name, says
what it counts and in what, opens rows that add up to it, and leaves out a comparison its page left out.

    prices pasta (920, 25 a day) sold at 20 in both branches on 2 October: an offer; tea (921, 30)
              at 26 twice by the account 27 at Giza and at 20 four times by Sara (65) at Zayed on 1
              October: two cashiers' own discounts, beside Maryam's two Reva at 84 (tests/common.py)
    ours Kheir El Reef's beans (800) sold at Zayed on 2 September and 2 October and twice at
              Giza on 25 September, and none is left in either: one product out in two branches
    receipts 150 of Pepsico's 1,400 went back to it from Zayed in October
"""
from datetime import date
from unittest.mock import patch

import psycopg2

from odoo.tests import TransactionCase, tagged

from odoo.addons.retail_smart_sales.models.advice import engine as advice_engine
from odoo.addons.retail_smart_sales.models.features import (control as control_page, outlook as outlook_page,
                                                                owner as owner_page)

from . import test_sales_pages
from .common import D_OCT, LAST
from .test_core import sell
from .test_sales_pages import D_OCT1, D_OCT2, D_SEP2, G3Case

D_SEP25 = date(2026, 9, 25)


class G5Case(G3Case):

    def notes(self, page, **filters):
        """The advisor's notes on a page: its box, or the advisor page's and the summary's own list."""
        found = self.page(page, **filters)
        key = 'top' if page == 'owner' else 'advice'
        return next((s['items'] for s in found['sections'] if s['key'] == key), [])

    @staticmethod
    def note(notes, *words):
        return next(n for n in notes if all(w in n['text'] for w in words))


@tagged('post_install', '-at_install')
class TestG5Advice(G5Case):

    @classmethod
    def _more(cls, cur):
        cur.execute("INSERT INTO cashier VALUES (65, 'سارة محمود')")
        cur.execute("INSERT INTO item (item_id, name, sector_id, dept_id) VALUES "
                    "(800, 'خير الريف فول', 2, 31), (920, 'مكرونة', 2, 31), (921, 'شاي', 2, 31)")
        cur.execute("INSERT INTO item_price (cip_id, item_id, unit_id, price, price_date, sto_id) VALUES "
                    "(20, 920, 1, 25, '2026-08-01', 0), (21, 921, 1, 30, '2026-08-01', 0)")
        for sth, day, sto, item, qty, price, cost, cashier in [
                (1001, D_OCT2, 2, 920, 1, 20, 15, 63), (1002, D_OCT2, 3, 920, 1, 20, 15, 27),
                (1003, D_OCT1, 3, 921, 2, 26, 20, 27), (1004, D_OCT1, 2, 921, 4, 20, 15, 65),
                (1010, D_SEP2, 2, 800, 1, 50, 30, 63), (1011, D_SEP25, 3, 800, 2, 50, 30, 63),
                (1012, D_OCT2, 2, 800, 1, 50, 30, 63)]:
            sell(cur, cls.sink, sth, day, sto, item, qty, price, cost, cashier=cashier)
        for sto, item, balance, cost, last_sale in [
                (2, 800, 0, 30, D_OCT2), (3, 800, 0, 30, D_SEP25), (2, 920, 100, 15, D_OCT2),
                (3, 920, 100, 15, D_OCT2), (2, 921, 100, 15, D_OCT1), (3, 921, 100, 20, D_OCT1)]:
            cur.execute("INSERT INTO stock_item (sto_id, item_id, balance, avg_cost, last_sale_at) "
                        "VALUES (%s, %s, %s, %s, %s)", (sto, item, balance, cost, last_sale))
        cur.execute("INSERT INTO stock_doc (month, sth_id, doc_type, status, sto_id, supp_id, doc_no, doc_at, doc_day, "
                    "entered_at, net_value) VALUES ('26_10', 60, 6, 1, 2, 40, 'P60', %s, %s, %s, 150)",
                    (D_OCT, D_OCT, D_OCT))

    # ------------------------------------------------------------------ R17, R28, R43: discounts

    def test_only_the_cashiers_own_discounts_are_put_on_a_cashier_with_their_share(self):
        page = self.page('discounts')
        cashier = self.kpi(page, 'cashier')
        # 42 by Maryam, 40 by Sara, 8 by the account 27; the pasta's 10 is an offer, nobody's.
        self.assertEqual((self.kpi(page, 'lost')['value'], cashier['value']), (100.0, 90.0))
        note = self.note(self.section(page, 'advice')['items'], 'مريم حسن')
        self.assertIn('90', note['text'])
        self.assertIn('EGP', note['text'])
        self.assertIn('the largest share', note['text'])
        self.assertIn('46.7%', note['text'])
        self.assertNotIn('most of it', note['text'])
        self.assertEqual(note['drill'], cashier['drill'])
        self.assertAlmostEqual(sum(r['value'] for r in self.drill(note['drill'])['rows']), 90.0, places=2)

    def test_a_day_of_offers_only_names_nobody(self):
        page = self.page('discounts', period='custom', date_from=D_OCT2.isoformat(), date_to=D_OCT2.isoformat())
        [note] = self.section(page, 'advice')['items']
        self.assertEqual(note['tone'], 'info')
        self.assertNotIn('مريم', note['text'])
        self.assertIn('offers', note['text'])
        self.assertEqual(note['drill'], self.kpi(page, 'offers')['drill'])

    # ------------------------------------------------------------------ R16, R37, R42, R43: running out

    def test_ours_out_counts_products_once_and_branches_as_item_by_branch(self):
        page = self.page('own')
        note = self.note(self.section(page, 'advice')['items'], 'of our products are out')
        # The beans, out at Zayed and at Giza: one product, two places.
        self.assertTrue(note['text'].startswith('1 of our products'), note['text'])
        self.assertIn('2 item × branch', note['text'])
        self.assertIn('EGP', note['text'])
        self.assertIsNone(note['drill'])
        everything = self.notes('advisor')
        self.assertEqual(self.note(everything, 'of our products are out')['page'], 'own')

    def test_reorder_says_what_it_counts(self):
        page = self.page('reorder')
        out, soon = self.kpi(page, 'out')['value'], self.kpi(page, 'soon')['value']
        self.assertEqual((out, soon), (2, 1))
        [note] = self.section(page, 'advice')['items']
        self.assertTrue(note['text'].startswith('2 item × branch'), note['text'])
        self.assertIn('and 1 more', note['text'])

    # ------------------------------------------------------------------ R18, R27, R63: growth

    def test_growth_notes_say_the_days_compared_and_the_same_branches(self):
        # The days compared are named. 1 to 3 October against the same days of September.
        sector = self.row(self.section(self.page('departments'), 'sectors')['rows'], name='غذائي')
        note = self.note(self.notes('departments'), 'غذائي')
        self.assertIn('vs the same days last month, same branches', note['text'])
        self.assertIn(f"{sector['growth']:,.1f}%", note['text'])
        brand = self.note(self.notes('own'), 'Kheir El Reef sold')
        self.assertIn('vs the same days last month, same branches', brand['text'])
        forecast = self.note(self.notes('forecast'), 'At this pace')
        self.assertIn('a day on last month over the same branches', forecast['text'])
        for note in self.notes('advisor'):
            self.assertNotIn('on last month.', note['text'])
            self.assertNotIn('the days compared', note['text'])

    def test_the_sales_note_is_worth_what_the_same_branches_gained(self):
        notes = self.notes('owner')
        note = self.note(notes, 'Sales are')
        # Zayed 428 against 150 and Giza 177 against 50: +405 for the same branches. The chain's +435
        # counts the 30 of the new store 9 the note tells the owner to look past.
        self.assertAlmostEqual(note['impact'], 405.0, delta=0.5)
        self.assertIn('vs the same days last month', note['text'])

    # ------------------------------------------------------------------ R43, U31: the cost note

    def test_the_cost_note_only_when_a_pack_s_cost_was_found(self):
        # October has no wrong cost: Reva's 90 over its 84 is a sale below cost, in the margin.
        # Nothing to divide.
        self.assertEqual([n for n in self.notes('advisor') if n['area'] == 'Profit' and 'pack' in n['text']], [])
        september = self.note(self.notes('advisor', period='last_month'), "pack's cost divided")
        self.assertEqual((september['drill'], september['page']), (None, 'odd'))
        self.assertIn('EGP', september['text'])

    # ------------------------------------------------------------------ R5, R57, U28, U30: the rest

    def test_a_supplier_s_returns_open_its_returns(self):
        pepsico = self.row(self.section(self.page('suppliers'), 'suppliers')['rows'], name='بيبسيكو')
        note = self.note(self.notes('suppliers'), 'went back to')
        self.assertEqual(note['drill'], pepsico['drills']['returns'])
        self.assertAlmostEqual(sum(r['net'] for r in self.drill(note['drill'])['rows']), 150.0)

    def test_a_backup_that_was_not_written_is_said_on_the_match(self):
        # The match page's own card: the newest True5 backup failed, so every screen reads the run
        # before it, and Zaki says so first.
        data = {'kpis': [{'key': 'status', 'tone': 'bad', 'value': 'disk full'}], 'sections': []}
        notes = self.env['retail.smart.sales']._advise_match(data)
        self.assertEqual([(n['tone'], n['page']) for n in notes], [('bad', 'match')])
        self.assertIn('disk full', notes[0]['text'])
        data['kpis'][0].update(tone=None, value='ok')
        self.assertEqual(self.env['retail.smart.sales']._advise_match(data), [])

    def test_money_says_it_is_money(self):
        for page, words in (('stagnant', 'has not sold for 90 days'),
                            ('reorder', 'EGP a day'), ('own', 'of our stock has not sold')):
            with self.subTest(page=page):
                self.assertIn(' EGP', self.note(self.notes(page), words)['text'])
        # A balance below zero is items to settle, never money.
        note = self.note(self.notes('negatives'), 'below zero')
        self.assertNotIn(' EGP', note['text'])
        self.assertEqual(note['impact'], 0.0)
        self.assertEqual(self.drill(note['drill'])['total'], 1)

    def test_ours_under_the_price_is_a_cashier_s_own_discount_not_one_cashier(self):
        note = self.note(self.notes('own'), 'under the price of the day')
        self.assertIn("as a cashier's own discount", note['text'])
        self.assertNotIn('one cashier', note['text'])
        # Maryam's two Reva at 84, 42 given up, and no other of ours: every product's lines,
        # not the first row's.
        found = self.drill(note['drill'])
        self.assertEqual(found['total'], 1)
        self.assertAlmostEqual(sum(r['value'] for r in found['rows']), note['impact'], places=2)

    def test_our_margin_is_read_beside_the_chain_s_and_opens_ours(self):
        page = self.page('own')
        note = self.note(self.section(page, 'advice')['items'], "recorded margin")
        # October's costs can all be right: ours is graded against the chain's.
        self.assertIn(note['tone'], ('good', 'warn'))
        # While many of the chain's costs cannot be right, it is read beside it, not graded.
        doubtful = {**page, 'facts': {**page['facts'], 'chain_bad': 5.0}}
        self.assertEqual(self.note(self.env['retail.smart.sales']._advise_own(doubtful), 'recorded margin')['tone'],
                         'info')
        self.assertEqual(note['drill']['kind'], 'margin_items')
        self.assertEqual(note['drill']['params']['item_ids'], self.kpi(page, 'own')['drill']['params']['item_ids'])
        self.assertEqual({r['item'] for r in self.drill(note['drill'])['rows']},
                         {'ريفا بطاطس درجة تانيه', 'خير الريف فول'})
        data = {**page, 'facts': {**page['facts'], 'chain_bad': 0.5}}
        graded = self.note(self.env['retail.smart.sales']._advise_own(data), 'recorded margin')
        self.assertIn(graded['tone'], ('good', 'warn'))

    def test_the_advisor_box_is_zaki(self):
        self.assertEqual(self.section(self.page('own'), 'advice')['title'], 'Zaki, the smart advisor')

    # ------------------------------------------------------------------ R48, U11, U29: the kept list

    def test_a_page_out_of_time_loses_its_own_notes_only(self):
        self.env.registry.clear_cache()

        def out_of_time(self, cur, p, stores, names):
            cur.execute("SET LOCAL statement_timeout = 1")
            cur.execute("SELECT pg_sleep(1)")

        with patch.object(type(self.env['retail.smart.sales']), '_page_discounts', out_of_time):
            areas = {n['area'] for n in self.notes('advisor')}
        self.assertNotIn('Prices', areas)
        self.assertIn('Suppliers', areas)
        # Not kept: the next request reads the discounts again.
        self.assertIn('Prices', {n['area'] for n in self.notes('advisor')})

    def test_a_renamed_brand_is_renamed_in_the_kept_list(self):
        self.env.registry.clear_cache()
        self.note(self.notes('advisor'), 'Kheir El Reef sold')
        self.env.ref('retail_smart_sales.brand_kheir_el_reef').name = 'خير'
        texts = [n['text'] for n in self.notes('advisor')]
        self.assertTrue(any(t.startswith('خير sold') for t in texts))
        self.assertFalse(any('Kheir El Reef' in t for t in texts))

    def test_a_list_worked_out_while_the_agent_writes_is_not_kept(self):
        self.env.registry.clear_cache()
        cnx = psycopg2.connect(self.dsn)
        cnx.autocommit = True
        cur = cnx.cursor()
        cur.execute("INSERT INTO sync_run (status) VALUES ('running') RETURNING run_id")
        run = cur.fetchone()[0]
        try:
            self.note(self.notes('advisor'), 'went back to')
            # The agent writes on: the return is now 10 of 1,400, under SUPPLIER_RETURNS.
            cur.execute("UPDATE stock_doc SET net_value = 10 WHERE month = '26_10' AND sth_id = 60")
            self.assertFalse([n for n in self.notes('advisor') if 'went back to' in n['text']])
        finally:
            cur.execute("UPDATE stock_doc SET net_value = 150 WHERE month = '26_10' AND sth_id = 60")
            cur.execute("DELETE FROM sync_run WHERE run_id = %s", (run,))
            cnx.close()

    # ------------------------------------------------------------------ U32: one threshold, one meaning

    def test_each_threshold_is_defined_once_for_one_meaning(self):
        # The forecast's rule sits beside its page and reads the page's own threshold.
        self.assertTrue(hasattr(outlook_page, 'WARN_MONTH'))
        self.assertFalse(hasattr(advice_engine, 'WARN_MONTH'))
        self.assertFalse(hasattr(outlook_page, 'WARN_FORECAST'))
        self.assertFalse(hasattr(advice_engine, 'WARN_FORECAST'))
        # The chain's returns have a threshold of their own, apart from an account's.
        self.assertFalse(hasattr(owner_page, 'RETURNS_ALERT'))
        self.assertTrue(hasattr(control_page, 'RETURNS_ALERT'))
        self.assertTrue(hasattr(owner_page, 'RETURNS_HIGH'))


@tagged('post_install', '-at_install')
class TestG5Spread(G5Case):

    def spread(self, **row):
        data = {'kpis': [], 'sections': [{'key': 'spread', 'rows': [
            {'name': 'سكر', 'worst': 'الجيزة', 'worst_index': 0.0, 'missing': 0, 'net': 100.0, 'drill': None,
             **row}]}]}
        [note] = self.env['retail.smart.sales']._advise_spread(data)
        return note['text']

    def test_the_branches_not_selling_an_item_are_counted_as_they_are(self):
        # U27: never "not sold at all in 0 branches", nor the same branch named and counted again.
        self.assertEqual(self.spread(worst_index=0.3), 'سكر sells at 0.3× its share in الجيزة: a shelf, a price '
                                                       'or a stock question.')
        self.assertEqual(self.spread(missing=1), 'سكر does not sell at all in الجيزة: a shelf, a price or a stock '
                                                 'question.')
        self.assertEqual(self.spread(missing=3), 'سكر does not sell at all in 3 branches, الجيزة among them: a '
                                                 'shelf, a price or a stock question.')
        # Through the page: sugar sold at Zayed and the new store, none at Giza.
        note = self.note(self.notes('spread'), 'سكر')
        self.assertIn('does not sell at all in الجيزة', note['text'])


@tagged('post_install', '-at_install')
class TestG5ChainReturns(TransactionCase):
    """Zaki's note on the chain's returns, on the owner page: from 2% of what was sold, no longer 5%
. An account's own returns keep the returns page's 5%. The
    rule reads the owner's cards alone, so no mirror is needed."""

    def returns_notes(self, share):
        def card(key, value=None):
            return {'key': key, 'value': value, 'delta': None, 'drill': {'kind': 'branches', 'params': {}}}
        data = {'kpis': [card('net', 1000.0), card('lfl'), card('invoices'), card('ticket'), card('returns', share)],
                'sections': [], 'partial': True}
        return [n for n in self.env['retail.smart.sales']._advise_owner(data) if 'Returns are' in n['text']]

    def test_the_chain_s_returns_from_two_percent_are_a_note(self):
        self.assertEqual((owner_page.RETURNS_HIGH, control_page.RETURNS_ALERT), (2.0, 5.0))
        # 2.5%, under the old 5%, now raises it; it opens the returns card's own drill.
        [note] = self.returns_notes(2.5)
        self.assertIn('2.5%', note['text'])
        self.assertEqual((note['tone'], note['drill']['kind']), ('warn', 'branches'))
        self.assertEqual(len(self.returns_notes(2.0)), 1)
        self.assertFalse(self.returns_notes(1.9))
        self.assertFalse(self.returns_notes(None))


@tagged('post_install', '-at_install')
class TestG5OwnPrices(G5Case):
    """Reva crisps (803, 20 a bag) sold five at 15 by the account 27 at Giza on 2 October: a
    second product of ours under its price by one cashier, beside Maryam's two Reva at 84 at
    Zayed (tests/common.py)."""

    @classmethod
    def _more(cls, cur):
        cur.execute("INSERT INTO item (item_id, name, sector_id, dept_id) VALUES (803, 'ريفا شيبسي', 1, 30)")
        cur.execute("INSERT INTO item_price (cip_id, item_id, unit_id, price, price_date, sto_id) VALUES "
                    "(40, 803, 1, 20, '2026-08-01', 0)")
        sell(cur, cls.sink, 1020, D_OCT2, 3, 803, 5, 15, 12, cashier=27)

    def test_ours_under_the_price_opens_every_product_s_lines(self):
        # R43: 42 on the Reva and 25 on the crisps; the first row's drill opens 42 of the 67.
        page = self.page('own')
        rows = [r for r in self.section(page, 'prices')['rows'] if r['tone'] == 'warn']
        self.assertEqual(sorted(r['lost'] for r in rows), [25.0, 42.0])
        note = self.note(self.section(page, 'advice')['items'], 'under the price of the day')
        self.assertEqual(note['impact'], 67.0)
        found = self.drill(note['drill'])
        self.assertEqual(found['total'], 2)
        self.assertAlmostEqual(sum(r['value'] for r in found['rows']), 67.0, places=2)
        giza = self.env['retail.sales.store'].search([('sto_id', '=', 3)]).department_id
        note = self.note(self.notes('own', branch_ids=giza.ids), 'under the price of the day')
        self.assertEqual((note['impact'], self.drill(note['drill'])['total']), (25.0, 1))


@tagged('post_install', '-at_install')
class TestG5Today(G5Case):
    """Store 2 sold 200 of sugar and a Reva at 145 on 4 September; 4 October is still open."""

    @classmethod
    def _more(cls, cur):
        test_sales_pages.TestG3Today._more.__func__(cls, cur)

    def test_a_day_not_over_says_so_and_compares_nothing(self):
        # R20, R25, R44: 'today' set against the whole of 4 September would read +220%. The advisor
        # page and the summary run the pages themselves, past get_page, which says it is partial.
        for page in ('owner', 'advisor'):
            with self.subTest(page=page):
                notes = self.notes(page, period='today')
                self.assertFalse([n for n in notes if ' vs the ' in n['text']])
                note = self.note(notes, 'not over')
                self.assertEqual(note['tone'], 'info')
                self.assertEqual(self.drill(note['drill'])['title'].count(LAST.isoformat()), 2)
        self.assertEqual(self.notes('departments', period='today'), [])


@tagged('post_install', '-at_install')
class TestG5OwnShares(G5Case):
    """test_sales_pages.TestG3Own's chain: Reva's share of its True5 category grew."""

    @classmethod
    def _more(cls, cur):
        test_sales_pages.TestG3Own._more.__func__(cls, cur)

    def test_a_category_share_that_moved_is_a_note(self):
        # C9: the page's rows name the category; the advisor read a department and fell over.
        page = self.page('own')
        row = self.section(page, 'shares')['rows'][0]
        note = self.note(self.section(page, 'advice')['items'], row['category'])
        self.assertEqual(note['tone'], 'good')
        self.assertIn('on the same days last month', note['text'])
        self.assertEqual(note['drill'], row['drill'])
        self.assertAlmostEqual(note['impact'], (row['share'] - row['share_prev']) / 100 * row['category_sales'])
        self.assertTrue(self.notes('owner'))


@tagged('post_install', '-at_install')
class TestG5ClosedBranch(G5Case):
    """2 October against 25 September, the same weekday a week before: Zayed 80 more against 50 more,
    and Giza, which sold on 25 September, sold nothing on 2 October (closed, or missing from the
    backup)."""

    @classmethod
    def _more(cls, cur):
        for sth, day, sto, qty in [(1101, D_SEP25, 2, 5), (1102, D_SEP25, 3, 10), (1103, D_OCT2, 2, 8)]:
            sell(cur, cls.sink, sth, day, sto, 500, qty, 10, 8)

    def _same_branches(self, day):
        """The day's net of the stores already selling on 25 September, read off the mirror."""
        cnx = psycopg2.connect(self.dsn)
        cur = cnx.cursor()
        cur.execute("""SELECT coalesce(sum(net_sales), 0) FROM sales_day_store WHERE business_day = %s AND sto_id IN
                       (SELECT sto_id FROM sales_day_store GROUP BY 1 HAVING min(business_day) <= %s)""",
                    (day, D_SEP25))
        net = float(cur.fetchone()[0])
        cnx.close()
        return net

    def test_a_same_branch_that_sold_nothing_still_counts_in_the_sales_note(self):
        day = {'period': 'custom', 'date_from': D_OCT2.isoformat(), 'date_to': D_OCT2.isoformat()}
        now, before = self._same_branches(D_OCT2), self._same_branches(D_SEP25)
        self.assertLess(now, before)
        self.assertAlmostEqual(self.kpi(self.page('owner', **day), 'lfl')['value'],
                               round((now - before) / before * 100, 1), places=1)
        note = self.note(self.notes('owner', **day), 'Sales are')
        # Giza has no row in the branches table: its whole day is still in the same branches' fall.
        self.assertEqual(note['tone'], 'bad')
        self.assertAlmostEqual(note['impact'], before - now, places=2)
