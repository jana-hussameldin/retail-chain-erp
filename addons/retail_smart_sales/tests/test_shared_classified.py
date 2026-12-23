"""The whole chain's classified lines worked out once a connection (core/db.py `_SalesCursor._shared`).

The owner's page read the same block nine times, 41 of its 145 seconds.
Shared, every page must read the very same figures it read before; the table is made once a
connection and period, inside a reader's savepoint as well, and only for a role that can write
nothing else."""
import json
from unittest.mock import patch

from odoo.tests import tagged
from odoo.tools.json import json_default

from ..models.core import db as sales_db
from ..models.core.cache import WARMING
from .common import SalesMirrorCase

DB = 'odoo.addons.retail_smart_sales.models.core.db'


@tagged('post_install', '-at_install')
class TestSharedClassified(SalesMirrorCase):

    def setUp(self):
        super().setUp()
        self.env.cr.execute("DELETE FROM retail_smart_sales_page_cache")
        sales_db._ROLE_READS_ONLY.clear()
        self.addCleanup(sales_db._ROLE_READS_ONLY.clear)
        # Worked out every time: a kept page would answer before the mirror is read.
        self.Sales = self.env['retail.smart.sales'].with_context(**{WARMING: True})
        kept = type(self.env['retail.smart.sales.page.cache'])
        for name, value in (('_read_kept', lambda model, key: None),
                            ('_read_previous', lambda model, base_key, sync_run: None)):
            patcher = patch.object(kept, name, value)
            patcher.start()
            self.addCleanup(patcher.stop)

    def page(self, page, share, filters=None):
        """The page as the client receives it, and the statements that made shared tables."""
        made = []
        real = sales_db._SalesCursor._make_shared

        def counting(cursor, table, block):
            made.append(table)
            return real(cursor, table, block)
        with patch(DB + '._writes_nothing', lambda cur, dsn: share), \
                patch.object(sales_db._SalesCursor, '_make_shared', counting):
            data = self.Sales.get_page(page, {'period': 'month', 'branch_ids': [], **(filters or {})})
        data.pop('freshness', None)
        return json.loads(json.dumps(data, default=json_default)), made

    def test_every_page_reads_the_same_figures_shared(self):
        for page in ('owner', 'discounts', 'items', 'own', 'control'):
            if page not in self.Sales._allowed_pages():
                continue
            before, made = self.page(page, share=False)
            self.assertFalse(made, f"{page}: a table made on a connection that may not")
            after, _made = self.page(page, share=True)
            self.assertEqual(after, before, f"{page} read other figures from the shared lines")

    def test_the_owners_page_works_the_lines_out_once(self):
        _page, made = self.page('owner', share=True)
        self.assertTrue(made, "the owner's page reads the classified lines")
        self.assertEqual(len(made), len(set(made)), "the same lines were worked out twice on one connection")

    def test_a_branch_reads_the_whole_chains_lines(self):
        # The offer test always counts the whole chain (model.py `_day_priced`): a branch filter
        # reads the same shared lines and keeps its own stores afterwards.
        store = self.env['retail.sales.store'].search([('sto_id', '=', 2)])
        branch = {'branch_ids': store.department_id.ids}
        before, _made = self.page('discounts', share=False, filters=branch)
        after, _made = self.page('discounts', share=True, filters=branch)
        self.assertEqual(after, before)

    def test_a_reader_rolling_back_its_savepoint_has_the_table_made_again(self):
        Sales = self.env['retail.smart.sales']
        with patch(DB + '._writes_nothing', lambda cur, dsn: True), Sales._cursor() as cur:
            p = Sales._period(cur, {'period': 'month'})
            args = {'start': p['start'], 'end': p['end'], 'tol': 0.01}
            statement = f"WITH {Sales._day_priced(None, points=True)} SELECT count(*) FROM classified"
            cur.execute(statement, args)
            lines = cur.fetchone()[0]
            self.assertEqual(len(cur._made), 1)
            cur.execute("SAVEPOINT reader")
            cur.execute(statement, args)
            cur.execute("ROLLBACK TO SAVEPOINT reader")
            self.assertFalse(cur._made, "a rollback may have taken the table with it")
            cur.execute(statement, args)
            self.assertEqual(cur.fetchone()[0], lines)

    def test_a_role_that_writes_keeps_a_read_only_connection(self):
        # The test mirror's role is the server's own and may write: the check says so, and the
        # connection stays read-only with nothing shared.
        Sales = self.env['retail.smart.sales']
        with Sales._cursor() as cur:
            self.assertFalse(cur.share)
            self.assertTrue(cur.connection.readonly)
