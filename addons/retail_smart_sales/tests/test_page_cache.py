"""The pages kept until the next sync, for every worker."""
import contextlib
from datetime import timedelta
from unittest.mock import patch

import psycopg2

from odoo.tests import tagged
from odoo.tests.common import new_test_user

from ..models.core.model import LIVE, PAGES
from ..models.core.sql import READS_KEPT
from .common import SalesMirrorCase

SALES_MODEL = 'odoo.addons.retail_smart_sales.models.core.model.RetailSmartSales'
CACHE = 'odoo.addons.retail_smart_sales.models.core.cache'


class PageCacheCase(SalesMirrorCase):

    def setUp(self):
        super().setUp()
        self.env.cr.execute("DELETE FROM retail_smart_sales_page_cache")

    def built(self, page, filters=None, user=None):
        """The page, and whether it was worked out rather than read back."""
        Sales = self.env['retail.smart.sales']
        if user:
            # In the reader's own language, as the screen asks: with_user alone keeps the test's.
            Sales = Sales.with_user(user).with_context(lang=user.lang)
        real = type(Sales)._built_page
        calls = []

        def counting(model, *args, **kwargs):
            calls.append(1)
            return real(model, *args, **kwargs)
        with patch(SALES_MODEL + '._built_page', counting):
            data = Sales.get_page(page, {'period': 'month', **(filters or {})})
        return data, bool(calls)

    def committing(self):
        """The cron commits each page, which a test may not: what Odoo's commit leaves of the
        transaction instead, flushed then cleared, cr.cache with it (Transaction.clear). A commit
        that did nothing hid that the warm-up lost what it had read at every page."""
        cr = self.env.cr

        def commit():
            cr.flush()
            cr.clear()
        return patch.object(cr, 'commit', commit)

    @contextlib.contextmanager
    def new_sync(self):
        """A sync run finished now, in the mirror, gone again after the block."""
        cnx = psycopg2.connect(self.dsn)
        try:
            cnx.cursor().execute("INSERT INTO sync_run (status, finished_at) VALUES ('ok', now())")
            cnx.commit()
            yield
        finally:
            cnx.cursor().execute("DELETE FROM sync_run WHERE run_id = (SELECT max(run_id) FROM sync_run)")
            cnx.commit()
            cnx.close()

    def warm_done(self):
        """Note the warm-up as done for the sync and decisions as they are now."""
        Sales = self.env['retail.smart.sales']
        with Sales._cursor() as cur:
            stamp = Sales._warm_stamp(cur)
        self.env['ir.config_parameter'].sudo().set_param('retail_smart_sales.warmed_sync', stamp)

    def kept_syncs(self):
        self.env.cr.execute("SELECT DISTINCT sync_run FROM retail_smart_sales_page_cache ORDER BY 1")
        return [run for run, in self.env.cr.fetchall()]

    @contextlib.contextmanager
    def last_day_closed(self):
        """The mirror's last day with every shift closed, as the first sync after closing finds it."""
        cnx = psycopg2.connect(self.dsn)
        cnx.autocommit = True
        cur = cnx.cursor()
        cur.execute("UPDATE shift SET status = 1 WHERE status = 2 RETURNING ps_id")
        closed = [ps_id for ps_id, in cur.fetchall()]
        try:
            yield
        finally:
            cur.execute("UPDATE shift SET status = 2 WHERE ps_id = ANY(%s)", (closed,))
            cnx.close()


@tagged('post_install', '-at_install')
class TestPageCache(PageCacheCase):

    def test_a_page_is_worked_out_once_until_the_next_sync(self):
        first, worked = self.built('departments')
        self.assertTrue(worked)
        again, worked = self.built('departments')
        self.assertFalse(worked, "read back, not worked out again")
        self.assertEqual(again['kpis'], first['kpis'])

        # Another branch is another page; a new sync is a new page for everything.
        _page, worked = self.built('departments', {'branch_ids': self.env['retail.sales.store'].search([('sto_id', '=', 2)]).department_id.ids})
        self.assertTrue(worked)
        with self.new_sync():
            # Until the warm-up has worked the new sync's pages out, the previous one is shown
            # (test_a_new_sync_shows_the_previous_page_meanwhile); once it has, a page it did not
            # keep is worked out for the new sync.
            self.warm_done()
            _page, worked = self.built('departments')
            self.assertTrue(worked)

    def test_a_new_sync_shows_the_previous_page_meanwhile(self):
        # After each sync the warm-up took 12 to 16 minutes, and the first page it kept dropped the
        # previous sync's: whoever opened the screen meanwhile waited for theirs, three times a
        # working day.
        before, worked = self.built('departments', {'branch_ids': []})
        self.assertTrue(worked)
        self.assertTrue(before['freshness']['last_sale'])
        old_sync = self.kept_syncs()
        with self.new_sync():
            shown, worked = self.built('departments', {'branch_ids': []})
            self.assertFalse(worked, "the reader waited for the new sync's page")
            self.assertEqual(shown['kpis'], before['kpis'], "the previous sync's page")
            # The band says how old it is: the sync it was made of, and no last sale -- the
            # mirror's newest is the new sync's.
            self.assertEqual(shown['freshness']['synced_at'], before['freshness']['synced_at'])
            self.assertIsNone(shown['freshness']['last_sale'])

            # A page the warm-up does not make (a branch) is worked out, as before.
            store = self.env['retail.sales.store'].search([('sto_id', '=', 2)])
            _page, worked = self.built('departments', {'branch_ids': store.department_id.ids})
            self.assertTrue(worked)

            # The warm-up works its pages out itself, never takes the previous, and drops the
            # previous sync's once it has done them all.
            self.env['ir.config_parameter'].sudo().set_param('retail_smart_sales.warmed_sync', '')
            with self.committing():
                self.env['retail.smart.sales']._cron_warm()
            self.assertNotIn(old_sync[0], self.kept_syncs())
            after, worked = self.built('departments', {'branch_ids': []})
            self.assertFalse(worked, "kept by the warm-up for the new sync")
            self.assertTrue(after['freshness']['last_sale'])

    def test_a_sync_that_closes_a_day_shows_the_previous_page_too(self):
        # The days of the period were part of what finds the previous page: the first sync after a
        # day closed moved them, and everybody waited.
        before = {period: self.built('departments', {'period': period, 'branch_ids': []})[0]
                  for period in ('month', 'week')}
        with self.last_day_closed(), self.new_sync():
            for period, page in before.items():
                shown, worked = self.built('departments', {'period': period, 'branch_ids': []})
                self.assertFalse(worked, f"{period}: the reader waited for the new sync's page")
                self.assertEqual(shown['kpis'], page['kpis'])
                # The page says the days it is of, not the new sync's, and nothing is said of days
                # its figures do not hold.
                self.assertEqual(shown['period'], page['period'])
                self.assertIsNone(shown['freshness']['trust'])
            self.warm_done()
            after, worked = self.built('departments', {'branch_ids': []})
            self.assertTrue(worked)
            self.assertGreater(after['period']['end'], before['month']['period']['end'])

    def test_another_day_or_month_is_never_shown_under_the_same_button(self):
        Sales = self.env['retail.smart.sales']
        with Sales._cursor() as cur:
            p = Sales._period(cur, {'period': 'today'})
        month = dict(p, period='month', start=p['start'].replace(day=1))
        for days in (p, month):
            another = dict(days, start=days['start'] - timedelta(days=1))
            self.assertNotEqual(Sales._base_period(days), Sales._base_period(another))

    def test_a_branch_people_open_is_ready_after_the_next_sync(self):
        # A branch's page and chosen days were worked out by the first to open them after every
        # sync: the warm-up made the whole chain's alone.
        reader = new_test_user(self.env, login='gss_cache_branch', groups='base.group_user,ar_hr.group_ceo')
        branch = self.env['retail.sales.store'].search([('sto_id', '=', 2)]).department_id.ids
        asked = [{'branch_ids': branch}, {'period': 'custom', 'date_from': '2026-09-01', 'date_to': '2026-09-15',
                                          'branch_ids': []}]
        before = [self.built('departments', filters, user=reader)[0] for filters in asked]
        Kept = self.env['retail.smart.sales.page.cache']
        self.assertEqual(len(Kept._asked_pages()), 2)
        self.env.cr.execute("UPDATE retail_smart_sales_page_cache SET asked_at = asked_at - interval '1 day'")
        opened = [at for _asked, at in Kept._asked_pages()]
        with self.new_sync():
            for filters, page in zip(asked, before):
                shown, worked = self.built('departments', filters, user=reader)
                self.assertFalse(worked, "the previous sync's page meanwhile")
                self.assertEqual(shown['kpis'], page['kpis'])
            self.assertGreater(min(at for _asked, at in Kept._asked_pages()), max(opened), "opened again now")
            noted = Kept._asked_pages()
            self.env['ir.config_parameter'].sudo().set_param('retail_smart_sales.warmed_sync', '')
            with self.committing():
                self.env['retail.smart.sales']._cron_warm()
            self.assertEqual(len(self.kept_syncs()), 1)
            for filters in asked:
                _page, worked = self.built('departments', filters, user=reader)
                self.assertFalse(worked, f"worked out by the warm-up: {filters}")
            self.assertEqual(Kept._asked_pages(), noted, "the warm-up's own reading is nobody's")

    def test_a_page_nobody_opens_any_more_is_let_go(self):
        branch = self.env['retail.sales.store'].search([('sto_id', '=', 2)]).department_id.ids
        gone = new_test_user(self.env, login='gss_cache_gone', groups='base.group_user,base.group_system')
        self.built('departments', {'branch_ids': branch}, user=gone)
        Sales, Kept = self.env['retail.smart.sales'], self.env['retail.smart.sales.page.cache']
        self.assertEqual(len(Sales._asked_steps()), 1)
        gone.active = False
        self.assertFalse(Sales._asked_steps(), "never worked out as somebody who left")
        self.env.cr.execute("UPDATE retail_smart_sales_page_cache SET asked_at = asked_at - interval '4 days'")
        self.assertFalse(Kept._asked_pages())

    def test_a_page_opened_while_the_agent_writes_is_the_last_sync_s(self):
        # While the agent wrote the mirror, every page was worked out from it on the spot, half a
        # sync and never kept: the owner's page took 103 s, opened during the 14:02 sync, ten
        # minutes every four hours.
        before, worked = self.built('departments')
        self.assertTrue(worked)
        self.env.cr.execute("SELECT count(*) FROM retail_smart_sales_page_cache")
        kept = self.env.cr.fetchone()[0]
        cnx = psycopg2.connect(self.dsn)
        try:
            cnx.cursor().execute("INSERT INTO sync_run (status) VALUES ('running')")
            cnx.commit()
            shown, worked = self.built('departments')
            self.assertFalse(worked, "the reader waited while the agent wrote")
            self.assertEqual(shown['kpis'], before['kpis'], "the last finished sync's page")
            # The band says which sync it is, and no last sale: the mirror's newest is half written.
            self.assertEqual(shown['freshness']['synced_at'], before['freshness']['synced_at'])
            self.assertIsNone(shown['freshness']['last_sale'])

            # A page nobody has kept is worked out from the mirror as it is, and not kept.
            store = self.env['retail.sales.store'].search([('sto_id', '=', 2)])
            _page, worked = self.built('departments', {'branch_ids': store.department_id.ids})
            self.assertTrue(worked)
            self.env.cr.execute("SELECT count(*) FROM retail_smart_sales_page_cache")
            self.assertEqual(self.env.cr.fetchone()[0], kept, "nothing of half a sync is kept")
        finally:
            cnx.cursor().execute("DELETE FROM sync_run WHERE status = 'running'")
            cnx.commit()
            cnx.close()

    def test_an_item_excluded_is_another_page(self):
        # The items most asked for leave the excluded items out (settings/excluded_item.py): a page
        # kept before the administrator listed one would still show it.
        self.built('items')
        _page, worked = self.built('items')
        self.assertFalse(worked)
        excluded = self.env['retail.sales.excluded.item'].create({'item_id': 500, 'name': 'سكر'})
        _page, worked = self.built('items')
        self.assertTrue(worked, "the list changed, the page did")
        excluded.active = False
        _page, worked = self.built('items')
        self.assertFalse(worked, "archived, it is the page kept before the list")

    def test_somebody_who_sees_less_never_reads_a_page_kept_for_more(self):
        self.built('own')
        marketing = new_test_user(self.env, login='gss_cache_marketing',
                                  groups='base.group_user,retail_smart_sales.group_marketing')
        _page, worked = self.built('own', user=marketing)
        self.assertTrue(worked, "a page kept for the administrator is not this person's page")

    def test_the_pages_are_worked_out_after_a_sync_before_anybody_asks(self):
        self.env['ir.config_parameter'].sudo().set_param('retail_smart_sales.warmed_sync', '')
        with self.committing():
            self.env['retail.smart.sales']._cron_warm()
        for page in (p for p in PAGES if p not in LIVE):
            _page, worked = self.built(page, {'branch_ids': []})
            self.assertFalse(worked, f"{page} waited for the first person to open it")
        # In the readers' own language too: the cron runs in English, and a page kept in English
        # alone missed for every Arabic reader.
        self.env['res.lang']._activate_lang('ar_001')
        arabic = new_test_user(self.env, login='gss_cache_arabic', lang='ar_001',
                               groups='base.group_user,base.group_system')
        self.env['ir.config_parameter'].sudo().set_param('retail_smart_sales.warmed_sync', '')
        with self.committing():
            self.env['retail.smart.sales']._cron_warm()
        _page, worked = self.built('departments', {'branch_ids': []}, user=arabic)
        self.assertFalse(worked, "the Arabic reader waited for a page kept in English only")
        # Once a sync: run again, nothing is worked out.
        with patch(SALES_MODEL + '.get_page') as get_page:
            self.env['retail.smart.sales']._cron_warm()
        get_page.assert_not_called()

    def test_the_owner_who_is_no_administrator_finds_his_pages_ready(self):
        # The pages were kept for the superuser alone, who opens the decisions part: the owner and
        # the senior management, who do not, missed on every page and waited 143 and 157 seconds for
        # one.
        self.env['res.lang']._activate_lang('ar_001')
        owner = new_test_user(self.env, login='gss_cache_owner', lang='ar_001',
                              groups='base.group_user,ar_hr.group_ceo')
        marketing = new_test_user(self.env, login='gss_cache_marketing_warm', lang='ar_001',
                                  groups='base.group_user,retail_smart_sales.group_marketing')
        self.env['ir.config_parameter'].sudo().set_param('retail_smart_sales.warmed_sync', '')
        with self.committing():
            self.env['retail.smart.sales']._cron_warm()
        Sales = self.env['retail.smart.sales']
        for user in (owner, marketing):
            for page in Sales.with_user(user)._allowed_pages():
                if page in LIVE:
                    continue
                _page, worked = self.built(page, {'branch_ids': []}, user=user)
                self.assertFalse(worked, f"{user.login} waited for {page}")

    def test_the_parts_are_worked_out_once_for_every_kind_of_reader(self):
        # Another kind of reader is another page, not another reading of the mirror: the parts
        # are kept by whether the reader sees cost, so the owner's pages cost the warm-up little.
        owner = new_test_user(self.env, login='gss_cache_owner_parts',
                              groups='base.group_user,ar_hr.group_ceo')
        Sales = self.env['retail.smart.sales']
        real = type(Sales)._page_departments
        calls = []

        def counting(model, *args, **kwargs):
            calls.append(model.env.uid)
            return real(model, *args, **kwargs)
        with patch.object(type(Sales), '_page_departments', counting), Sales._parts_kept():
            Sales.get_page('departments', {'period': 'month', 'branch_ids': []})
            Sales.with_user(owner).get_page('departments', {'period': 'month', 'branch_ids': []})
        self.assertEqual(len(calls), 1, "the owner's page read the part the administrator's did")

    def test_an_approval_has_the_pages_worked_out_again(self):
        """An approval makes every page another page (model.py `_decisions`): the warm-up works them
        out again on its next run, not at the next sync. Merges and links were approved one morning,
        and every page opened after was worked out on the spot, the owner's page in three and a half
        minutes."""
        Param = self.env['ir.config_parameter'].sudo()
        Param.set_param('retail_smart_sales.warmed_sync', '')
        with self.committing():
            self.env['retail.smart.sales']._cron_warm()
        with patch(SALES_MODEL + '.get_page') as get_page:
            self.env['retail.smart.sales']._cron_warm()
        get_page.assert_not_called()
        self.env['retail.sales.excluded.item'].create({'item_id': 500, 'name': 'سكر'})
        with self.committing():
            self.env['retail.smart.sales']._cron_warm()
        for page in (p for p in PAGES if p not in LIVE):
            _page, worked = self.built(page, {'branch_ids': []})
            self.assertFalse(worked, f"{page} waited for the first person to open it after the approval")

    def test_an_approval_under_a_run_stops_it(self):
        """The parts a run kept were made before the approval: a page made of them under the new key
        would show what was there before it. The run stops; the next one works the pages out."""
        Param = self.env['ir.config_parameter'].sudo()
        Param.set_param('retail_smart_sales.warmed_sync', '')
        Model = type(self.env['retail.smart.sales'])
        real = Model.get_page
        asked = []

        def approved_after_the_first_page(model, page, filters=None, part=None):
            asked.append(page)
            if len(asked) == 1:
                self.env['retail.sales.excluded.item'].create({'item_id': 500, 'name': 'سكر'})
            return real(model, page, filters, part)
        with self.committing(), patch.object(Model, 'get_page', approved_after_the_first_page):
            self.env['retail.smart.sales']._cron_warm()
        self.assertEqual(len(asked), 1, "the run went on under the approval")
        self.assertFalse(Param.get_param('retail_smart_sales.warmed_sync'))
        with self.committing():
            self.env['retail.smart.sales']._cron_warm()
        self.assertTrue(Param.get_param('retail_smart_sales.warmed_sync'))

    def test_a_page_reads_the_mirror_once_for_every_language(self):
        """A page's figures are the same in every language, only its words differ: the warm-up reads
        the mirror for the first and answers the others from what it read (core/db.py
        `_SalesCursor`). Each language read it again, and a sync's pages passed the cron's 20
        minutes."""
        self.env['res.lang']._activate_lang('ar_001')
        Sales = self.env['retail.smart.sales']
        fresh = Sales.with_context(lang='en_US').get_page('stock', {'period': 'month'})
        self.env.cr.execute("DELETE FROM retail_smart_sales_page_cache")
        reads = self.env.cr.cache[READS_KEPT] = {}
        try:
            Sales.with_context(lang='ar_001').get_page('stock', {'period': 'month'})
            read = sum(len(statements) for statements in reads.values())
            english = Sales.with_context(lang='en_US').get_page('stock', {'period': 'month'})
            self.assertEqual(sum(len(statements) for statements in reads.values()), read,
                             "the English page read the mirror again")
        finally:
            self.env.cr.cache.pop(READS_KEPT, None)
        self.assertGreater(read, 5)
        # The same figures as a page that read the mirror itself, and, kept for the next language,
        # each statement whole: one page's rows are not handed to the next one short.
        self.assertEqual(english['kpis'], fresh['kpis'])
        self.assertEqual(english['sections'], fresh['sections'])
