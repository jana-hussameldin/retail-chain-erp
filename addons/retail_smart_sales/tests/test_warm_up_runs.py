"""The runs of the warm-up, which works the pages out after a sync (models/core/cache.py `_cron_warm`):
where one stops, and what the next one takes up."""
from unittest.mock import patch

import psycopg2

from odoo.tests import tagged
from odoo.tests.common import new_test_user

from ..models.core.cache import WARM_PERIODS
from ..models.core.model import LIVE, PAGES
from ..models.core.sql import READS_KEPT
from .test_page_cache import CACHE, SALES_MODEL, PageCacheCase


@tagged('post_install', '-at_install')
class TestWarmUpRuns(PageCacheCase):

    def test_a_warm_up_that_has_had_its_time_lets_the_other_crons_in(self):
        """The server has one cron worker, and a sync's pages held it past its 20 minutes, the
        attendance crons waiting behind them. Each run works pages out for
        WARM_BUDGET seconds, notes where it stopped and calls itself again; the next run takes it up
        there, and no page is worked out twice. A run stops between periods, never within one: its
        pages share what the period read."""
        self.env['res.lang']._activate_lang('ar_001')
        new_test_user(self.env, login='gss_warm_arabic', lang='ar_001',
                      groups='base.group_user,base.group_system')
        Param = self.env['ir.config_parameter'].sudo()
        Param.set_param('retail_smart_sales.warmed_sync', '')
        cron = self.env.ref('retail_smart_sales.cron_warm_pages')
        # Odoo drops a trigger for a cron switched off.
        cron.active = True
        worked = []
        real = type(self.env['retail.smart.sales'])._built_page

        def counting(model, page, part, cur, p, *args, **kwargs):
            worked.append((page, p['period'], model.env.lang, model.env.uid))
            return real(model, page, part, cur, p, *args, **kwargs)
        runs = 0
        each_run = []
        # A budget run out at once: one period a run, every page of it in every language.
        with self.committing(), patch(CACHE + '.WARM_BUDGET', -1), \
                patch(SALES_MODEL + '._built_page', counting):
            while not Param.get_param('retail_smart_sales.warmed_sync') and runs < 500:
                triggers = self.env['ir.cron.trigger'].search_count([('cron_id', '=', cron.id)])
                before = len(worked)
                self.env['retail.smart.sales']._cron_warm()
                each_run.append(worked[before:])
                runs += 1
                if not Param.get_param('retail_smart_sales.warmed_sync'):
                    self.assertEqual(self.env['ir.cron.trigger'].search_count([('cron_id', '=', cron.id)]),
                                     triggers + 1, "a run that stopped calls itself again")
        # A page is worked out once for each kind of reader and language it is kept for
        # (cache.py `_retail_warm_readers`): the same steps in every period.
        languages = {lang for _page, _period, lang, _uid in worked}
        self.assertGreater(len(languages), 1)
        self.assertEqual(runs, len(WARM_PERIODS))
        per_period = {(page, lang, uid) for page, _period, lang, uid in each_run[0]}
        for done in each_run:
            self.assertEqual(len({period for _page, period, _lang, _uid in done}), 1, "one period a run")
            self.assertEqual({(page, lang, uid) for page, _period, lang, uid in done}, per_period,
                             "a run stopped within a period")
        self.assertEqual(len(worked), len(set(worked)), "a page was worked out twice")
        self.assertEqual({page for page, _period, _lang, _uid in worked}, {p for p in PAGES if p not in LIVE})
        self.assertEqual({period for _page, period, _lang, _uid in worked}, set(WARM_PERIODS))
        self.assertFalse(Param.get_param('retail_smart_sales.warm_stopped'))

    def test_a_warm_up_taken_up_again_skips_no_page_people_open(self):
        """The pages people open are asked for afresh by each run. Taken up again by its place in the
        list, a run skipped a page whenever one before it had left the list meanwhile, and its
        previous one was dropped with the others."""
        reader = new_test_user(self.env, login='gss_cache_again', groups='base.group_user,ar_hr.group_ceo')
        asked = [{'period': 'custom', 'date_from': f'2026-09-0{day}', 'date_to': '2026-09-15', 'branch_ids': []}
                 for day in (1, 2, 3)]
        for filters in asked:
            self.built('departments', filters, user=reader)
        Param, Sales = self.env['ir.config_parameter'].sudo(), self.env['retail.smart.sales']
        with self.new_sync(), self.committing(), patch(CACHE + '.WARM_PERIODS', ()), \
                patch(CACHE + '.WARM_BUDGET', -1):
            Param.set_param('retail_smart_sales.warmed_sync', '')
            Sales._cron_warm()
            self.assertTrue(Param.get_param('retail_smart_sales.warm_stopped'), "one set of days a run")
            # The first leaves the list before the next run.
            self.env.cr.execute("""UPDATE retail_smart_sales_page_cache
                SET asked_at = asked_at - interval '4 days' WHERE asked LIKE %s""", ('%2026-09-01%',))
            for _run in range(5):
                Sales._cron_warm()
            self.assertTrue(Param.get_param('retail_smart_sales.warmed_sync'), "the runs come to an end")
            self.assertFalse(Param.get_param('retail_smart_sales.warm_tried'))
            for filters in asked[1:]:
                _page, worked = self.built('departments', filters, user=reader)
                self.assertFalse(worked, f"skipped by the warm-up: {filters['date_from']}")

    def test_a_sync_that_starts_halfway_stops_the_warm_up(self):
        """Once the agent writes the mirror again, what a run reads is half a sync: the run stops
        and leaves the pages to the next sync's. The sync's state is read every time, never from
        the reads the run keeps for its pages (core/sql.py FRESH), or the run would not see it."""
        Param = self.env['ir.config_parameter'].sudo()
        Param.set_param('retail_smart_sales.warmed_sync', '')
        Model = type(self.env['retail.smart.sales'])
        real = Model.get_page
        cnx = psycopg2.connect(self.dsn)
        asked = []

        def a_sync_starts_after_the_first_page(model, page, filters=None, part=None):
            asked.append(page)
            if len(asked) == 2:
                cnx.cursor().execute("INSERT INTO sync_run (status) VALUES ('running')")
                cnx.commit()
            return real(model, page, filters, part)
        try:
            with self.committing(), \
                    patch.object(Model, 'get_page', a_sync_starts_after_the_first_page):
                self.env['retail.smart.sales']._cron_warm()
        finally:
            cnx.cursor().execute("DELETE FROM sync_run WHERE status = 'running'")
            cnx.commit()
            cnx.close()
        self.assertLess(len(asked), 6, "the run went on through a sync")
        self.assertFalse(Param.get_param('retail_smart_sales.warmed_sync'))
        self.assertFalse(Param.get_param('retail_smart_sales.warm_stopped'))

    def test_the_warm_up_keeps_what_it_read_through_its_commits(self):
        """The run commits each page, and Odoo empties cr.cache at every commit: what the period read
        is handed to each page again. Lost with the first page's commit, every page and language read
        the mirror again, and the month alone passed the cron worker's 20 minutes."""
        self.env['res.lang']._activate_lang('ar_001')
        new_test_user(self.env, login='gss_reads_arabic', lang='ar_001',
                      groups='base.group_user,base.group_system')
        self.env['ir.config_parameter'].sudo().set_param('retail_smart_sales.warmed_sync', '')
        real = type(self.env['retail.smart.sales'])._built_page
        cache = self.env.cr.cache
        built = []

        def kept(reads):
            return None if reads is None else sum(len(statements) for statements in reads.values())

        def reading(model, page, part, cur, p, *args, **kwargs):
            before = kept(cache.get(READS_KEPT))
            data = real(model, page, part, cur, p, *args, **kwargs)
            built.append((p['period'], page, model.env.lang, before, kept(cache.get(READS_KEPT))))
            return data
        with self.committing(), patch(SALES_MODEL + '._built_page', reading):
            self.env['retail.smart.sales']._cron_warm()
        self.assertGreater(len({lang for _period, _page, lang, _before, _after in built}), 1)
        read = {}
        for period, page, lang, before, after in built:
            self.assertIsNotNone(before, f"{page} ({period}, {lang}) had nothing of what the run read")
            if (period, page) in read:
                self.assertEqual(after, before, f"{page} ({period}) read the mirror again in {lang}")
            else:
                read[period, page] = after - before
        self.assertGreater(sum(read.values()), 5)
        self.assertNotIn(READS_KEPT, cache)
