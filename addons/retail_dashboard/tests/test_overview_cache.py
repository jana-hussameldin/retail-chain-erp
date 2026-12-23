from unittest.mock import patch

from odoo.tests import TransactionCase, tagged


@tagged('post_install', '-at_install')
class TestOverviewCache(TransactionCase):
    """The one-minute cache must not hand one company's board to another.

    Every branch is its own company, so switching company in the switcher and reopening the
    dashboard within the minute returned the figures of the company switched away from.
    """

    def test_switching_company_reads_the_board_again(self):
        Dashboard = self.env['retail.dashboard']
        other = self.env['res.company'].create({'name': "Overview Cache Branch"})
        self.env.user.company_ids |= other
        type(Dashboard)._retail_overview_cache.clear()
        reads = []

        def overview(model, filters=None):
            reads.append(model.env.companies.ids)
            return {'companies': model.env.companies.ids}

        # The cache stands aside while tests run; this is the one test that wants it on.
        with patch('odoo.modules.module.current_test', None), \
                patch.object(type(Dashboard), '_retail_overview', overview):
            main = Dashboard.with_context(allowed_company_ids=[self.env.company.id])
            branch = Dashboard.with_context(allowed_company_ids=[other.id])
            main.fetch_overview({})
            main.fetch_overview({})
            result = branch.fetch_overview({})

        self.assertEqual(len(reads), 2, "the same company within the minute is served from the cache")
        self.assertEqual(result['companies'], [other.id])
        type(Dashboard)._retail_overview_cache.clear()

    def test_a_board_from_the_cache_says_how_old_it_is(self):
        Dashboard = self.env['retail.dashboard']
        type(Dashboard)._retail_overview_cache.clear()
        clock = [1000.0]
        with patch('odoo.modules.module.current_test', None), \
                patch.object(type(Dashboard), '_retail_overview', lambda model, filters=None: {}), \
                patch('odoo.addons.retail_dashboard.models.retail_dashboard.time.monotonic',
                      side_effect=lambda: clock[0]):
            fresh = Dashboard.fetch_overview({})
            clock[0] += 45
            cached = Dashboard.fetch_overview({})

        self.assertEqual(fresh['age_seconds'], 0)
        self.assertEqual(cached['age_seconds'], 45)
        type(Dashboard)._retail_overview_cache.clear()
