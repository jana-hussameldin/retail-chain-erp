"""Every page of «المبيعات الذكية» against the made-up chain of tests/common.py.

Each figure is checked against the rows its drill opens: a number that cannot be taken apart into
the rows behind it is the bug these screens exist to rule out.
"""
import psycopg2

from odoo.exceptions import AccessError
from odoo.tests import tagged
from odoo.tests.common import new_test_user

from .common import D_OCT, D_SEP, SHORT_BY, SalesMirrorCase
from .test_acceptance import FiguresAddUp


@tagged('post_install', '-at_install')
class TestSmartSales(FiguresAddUp, SalesMirrorCase):

    # ------------------------------------------------------------------ the pages

    def test_only_the_administrator_reads_it(self):
        manager = new_test_user(self.env, login='gss_gm', groups='base.group_user')
        Sales = self.env['retail.smart.sales'].with_user(manager)
        with self.assertRaises(AccessError):
            Sales.get_page('owner', {})
        with self.assertRaises(AccessError):
            Sales.drill('invoice', {'month': '26_10', 'sth_id': 7})
        with self.assertRaises(AccessError):
            Sales.check_invoice({'day': D_OCT.isoformat(), 'doc_no': '7'})

    def test_every_page_and_every_drill_it_offers_opens(self):
        # Not only that it opens: every figure that is a sum, on every row, adds up to what it opens,
        # down to the invoice (test_acceptance has the chain with receipts of several lines).
        self.take_every_figure_apart([{'period': period} for period in ('month', 'last_month', 'today')])

    def test_the_open_day_is_left_out_of_the_month(self):
        page = self.page('owner')
        self.assertEqual(page['period']['end'], D_OCT.isoformat())
        # 120 + 168 - 10 at store 2, 105 at store 3, 30 at store 9; the 1,000 of the open 4th is not in.
        self.assertEqual(self.kpi(page, 'net')['value'], 413.0)

    def test_growth_counts_new_stores_but_like_for_like_does_not(self):
        page = self.page('owner')
        self.assertEqual(self.kpi(page, 'net')['delta'], round((413 - 150) / 150 * 100, 1))
        self.assertEqual(self.kpi(page, 'lfl')['value'], round((383 - 150) / 150 * 100, 1))
        compared = self.drill(self.kpi(page, 'lfl')['drill'])
        self.assertEqual(sum(r['net'] for r in compared['rows']), 383.0)
        self.assertEqual(sum(r['before'] for r in compared['rows']), 150.0)

    def test_every_branch_row_adds_up_to_its_days_and_each_day_to_its_invoices(self):
        page = self.page('owner')
        branches = self.section(page, 'branches')['rows']
        for branch in branches:
            days = self.drill(branch['drill'])
            self.assertAlmostEqual(sum(d['net'] for d in days['rows']), branch['net'], places=2)
            for day in days['rows']:
                # The money, not only the count: a day's net is its sales less its returns (store 2 on
                # 3 October: 120 + 168 - 10), and a list of its sales alone added up to 288.
                net = self.drill(day['drills']['net'])
                self.assertAlmostEqual(sum(r['net'] for r in net['rows']), day['net'], places=2)
                self.assertEqual(len(self.drill(day['drill'])['rows']), day['invoices'])
                returns = self.drill(day['drills']['returns'])
                self.assertAlmostEqual(sum(r['net'] for r in returns['rows']), day['returns'], places=2)
        self.assertAlmostEqual(sum(b['net'] for b in branches), self.kpi(page, 'net')['value'], places=2)
        chain = self.drill(self.kpi(page, 'net')['drill'])
        self.assertAlmostEqual(sum(r['net'] for r in chain['rows']), self.kpi(page, 'net')['value'], places=2)

    def test_an_unlinked_store_is_counted_and_says_so(self):
        names = [b['name'] for b in self.section(self.page('owner'), 'branches')['rows']]
        self.assertIn('زايد', names)
        self.assertTrue(any('مخزن جديد' in n and n != 'مخزن جديد' for n in names))

    def test_an_invoice_opens_its_lines(self):
        branch = self.section(self.page('owner'), 'branches')['rows'][0]
        day = self.drill(branch['drill'])['rows'][0]
        invoice = self.drill(day['drill'])['rows'][0]
        lines = self.drill(invoice['drill'])
        self.assertAlmostEqual(sum(line['net'] for line in lines['rows']), invoice['net'], places=2)
        self.assertIn('مريم حسن', lines['title'])

    def test_a_branch_filter_keeps_to_its_stores(self):
        giza = self.env['retail.sales.store'].search([('sto_id', '=', 3)]).department_id
        page = self.page('owner', branch_ids=[giza.id])
        self.assertEqual([b['name'] for b in self.section(page, 'branches')['rows']], ['الجيزة'])
        self.assertEqual(self.kpi(page, 'net')['value'], 105.0)

    def test_department_cells_add_up_to_the_chain(self):
        page = self.page('departments')
        rows = self.section(page, 'departments')['rows']
        self.assertAlmostEqual(sum(r['total'] for r in rows), self.kpi(self.page('owner'), 'net')['value'], places=0)
        items = self.drill(rows[0]['drill'])
        self.assertAlmostEqual(sum(r['net'] for r in items['rows']), rows[0]['total'], places=0)
        sectors = {r['name']: r['net'] for r in self.section(page, 'sectors')['rows']}
        self.assertEqual(sectors, {'مجمدات': 273.0, 'غذائي': 140.0})

    def test_hours_and_quantities_add_up(self):
        hours = self.section(self.page('hours'), 'hours')['rows']
        self.assertEqual(sum(r['total'] for r in hours), self.kpi(self.page('owner'), 'invoices')['value'])
        noon = next(r for r in hours if r['label'] == '12 م')
        self.assertEqual(len(self.drill(noon['drill'])['rows']), noon['total'])
        tills = self.section(self.page('hours'), 'tills')['rows']
        self.assertEqual([(t['name'], t['invoices']) for t in tills], [('مريم حسن', 4)])
        units = self.section(self.page('departments'), 'units')['rows']
        self.assertEqual(units[0]['total'], 17.0)          # 12 + 2 + 1 + 3 sold, 1 returned
        self.assertAlmostEqual(sum(r['qty'] for r in self.drill(units[0]['drill'])['rows']), 17.0)

    # ------------------------------------------------------------------ our products and prices

    def test_our_brand_is_found_by_its_word_and_compared_with_the_price(self):
        page = self.page('own')
        product = next(p for p in self.section(page, 'products')['rows'] if p['item_id'] == 22773)
        self.assertEqual(product['price_today'], 105.0)          # the newest dated price: not July's, not undated
        self.assertAlmostEqual(product['avg_price'], (168 + 105) / 3, places=2)
        self.assertTrue(product['below'])
        self.assertEqual(self.kpi(page, 'own')['value'], 273.0)
        under = self.section(page, 'prices')['rows'][0]
        self.assertEqual((under['below'], under['lost']), (1, 42.0))     # two at 84 against the day's 105
        points = self.drill(under['drill'])
        self.assertEqual([(r['paid'], r['lines']) for r in points['rows']], [(84.0, 1)])
        lines = self.drill(points['rows'][0]['drill'])
        self.assertAlmostEqual(sum(r['value'] for r in lines['rows']), 42.0, places=2)

    def test_our_products_as_a_maker_sees_them(self):
        page = self.page('own')
        # Reva has no True5 category in the made-up chain, and nothing else on its shelf: no share
        # to compare (owner, D4; test_sales_pages has the shelf with another maker on it).
        self.assertEqual(self.section(page, 'shares')['rows'], [])
        # 273 of the chain's 413 is ours; store 9 sold 30 and none of it was ours.
        branches = {r['name']: r for r in self.section(page, 'branches')['rows']}
        unlinked = next(r for n, r in branches.items() if 'مخزن جديد' in n)
        self.assertEqual((unlinked['net'], unlinked['opportunity']), (0.0, round(273 / 413 * 30)))
        self.assertIsNone(branches['الجيزة']['opportunity'])
        product = next(r for r in self.section(page, 'products')['rows'] if r['item_id'] == 22773)
        self.assertEqual((product['sold_in'], product['missing']), (2, 1))
        # Below zero at store 2 but sold on 3 October, the last whole day: not out (owner, D1), the
        # negatives page's; in stock and never sold at store 3.
        out = self.section(page, 'running_out')['rows']
        self.assertEqual([(r['name'], r['tone']) for r in out], [])
        idle = self.kpi(page, 'idle')
        self.assertEqual(idle['value'], 450.0)
        self.assertAlmostEqual(sum(r['value'] for r in self.drill(idle['drill'])['rows']), 450.0)
        # Ours is Reva's 105 at Giza, costing 90, and the two at 84 at Zayed against a cost of 90:
        # a sale below cost, in the margin. The chain: sugar 120 and 30 at a cost of 96 and 24, less
        # the sugar Zayed took back (10, cost 8), and those Reva.
        self.assertEqual(self.kpi(page, 'margin')['value'], round(3 / 273 * 100, 2))
        self.assertEqual(page['facts']['chain_margin'], round(31 / 413 * 100, 2))

    def test_the_advisor_sits_on_every_page_it_has_rules_for(self):
        own = self.page('own')
        advice = self.section(own, 'advice')
        self.assertIs(own['sections'][0], advice)
        texts = ' '.join(n['text'] for n in advice['items'])
        self.assertIn('450', texts)                      # ours sitting unsold
        for note in advice['items']:
            self.assertNotEqual(note['page'], 'own')     # nothing points back at the page it is on
        everything = self.section(self.page('advisor'), 'advice')['items']
        self.assertIn(advice['items'][0]['text'], [n['text'] for n in everything])
        self.assertTrue(all(n['drill'] or n['page'] for n in everything))
        # The cash and the empty shelves reach the advisor from their own pages.
        loss = self.section(self.page('loss', period='last_month'), 'advice')['items']
        self.assertEqual(loss[0]['tone'], 'bad')

    def test_discounts_are_counted_against_the_price_of_the_day(self):
        page = self.page('discounts')
        # Two Reva at 84 on 3 October, the day its 105 was saved again: each line finds the span
        # of its own day once, not that one and the span that ended on it.
        self.assertEqual(self.kpi(page, 'lost')['value'], 42.0)
        cashier = self.section(page, 'cashiers')['rows'][0]
        self.assertEqual(cashier['name'], 'مريم حسن')
        self.assertEqual(self.drill(cashier['drill'])['total'], 1)
        # Sugar costs 12 today and sold at 10, its price in October: at today's price every sugar
        # line would be a discount.
        sugar = self.drill({'kind': 'item', 'params': {'item_id': 500, 'start': '2026-10-01',
                                                        'end': D_OCT.isoformat()}})
        self.assertEqual({r['price_today'] for r in sugar['rows'] if r['qty']}, {12.0})
        self.assertEqual([r['name'] for r in self.section(page, 'points')['rows']], ['ريفا بطاطس درجة تانيه'])

    # ------------------------------------------------------------------ control

    def test_an_account_returning_where_it_never_sells_is_flagged(self):
        page = self.page('returns', period='last_month')
        account = next(r for r in self.section(page, 'cashiers')['rows'] if r['name'] == 'محمد ربيع')
        self.assertEqual(account['tone'], 'bad')
        self.assertEqual(account['sales'], 0.0)
        returns = self.drill(account['drill'])
        self.assertEqual(returns['total'], 1)
        self.assertEqual(returns['rows'][0]['net'], 105.0)

    def test_a_row_without_a_cashier_opens_those_lines_and_not_all(self):
        period = {'start': D_SEP.isoformat(), 'end': D_OCT.isoformat()}
        for kind, params in (('invoices', period), ('lines', {'kind': 'all', **period})):
            with self.subTest(drill=kind):
                nobody = self.drill({'kind': kind, 'params': {**params, 'cashier_id': None}})
                self.assertEqual(nobody['total'], 0)
                self.assertTrue(self.drill({'kind': kind, 'params': {**params, 'cashier_id': 63}})['total'])

    def test_a_cost_entered_for_a_carton_is_read_as_one(self):
        row = self.section(self.page('odd', period='last_month'), 'cost')['rows'][0]
        # The carton's 120 is 15 times the 8 the cheese costs on its other line (it is read against
        # the item's own cost, not the price; test_stock_and_control_pages has a carton of 12 with its tax).
        self.assertEqual(row['ratio'], 15.0)
        self.assertIn('15', row['reading'])
        self.assertEqual(row['of_lines'], 50.0)
        # Recorded, only the line with a real cost: 10 sold at a cost of 8. Corrected, the carton's
        # line joins it at its 120 divided by 15.
        self.assertEqual((row['recorded'], row['corrected']), (2.0, 4.0))
        self.assertEqual(self.drill(row['drill'])['total'], 1)

    def test_below_cost_is_counted_by_how_far_under(self):
        # Two Reva at 84 against a cost of 90 at store 2: 12 under, on 168 of sales.
        odd = self.section(self.page('odd'), 'odd')['rows']
        rows = [r for r in odd if r['drill']['params']['kind'] == 'below_cost']
        self.assertEqual([(r['lines'], r['value']) for r in rows], [(1, 12.0)])
        lines = self.drill(rows[0]['drill'])
        self.assertAlmostEqual(sum(r['value'] for r in lines['rows']), 12.0, places=2)
        self.assertEqual(self.kpi(self.page('odd'), 'under_cost')['value'], 12.0)

    def test_a_till_closed_on_the_system_figure_was_not_counted(self):
        loss = self.page('loss', period='last_month')
        counted = self.kpi(loss, 'cash_counted')
        # September's six closed shifts: one counted (50 short at store 2), five closed on the system's figure.
        self.assertEqual(counted['value'], round(1 / 6 * 100, 2))
        self.assertEqual(self.drill(counted['drill'])['total'], 6)
        short = self.kpi(loss, 'cash_short')
        self.assertEqual(short['value'], float(SHORT_BY))
        till = self.drill(short['drill'])
        self.assertEqual([(r['branch'], r['difference']) for r in till['rows']], [('زايد', -float(SHORT_BY))])
        rows = {r['name']: r for r in self.section(loss, 'cash')['rows']}
        self.assertEqual((rows['زايد']['closed'], rows['زايد']['counted']), (2, 1))
        self.assertEqual((rows['الجيزة']['counted'], rows['الجيزة']['tone']), (0, 'bad'))

    def test_receipts_late_and_open_transfers(self):
        page = self.page('receipts')
        rows = {r['name']: r for r in self.section(page, 'receipts')['rows']}
        self.assertEqual((rows['زايد']['purchases'], rows['زايد']['same_day'], rows['زايد']['open']),
                         (1000.0, 100.0, 1))
        self.assertEqual(rows['الجيزة']['late'], 1)
        self.assertEqual(self.drill(rows['الجيزة']['drills']['late'])['total'], 1)
        # 50% typed in on the day: the card opens the other half.
        self.assertEqual(self.kpi(page, 'same_day')['value'], 50.0)
        self.assertEqual(self.drill(self.kpi(page, 'same_day')['drill'])['total'], 1)
        self.assertEqual(self.drill(self.kpi(page, 'open')['drill'])['total'], 1)
        loss = self.page('loss')
        self.assertEqual(self.kpi(loss, 'out')['value'], 60.0)
        self.assertEqual(self.kpi(loss, 'count')['value'], -35.0)

    # ------------------------------------------------------------------ stock

    def test_stock_stagnant_and_below_zero(self):
        stock = self.page('stock')
        self.assertEqual(self.kpi(stock, 'value')['value'], 1770.0)
        self.assertEqual(self.kpi(stock, 'no_cost')['value'], 1)
        listed = self.drill(self.kpi(stock, 'value')['drill'])
        self.assertAlmostEqual(sum(r['value'] for r in listed['rows']), 1770.0, places=2)
        stagnant = self.page('stagnant')
        rows = {r['label']: r for r in self.section(stagnant, 'stagnant')['rows']}
        self.assertEqual([r['total'] for r in rows.values()], [200.0, 800.0, 450.0])   # 30, 90, never
        self.assertEqual(self.kpi(stagnant, 'ninety')['value'], 800.0)
        # Reva is 3 below zero at Zayed, at an average cost of 90: one item to settle, no money.
        negatives = self.page('negatives')
        self.assertEqual(self.kpi(negatives, 'items')['value'], 1)
        self.assertEqual([k['key'] for k in negatives['kpis']], ['items'])

    def test_reorder_lists_what_is_out_and_still_asked_for(self):
        page = self.page('reorder')
        # Neither Reva below zero in store 2 nor sugar in the unlinked store 9 (no stock row) is
        # out: both sold on 3 October, the last complete day (owner, D1). Sugar, at nothing left, is
        # running out; Reva, still selling below zero, is the negatives page's. test_stock_and_control_pages
        # has the out ones.
        self.assertEqual(self.kpi(page, 'out')['value'], 0)
        self.assertEqual(self.kpi(page, 'lost')['value'], 0.0)
        self.assertEqual(self.kpi(page, 'soon')['value'], 1)

    # ------------------------------------------------------------------ outlook and loyalty

    def test_the_forecast_starts_from_the_month_so_far(self):
        page = self.page('forecast')
        self.assertEqual(self.kpi(page, 'mtd')['value'], 413.0)
        self.assertGreater(self.kpi(page, 'forecast')['value'], 413.0)

    def test_the_advisor_and_the_summary_point_somewhere(self):
        for name in ('advisor', 'owner'):
            notes = next(s for s in self.page(name)['sections'] if s['kind'] == 'notes')['items']
            self.assertTrue(notes)
            for note in notes:
                self.assertTrue(note.get('drill') or note.get('page'), note['text'])

    def test_a_receipt_is_found_by_its_number_and_amount(self):
        found = self.env['retail.smart.sales'].check_invoice(
            {'day': D_OCT.isoformat(), 'doc_no': '7', 'amount': 168})
        self.assertEqual(found['rows'][0]['net'], 168.0)
        self.assertEqual(found['rows'][0]['tone'], 'good')
        by_amount = self.env['retail.smart.sales'].check_invoice({'day': D_OCT.isoformat(), 'amount': 105.4})
        self.assertEqual([r['net'] for r in by_amount['rows']], [105.0])

    # ------------------------------------------------------------------ settings

    def test_a_new_store_links_to_the_branch_of_its_place_only(self):
        root = self.env.ref('ar_hr.branches_department')
        oasis = self.env['hr.department'].create({'name': 'فرع الواحة', 'parent_id': root.id})
        if not self.env['hr.department'].search([('name', '=', 'فرع زايد الجديدة'), ('parent_id', '=', root.id)]):
            self.env['hr.department'].create({'name': 'فرع زايد الجديدة', 'parent_id': root.id})
        cnx = psycopg2.connect(self.dsn)
        cnx.autocommit = True
        cnx.cursor().execute("INSERT INTO store VALUES (11, 'مخزن الواحه', 1), (12, 'مخزن جديد', 1)")
        try:
            self.env['retail.sales.store'].action_refresh_from_mirror()
        finally:
            cnx.cursor().execute("DELETE FROM store WHERE sto_id IN (11, 12)")
            cnx.close()
        stores = {s.sto_id: s for s in self.env['retail.sales.store'].search([])}
        self.assertEqual(stores[11].department_id, oasis)
        self.assertEqual(stores[11].kind, 'branch')
        self.assertFalse(stores[12].department_id)
        self.assertEqual(stores[12].kind, 'other')           # sells nothing: not a branch
        self.assertEqual(stores[2].name, 'مخزن زايد')     # already linked: left as it was
        # Store 9 sells and matches no branch: a branch nobody has linked, which the screens warn about.
        self.assertEqual((stores[9].kind, stores[9].department_id.id), ('branch', False))
        self.assertGreaterEqual(self.env['retail.smart.sales'].get_options()['unlinked'], 1)
