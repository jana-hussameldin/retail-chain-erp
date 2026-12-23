"""Our prices against competitors': what links a competitor product to ours, and the gaps.

On tests/common.py's chain, whose backup ends on 4 October, plus a sunflower oil of ours that names its
size (900,: 80 at the chain since 1 September, 76 in Zayed (store 2)
since 2 October, and sold in Zayed on the 3rd; and oil 600 at 35 from 2 October. Competitors' prices,
as market_agent writes them:

    carrefour oil 600 by its barcode, 32 on 3 October, from a staff shelf check
    carrefour sugar 500 by its barcode, 11 on 20 September: older than STALE_DAYS before the 4th
    seoudi «1 لتر», no barcode: 78 on 4 October, only suggested for 900,
               four words of five in common: close, not a 100% match
    seoudi oil 600 by its barcode, 30 on 4 October, read from its own site
    spinneys oil 600 by its barcode, 29 on 20 September: stale
"""
from datetime import timedelta
from unittest.mock import patch

import psycopg2
from lxml import etree

from odoo import fields
from odoo.exceptions import AccessError, UserError
from odoo.tests import HttpCase, tagged
from odoo.tests.common import new_test_user
from odoo.tools.misc import file_path

from ..models.core.market import STALE_DAYS, other_brand, other_variant, pack_size, suggest, words
from ..models.review.market import LINKS_SYNCED_RUN
from .common import D_OCT, LAST, SalesMirrorCase, fill_market
from .test_screen import PRELUDE

D_STALE = LAST - timedelta(days=STALE_DAYS + 7)
SEOUDI_OIL = 'زيت عباد شمس كريستال 1 لتر'


class MarketCase(SalesMirrorCase):

    @classmethod
    def _fill(cls):
        super()._fill()
        cnx = psycopg2.connect(cls.dsn)
        cur = cnx.cursor()
        cur.execute("INSERT INTO item (item_id, name, sector_id, dept_id) VALUES "
                    "(900, 'زيت عباد الشمس كريستال 1 لتر', 2, 31)")
        cur.execute("INSERT INTO item_price (cip_id, item_id, unit_id, price, price_date, sto_id) VALUES "
                    "(90, 900, 1, 80, '2026-09-01', 0), (91, 900, 1, 76, '2026-10-02', 2), "
                    "(92, 600, 1, 35, '2026-10-02', 0)")
        cur.execute("INSERT INTO sales_day_item VALUES (%s, 2, 900, 1, 3, 228, 0, 0)", (D_OCT,))
        fill_market(cur, [
            ('carrefour', '06281006666666', 'زيت عباد', '1 لتر', '06281006666666', D_OCT, 32),
            ('carrefour', '06281009876543', 'سكر', '1 كجم', '06281009876543', D_STALE, 11),
            ('seoudi', SEOUDI_OIL, 'زيت عباد شمس كريستال ممتاز', '1 لتر', None, LAST, 78),
            ('seoudi', 'seoudi-oil-600', 'زيت عباد', '1 لتر', '06281006666666', LAST, 30, 'site'),
            ('spinneys', 'spinneys-oil-600', 'زيت عباد', '1 لتر', '06281006666666', D_STALE, 29),
        ])
        cnx.commit()
        cnx.close()

    @property
    def Links(self):
        return self.env['retail.sales.market.link']

    def rows(self, page, key='prices'):
        return {(r['item_id'], r['competitor_id'], r.get('sto_id')): r for r in self.section(page, key)['rows']}


@tagged('post_install', '-at_install')
class TestMarketMatching(MarketCase):

    def test_pack_sizes_and_words(self):
        self.assertTrue(pack_size('زيت 1 لتر').total == pack_size('زيت 1000 مل').total)
        self.assertEqual(pack_size('عصير 6 × 200 مل').total, 1200)
        self.assertIsNone(pack_size('شيبسي 22ج'))          # the printed price, not a size
        self.assertIsNone(pack_size('زيت 1 لتر + 500 مل'))  # two sizes: never guessed
        self.assertEqual(words('زيت عبّاد الشمس'), words('زيت عباد شمس'))
        found = suggest([((900, 1), 'زيت عباد الشمس كريستال 1 لتر'), ((901, 1), 'زيت عباد الشمس كريستال 800 مل')],
                        [('k', 'زيت عباد شمس كريستال', '1000 مل')])
        self.assertEqual([(their, ours) for their, ours, *_r in found], [('k', (900, 1))])

    def test_a_barcode_match_counts_at_once(self):
        oil = self.rows(self.page('market'))[600, 'carrefour', None]
        # Oil is 35 at the chain since 2 October against Carrefour's 32: 3 dearer, 9.4% of theirs.
        self.assertEqual((oil['price_today'], oil['price'], oil['gap'], oil['gap_pct']), (35.0, 32.0, 3.0, 9.4))
        self.assertEqual((oil['verdict'], oil['match'], oil['tone']), ("We are dearer", "Barcode", 'bad'))
        # Where each price comes from is said beside it.
        rows = self.rows(self.page('market'))
        self.assertEqual((oil['source'], rows[600, 'seoudi', None]['source']), ("Staff check", "Chain's own site"))
        self.assertFalse(self.Links.search([]))       # nothing waits for a barcode

    def test_a_name_match_waits_for_the_administrator(self):
        self.assertNotIn((900, 'seoudi', None), self.rows(self.page('market')))
        counts = self.Links._retail_sync_market_links()
        self.assertEqual(counts, {'new': 1, 'refreshed': 0, 'gone': 0, 'approved': 0})
        link = self.Links.search([])
        self.assertEqual((link.competitor, link.product_key, link.item_id, link.unit_id, link.state),
                         ('seoudi', SEOUDI_OIL, 900, 1, 'pending'))
        self.assertEqual((link.their_price, link.our_price, link.sales, link.size), (78.0, 80.0, 228.0, '1000 ml'))
        self.assertNotIn((900, 'seoudi', None), self.rows(self.page('market')))
        link.action_approve()
        self.assertEqual(link.decided_by, self.env.user)
        found = self.rows(self.page('market'))[900, 'seoudi', None]
        self.assertEqual(found['match'], "Approved by name")
        # Found again on the next refresh, its decision kept; a rejected link stops counting.
        self.assertEqual(self.Links._retail_sync_market_links(),
                         {'new': 0, 'refreshed': 1, 'gone': 0, 'approved': 0})
        self.assertEqual(link.state, 'approved')
        link.action_reject()
        self.assertNotIn((900, 'seoudi', None), self.rows(self.page('market')))

    def test_every_word_in_common_is_approved_at_once(self):
        """Seoudi's oil named word for word as ours:
        approved by OdooBot, saying why, and compared at once; four words of five waited."""
        self._rename_seoudi_oil('زيت عباد شمس كريستال')
        self.addCleanup(self._rename_seoudi_oil, 'زيت عباد شمس كريستال ممتاز')
        counts = self.Links._retail_sync_market_links()
        link = self.Links.search([])
        self.assertEqual((link.score, link.state, link.decided_by), (1.0, 'approved', self.env.ref('base.user_root')))
        self.assertIn('every word', link.message_ids[0].body)
        self.assertEqual(counts['approved'], 1)
        self.assertIn((900, 'seoudi', None), self.rows(self.page('market')))
        # A wide gap is never a 100% match, whatever the words.
        link.action_reset()
        link.their_price = 20.0
        self.assertEqual(self.Links._approve_sure_links(), 0)

    def _rename_seoudi_oil(self, name):
        cnx = psycopg2.connect(self.dsn)
        cnx.cursor().execute("UPDATE market_product SET name = %s WHERE product_key = %s", (name, SEOUDI_OIL))
        cnx.commit()
        cnx.close()

    def test_one_competitor_product_is_one_of_our_items(self):
        self.Links._retail_sync_market_links()
        link = self.Links.search([])
        link.action_approve()
        other = link.copy({'item_id': 901, 'state': 'pending'})
        with self.assertRaises(UserError):
            other.action_approve()
        with self.assertRaises(UserError):
            link.write({'decided_by': self.env.uid})

    def test_a_product_linked_is_never_offered_again(self):
        """Production, the list still offered a competitor product already linked, against
        the same item in another unit, and «ربط» answered."""
        self.Links._retail_sync_market_links()
        link = self.Links.search([])
        rival = link.copy({'unit_id': 2, 'state': 'pending'})
        # Approving the link closes the other suggestion of the same product.
        link.action_approve()
        self.assertEqual((link.state, rival.state), ('approved', 'rejected'))
        # One left waiting from before the fix is neither shown nor counted.
        rival.action_reset()
        tab = self.Links.review_rows()
        self.assertEqual((tab['rows'], tab['counts']['pending'], tab['confident']), ([], 0, 0))
        # Review closed by the link and by OdooBot, it waits again once the link is undone, so the
        # right item is offered for the product after a wrong one.
        link._close_rivals([(link.competitor, link.product_key)])
        self.assertEqual((rival.state, rival.closed_by_id, rival.decided_by), ('rejected', link, self.env.ref('base.user_root')))
        link.action_reject()
        self.assertEqual((rival.state, rival.closed_by_id.id), ('pending', False))

    def test_only_the_administrator_decides(self):
        self.Links._retail_sync_market_links()
        clerk = new_test_user(self.env, login='gss_market_clerk', groups='base.group_user')
        with self.assertRaises(AccessError):
            self.Links.with_user(clerk).search([]).action_approve()
        with self.assertRaises(AccessError):
            self.Links.with_user(clerk).search_product('زيت')

    def test_an_item_looked_up_against_every_competitor(self):
        """the search inside Competitor Links. «زيت» finds oil 600, linked to all
        three by its barcode, and oil 900, whose closest product at Seoudi waits to be linked."""
        found = self.Links.search_product('زيت')['items']
        self.assertEqual([(i['item_id'], i['unit_id'], i['price']) for i in found], [(600, 1, 35.0), (900, 1, 80.0)])
        oil600, oil900 = found
        self.assertEqual([(r['competitor'], r['state'], r.get('how')) for r in oil600['rivals']],
                         [('carrefour', 'linked', 'barcode'), ('seoudi', 'linked', 'barcode'),
                          ('spinneys', 'linked', 'barcode')])
        seoudi = next(r for r in oil900['rivals'] if r['competitor'] == 'seoudi')
        # Seoudi's own oil 600 shares words but is already oil 600's by barcode: not offered again.
        self.assertEqual((seoudi['state'], seoudi['key'], seoudi['price'], seoudi['score']), ('candidate', SEOUDI_OIL, 78.0, 0.8))
        self.assertEqual({r['state'] for r in oil900['rivals'] if r['competitor'] != 'seoudi'}, {'none'})
        # By barcode too.
        self.assertEqual([i['item_id'] for i in self.Links.search_product('6281009876543')['items']], [500])
        # «اربط»: the link is written approved, and the page compares it at once.
        link_id = self.Links.link_offer('seoudi', SEOUDI_OIL, 900, 1)
        self.assertEqual(self.Links.browse(link_id).state, 'approved')
        self.assertIn((900, 'seoudi', None), self.rows(self.page('market')))
        seoudi = next(r for r in self.Links.search_product('زيت')['items'][1]['rivals'] if r['competitor'] == 'seoudi')
        self.assertEqual((seoudi['state'], seoudi['how'], seoudi['link_id']), ('linked', 'name', link_id))
        # «فك الربط» rejects it, and the product is not offered for that item again.
        self.Links.browse(link_id).action_reject()
        seoudi = next(r for r in self.Links.search_product('زيت')['items'][1]['rivals'] if r['competitor'] == 'seoudi')
        self.assertEqual(seoudi['state'], 'none')

    def test_two_brands_are_never_suggested(self):
        """One size and two words in
        common were enough to suggest El Fergany's «اشهي» burger for our «اطياب»."""
        self.assertTrue(other_brand('اطياب بيف برجر 1كجم فاخر', 'اشهي بيف برجر 20ق 1كجم'))
        self.assertFalse(other_brand('ارز الضحى مصري 1 كجم', 'الضحى أرز مصري 1كجم'))
        self.assertEqual(suggest([((1, 1), 'اطياب بيف برجر 1كجم فاخر')], [('k', 'اشهي بيف برجر 20ق 1كجم', None)]), [])

    def test_two_variants_and_a_multipack_are_two_products(self):
        """Review the words alone read «لبن 3%» and «لبن 1.5%», or «مقاس 4» and «مقاس 5», as
        one product, and six 200 مل cans as one 1.2 لتر bottle."""
        self.assertTrue(other_variant('جهينة لبن 3% 1 لتر', 'جهينة لبن 1.5% 1 لتر'))
        self.assertTrue(other_variant('بامبرز مقاس 4 44 قطعة', 'بامبرز مقاس 5 44 قطعة'))
        self.assertFalse(other_variant('زيت عباد الشمس كريستال 1 لتر', 'زيت عباد شمس كريستال'))
        self.assertFalse(other_variant('شيبسي 22ج', 'شيبسي'))           # a printed price is not a variant
        self.assertEqual(suggest([((1, 1), 'جهينة لبن 3% 1 لتر')], [('k', 'جهينة لبن 1.5% 1 لتر', None)]), [])
        self.assertEqual(suggest([((1, 1), 'عصير جهينة مانجو 6 × 200 مل')], [('k', 'عصير جهينة مانجو 1.2 لتر', None)]), [])

    def test_a_carton_is_never_suggested_against_a_piece(self):
        """Oil 900 also sold by the carton (unit 2, at 450): the name's «1 لتر» is the piece's, so only
        the piece is suggested against Seoudi's bottle."""
        cnx = psycopg2.connect(self.dsn)
        cur = cnx.cursor()
        cur.execute("INSERT INTO item_price (cip_id, item_id, unit_id, price, price_date, sto_id) VALUES "
                    "(93, 900, 2, 450, '2026-09-01', 0)")
        cur.execute("INSERT INTO sales_day_item VALUES (%s, 2, 900, 2, 1, 450, 0, 0)", (D_OCT,))
        cnx.commit()
        cnx.close()
        self.addCleanup(self._uncarton)
        self.Links._retail_sync_market_links()
        self.assertEqual({(r.item_id, r.unit_id) for r in self.Links.search([])}, {(900, 1)})

    def _uncarton(self):
        cnx = psycopg2.connect(self.dsn)
        cnx.cursor().execute("DELETE FROM item_price WHERE cip_id = 93")
        cnx.cursor().execute("DELETE FROM sales_day_item WHERE item_id = 900 AND unit_id = 2")
        cnx.commit()
        cnx.close()

    def test_a_wide_gap_is_never_approved_at_one_click(self):
        self.Links._retail_sync_market_links()
        link = self.Links.search([])
        link.their_price = 20.0          # 80 here against 20: a carton against a piece, or two products
        self.assertFalse(link._confident())
        self.assertEqual(self.Links.approve_confident(), 0)
        self.assertIn("large for one product", ' '.join(c['text'] for c in self.Links.review_rows()['rows'][0]['checks']))

    def test_the_links_tab_and_the_close_ones_at_one_click(self):
        self.Links._retail_sync_market_links()
        tab = self.Links.review_rows()
        self.assertEqual((tab['total'], tab['counts']['pending'], tab['confident']), (1, 1, 1))
        row = tab['rows'][0]
        self.assertEqual((row['our_name'], row['competitor'], row['confident'], row['other_brand']),
                         ('زيت عباد الشمس كريستال 1 لتر', 'Seoudi', True, False))
        self.assertTrue(all(check['ok'] for check in row['checks']))
        self.assertTrue(row['zaki'])
        self.assertEqual(self.Links.approve_confident(), 1)
        self.assertEqual(self.Links.search([]).state, 'approved')
        self.assertEqual(self.Links.review_rows('approved')['total'], 1)
        self.assertEqual(self.Links.approve_confident(), 0)

    def test_the_page_is_on_the_top_bar_in_place_of_the_links(self):
        menu = self.env.ref('retail_smart_sales.menu_smart_sales_market')
        self.assertEqual((menu.parent_id, menu.action), (self.env.ref('retail_smart_sales.menu_smart_sales_root'),
                                                         self.env.ref('retail_smart_sales.action_smart_sales_market')))
        self.assertFalse(self.env.ref('retail_smart_sales.menu_smart_sales_market_links', raise_if_not_found=False))

    def test_a_suggestion_waiting_is_shown_to_decide(self):
        self.Links._retail_sync_market_links()
        waiting = self.Links.search([])
        seoudi = next(r for r in self.Links.search_product('كريستال')['items'][0]['rivals'] if r['competitor'] == 'seoudi')
        self.assertEqual((seoudi['state'], seoudi['link_id']), ('pending', waiting.id))
        # «مش هو» on a product found with no row yet writes it rejected.
        self.Links.link_offer('carrefour', '06281009876543', 900, 1, False)
        self.assertEqual(self.Links.search([('competitor', '=', 'carrefour')]).state, 'rejected')

    # ------------------------------------------------------------------ the hourly cron

    def _mirror(self, sql, args=()):
        cnx = psycopg2.connect(self.dsn)
        cur = cnx.cursor()
        cur.execute(sql, args)
        found = cur.fetchone() if cur.description else None
        cnx.commit()
        cnx.close()
        return found

    def _collector_run(self):
        """A run of market_agent started, as store.start_run writes it: 'running' until it finishes."""
        run_id, = self._mirror("INSERT INTO market_run DEFAULT VALUES RETURNING run_id")
        self.addCleanup(self._mirror, "DELETE FROM market_run WHERE run_id = %s", (run_id,))
        return run_id

    def _cron_passes(self):
        """How many times the hourly cron refreshed the list."""
        Links = type(self.Links)
        sync = Links._retail_sync_market_links
        calls = []

        def counted(links):
            calls.append(links)
            return sync(links)
        with patch.object(Links, '_retail_sync_market_links', counted):
            self.Links._cron_retail_sync_market_links()
        return len(calls)

    def test_the_hourly_cron_refreshes_once_after_each_finished_run(self):
        """Review, market_agent collects from 02:40 on the branch machine and cannot call
        Odoo. Every hour the cron looks at its newest finished run: one the list was not refreshed
        from is read once, its 100% matches approved with it; until the next one nothing is done."""
        Param = self.env['ir.config_parameter'].sudo()
        Param.set_param(LINKS_SYNCED_RUN, False)
        first, = self._mirror("SELECT max(run_id) FROM market_run WHERE status <> 'running'")
        self.assertEqual(self._cron_passes(), 1)
        self.assertEqual(self.Links.search([]).state, 'pending')
        self.assertEqual(Param.get_param(LINKS_SYNCED_RUN), str(first))
        self.assertEqual(self._cron_passes(), 0)
        # A run collecting: its prices are coming in, nothing is read yet.
        run = self._collector_run()
        self.assertEqual(self._cron_passes(), 0)
        # Finished, the night's prices are read once, and a name word for word ours approved at once.
        self._rename_seoudi_oil('زيت عباد شمس كريستال')
        self.addCleanup(self._rename_seoudi_oil, 'زيت عباد شمس كريستال ممتاز')
        self._mirror("UPDATE market_run SET status = 'ok', finished_at = now() WHERE run_id = %s", (run,))
        self.assertEqual(self._cron_passes(), 1)
        self.assertEqual(self.Links.search([]).state, 'approved')
        self.assertEqual(Param.get_param(LINKS_SYNCED_RUN), str(run))
        self.assertEqual(self._cron_passes(), 0)
        # A run that failed on one site of several still brought the others' prices: it counts.
        failed = self._collector_run()
        self._mirror("UPDATE market_run SET status = 'failed', finished_at = now() WHERE run_id = %s", (failed,))
        self.assertEqual(self._cron_passes(), 1)
        self.assertEqual(self._cron_passes(), 0)

    def test_the_cron_tries_again_while_the_true5_mirror_is_written(self):
        """The True5 agent writing the mirror stops a refresh (a half-written day reads as items gone):
        the run is not counted as read, and the next hour reads it."""
        Param = self.env['ir.config_parameter'].sudo()
        Param.set_param(LINKS_SYNCED_RUN, False)
        sync_run, = self._mirror("INSERT INTO sync_run (status) VALUES ('running') RETURNING run_id")
        self.addCleanup(self._mirror, "DELETE FROM sync_run WHERE run_id = %s", (sync_run,))
        self.assertEqual(self._cron_passes(), 1)
        self.assertFalse(self.Links.search([]))
        self.assertFalse(Param.get_param(LINKS_SYNCED_RUN))
        self._mirror("UPDATE sync_run SET status = 'ok', finished_at = now() WHERE run_id = %s", (sync_run,))
        self.assertEqual(self._cron_passes(), 1)
        self.assertEqual(len(self.Links.search([])), 1)
        self.assertEqual(self._cron_passes(), 0)

    def test_the_button_still_refreshes_and_the_cron_does_not_read_it_again(self):
        """«اقترح تاني» refreshes whenever it is pressed, as before; the run it read is the cron's too."""
        Param = self.env['ir.config_parameter'].sudo()
        Param.set_param(LINKS_SYNCED_RUN, False)
        self.Links.action_refresh_links()
        self.assertEqual(len(self.Links.search([])), 1)
        self.assertEqual(self._cron_passes(), 0)
        with patch.object(type(self.Links), '_refreshed', lambda links, counts: counts):
            self.assertEqual(self.Links.action_refresh_links(), {'new': 0, 'refreshed': 1, 'gone': 0, 'approved': 0})

    def test_the_cron_is_hourly_on_a_database_from_before(self):
        """The cron is a noupdate record: an upgrade leaves a database's daily 07:55 as it was, so the
        data file sets the hour after the record, its next call within the hour."""
        path = file_path('retail_smart_sales/data/retail_sales_review_cron.xml')
        nodes = list(etree.parse(path).getroot().iter('record', 'function'))
        position = {(node.tag, node.get('id') or node.get('name')): index for index, node in enumerate(nodes)}
        self.assertGreater(position[('function', '_retail_set_links_interval')],
                           position[('record', 'cron_sync_market_links')])
        cron = self.env.ref('retail_smart_sales.cron_sync_market_links')
        cron.write({'interval_number': 1, 'interval_type': 'days',
                    'nextcall': fields.Datetime.now() + timedelta(hours=20)})
        self.Links._retail_set_links_interval()
        self.assertEqual((cron.interval_number, cron.interval_type), (1, 'hours'))
        self.assertLessEqual(cron.nextcall, fields.Datetime.now() + timedelta(hours=1))
        self.assertEqual(cron.code.strip(), 'model._cron_retail_sync_market_links()')


@tagged('post_install', '-at_install')
class TestMarketPage(MarketCase):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.env['retail.sales.market.link']._retail_sync_market_links()
        cls.env['retail.sales.market.link'].search([]).action_approve()

    def test_the_gap_is_against_a_branchs_own_price(self):
        page = self.page('market')
        chain = self.rows(page)[900, 'seoudi', None]
        self.assertEqual((chain['price_today'], chain['gap'], chain['gap_pct'], chain['verdict']),
                         (80.0, 2.0, 2.6, "We are dearer"))
        zayed = self.rows(page, 'branches')[900, 'seoudi', 2]
        self.assertEqual(zayed['branch'], 'زايد')
        self.assertEqual((zayed['price_today'], zayed['list_price'], zayed['gap'], zayed['gap_pct'], zayed['verdict']),
                         (76.0, 80.0, -2.0, -2.6, "We are cheaper"))
        # The row opens the item at every price of ours, Zayed's own under the chain's.
        opened = self.drill(zayed['drill'])
        self.assertEqual([(r['where'], r['gap']) for r in opened['rows']], [("Chain", 2.0), ('زايد', -2.0)])
        # A branch chosen that charges the chain's price has no row of its own.
        self.assertNotIn('branches', [s['key'] for s in self.page('market', branch_ids=[self._giza()])['sections']])

    def test_our_price_is_the_shelf_price_with_its_vat(self):
        """Review True5 keeps a price before tax, a competitor's is the shelf's, VAT in. Oil
        900 taxed at 14%: Zayed's own 76 is 86.64 on the shelf, dearer than Seoudi's 78, where the price
        before tax read «we are cheaper»."""
        cnx = psycopg2.connect(self.dsn)
        cur = cnx.cursor()
        cur.execute("INSERT INTO item_class VALUES ('tax', 93, '14', '14%')")
        cur.execute("UPDATE item SET tax_id = 93 WHERE item_id = 900")
        cnx.commit()
        cnx.close()
        self.addCleanup(self._untaxed)
        self.env['retail.smart.sales.page.cache'].sudo().search([]).unlink()
        page = self.page('market')
        chain = self.rows(page)[900, 'seoudi', None]
        self.assertEqual((chain['price_today'], chain['verdict']), (91.2, "We are dearer"))
        zayed = self.rows(page, 'branches')[900, 'seoudi', 2]
        self.assertEqual((zayed['price_today'], zayed['gap'], zayed['verdict']), (86.64, 8.64, "We are dearer"))

    def test_a_competitor_card_opens_its_prices_against_ours(self):
        """"""
        rival = next(r for r in self.section(self.page('market'), 'rivals')['rows'] if r['competitor'] == 'seoudi')
        opened = self.drill(rival['drills']['all'])
        self.assertIn('Seoudi', opened['title'])
        self.assertTrue(opened['rows'])
        self.assertEqual({r['competitor_id'] for r in opened['rows']}, {'seoudi'})

    def _untaxed(self):
        cnx = psycopg2.connect(self.dsn)
        cnx.cursor().execute("UPDATE item SET tax_id = NULL WHERE item_id = 900")
        cnx.cursor().execute("DELETE FROM item_class WHERE level = 'tax' AND class_id = 93")
        cnx.commit()
        cnx.close()
        self.env['retail.smart.sales.page.cache'].sudo().search([]).unlink()

    def _giza(self):
        return self.env['retail.sales.store'].search([('sto_id', '=', 3)]).department_id.id

    def test_a_stale_price_is_flagged_not_compared(self):
        page = self.page('market')
        sugar = self.rows(page)[500, 'carrefour', None]
        self.assertTrue(sugar['stale'])
        self.assertEqual((sugar['gap'], sugar['gap_pct'], sugar['verdict'], sugar['tone']),
                         (None, None, "Stale", 'warn'))
        self.assertEqual(sugar['seen_on'], D_STALE.isoformat())
        self.assertEqual(self.kpi(page, 'stale')['value'], 2)        # and Spinneys' oil
        self.assertEqual(self.drill(self.kpi(page, 'stale')['drill'])['total'], 2)
        # Carrefour: oil compared and cheaper there by 9.4%, the stale sugar in neither figure.
        carrefour = self.rival(page, 'carrefour')
        self.assertEqual((carrefour['dearer'], carrefour['cheaper'], carrefour['compared'], carrefour['average']),
                         (1, 0, 1, 9.4))
        self.assertIn('9.4%', carrefour['headline'])
        self.assertEqual(self.drill(carrefour['drills']['dearer'])['total'], 1)
        # Spinneys' only price is stale: nothing compared.
        self.assertEqual((self.rival(page, 'spinneys')['compared'], self.rival(page, 'spinneys')['average']), (0, None))

    @staticmethod
    def rival(page, code):
        return next(r for r in next(s for s in page['sections'] if s['key'] == 'rivals')['rows']
                    if r['competitor'] == code)

    def test_every_card_opens_what_it_counts_and_rows_follow_our_sales(self):
        page = self.page('market')
        for kpi in page['kpis']:
            if kpi['drill']:
                self.assertEqual(self.drill(kpi['drill'])['total'], kpi['value'], kpi['key'])
        seoudi = self.rival(page, 'seoudi')
        self.assertEqual((seoudi['dearer'], seoudi['compared']), (2, 2))
        for kind in ('cheaper', 'dearer'):
            self.assertEqual(self.drill(seoudi['drills'][kind])['total'], seoudi[kind], kind)
        # Sold from 1 to 3 October: oil 900 228, sugar 140 (120 - 10 in Zayed, 30 in the new store), oil
        # 600 none.
        ids = [r['item_id'] for r in self.section(page, 'prices')['rows']]
        self.assertEqual(list(dict.fromkeys(ids)), [900, 500, 600])
        self.assertEqual([r['item'] for r in self.section(page, 'stores')['rows']],
                         ['زيت عباد الشمس كريستال 1 لتر', 'سكر', 'زيت عباد'])
        sales = next(r for r in self.section(page, 'prices')['rows'] if r['item_id'] == 900)
        self.assertEqual(sales['sales'], 228.0)

    def test_every_store_side_by_side(self):
        section = self.section(self.page('market'), 'stores')
        labels = [label for key, label, _k in section['columns'] if key.startswith('shop_')]
        self.assertEqual(labels, ["Retail Chain", 'Carrefour Egypt', 'Seoudi', 'Spinneys Egypt'])
        oil = next(r for r in section['rows'] if r['item'] == 'زيت عباد')
        # 35 here, 32 at Carrefour, 30 at Seoudi; Spinneys' 29 is stale: an empty cell, not a price.
        self.assertEqual((oil['shop_retail'], oil['shop_carrefour'], oil['shop_seoudi'], oil['shop_spinneys']),
                         (35.0, 32.0, 30.0, None))
        self.assertEqual(oil['badges'], {'shop_spinneys': "stale"})
        self.assertEqual((oil['cheapest_store'], oil['cheapest'], oil['dearest_store'], oil['dearest']),
                         ('Seoudi', 30.0, "Retail Chain", 35.0))
        self.assertEqual((oil['spread'], oil['spread_pct'], oil['rank'], oil['our_gap'], oil['our_gap_pct']),
                         (5.0, 16.7, 3, 5.0, 16.7))
        self.assertEqual(oil['tones'], {'shop_seoudi': 'good', 'shop_retail': 'bad'})
        # The prices open nothing: they are not sums. The row opens the item at every price.
        self.assertIsNone(oil['drills']['shop_seoudi'])
        self.assertEqual(oil['drill']['kind'], 'market_prices')
        # Sugar: only our price is current, so nothing to rank against and no spread.
        sugar = next(r for r in section['rows'] if r['item'] == 'سكر')
        self.assertEqual((sugar['shop_retail'], sugar['rank'], sugar['spread']), (12.0, 1, None))
        self.assertEqual(sugar['badges'], {'shop_carrefour': "stale", 'shop_seoudi': "none", 'shop_spinneys': "none"})
        self.assertIn('rank', section['print'])
        self.assertNotIn('our_gap', section['print'])

    def test_a_site_that_turned_the_collector_away_shows_its_prices_stale(self):
        cnx = psycopg2.connect(self.dsn)
        cur = cnx.cursor()
        cur.execute("INSERT INTO market_run (status, finished_at) VALUES ('ok', now()) RETURNING run_id")
        run_id = cur.fetchone()[0]
        cur.execute("INSERT INTO market_run_source (run_id, competitor_id, source, status, message) VALUES "
                    "(%s, 'seoudi', 'site', 'blocked', 'answered 429: the site turned us away')", (run_id,))
        cnx.commit()
        cnx.close()
        self.addCleanup(self._unblock, run_id)
        page = self.page('market')
        rows = self.rows(page)
        oil = rows[600, 'seoudi', None]
        self.assertEqual((oil['stale'], oil['gap'], oil['verdict']),
                         (True, None, "Stale: the site turned the collector away"))
        self.assertIn('429', oil['titles']['verdict'])
        # Its price from a staff check is not the site's, and stays current.
        self.assertFalse(rows[900, 'seoudi', None]['stale'])
        status = next(r for r in self.section(page, 'collection')['rows'] if r['competitor'] == 'Seoudi')
        self.assertEqual((status['status'], status['tone']), ("Turned the collector away", 'bad'))
        notes = [n['text'] for n in self.section(page, 'advice')['items']]
        self.assertTrue(any('Seoudi turned the price collector away' in n and '429' in n for n in notes), notes)

    def test_a_run_that_stopped_says_why_in_words(self):
        """Tester, the cell printed the collector's own exception."""
        reason = self.env['retail.smart.sales']._market_reason(
            'stopped', "TimeoutError: The read operation timed out; 0 linked page(s), 665 new or "
                       "oldest, 27 sitemap(s); 8 http_400, 657 ok")
        self.assertEqual(reason, "Stopped early: the site stopped answering. 657 pages answered, "
                                 "8 returned an error.")
        self.assertNotIn('Error', reason)

    def test_what_the_collector_pulled_is_shown_night_by_night(self):
        """a report of what each competitor's site gave, among the reports."""
        cnx = psycopg2.connect(self.dsn)
        cur = cnx.cursor()
        cur.execute("INSERT INTO market_run (status, finished_at) VALUES ('ok', now()) RETURNING run_id")
        run_id = cur.fetchone()[0]
        cur.execute("INSERT INTO market_run_source (run_id, competitor_id, source, status, pages, prices_read, "
                    "prices_new, message) VALUES (%s, 'carrefour', 'site', 'ok', 50, 25, 20, "
                    "'0 linked page(s), 50 new or oldest, 0 sitemap(s); 25 no_price, 25 ok'), "
                    "(%s, 'seoudi', 'site', 'blocked', 3, 0, 0, 'answered 429')", (run_id, run_id))
        cnx.commit()
        cnx.close()
        self.addCleanup(self._unblock, run_id)
        nights = self.section(self.page('market'), 'nights')
        carrefour = next(r for r in nights['rows'] if r['competitor'] == 'Carrefour Egypt')
        self.assertEqual((carrefour['pages'], carrefour['prices'], carrefour['new'], carrefour['no_price']),
                         (50, 25, 20, 25))
        self.assertEqual((carrefour['message'], carrefour['tone']), ('', None))
        seoudi = next(r for r in nights['rows'] if r['competitor'] == 'Seoudi')
        self.assertEqual((seoudi['message'], seoudi['tone']),
                         ("Stopped: the site turned the collector away.", 'bad'))
        self.assertFalse(any(r['status'] == "Off" for r in nights['rows']), "a site that is off is left out")
        # Linked by barcode as well as by name: Carrefour's oil and sugar by their barcodes; Seoudi's
        # oil 600 by its barcode and its 900 by the name approved.
        self.assertEqual((carrefour['linked'], seoudi['linked']), (2, 2))

    def _unblock(self, run_id):
        cnx = psycopg2.connect(self.dsn)
        cnx.cursor().execute("DELETE FROM market_run_source WHERE run_id = %s", (run_id,))
        cnx.cursor().execute("DELETE FROM market_run WHERE run_id = %s", (run_id,))
        cnx.commit()
        cnx.close()

    def test_the_items_shoppers_know_the_price_of_as_an_index(self):
        # Oil 900 on two sale invoices in Zayed in October, oil 600 on one: the two bought most often.
        cnx = psycopg2.connect(self.dsn)
        cur = cnx.cursor()
        for sth, item, price in ((9001, 900, 80), (9002, 900, 80), (9003, 600, 35)):
            cur.execute("INSERT INTO invoice_line (month, sth_id, line_no, business_day, sto_id, doc_type, item_id, "
                        "unit_id, qty, unit_factor, price, cost, net_value) "
                        "VALUES (%s, %s, 1, %s, 2, 51, %s, 1, 1, 1, %s, 0, %s)",
                        (f'{D_OCT:%y_%m}', sth, D_OCT, item, price, price))
        cnx.commit()
        cnx.close()
        self.addCleanup(self._unsell)
        kvi = self.section(self.page('market'), 'kvi')
        # Seoudi: 78 + 30 for our 80 + 35, 94; Carrefour 32 for our 35, 91. Spinneys' price is stale.
        self.assertEqual([(r['label'], r['value'], r['tone']) for r in kvi['rows']],
                         [('Seoudi', 94, 'bad'), ('Carrefour Egypt', 91, 'bad')])
        self.assertIn('2 items', kvi['rows'][0]['note'])
        for row in kvi['rows']:
            opened = self.drill(row['drill'])['rows']
            self.assertEqual(round(sum(r['price'] for r in opened) / sum(r['price_today'] for r in opened) * 100),
                             row['value'])
        # Only the item bought most often: oil 900 at Seoudi, 78 for our 80. The page kept is dropped.
        self.env['retail.smart.sales.page.cache'].sudo().search([]).unlink()
        with patch('odoo.addons.retail_smart_sales.models.features.charts.KVI_ITEMS', 1):
            kvi = self.section(self.page('market'), 'kvi')
        self.assertEqual([(r['label'], r['value']) for r in kvi['rows']], [('Seoudi', 98)])

    def _unsell(self):
        cnx = psycopg2.connect(self.dsn)
        cnx.cursor().execute("DELETE FROM invoice_line WHERE sth_id IN (9001, 9002, 9003)")
        cnx.commit()
        cnx.close()

    def test_an_item_at_a_time_and_zaki_says_what_the_page_is(self):
        page = self.page('market')
        # Oil 600: 35 here, Seoudi 30 and Carrefour 32 (Spinneys' 29 stale); oil 900: 80 here, Seoudi 78.
        # Sugar has only a stale price: not compared.
        self.assertEqual([(self.kpi(page, k)['value'], self.kpi(page, k)['band'])
                          for k in ('items_cheaper', 'items_dearer', 'items_same')],
                         [(0, 'Summary'), (2, 'Summary'), (0, 'Summary')])
        dearer = self.drill(self.kpi(page, 'items_dearer')['drill'])
        self.assertEqual([(r['item_id'], r['cheapest_store'], r['cheapest'], r['gap'], r['rank']) for r in dearer['rows']],
                         [(900, 'Seoudi', 78.0, 2.0, 2), (600, 'Seoudi', 30.0, 5.0, 3)])
        # The risk: oil 900 sold in the period and is dearer; oil 600 sold nothing.
        risk = self.section(page, 'risk')
        self.assertEqual(risk['span'], 6)
        self.assertIn('زيت عباد الشمس كريستال 1 لتر', risk['items'][0]['text'])
        # Every item compared as a card, the page opening on those where we are dearer.
        cards = self.section(page, 'market_items')
        self.assertEqual(cards['filter_default'], "We are dearer")
        self.assertEqual([(c['value'], c['count']) for c in cards['filter_values']],
                         [("We are dearer", 2), ("Old prices", 1)])
        self.assertEqual([r['item_id'] for r in cards['rows']], [600, 900, 500])
        # Opened, a card says what the item sold in the last 30 days and where it ranks; Zaki reads it.
        oil = next(r for r in cards['rows'] if r['item_id'] == 900)
        self.assertEqual(oil['sales30'], 228.0)
        self.assertTrue(oil['rank_text'])
        self.assertIn('Seoudi', oil['zaki'])
        self.assertTrue(all(kpi['ai'] for kpi in page['kpis']))
        # A card a competitor, «+ Add a competitor» last; Zaki opens the page with what it is.
        rivals = self.section(page, 'rivals')
        self.assertEqual([r['competitor'] for r in rivals['rows']], ['carrefour', 'seoudi', 'spinneys'])
        self.assertEqual(rivals['add']['action'], 'retail_smart_sales.action_retail_sales_market_upload')
        self.assertTrue(page['intro']['title'])
        self.assertEqual([s['state'] for s in page['intro']['steps']], ['done', 'done', 'now'])
        self.assertEqual(page['intro']['steps'][1]['tab'], 'links')
        # Four tabs: the comparison first, the links, the offers (none now, said in their tab), and the tables.
        self.assertEqual([t['id'] for t in page['tabs']], ['compare', 'links', 'market_offers', 'details'])
        self.assertEqual({s['key']: s['tab'] for s in page['sections']}['stores'], 'details')
        self.assertEqual({k['tab'] for k in page['kpis']}, {'compare'})
        # When each competitor's prices were pulled: from a file, its newest day.
        self.assertEqual([(r['competitor'], r['at']) for r in page['market_pulled']],
                         [('carrefour', D_OCT.isoformat()), ('seoudi', LAST.isoformat()),
                          ('spinneys', D_STALE.isoformat())])

    def test_an_offer_and_an_opportunity(self):
        # Metro: sugar at 14, oil 600 at 40 on offer (45 before).
        cnx = psycopg2.connect(self.dsn)
        cur = cnx.cursor()
        fill_market(cur, [('metro', 'metro-sugar', 'سكر', '1 كجم', '06281009876543', LAST, 14),
                          ('metro', 'metro-oil', 'زيت عباد', '1 لتر', '06281006666666', LAST, 40)],
                    competitors=[('metro', 'Metro Markets')])
        cur.execute("UPDATE market_price SET regular_price = 45 WHERE product_key = 'metro-oil'")
        cur.execute("UPDATE market_competitor SET area = 'وسط القاهرة' WHERE competitor_id = 'metro'")
        cnx.commit()
        cnx.close()
        self.addCleanup(self._unmetro)
        # The page kept for this backup was built before Metro's prices.
        self.env['retail.smart.sales.page.cache'].sudo().search([]).unlink()
        page = self.page('market')
        self.assertEqual(self.kpi(page, 'items_cheaper')['value'], 1)
        # Metro's oil is an offer: under «Competitors' offers», never set against ours.
        offers = self.section(page, 'market_offers')
        self.assertEqual([(r['item_id'], r['competitor_id'], r['price'], r['regular_price'], r['discount_pct'])
                          for r in offers['rows']], [(600, 'metro', 40.0, 45.0, 11.1)])
        self.assertEqual(self.rows(page)[600, 'metro', None]['verdict'], "On offer: not compared")
        self.assertEqual(self.drill(page['market_offer_count'][1])['total'], 1)
        self.assertEqual(page['tab_badges']['market_offers'], 1)
        self.assertEqual([t['id'] for t in page['tabs']], ['compare', 'links', 'market_offers', 'details'])
        sugar = next(r for r in self.drill(self.kpi(page, 'items_cheaper')['drill'])['rows'] if r['item_id'] == 500)
        # 12 here against Metro's 14: 2 under (-14.3%), room to 13.50 under Metro and still the cheapest.
        self.assertEqual((sugar['cheapest'], sugar['gap'], sugar['room'], sugar['area']),
                         (14.0, -2.0, 1.5, 'وسط القاهرة'))
        opportunity = self.drill(self.kpi_drill(page, 'opportunity'))
        self.assertEqual([r['item_id'] for r in opportunity['rows']], [500])
        # As printed: the price to ask 0.50 under Metro's, the gap in pounds and never below zero, under
        # Metro's price who it is, how old and how many we beat; the gain a month.
        sugar = opportunity['rows'][0]
        self.assertEqual((sugar['suggested'], sugar['gap_word']), (13.5, "Cheaper by 2.00 EGP"))
        self.assertTrue(sugar['subs']['cheapest'].startswith('Metro Markets · Price seen'), sugar['subs'])
        self.assertTrue(sugar['subs']['cheapest'].endswith("Cheaper than the only competitor"), sugar['subs'])
        self.assertGreater(sugar['monthly_gain'], 0)
        facts = {f['key']: f['value'] for f in opportunity['facts']}
        self.assertEqual((facts['count'], facts['monthly_gain']), (1, sugar['monthly_gain']))
        self.assertTrue(facts['oldest'].startswith("Price seen"))
        keys = [c[0] for c in opportunity['columns']]
        self.assertEqual([k for k in opportunity['print'] if k in keys], opportunity['print'])
        self.assertIn('0.50', opportunity['sub'])
        metro = self.rival(page, 'metro')
        self.assertEqual((metro['name'], metro['area'], metro['cheaper'], metro['dearer']),
                         ('Metro Markets', 'وسط القاهرة', 1, 0))
        notes = [n['text'] for n in self.section(page, 'advice')['items']]
        self.assertTrue(any('سكر' in n and 'could rise' in n for n in notes), notes)
        self.assertTrue(any("Competitors' offers" in n for n in notes), notes)

    def kpi_drill(self, page, kind):
        return next(n['drill'] for n in self.section(page, 'advice')['items']
                    if n['drill'] and n['drill']['params'].get('filter') == kind)

    def _unmetro(self):
        cnx = psycopg2.connect(self.dsn)
        cur = cnx.cursor()
        cur.execute("DELETE FROM market_price WHERE competitor_id = 'metro'")
        cur.execute("DELETE FROM market_product WHERE competitor_id = 'metro'")
        cur.execute("DELETE FROM market_run_source WHERE competitor_id = 'metro'")
        cur.execute("DELETE FROM market_competitor WHERE competitor_id = 'metro'")
        cnx.commit()
        cnx.close()

    def test_a_department_shows_every_item_against_every_competitor(self):
        """
        طعام (31) holds oil 600 and 900, sugar and the cheddar no competitor sells."""
        page = self.page('market', market_dept=31)
        self.assertEqual(page['market_filters']['dept'], 31)
        self.assertEqual([d['name'] for d in page['market_filters']['depts']], ['طعام', 'مجمد'])
        self.assertEqual([r['name'] for r in page['market_filters']['rivals']],
                         ['Carrefour Egypt', 'Seoudi', 'Spinneys Egypt'])
        section = self.section(page, 'market_items')
        self.assertEqual(section['cards']['page_size'], 24)
        self.assertEqual([label for key, label, _k in section['cards']['facts']],
                         ['Carrefour Egypt', 'Seoudi', 'Spinneys Egypt'])
        # The biggest gap first: oil 600 (35 against Seoudi's 30), oil 900 (80 against 78); then sugar with
        # only Carrefour's stale price, then the cheddar with none.
        self.assertEqual([r['item_id'] for r in section['rows']], [600, 900, 500, 700])
        oil = section['rows'][0]
        self.assertEqual((oil['price_today'], oil['shop_carrefour'], oil['shop_seoudi'], oil['shop_spinneys']),
                         (35.0, 32.0, 30.0, None))
        self.assertEqual((oil['tone'], oil['gap_pct'], oil['badges']), ('bad', 16.7, {'shop_spinneys': "stale"}))
        self.assertEqual(oil['tones'], {'shop_carrefour': 'bad', 'shop_seoudi': 'bad'})
        self.assertIn('Seoudi', oil['verdict'])
        self.assertIn('5.00', oil['verdict'])
        sugar, cheddar = section['rows'][2:]
        self.assertEqual((sugar['tone'], sugar['shop_carrefour'], sugar['badges']), ('warn', None, {'shop_carrefour': "stale"}))
        self.assertEqual((cheddar['price_today'], cheddar['tone'], cheddar['shop_seoudi']), (10.0, None, None))
        self.assertIn('Their products and ours', cheddar['verdict'])
        # A price is not a sum: no figure opens a list. The card opens the item at every competitor's price,
        # or, with none, what was sold of it.
        self.assertTrue(all(value is None for value in oil['drills'].values()))
        self.assertEqual(self.drill(oil['drill'])['total'], 3)
        self.assertEqual(cheddar['drill']['kind'], 'item')
        # The cards above count the department alone, and each opens what it counts.
        self.assertEqual(sum(self.rival(page, c)['compared'] for c in ('carrefour', 'seoudi', 'spinneys')), 3)
        for kpi in page['kpis']:
            if kpi['drill']:
                self.assertEqual(self.drill(kpi['drill'])['total'], kpi['value'], kpi['key'])

    def test_one_competitor_alone(self):
        page = self.page('market', market_dept=31, market_rival='seoudi')
        self.assertEqual([r['competitor'] for r in self.section(page, 'rivals')['rows']], ['seoudi'])
        self.assertEqual(self.rival(page, 'seoudi')['compared'], 2)
        for kpi in page['kpis']:
            if kpi['drill']:
                self.assertEqual(self.drill(kpi['drill'])['total'], kpi['value'], kpi['key'])
        section = self.section(page, 'market_items')
        self.assertEqual([key for key, _l, _k in section['cards']['facts']], ['shop_seoudi'])
        # Seoudi has no sugar: sugar and the cheddar have no price of it, by name after the two compared.
        self.assertEqual([r['item_id'] for r in section['rows']], [600, 900, 700, 500])
        # Without a department: the competitor's items of every department, those compared as cards.
        page = self.page('market', market_rival='carrefour')
        self.assertEqual({r['competitor_id'] for r in self.section(page, 'prices')['rows']}, {'carrefour'})
        self.assertEqual([r['item_id'] for r in self.section(page, 'market_items')['rows']], [600, 500])

    def test_an_item_looked_up_by_name_or_barcode(self):
        page = self.page('market', market_search='زيت')
        self.assertEqual(page['market_filters']['search'], 'زيت')
        self.assertEqual(sorted(r['item_id'] for r in self.section(page, 'market_items')['rows']), [600, 900])
        page = self.page('market', market_search='6281005555555')
        self.assertEqual([r['item_id'] for r in self.section(page, 'market_items')['rows']], [700])

    def test_a_department_with_no_competitor_price(self):
        page = self.page('market', market_dept=30)
        self.assertEqual(page['kpis'], [])
        self.assertIn('department', self.section(page, 'prices')['empty'])
        reva = self.section(page, 'market_items')['rows']
        self.assertEqual([(r['item_id'], r['price_today'], r['tone']) for r in reva], [(22773, 105.0, None)])

    def test_zaki_says_where_we_are_dearer(self):
        notes = [n['text'] for n in self.section(self.page('market'), 'advice')['items']]
        self.assertTrue(any('Carrefour Egypt' in n and '1 items' in n for n in notes), notes)
        self.assertTrue(any('Seoudi' in n for n in notes), notes)
        self.assertTrue(any(str(STALE_DAYS) in n for n in notes), notes)


class MarketScreenCase(MarketCase, HttpCase):
    """The page in a real browser, drawn by the screen's own sections: no part of it has a look of
    its own, so what is checked is that it draws, reads in both themes and fits a phone."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.env['retail.sales.market.link']._retail_sync_market_links()
        cls.env['retail.sales.market.link'].search([]).action_approve()

    def _run(self, steps):
        action = self.env.ref('retail_smart_sales.action_smart_sales_market')
        self.browser_js('/odoo/action-%s' % action.id, """(async () => {
            %s
            try {
                await settled();
                %s
                console.log("test successful");
            } catch (error) {
                console.error(error.message);
            }
        })();""" % (PRELUDE, steps), login='admin', timeout=90)


# The ladder: the stores' cells drawn with the tables' own cheapest/dearest colours and badges.
LADDER = """
    // The page opens on the comparison: a card a competitor, and «+ Add a competitor» last.
    await until("the competitor cards", () => $(".gss_rival_add"));
    check("a card a competitor", $$(".gss_rival:not(.gss_rival_add)").length === 3);
    // The tables are the last tab. The administrator reads Arabic: the table is found by what only it
    // has, a cheapest cell.
    $$(".gss_page_tabs button").at(-1).click();
    const card = await until("the stores table", () => $$(".gss_card").find((c) => c.querySelector("td.gss_cell_good")));
    check("the dearest store is red", card.querySelector("td.gss_cell_bad"));
    check("a missing price says so", [...card.querySelectorAll("td.gss_badge_cell")].some((td) => td.textContent.trim()));
"""
DARK = """
    const rgb = (color) => color.match(/[\\d.]+/g).map(Number);
    const opaque = (el) => {
        for (; el; el = el.parentElement) {
            const [r, g, b, a] = rgb(getComputedStyle(el).backgroundColor);
            if (a === undefined || a > 0.5) {
                return [r, g, b];
            }
        }
        return [255, 255, 255];
    };
    const luminance = ([r, g, b]) => [r, g, b]
        .map((v) => (v /= 255) <= 0.03928 ? v / 12.92 : ((v + 0.055) / 1.055) ** 2.4)
        .reduce((sum, v, i) => sum + v * [0.2126, 0.7152, 0.0722][i], 0);
    const contrast = (el) => {
        const [a, b] = [luminance(rgb(getComputedStyle(el).color)), luminance(opaque(el))];
        return (Math.max(a, b) + 0.05) / (Math.min(a, b) + 0.05);
    };
"""


@tagged('post_install', '-at_install')
class TestMarketScreen(MarketScreenCase):

    def test_the_page_draws_in_the_light(self):
        self._run(LADDER)

    def test_the_page_reads_in_the_dark(self):
        with patch.object(type(self.env['ir.http']), 'color_scheme', lambda model: 'dark'):
            self._run(LADDER + DARK + """
                check("the page is dark", luminance(opaque($(".gss_scroll"))) < 0.1);
                const cell = card.querySelector("td");
                check("a table cell reads in the dark (" + contrast(cell).toFixed(2) + ")", contrast(cell) >= 4.5);
            """)


@tagged('post_install', '-at_install')
class TestMarketPhone(MarketScreenCase):
    browser_size = '390x844'
    touch_enabled = True

    def test_the_page_fits_a_phone(self):
        # A wide table scrolls inside its own card, as every table of the screen does: the page never does.
        self._run(LADDER + """
            check("the page does not scroll sideways",
                  document.documentElement.scrollWidth <= window.innerWidth + 1);
            check("the table scrolls in its card", card.scrollWidth >= card.clientWidth);
        """)


@tagged('post_install', '-at_install')
class TestMarketEmpty(SalesMirrorCase):
    """tests/common.py's chain with the collector's tables, no price in them and no file dropped."""

    def reason(self):
        page = self.page('market')
        self.assertEqual(page['kpis'], [])
        return self.section(page, 'prices')['empty']

    def test_no_price_says_drop_a_file(self):
        """Nothing collected and no file dropped: the page says where to drop one, not how the branch
        machine's collector works."""
        self.assertIn("drop a competitor's price file", self.reason())

    def test_no_links_to_suggest_without_prices(self):
        self.assertEqual(self.env['retail.sales.market.link']._retail_sync_market_links(),
                         {'new': 0, 'refreshed': 0, 'gone': 0})
