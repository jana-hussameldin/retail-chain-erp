"""The drawings on the pages: each is there with the module's
own figures, and each figure is what the rows it opens add up to. test_acceptance takes every one of
them apart in four periods; these say what each one shows on the chain of tests/test_acceptance.py."""
import json

import psycopg2

from odoo.tests import tagged
from odoo.tests.common import new_test_user

from ..models.core.model import PAGES
from ..models.features.charts import PULSE_WEEKS
from .common import LAST
from .test_acceptance import G8ChainCase


@tagged('post_install', '-at_install')
class TestCharts(G8ChainCase):

    @classmethod
    def _fill(cls):
        """The agent's digest of the backup's last day, as it counted it on True5: Zayed's as the
        mirror holds it, Giza's with one invoice more than reached the mirror; and the newest run's
        controls, one of them failed."""
        super()._fill()
        cnx = psycopg2.connect(cls.dsn)
        cur = cnx.cursor()
        cur.execute("""
            INSERT INTO day_digest (business_day, sto_id, invoices, lines, payments, digest, run_id)
            SELECT %(day)s, s.sto_id,
                   (SELECT count(*) FROM invoice i WHERE i.business_day = %(day)s AND i.sto_id = s.sto_id)
                       + CASE WHEN s.sto_id = 3 THEN 1 ELSE 0 END,
                   (SELECT count(*) FROM invoice_line l WHERE l.business_day = %(day)s AND l.sto_id = s.sto_id),
                   (SELECT count(*) FROM payment y WHERE y.business_day = %(day)s AND y.sto_id = s.sto_id), 'x', 1
            FROM (SELECT DISTINCT sto_id FROM invoice WHERE business_day = %(day)s) s""", {'day': LAST})
        # The month's one C item (820) holds twelve on Zayed's shelf, sold on the backup's day.
        cur.execute("INSERT INTO stock_item (sto_id, item_id, balance, avg_cost, last_sale_at) VALUES (2, 820, 12, 15, %s)",
                    (LAST,))
        cur.execute("""UPDATE sync_run SET checks = %s WHERE run_id = (SELECT max(run_id) FROM sync_run)""", (json.dumps([
            {'name': 'closed shift total = True5 PS_TOTAL_SALES', 'hard': True, 'total': 40, 'ok': 40,
             'passed': True, 'error': ''},
            {'name': 'payment type is cash or card', 'hard': False, 'total': 12, 'ok': 11, 'passed': False,
             'error': ''},
        ]),))
        cnx.commit()
        cnx.close()

    def rows_of(self, drill):
        found = self.drill(drill)
        rows = list(found['rows'])
        while len(rows) < (found['total'] or 0) and found.get('page'):
            rows += self.drill(drill, len(rows))['rows']
        return found, rows

    def adds_up(self, value, drill, column='net', places=0):
        rows = self.rows_of(drill)[1]
        self.assertAlmostEqual(value, round(sum(r.get(column) or 0 for r in rows), places), delta=0.5)

    # ------------------------------------------------------------------ the owner's page

    def test_how_it_was_paid_and_what_the_card_and_wallets_cost(self):
        payments = self.section(self.page('owner'), 'payments')
        rows = {r['key']: r for r in payments['rows']}
        self.assertEqual(set(rows), {'cash', 'card', 'other'})
        self.assertAlmostEqual(sum(r['share'] for r in rows.values()), 100.0, delta=0.05)
        for key, row in rows.items():
            self.adds_up(row['value'], row['drill'], column=key)
        self.assertIn('Payment Fees', payments['foot'])
        # 2% on the card until the 4th, 5% from it; 10% on the other ways: each day at its own rate.
        Fee = self.env['retail.sales.payment.fee']
        Fee.create([{'method': 'card', 'rate': 2, 'date_from': '2026-01-01'},
                    {'method': 'card', 'rate': 5, 'date_from': LAST},
                    {'method': 'other', 'rate': 10, 'date_from': '2026-01-01'}])
        cnx = psycopg2.connect(self.dsn)
        cur = cnx.cursor()
        cur.execute("SELECT business_day, sum(card_value), sum(other_value) FROM sales_day_store "
                    "WHERE business_day BETWEEN %s AND %s GROUP BY 1", (LAST.replace(day=1), LAST))
        card = sum(float(c) * (0.05 if day >= LAST else 0.02) for day, c, _o in cur.fetchall())
        cur.execute("SELECT sum(other_value) FROM sales_day_store WHERE business_day BETWEEN %s AND %s",
                    (LAST.replace(day=1), LAST))
        other = float(cur.fetchone()[0]) * 0.10
        cnx.close()
        # The figures sit in their own direction marks inside the Arabic sentence.
        foot = self.section(self.page('owner'), 'payments')['foot'].replace('\u2066', '').replace('\u2069', '')
        for said in (f'{card + other:,.0f}', f'card {card:,.0f}', f'wallets and on account together {other:,.0f}, '
                                                                   'fee on all'):
            self.assertIn(said, foot)

    def test_a_sale_on_account_is_said_to_be_in_the_wallets_fee(self):
        """Review, , told the owner: \u00ab\u0639\u0645\u0648\u0644\u0629 \u0627\u0644\u0645\u062d\u0627\u0641\u0638 \u0628\u062a\u062a\u062d\u0633\u0628 \u0643\u0645\u0627\u0646 \u0639\u0644\u0649 \u0645\u0628\u064a\u0639\u0627\u062a \u0627\u0644\u0622\u062c\u0644 \u0627\u0644\u0644\u064a \u0644\u0644\u0634\u0631\u0643\u0627\u062a\u060c
        \u0648\u062f\u064a \u0645\u0644\u0647\u0627\u0634 \u0639\u0645\u0648\u0644\u0629\u00bb. True5's records do not tell a sale on account from a wallet yet: a payment of
        a type other than cash or card is in the other ways' fee whatever it is, and the card, its
        fee and the branches it opens all say the on-account sales are in it."""
        cnx = psycopg2.connect(self.dsn)
        cur = cnx.cursor()
        cur.execute("SELECT DISTINCT pay_type FROM payment WHERE pay_type IS DISTINCT FROM 0 "
                    "AND pay_type IS DISTINCT FROM 1")
        others = {t for t, in cur.fetchall()}
        cur.execute("SELECT sum(other_value) FROM sales_day_store WHERE business_day BETWEEN %s AND %s",
                    (LAST.replace(day=1), LAST))
        other = float(cur.fetchone()[0])
        cnx.close()
        self.assertTrue(others and other > 0, "the chain pays some of it neither in cash nor by card")
        self.env['retail.sales.payment.fee'].create({'method': 'other', 'rate': 10, 'date_from': '2026-01-01'})
        payments = self.section(self.page('owner'), 'payments')
        row = next(r for r in payments['rows'] if r['key'] == 'other')
        self.assertEqual(row['label'], "Wallets and on account")
        self.assertAlmostEqual(row['value'], other, delta=0.5)
        foot = payments['foot'].replace('\u2066', '').replace('\u2069', '')
        self.assertIn(f'wallets and on account together {other * 0.10:,.0f}, fee on all', foot)
        self.assertIn('the most they cost', foot)
        # The branches it opens name their column as the card names its part, and add up to it.
        found, rows = self.rows_of(row['drill'])
        self.assertIn(('other', "Wallets and on account", 'money'), [tuple(c) for c in found['columns']])
        self.assertAlmostEqual(sum(r['other'] or 0 for r in rows), row['value'], delta=0.5)
        # And so does a branch's days.
        days = self.drill(rows[0]['drill'])
        self.assertIn(('other', "Wallets and on account", 'money'), [tuple(c) for c in days['columns']])
        # Where the administrator sets the rate, the same is said.
        method = self.env['retail.sales.payment.fee']._fields['method']
        self.assertIn('sales on account included', method.help)

    def test_the_months_target_branch_by_branch(self):
        targets = self.section(self.page('owner'), 'targets')
        self.assertEqual(targets['rows'], [])
        self.assertIn('Monthly Targets', targets['empty'])
        zayed = self.env['retail.sales.store'].search([('sto_id', '=', 2)])
        self.env['retail.sales.target'].create({'store_id': zayed.id, 'month': LAST, 'amount': 5000})
        self.assertEqual(self.env['retail.sales.target'].search([]).month.isoformat(), '2026-10-01')
        row, = self.section(self.page('owner'), 'targets')['rows']
        sold = sum(r['net'] for r in self.rows_of(row['drill'])[1])
        self.assertAlmostEqual(row['value'], sold / 5000 * 100, delta=0.01)
        # Four days of October's 31 gone: 13%, and Zayed is past it.
        self.assertEqual(row['tone'], 'good')
        self.assertTrue(row['not_sum'])

    def test_the_days_pulse_is_the_last_day_against_its_weekday(self):
        page = self.page('owner')
        pulse = self.section(page, 'pulse')
        self.assertEqual(pulse['kind'], 'curve')
        hours = {r['label']: r for r in pulse['rows']}
        # 4 October, still open: Zayed's 1,000 at noon and Giza's 55 at one; the hours after one are
        # not reached yet, so they are empty rather than nothing sold.
        self.assertEqual(hours['12م']['value'], 1000.0)
        self.assertEqual(hours['1م']['value'], 55.0)
        self.assertIsNone(hours['7م']['value'])
        self.assertIsNone(hours['7م']['drill'])
        # The same weekday of the four weeks before: only 20 September sold, Heba's 110 at seven.
        self.assertEqual(PULSE_WEEKS, 4)
        self.assertEqual(hours['7م']['normal'], 110.0)
        for label in ('12م', '1م'):
            self.adds_up(hours[label]['value'], hours[label]['drill'])
        self.assertIn(LAST.isoformat(), pulse['sub'])
        # The line stops at the last sale, marked "now", and the card says the day's figure in its
        # corner, as the branches' half does.
        self.assertEqual([r['label'] for r in pulse['rows'] if r['now']], ['1م'])
        self.assertIn('055', pulse['headline']['value'])
        self.assertEqual((pulse['span'], self.section(page, 'race')['span']), (6, 6))

    def test_the_branches_race_on_the_last_day(self):
        race = self.section(self.page('owner'), 'race')['rows']
        self.assertEqual([(r['rank'], r['label'], r['value']) for r in race],
                         [(1, 'زايد', 1000.0), (2, 'الجيزة', 55.0)])
        for row in race:
            self.adds_up(row['value'], row['drill'])
        # No same weekday sold by one o'clock: no pace, so no colour and an empty bar, never red.
        self.assertEqual([(r['tone'], r['bar']) for r in race], [(None, 0.0), (None, 0.0)])

    def test_the_league_is_the_branch_table_as_cards_with_their_last_30_days(self):
        page = self.page('owner')
        table = self.section(page, 'branches')['rows']
        league = self.section(page, 'league')['rows']
        self.assertEqual([(c['label'], c['value'], c['rank']) for c in league],
                         [(r['name'], r['net'], r['rank']) for r in table])
        keys = [s['key'] for s in page['sections']]
        self.assertEqual(keys.index('league') + 1, keys.index('branches'))
        # Each card its margin and its stagnant items as a count, which open them.
        for card, row in zip(league, table):
            self.assertEqual(card['margin'], row['margin_pct'])
            self.assertEqual(card['stagnant'], len(self.drill(card['stagnant_drill'])['rows']))
        for card in league:
            self.assertEqual(len(card['series']), 30)
            self.adds_up(card['value'], card['drill'], places=2)
            self.adds_up(round(sum(card['series']), 2), card['series_drill'], places=2)

    # ------------------------------------------------------------------ sales

    def test_the_departments_as_tiles_biggest_first(self):
        page = self.page('departments')
        tiles = self.section(page, 'tiles')
        matrix = self.section(page, 'departments')
        self.assertEqual(tiles['kind'], 'treemap')
        values = [t['value'] for t in tiles['rows']]
        self.assertEqual(values, sorted(values, reverse=True))
        self.assertEqual([(t['label'], t['shade']) for t in tiles['rows']],
                         [(r['label'], r['margin_pct']) for r in matrix['rows'] if r['total'] > 0])
        for tile in tiles['rows']:
            self.adds_up(tile['value'], tile['drill'])

    def test_the_rush_marks_the_busiest_and_the_quietest_hour(self):
        page = self.page('hours', period='custom', date_from='2026-09-01', date_to='2026-10-04')
        rush = self.section(page, 'rush')
        peak, quiet = self.kpi(page, 'peak'), self.kpi(page, 'quiet')
        marks = {r['mark']: r['label'] for r in rush['rows'] if r['mark']}
        self.assertEqual(marks['peak'], peak['value'].replace(' ', ''))
        if quiet['value']:
            self.assertEqual(marks['quiet'], quiet['value'].replace(' ', ''))
            self.assertEqual(self.drill(quiet['drill'])['total'], next(
                r['now'] for r in rush['rows'] if r['mark'] == 'quiet'))
        for row in rush['rows']:
            self.assertEqual(self.drill(row['drill'])['total'], row['now'])

    def test_the_podium_and_the_few_items_that_make_most_of_the_sales(self):
        page = self.page('items')
        podium = self.section(page, 'podium')['rows']
        best = self.section(page, 'by_value')['rows'][:3]
        self.assertEqual([(p['rank'], p['label'], p['value']) for p in podium],
                         [(n, r['name'], r['net']) for n, r in enumerate(best, 1)])
        # A carries the first PARETO percent of the sales, B to ABC_B percent, C the rest; each part
        # opens its own items.
        split = self.section(page, 'pareto')['rows']
        self.assertGreaterEqual(split[0]['share'], 80.0)
        self.assertEqual([r['part'] for r in split], sorted(r['part'] for r in split))
        self.assertTrue(split[0]['label'].startswith('A'))
        self.assertAlmostEqual(sum(r['share'] for r in split), 100.0, delta=0.05)
        for row in split:
            self.adds_up(row['value'], row['drill'])
        # The C item holding stock: its stock at cost opens that stock, its sales its lines.
        shelf = self.section(page, 'abc_shelf')
        self.assertEqual([r['name'] for r in shelf['rows']], ['خير الريف فول'])
        for row in shelf['rows']:
            self.adds_up(row['stock_value'], row['drills']['stock_value'], column='value')
            self.adds_up(row['net'], row['drill'])

    def test_marketing_gets_no_podium(self):
        marketing = new_test_user(self.env, login='gss_charts_marketing',
                                  groups='base.group_user,retail_smart_sales.group_marketing')
        page = self.env['retail.smart.sales'].with_user(marketing).get_page('items', {'period': 'month'})
        keys = {s['key'] for s in page['sections']}
        self.assertFalse(keys & {'podium', 'pareto'})

    # ------------------------------------------------------------------ money

    def test_the_waterfall_and_each_branchs_margin_ring(self):
        page = self.page('profit')
        steps = {r['key']: r for r in self.section(page, 'waterfall')['rows']}
        # Each step is its own figure to the pound: a cost without VAT has piastres, so the three may
        # part by a pound in their rounding.
        self.assertAlmostEqual(steps['ex_tax']['value'] - steps['cost']['value'], steps['margin']['value'], delta=1)
        for key, row in steps.items():
            self.adds_up(row['value'], row['drill'], column=key)
        rings = self.section(page, 'rings')['rows']
        branches = self.section(page, 'branches')['rows']
        self.assertEqual([(r['label'], r['value']) for r in rings], [(b['name'], b['margin_pct']) for b in branches])
        self.assertTrue(all(r['not_sum'] and r['drill'] for r in rings))

    def test_a_risk_score_for_each_cashier(self):
        page = self.page('returns')
        keys = [s['key'] for s in page['sections']]
        self.assertEqual(keys.index('risk'), keys.index('eye') + 1)
        risk = self.section(page, 'risk')['rows']
        self.assertEqual([r['value'] for r in risk], sorted((r['value'] for r in risk), reverse=True))
        for row in risk:
            self.assertTrue(row['not_sum'] and 0 <= row['value'] <= 100)
            self.assertEqual(row['tone'], 'bad' if row['value'] >= 75 else 'warn' if row['value'] >= 50 else 'good')
            self.assertTrue(self.drill(row['drill'])['title'])
        # Heba returned 30.1% of her sales: the chain's highest, opening her returns.
        heba = risk[0]
        self.assertEqual(heba['label'], 'هبة')
        self.assertIn('30.1%', heba['note'])
        self.assertEqual((heba['drill']['kind'], heba['drill']['params']['doc_type']), ('invoices', 17))
        # In September Maryam's shift 3 came out 50 short, the chain's only shortage: the count that
        # weighs most in her score, and it opens that shift.
        september = self.section(self.page('returns', period='last_month'), 'risk')['rows']
        maryam = next(r for r in september if r['label'] == 'مريم حسن')
        self.assertEqual(maryam['drill']['kind'], 'shifts')
        self.assertEqual(maryam['drill']['params']['cashier_id'], 63)
        shifts = self.drill(maryam['drill'])
        self.assertEqual(shifts['total'], 1)
        self.assertEqual(shifts['rows'][0]['difference'], -50.0)

    # ------------------------------------------------------------------ stock

    def test_waste_as_a_share_of_each_departments_sales(self):
        # The chain's one stock-out note, 60 of sugar in Zayed on 1 October, against what the food
        # department (31) sold in the month: the departments' own figure.
        page = self.page('loss')
        waste = self.section(page, 'waste')
        food = next(r for r in self.section(self.page('departments'), 'departments')['rows'] if r['label'] == 'طعام')
        self.assertEqual([r['label'] for r in waste['rows']], ['طعام'])
        row = waste['rows'][0]
        self.assertAlmostEqual(row['value'], 60 / food['total'] * 100, delta=0.01)
        self.assertTrue(row['not_sum'])
        self.adds_up(60, row['drill'])
        lines = self.rows_of(row['drill'])[1]
        self.assertEqual([(r['item'], r['net']) for r in lines], [('سكر', 60.0)])
        self.assertEqual(self.drill(lines[0]['drill'])['rows'][0]['item'], 'سكر')
        # Giza wrote nothing off.
        giza = self.env['retail.sales.store'].search([('sto_id', '=', 3)]).department_id.id
        self.assertNotIn('waste', [s['key'] for s in self.page('loss', branch_ids=[giza])['sections']])

    def test_money_asleep_suggests_a_branch_that_sells_it(self):
        page = self.page('stagnant')
        asleep = self.section(page, 'asleep')
        sugar = next(r for r in asleep['rows'] if r['item'] == 'سكر')
        # A hundred sugar at Giza, unsold for a hundred days, at 8 each; Zayed sold sugar in the last
        # 30 complete days.
        self.assertEqual((sugar['branch'], sugar['value'], sugar['target']), ('الجيزة', 800.0, 'زايد'))
        self.adds_up(sugar['value'], sugar['drills']['value'], column='value')
        self.adds_up(sugar['net'], sugar['drills']['net'], column='item_net')
        self.assertEqual(self.drill(sugar['drills']['invoices'])['total'], sugar['invoices'])
        self.assertTrue(asleep['cards'])

    def test_runs_out_soon_as_rings_of_the_days_left(self):
        page = self.page('reorder')
        soon = [r for r in self.section(page, 'reorder')['rows'] if r['tone'] != 'bad']
        rings = next((s for s in page['sections'] if s['key'] == 'soon'), None)
        if not soon:
            self.assertIsNone(rings)
            return
        self.assertEqual(sorted(r['days_left'] for r in soon)[:len(rings['rows'])], [r['value'] for r in rings['rows']])
        self.assertTrue(all(r['max'] == 3 and r['drill'] for r in rings['rows']))

    # ------------------------------------------------------------------ control

    def test_an_eye_on_the_till_puts_the_red_accounts_first(self):
        page = self.page('returns', period='last_month')
        eye = self.section(page, 'eye')
        # The page is the returns alone again: nothing in tabs.
        self.assertEqual(page['tabs'], [])
        self.assertIsNone(eye.get('tab'))
        first = eye['rows'][0]
        # The account 27 returned 105 at Giza without selling anything.
        self.assertEqual((first['value'], first['tone']), (105.0, 'bad'))
        for row in eye['rows']:
            self.adds_up(row['value'], row['drill'])

    def test_the_match_with_true5_sets_the_agents_count_against_the_mirror(self):
        page = self.page('match')
        self.assertEqual(page['scope'], 'sync')
        days = {r['name']: r for r in self.section(page, 'days')['rows']}
        zayed, giza = days['زايد'], days['الجيزة']
        self.assertEqual((zayed['tone'], giza['tone']), (None, 'bad'))
        self.assertEqual(giza['invoices'], giza['held'] + 1)
        for row in days.values():
            self.assertEqual(self.drill(row['drill'])['total'], row['held'])
        self.assertEqual((self.kpi(page, 'days')['value'], self.kpi(page, 'checks')['value']), (1, 1))
        checks = self.section(page, 'checks')['rows']
        self.assertEqual([r['tone'] for r in checks], [None, 'warn'])
        # A check the page knows is named in words, one it does not as the agent did.
        self.assertEqual([r['name'] for r in checks], ["A closed shift's total equals True5's own total",
                                                        'payment type is cash or card'])
        notes = self.section(page, 'advice')['items']
        self.assertEqual(len(notes), 2)
        self.assertIn('الجيزة', notes[0]['text'] + notes[1]['text'])

    def test_zaki_in_three_columns_says_where_each_note_comes_from(self):
        section = self.section(self.page('advisor'), 'advice')
        self.assertEqual([lane['key'] for lane in section['lanes']], ['urgent', 'chance', 'know'])
        tones = [t for lane in section['lanes'] for t in lane['tones']]
        self.assertEqual(sorted(tones), ['bad', 'good', 'info', 'warn'])
        self.assertTrue(section['items'])
        self.assertTrue(all(note['source'] in PAGES for note in section['items']))
