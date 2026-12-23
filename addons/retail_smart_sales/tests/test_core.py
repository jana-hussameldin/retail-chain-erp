"""What the pages share (core/, settings/store.py, the seed and the menus), against the made-up
chain of tests/common.py: the access gate, the period and its comparison, the window each page
really reads, the price spans and price points, and the cost of a day's sales."""
import contextlib
import re
from datetime import date, datetime, timedelta
from unittest.mock import patch

import psycopg2

from odoo.exceptions import AccessError, UserError
from odoo.service.model import call_kw
from odoo.tests import tagged
from odoo.tests.common import new_test_user
from odoo.tools import convert_file, file_path

from odoo.addons.retail_smart_sales.models.advice.engine import ADVISED
from odoo.addons.retail_smart_sales.models.core.model import PAGE_SCOPE, PAGES, PART_NAMES, RetailSmartSales
from odoo.addons.retail_smart_sales.models.core.sections import _drill, _fmt_pct, _pct
from odoo.addons.retail_smart_sales.models.core.sql import PRICE_TOLERANCE, SPEED_DAYS

from .common import D_MID, D_OCT, D_SEP, LAST, SalesMirrorCase

D_AUG = date(2026, 8, 31)
D_POINTS = date(2026, 9, 2)


def sell(cur, sink, sth, day, sto, item, qty, price, cost, cashier=63, hour=12, unit=1):
    """One more sale invoice of one line, and the day's summaries for its store rebuilt."""
    month, net = f'{day:%y_%m}', qty * price
    cur.execute("INSERT INTO shift (ps_id, safe_id, start_at, status, business_day, calc_cash, actual_cash) "
                "VALUES (%s, 1, %s, 1, %s, %s, %s)", (sth, datetime.combine(day, datetime.min.time()), day, net, net))
    cur.execute("INSERT INTO invoice (month, sth_id, doc_type, status, sto_id, ps_id, cashier_id, doc_no, sold_at, "
                "business_day, total_value, net_value) VALUES (%s, %s, 51, 1, %s, %s, %s, %s, %s, %s, %s, %s)",
                (month, sth, sto, sth, cashier, str(sth),
                 datetime.combine(day, datetime.min.time()) + timedelta(hours=hour), day, net, net))
    cur.execute("INSERT INTO invoice_line (month, sth_id, line_no, business_day, sto_id, doc_type, item_id, unit_id, "
                "qty, unit_factor, price, cost, net_value) VALUES (%s, %s, 1, %s, %s, 51, %s, %s, %s, 1, %s, %s, %s)",
                (month, sth, day, sto, item, unit, qty, price, cost, net))
    cur.execute("INSERT INTO payment VALUES (%s, %s, 1, %s, %s, 51, 0, %s)", (month, sth, day, sto, net))
    for table in ('sales_day_store', 'sales_day_hour', 'sales_day_item', 'sales_day_unit'):
        cur.execute(f"DELETE FROM {table} WHERE business_day = %s AND sto_id = %s", (day, sto))
    for sql in sink._SUMMARIES:
        cur.execute(sql, (day, sto) * (sql.count('%s') // 2))


@tagged('post_install', '-at_install')
class TestCoreAccess(SalesMirrorCase):

    def test_an_hour_reads_on_the_egyptian_clock(self):
        """not 21:00."""
        hour = self.env['retail.smart.sales']._egyptian_hour
        self.assertEqual([hour(h) for h in (0, 9, 12, 13, 21)],
                         ["12 ص", "9 ص", "12 م", "1 م", "9 م"])
        self.assertEqual(hour(21, short=True), "9م")
        self.assertIsNone(hour(None))

    def test_odoo_can_ask_any_user_about_this_model(self):
        # Odoo's has_access calls _check_access(operation) on every model; the model selector of a
        # many2one property field asks it of every model in the registry.
        admin = self.env.ref('base.user_admin')
        manager = new_test_user(self.env, login='gss_core_user', groups='base.group_user')
        for user in (admin, manager):
            with self.subTest(user=user.login):
                self.assertIsInstance(self.env['retail.smart.sales'].with_user(user).has_access('read'), bool)
                models = [m['model'] for m in self.env['ir.model'].with_user(user).get_available_models()]
                self.assertIn('res.partner', models)

    def test_a_page_is_in_every_list_that_names_the_pages(self):
        # A page missing from the screen's list opens under the Owner dashboard's header, and one
        # with rules left out of ADVISED never reaches Zaki's page or the summary.
        Sales = self.env['retail.smart.sales']
        self.assertEqual(set(ADVISED), {p for p in PART_NAMES if hasattr(Sales, '_advise_' + p)})
        with open(file_path('retail_smart_sales/static/src/smart_sales.js'), encoding='utf-8') as js:
            screen = re.search(r'const PAGES = \[(.*?)\n\];', js.read(), re.S).group(1)
        self.assertEqual(sorted(re.findall(r'\{ id: "(\w+)"', screen)), sorted(PAGES))

    def test_the_company_switcher_picks_the_branches_the_page_opens_on(self):
        Sales = self.env['retail.smart.sales']
        giza = self.env['retail.sales.store'].search([('sto_id', '=', 3)]).department_id
        branch_company = self.env['res.company'].create({'name': 'شركة فرع الجيزة'})
        giza.sudo().branch_company_id = branch_company
        self.env.ref('base.user_admin').company_ids |= branch_company
        as_branch = Sales.with_context(allowed_company_ids=[branch_company.id]).get_options()
        self.assertEqual(as_branch['default_branch_ids'], giza.ids)
        # Every branch is still offered: the switcher is where the page starts, not a limit.
        self.assertGreater(len(as_branch['branches']), 1)
        main = self.env.ref('base.main_company')
        self.assertEqual(Sales.with_context(allowed_company_ids=[main.id]).get_options()['default_branch_ids'], [])

    def test_a_narrow_company_switcher_still_shows_the_chain(self):
        admin = self.env.ref('base.user_admin')
        branch_company = self.env['res.company'].create({'name': 'شركة فرع الجيزة'})
        admin.company_ids |= branch_company
        giza = self.env['retail.sales.store'].search([('sto_id', '=', 3)]).department_id
        giza.company_id = branch_company
        root = self.env.ref('ar_hr.branches_department')
        oasis = self.env['hr.department'].create({'name': 'فرع الواحة', 'parent_id': root.id,
                                                  'company_id': branch_company.id})
        main = self.env.ref('base.main_company')
        Sales = self.env['retail.smart.sales'].with_user(admin).with_context(allowed_company_ids=[main.id])
        # A name already in the cache is served without the record rules: read them as the screen does.
        self.env.invalidate_all()

        self.assertIn('الجيزة', [b['name'] for b in Sales.get_options()['branches']])
        page = Sales.get_page('owner', {'period': 'month'})
        self.assertIn('الجيزة', [r['name'] for r in self.section(page, 'branches')['rows']])
        giza_row = next(r for r in self.section(page, 'branches')['rows'] if r['name'] == 'الجيزة')
        self.assertTrue(Sales.drill(giza_row['drill']['kind'], giza_row['drill']['params'])['rows'])
        found = Sales.check_invoice({'day': D_OCT.isoformat(), 'amount': 105})
        self.assertEqual([r['branch'] for r in found['rows']], ['الجيزة'])
        # The store refresh links a new store to a branch of a company the switcher does not show,
        # and the True5 Stores list names it.
        self.assertIn(oasis, Sales._branch_departments())
        stores = self.env['retail.sales.store'].with_user(admin).with_context(allowed_company_ids=[main.id])
        self.assertIn('الجيزة', stores.search([]).mapped('display_name'))

    def test_the_store_refresh_checks_the_user_before_it_opens_the_mirror(self):
        manager = new_test_user(self.env, login='gss_core_branch', groups='base.group_user')
        with patch.object(RetailSmartSales, '_cursor', side_effect=AssertionError("mirror opened")) as cursor:
            with self.assertRaises(AccessError):
                self.env['retail.sales.store'].with_user(manager).action_refresh_from_mirror()
        cursor.assert_not_called()


@tagged('post_install', '-at_install')
class TestCorePeriod(SalesMirrorCase):
    """Store 2 also sold 70 on 31 August, the day the 4 days to 3 October are compared from."""

    def test_the_backup_time_reads_as_it_does_in_egypt(self):
        """"""
        Sales = self.env['retail.smart.sales']
        self.assertEqual(Sales._egyptian_time(datetime(2026, 10, 14, 21, 5)), "14/10/2026 9:05 م")
        self.assertEqual(Sales._egyptian_time(datetime(2026, 10, 14, 0, 30)), "14/10/2026 12:30 ص")
        self.assertIsNone(Sales._egyptian_time(None))
        fresh = Sales.get_page('owner', {'period': 'month'})['freshness']
        self.assertRegex(fresh['last_sale'], r'^\d\d/\d\d/\d{4} \d{1,2}:\d\d [صم]$')
        # The band says how long ago True5 was read; the mirror's run just finished.
        self.assertIsInstance(fresh['synced_minutes'], int)
        self.assertLess(fresh['synced_minutes'], 60)

    def test_a_drill_without_a_valid_period_is_refused_in_words(self):
        Sales = self.env['retail.smart.sales']
        for params in ({}, {'start': '2026-10-01'}, {'start': 'yesterday', 'end': '2026-10-03'},
                       {'start': None, 'end': '2026-10-03'}):
            with self.assertRaises(UserError, msg=params):
                Sales._dates(params)
        self.assertEqual(Sales._dates({'start': '2026-10-01', 'end': '2026-10-03'}),
                         (date(2026, 10, 1), date(2026, 10, 3)))

    @classmethod
    def _fill(cls):
        super()._fill()
        cnx = psycopg2.connect(cls.dsn)
        sell(cnx.cursor(), cls.sink, 900, D_AUG, 2, 500, 7, 10, 8)
        cnx.commit()
        cnx.close()

    def period(self, **filters):
        Sales = self.env['retail.smart.sales']
        with Sales._cursor() as cur:
            return Sales._period(cur, filters)

    def custom(self, start, end):
        return self.period(period='custom', date_from=start, date_to=end)

    def test_the_compared_days_are_as_many_and_end_a_month_earlier(self):
        cases = {  # period: the window it is compared with
            ('2026-09-30', '2026-10-03'): (D_AUG, date(2026, 9, 3)),
            ('2026-07-02', '2026-07-31'): (date(2026, 6, 1), date(2026, 6, 30)),
            ('2026-03-25', '2026-03-31'): (date(2026, 2, 22), date(2026, 2, 28)),
        }
        for (start, end), compared in cases.items():
            with self.subTest(start=start, end=end):
                p = self.custom(start, end)
                self.assertEqual((p['prev_start'], p['prev_end']), compared)
                self.assertEqual((p['prev_end'] - p['prev_start']).days + 1, p['days'])
        # The month to date is still the same days a month before.
        p = self.period(period='month')
        self.assertEqual((p['start'], p['end'], p['prev_start'], p['prev_end']),
                         (date(2026, 10, 1), D_OCT, D_SEP, date(2026, 9, 3)))
        self.assertEqual(self.env['retail.smart.sales']._compared(p)['vs'], 'vs the same days last month')

    def test_this_month_is_the_month_of_the_last_sales_day(self):
        """On the 1st, before a day of the new month is whole, «this month» is its days so far, still
        being sold: it was last month, under the button that says this one. Later in the month it runs to
        the last whole day, as before."""
        cases = {  # (last, complete): (start, end, partial)
            (date(2026, 10, 1), date(2026, 9, 30)): (date(2026, 10, 1), date(2026, 10, 1), True),
            (date(2026, 10, 2), date(2026, 9, 30)): (date(2026, 10, 1), date(2026, 10, 2), True),
            (date(2026, 10, 4), date(2026, 10, 3)): (date(2026, 10, 1), date(2026, 10, 3), False),
        }
        for days, (start, end, partial) in cases.items():
            with self.subTest(last=days[0], complete=days[1]), \
                    patch.object(RetailSmartSales, '_last_days', return_value=days):
                p = self.period(period='month')
                self.assertEqual((p['start'], p['end'], p['partial']), (start, end, partial))
        # Last month is the whole month before it from the 1st on.
        with patch.object(RetailSmartSales, '_last_days', return_value=(date(2026, 10, 1), date(2026, 9, 30))):
            p = self.period(period='last_month')
        self.assertEqual((p['start'], p['end']), (date(2026, 9, 1), date(2026, 9, 30)))

    def test_a_whole_month_is_compared_with_the_whole_month_before(self):
        """-- 1-30 September against 1-31 August, not 1-30 August, however
        long each month is."""
        p = self.period(period='last_month')
        self.assertEqual((p['start'], p['end'], p['prev_start'], p['prev_end']),
                         (D_SEP, date(2026, 9, 30), date(2026, 8, 1), date(2026, 8, 31)))
        self.assertEqual((p['days'], (p['prev_end'] - p['prev_start']).days + 1), (30, 31))
        # A custom range that is one whole month is compared as last month is: the printed «previous
        # month» is one. A month a day short of whole is still the same days a month before.
        for (start, end), compared in {
                ('2026-07-01', '2026-07-31'): (date(2026, 6, 1), date(2026, 6, 30)),
                ('2026-03-01', '2026-03-31'): (date(2026, 2, 1), date(2026, 2, 28)),
                ('2026-09-01', '2026-09-29'): (date(2026, 8, 1), date(2026, 8, 29))}.items():
            with self.subTest(start=start, end=end):
                p = self.custom(start, end)
                self.assertEqual((p['prev_start'], p['prev_end']), compared)
        # The month to date on its last day is a whole month too, whichever button chose it.
        Sales = self.env['retail.smart.sales']
        self.assertEqual(Sales._compared_days(date(2026, 10, 1), date(2026, 10, 31), 'month'),
                         (date(2026, 9, 1), date(2026, 9, 30)))
        page = self.page('owner', period='last_month')
        self.assertIn("compared with the whole month before: 2026-08-01 to 2026-08-31", page['scope_note'])
        self.assertEqual(page['vs_compared'], 'vs the whole month before')

    def test_the_week_is_compared_with_the_7_days_just_before(self):
        """told: «تمام». The same 7 days
        chosen as a custom range keep the same days a month before."""
        p = self.period(period='week')
        self.assertEqual((p['start'], p['end'], p['prev_start'], p['prev_end']),
                         (date(2026, 9, 27), D_OCT, date(2026, 9, 20), date(2026, 9, 26)))
        p = self.custom('2026-09-27', '2026-10-03')
        self.assertEqual((p['prev_start'], p['prev_end']), (date(2026, 8, 28), date(2026, 9, 3)))

    def test_each_window_compared_is_named(self):
        Sales = self.env['retail.smart.sales']
        cases = [
            ({'period': 'today'}, 'the same day last week'),
            ({'period': 'yesterday'}, 'the same day last week'),
            ({'period': 'week'}, 'the 7 days just before'),
            ({'period': 'month'}, 'the same days last month'),
            ({'period': 'last_month'}, 'the whole month before'),
            ({'period': 'custom', 'date_from': '2026-07-01', 'date_to': '2026-07-31'}, 'the whole month before'),
            ({'period': 'custom', 'date_from': '2026-09-27', 'date_to': '2026-10-03'}, 'the same days last month'),
            ({'period': 'custom', 'date_from': '2026-07-01', 'date_to': '2026-09-30'}, 'the days just before'),
        ]
        for filters, noun in cases:
            with self.subTest(**filters):
                self.assertEqual(Sales._compared(self.period(**filters)),
                                 {'title': noun[0].upper() + noun[1:], 'noun': noun, 'vs': 'vs ' + noun})
        # A drill's list of branches is named from its own dates, as the page that sent them.
        self.assertEqual(Sales._compared({'start': '2026-09-01', 'end': '2026-09-30', 'prev_start': '2026-08-01',
                                          'prev_end': '2026-08-31'})['title'], 'The whole month before')
        self.assertEqual(Sales._compared({'start': '2026-09-27', 'end': '2026-10-03',
                                          'prev_end': '2026-09-26'})['title'], 'The 7 days just before')

    def test_a_range_longer_than_a_month_is_compared_with_the_days_before_it(self):
        p = self.custom('2026-07-01', '2026-09-30')
        self.assertEqual((p['prev_start'], p['prev_end'], p['days']), (date(2026, 3, 31), date(2026, 6, 30), 92))

    def test_each_daily_bar_is_set_against_one_day_of_the_compared_window(self):
        page = self.page('owner', period='custom', date_from='2026-09-30', date_to='2026-10-03')
        bars = self.section(page, 'daily')['rows']
        self.assertEqual([b['prev'] for b in bars], [70.0, 150.0, 0, 0])
        net = self.kpi(page, 'net')
        self.assertEqual(net['delta'], round((413 - 220) / 220 * 100, 1))

    def test_today_is_partial_and_a_range_stops_where_the_mirror_does(self):
        today = self.period(period='today')
        self.assertEqual((today['start'], today['end'], today['days'], today['partial']), (LAST, LAST, 1, True))
        self.assertFalse(self.period(period='month')['partial'])
        p = self.custom('2026-10-20', '2026-10-01')
        self.assertEqual((p['start'], p['end'], p['days'], p['partial']), (date(2026, 10, 1), LAST, 4, True))
        p = self.custom('2026-10-10', '2026-10-20')
        self.assertEqual((p['start'], p['end'], p['days']), (LAST, LAST, 1))
        # Five sale invoices over the four days the mirror holds, not over twenty.
        hours = self.page('hours', period='custom', date_from='2026-10-01', date_to='2026-10-20')
        self.assertEqual(self.kpi(hours, 'invoices')['value'], 1.0)
        page = self.page('owner', period='today')
        self.assertTrue(page['partial'])
        self.assertTrue(page['period']['partial'])

    def test_every_page_says_which_days_its_figures_read(self):
        Sales = self.env['retail.smart.sales']
        model = type(Sales)
        original, seen = model._with_advice, {}

        def spy(self, page, data):
            seen[page] = (data.get('scope'), data.get('partial'))
            return original(self, page, data)

        with patch.object(model, '_with_advice', spy):
            for name in PAGES:
                with self.subTest(page=name):
                    page = self.page(name)
                    self.assertEqual(page['scope'], PAGE_SCOPE.get(name, 'period'))
                    self.assertFalse(page['partial'])
                    self.assertEqual(seen[name], (page['scope'], False))     # the advisor sees it too
            self.page('owner', period='today')
            self.assertEqual(seen['owner'], ('period', True))
        notes = {name: self.page(name)['scope_note'] for name in ('stock', 'reorder', 'forecast', 'owner')}
        self.assertIn(LAST.isoformat(), notes['stock'])
        self.assertIn((D_OCT - timedelta(days=SPEED_DAYS - 1)).isoformat(), notes['reorder'])
        self.assertIn('2026-10-01', notes['forecast'])
        self.assertIn(D_OCT.isoformat(), notes['forecast'])
        self.assertIn('2026-09-03', notes['owner'])


@tagged('post_install', '-at_install')
class TestCoreComparedDrills(SalesMirrorCase):
    """The item and the branch drills set their days against the days their page did,
    with the pages' two guards. Beside tests/common.py's chain:

        1 Aug store 2 sells 50 of sugar the first day of whole August
        31 Aug store 2 sells 70 of sugar the day the old window left out of August
        22 Sep store 2 sells 80 of sugar in the 7 days before the week (20-26 September)
        24 Sep store 9 sells 20 of sugar a branch new since 20 September: not «same branches»
        27 Sep store 2 sells 20 of oil the week's first day, the same weekday before the 4th

    So the week (27 September - 3 October) is Zayed's 298 against 80, and sugar's 110 against 80 in
    the same branches (140 against 100 with the new one); September is Zayed's 500 (480 of sugar and
    the 20 of oil) against August's 120, not the 50 of 1-30 August."""

    @classmethod
    def _fill(cls):
        super()._fill()
        cnx = psycopg2.connect(cls.dsn)
        cur = cnx.cursor()
        for sth, day, sto, item, qty, price in ((910, date(2026, 8, 1), 2, 500, 5, 10), (911, D_AUG, 2, 500, 7, 10),
                                                (912, date(2026, 9, 22), 2, 500, 8, 10),
                                                (913, date(2026, 9, 24), 9, 500, 2, 10),
                                                (914, date(2026, 9, 27), 2, 600, 1, 20)):
            sell(cur, cls.sink, sth, day, sto, item, qty, price, 8)
        cnx.commit()
        cnx.close()

    def net_sub(self, found):
        return next(f for f in found['facts'] if f['key'] == 'net')['sub']

    def test_a_branch_opens_on_the_days_its_row_was_compared_with(self):
        for period, growth, vs in (('week', _pct(298, 80), 'vs the 7 days just before'),
                                   ('last_month', _pct(500, 120), 'vs the whole month before')):
            with self.subTest(period=period):
                rows = self.section(self.page('owner', period=period), 'branches')['rows']
                zayed = next(r for r in rows if r['name'] == 'زايد')
                self.assertEqual(zayed['growth'], growth)
                found = self.drill(zayed['drills']['name'])
                self.assertIn(f"▲ {_fmt_pct(growth)} {vs}", self.net_sub(found))
        # A link sent before the week was carried reads its days as a custom range of them does:
        # 298 against 28 August - 3 September, the 70 of the 31st and the 100 of the 1st.
        old = self.drill(_drill('branch', sto_id=2, start='2026-09-27', end='2026-10-03'))
        self.assertIn(f"▲ {_fmt_pct(_pct(298, 170))} vs the same days last month", self.net_sub(old))

    def test_a_branch_new_since_or_a_day_not_over_is_not_compared(self):
        rows = self.section(self.page('owner', period='week'), 'branches')['rows']
        new = next(r for r in rows if r['sto_id'] == 9)
        self.assertEqual((new['growth'], new['badges']), (None, {'growth': 'New'}))
        # 30 on 3 October against its 20 of 24 September: it was not selling when the 20th began.
        self.assertEqual(self.net_sub(self.drill(new['drills']['name'])), "1 invoices")
        # 1,000 of the 4th, still open, never against the 20 of 27 September.
        today = self.drill(_drill('branch', sto_id=2, start=LAST, end=LAST))
        self.assertEqual(self.net_sub(today), "1 invoices")

    def test_an_item_opens_on_the_days_and_branches_its_row_was_compared_with(self):
        page = self.page('items', period='week')
        sugar = next(r for r in self.section(page, 'up')['rows'] if r['name'] == 'سكر')
        self.assertEqual((sugar['net'], sugar['change']), (110.0, 30.0))
        self.assertEqual(sugar['drill']['params']['period'], 'week')
        said = f"▲ {_fmt_pct(_pct(110, 80))} vs the 7 days just before"
        self.assertEqual(self.net_sub(self.drill(sugar['drill'])), said)
        # Every branch: store 9's 30 and 20 are sold, and left out of the growth, 37.5% and not 40%.
        every = self.drill(_drill('item', item_id=500, start='2026-09-27', end=D_OCT, period='week'))
        self.assertEqual(next(f for f in every['facts'] if f['key'] == 'net')['value'], 140.0)
        self.assertEqual(self.net_sub(every), said)
        # A day still being sold is shown, never compared.
        today = self.drill(_drill('item', item_id=500, start=LAST, end=LAST))
        self.assertEqual(self.net_sub(today), f"{LAST} is not over: not compared")
        # September's sugar against the whole of August, the 31st in it, in Zayed alone, the one branch
        # selling on 1 August: 100 + 300 + 80 against 50 + 70.
        september = self.drill(_drill('item', item_id=500, start=D_SEP, end='2026-09-30'))
        self.assertEqual(self.net_sub(september), f"▲ {_fmt_pct(_pct(480, 120))} vs the whole month before")

    def test_the_week_s_drills_carry_the_week_on_and_no_other_period_does(self):
        def carried(node, found):
            if isinstance(node, dict) and set(node) == {'kind', 'params'}:
                found.append(node['params'])
            elif isinstance(node, dict):
                for value in node.values():
                    carried(value, found)
            elif isinstance(node, list):
                for value in node:
                    carried(value, found)
            return found

        week = carried(self.page('owner', period='week'), [])
        on_the_week = [d for d in week if (d.get('start'), d.get('end')) == ('2026-09-27', '2026-10-03')]
        self.assertTrue(on_the_week)
        self.assertEqual({d.get('period') for d in on_the_week}, {'week'})
        self.assertFalse([d for d in week if d.get('period') and d not in on_the_week])
        self.assertFalse([d for d in carried(self.page('owner'), []) if 'period' in d])
        # A list opened from the week opens its own lists on the week's days with it.
        branch = next(r for r in self.section(self.page('owner', period='week'), 'branches')['rows']
                      if r['name'] == 'زايد')
        inner = [d for d in carried(self.drill(branch['drills']['name']), []) if d.get('start') == '2026-09-27']
        self.assertTrue(inner)
        self.assertEqual({d.get('period') for d in inner}, {'week'})


@tagged('post_install', '-at_install')
class TestCoreSql(SalesMirrorCase):
    """Sunflower oil (600) at 25 from August, sold on 2 September under it at three prices: 22 by one
    cashier in one branch, 20 by three cashiers in Giza, 18 by one cashier in both branches, and once
    at its price. And 400 more items priced chain-wide, so the spans are many."""

    @classmethod
    def _fill(cls):
        super()._fill()
        cnx = psycopg2.connect(cls.dsn)
        cur = cnx.cursor()
        cur.execute("INSERT INTO cashier VALUES (64, 'هبة'), (65, 'كريم')")
        cur.execute("INSERT INTO item_price (cip_id, item_id, unit_id, price, price_date, sto_id) "
                    "SELECT 1000 + g, 10000 + g, 1, 5, '2026-08-01', CASE WHEN g % 2 = 0 THEN 0 END "
                    "FROM generate_series(1, 400) g")
        cur.execute("INSERT INTO item_price (cip_id, item_id, unit_id, price, price_date, sto_id) "
                    "VALUES (999, 600, 1, 25, '2026-08-01', 0)")
        sales = [(901, 2, 63, 22), (902, 3, 27, 20), (903, 3, 64, 20), (904, 3, 65, 20),
                 (905, 2, 63, 18), (906, 3, 63, 18), (907, 2, 63, 25)]
        for sth, sto, cashier, price in sales:
            sell(cur, cls.sink, sth, D_POINTS, sto, 600, 1, price, 15, cashier=cashier)
        cnx.commit()
        cnx.close()

    def _rows(self, sql, stores=None):
        Sales = self.env['retail.smart.sales']
        with Sales._cursor() as cur:
            cur.execute(sql.replace('{priced}', Sales._day_priced(stores, points=True)),
                        {'start': D_SEP, 'end': D_OCT, 'tol': PRICE_TOLERANCE, 'stores': stores})
            return cur.fetchall()

    def test_one_branch_still_sees_an_offer_run_in_two(self):
        # 18 was rung up in both branches: an offer, also when only store 2 is on screen.
        found = self._rows("WITH {priced} SELECT sto_id, round(paid, 2), offer FROM classified "
                           "WHERE offer IS NOT NULL ORDER BY 2", stores=[2])
        self.assertEqual([(sto, float(paid), offer) for sto, paid, offer in found],
                         [(2, 18.0, True), (2, 22.0, False), (2, 84.0, False)])

    def test_an_offer_and_a_cashiers_discount_are_told_apart_one_way(self):
        points = self._rows("WITH {priced} SELECT item_id, paid_at, cashiers, branches, offer FROM points ORDER BY 1, 2")
        self.assertEqual([(i, float(p), c, b, o) for i, p, c, b, o in points], [
            (600, 18.0, 1, 2, True),          # two branches
            (600, 20.0, 3, 1, True),          # three cashiers
            (600, 22.0, 1, 1, False),
            (22773, 84.0, 1, 1, False),       # two Reva at 84 against the day's 105
        ])
        # Every line once, and an offer or not only on a line under the price.
        (lines, priced, offers, discounts, at_price), = self._rows("""
            WITH {priced}
            SELECT count(*), (SELECT count(*) FROM priced),
                   sum((list_price - paid) * qty) FILTER (WHERE offer),
                   sum((list_price - paid) * qty) FILTER (WHERE NOT offer),
                   count(*) FILTER (WHERE offer IS NULL)
            FROM classified""")
        self.assertEqual(lines, priced)
        self.assertEqual((offers, discounts), (7 * 2 + 5 * 3, 3 + 21 * 2))
        self.assertEqual(at_price, lines - 7)

    def test_a_drill_on_one_item_reads_only_that_items_prices(self):
        """Review each line looks its price up on item_price_item_date, a few rows of its own
        item and unit, never the chain's whole price list."""
        statements = []
        original = RetailSmartSales._cursor

        class Recording:
            def __init__(self, cur):
                self.cur = cur

            def execute(self, sql, args=None):
                statements.append(self.cur.mogrify(sql, args).decode())
                return self.cur.execute(sql, args)

            def __getattr__(self, name):
                return getattr(self.cur, name)

        @contextlib.contextmanager
        def recording(model):
            with original(model) as cur:
                yield Recording(cur)

        october = {'start': D_OCT.isoformat(), 'end': D_OCT.isoformat()}
        drills = [
            {'kind': 'lines', 'params': {'kind': 'below_price', 'item_id': 22773, 'unit_id': 1, **october}},
            {'kind': 'lines', 'params': {'kind': 'bad_cost', 'item_id': 700, 'start': D_MID.isoformat(),
                                         'end': D_MID.isoformat()}},
            {'kind': 'item_prices', 'params': {'item_id': 22773, 'unit_id': 1, 'only_below': True, **october}},
        ]
        with patch.object(RetailSmartSales, '_cursor', recording):
            totals = [self.drill(d)['total'] for d in drills]
        self.assertEqual(totals, [1, 1, 1])
        priced = [s for s in statements if 'day_price ON true' in s]
        self.assertEqual(len(priced), 5)        # count and rows of each lines drill, and the prices
        with contextlib.closing(psycopg2.connect(self.dsn)) as cnx:
            cur = cnx.cursor()
            for sql in priced:
                cur.execute("EXPLAIN (ANALYZE, FORMAT JSON) " + sql)
                prices = [node for node in _nodes(cur.fetchone()[0][0]['Plan'])
                          if node.get('Relation Name') == 'item_price']
                self.assertTrue(prices, sql)
                for node in prices:
                    # Reva's three dated prices, the cheese's one: not the chain's four hundred.
                    self.assertLessEqual(node['Actual Rows'] + node.get('Rows Removed by Filter', 0), 3, sql)

    def test_the_cost_of_a_day_counts_the_days_each_store_sold(self):
        Sales = self.env['retail.smart.sales']
        with Sales._cursor() as cur:
            p = Sales._period(cur, {'period': 'today'})
            cost = Sales._cost_a_day(cur, p, None)
            giza = Sales._cost_a_day(cur, p, [3])
        # 4 September to 3 October, the lines with a real cost: store 2 sold on two days, store 3 on
        # two (8 + 90; the cheese at a carton's cost is left out), store 9 on one (24). The open 4th is
        # not one of them, nor the oil of the 2nd.
        self.assertEqual(cost, {2: 258.0, 3: 49.0, 9: 24.0})
        self.assertEqual(giza, {3: 49.0})


@tagged('post_install', '-at_install')
class TestOfferWindow(SalesMirrorCase):
    """Review. Corn oil (650) at 30, sold at 27 by هبة on 2 September and by كريم and
    the default cashier on the 6th, all in Zayed: three tills within OFFER_DAYS, an offer. And a
    cheese sold by weight (660, «جبنة رومي وزن») at 100 a kilo, rung up at 89.95 by three cashiers,
    one a whole kilo and two a part of one: one offer price, not two."""

    @classmethod
    def _fill(cls):
        super()._fill()
        cnx = psycopg2.connect(cls.dsn)
        cur = cnx.cursor()
        cur.execute("INSERT INTO cashier VALUES (64, 'هبة'), (65, 'كريم') ON CONFLICT DO NOTHING")
        cur.execute("INSERT INTO item (item_id, name, sector_id, dept_id) VALUES "
                    "(650, 'زيت ذرة 1 لتر', 2, 31), (660, 'جبنة رومي وزن', 2, 31)")
        cur.execute("INSERT INTO item_price (cip_id, item_id, unit_id, price, price_date, sto_id) VALUES "
                    "(650, 650, 1, 30, '2026-08-01', 0), (660, 660, 1, 100, '2026-08-01', 0)")
        for sth, day, cashier in ((951, D_POINTS, 64), (952, D_POINTS + timedelta(days=4), 65),
                                  (953, D_POINTS + timedelta(days=4), 63)):
            sell(cur, cls.sink, sth, day, 2, 650, 1, 27, 20, cashier=cashier)
        for sth, qty, cashier in ((961, 1, 63), (962, 0.5, 64), (963, 0.75, 65)):
            sell(cur, cls.sink, sth, D_POINTS, 2, 660, qty, 89.95, 70, cashier=cashier)
        cnx.commit()
        cnx.close()

    def _offer(self, item, start, end):
        Sales = self.env['retail.smart.sales']
        with Sales._cursor() as cur:
            cur.execute(f"WITH {Sales._day_priced(None, points=True)} SELECT DISTINCT offer FROM classified "
                        "WHERE item_id = %(item)s AND business_day = %(day)s",
                        {'start': start, 'end': end, 'tol': PRICE_TOLERANCE, 'stores': None, 'item': item,
                         'day': D_POINTS})
            return [offer for offer, in cur.fetchall()]

    def test_a_day_alone_counts_the_days_around_it_as_its_month_does(self):
        # The 2nd alone saw only هبة and called it her discount; the month saw three tills.
        self.assertEqual(self._offer(650, D_POINTS, D_POINTS), [True])
        self.assertEqual(self._offer(650, D_SEP, D_OCT), [True])

    def test_a_weighed_items_offer_is_one_price_whatever_the_weight(self):
        # A whole kilo keyed 89.95 and the parts of one 90.0: two points of fewer than three tills.
        self.assertEqual(self._offer(660, D_POINTS, D_POINTS), [True])
        Sales = self.env['retail.smart.sales']
        with Sales._cursor() as cur:
            cur.execute(f"WITH {Sales._day_priced(None, points=True)} SELECT paid_at, cashiers FROM points "
                        "WHERE item_id = 660", {'start': D_POINTS, 'end': D_POINTS, 'tol': PRICE_TOLERANCE})
            self.assertEqual([(float(p), c) for p, c in cur.fetchall()], [(90.0, 3)])


@tagged('post_install', '-at_install')
class TestCoreSettings(SalesMirrorCase):
    """True5 also lists store 12, «مخزن العبور», a week before its branch opens: no sales yet."""

    @classmethod
    def _fill(cls):
        super()._fill()
        with contextlib.closing(psycopg2.connect(cls.dsn)) as cnx:
            cnx.cursor().execute("INSERT INTO store VALUES (12, 'مخزن العبور', 1)")
            cnx.commit()

    def test_the_store_button_is_pressed_as_the_list_presses_it(self):
        # The list's header button reaches the method through call_button with the ticked rows,
        # none: an @api.model method refused them, and production never read a store.
        Store = self.env['retail.sales.store']
        Store.search([]).unlink()
        action = call_kw(Store, 'action_refresh_from_mirror', [[]], {})
        self.assertEqual(action['tag'], 'display_notification')
        self.assertEqual(Store.search([]).mapped('sto_id'), [2, 3, 9, 12])

    def test_a_store_the_refresh_called_other_is_looked_at_again(self):
        Store = self.env['retail.sales.store']
        Store.action_refresh_from_mirror()
        stores = {s.sto_id: s for s in Store.search([])}
        self.assertEqual((stores[12].kind, stores[12].department_id.id), ('other', False))
        # Store 9 sells and matches no branch; the administrator says it is not one.
        self.assertEqual(stores[9].kind, 'branch')
        stores[9].kind = 'other'
        # The branch opens: HR adds it and its till sells. A branch named like store 9 appears too.
        root = self.env.ref('ar_hr.branches_department')
        obour = self.env['hr.department'].create({'name': 'فرع العبور', 'parent_id': root.id})
        self.env['hr.department'].create({'name': 'فرع جديد', 'parent_id': root.id})
        with contextlib.closing(psycopg2.connect(self.dsn)) as cnx:
            sell(cnx.cursor(), self.sink, 950, D_OCT, 12, 500, 1, 10, 8)
            cnx.commit()
        Store.action_refresh_from_mirror()
        self.assertEqual((stores[12].kind, stores[12].department_id), ('branch', obour))
        self.assertFalse(stores[12].kind_by_hand)
        self.assertEqual((stores[9].kind, stores[9].department_id.id, stores[9].kind_by_hand), ('other', False, True))

    def test_a_brand_the_owner_deleted_stays_deleted(self):
        Brand = self.env['retail.sales.brand'].with_context(active_test=False)
        self.env.ref('retail_smart_sales.brand_kheir_el_reef').unlink()
        reva = self.env.ref('retail_smart_sales.brand_reva')
        reva.keywords = 'ريفا'
        # What `-u` does with the seed.
        convert_file(self.env, 'retail_smart_sales', 'data/retail_sales_brand_data.xml', {}, mode='update')
        self.assertFalse(Brand.search([('name', '=', 'Kheir El Reef')]))
        self.assertEqual(reva.keywords, 'ريفا')
        arch = self.env.ref('retail_smart_sales.view_retail_sales_brand_list').arch
        self.assertIn('delete="false"', arch)

    def test_the_glossary_defines_every_card_it_names(self):
        page = self.page('glossary')
        self.assertEqual(page['scope'], 'none')
        rows = self.section(page, 'glossary')['rows']
        self.assertGreaterEqual(len(rows), 20)
        self.assertTrue(all(r['meaning'] for r in rows))
        # Where a card carries its own definition, the glossary says the very same words.
        owner = self.page('owner')
        meaning = {r['term']: r['meaning'] for r in rows}
        for key, term in (('net', 'Net sales'), ('discount_rate', 'Discount rate'),
                          ('profit', 'Gross profit'), ('margin', 'Recorded margin'), ('stock', 'Stock')):
            self.assertEqual(self.kpi(owner, key)['hint'], meaning[term], key)

    def test_the_advisor_is_called_zaki(self):
        self.assertEqual(self.env.ref('retail_smart_sales.action_smart_sales_advisor').name, 'Zaki, the smart advisor')
        # The menu holds Zaki and the decisions as two tabs.
        self.assertEqual(self.env.ref('retail_smart_sales.menu_smart_sales_advisor').name, 'Zaki and Decisions')


def _nodes(plan):
    yield plan
    for child in plan.get('Plans', []):
        yield from _nodes(child)
