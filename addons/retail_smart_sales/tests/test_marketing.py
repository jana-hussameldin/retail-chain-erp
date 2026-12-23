"""Marketing opens three pages, without a cost, a margin or a stock figure anywhere in what it gets,
and the drills behind them; the administrator keeps everything (core/access.py)."""
from odoo.exceptions import AccessError
from odoo.tests import tagged
from odoo.tests.common import new_test_user

from ..models.core.access import HIDDEN, MARKETING_PARTS, PART_GROUPS
from ..models.core.model import PAGES, PART_NAMES
from .common import SalesMirrorCase

# The pages the three parts are on (core/compose.py).
MARKETING_PAGES = ('items', 'own', 'discounts')


def _keys(value, found=None):
    """Every dict key, every column key and every card or section key in `value`."""
    found = set() if found is None else found
    if isinstance(value, dict):
        found.update(value)
        if isinstance(value.get('key'), str):
            found.add(value['key'])
        for item in value.values():
            _keys(item, found)
    elif isinstance(value, (list, tuple)):
        if len(value) == 3 and all(isinstance(v, str) for v in value):
            found.add(value[0])
        for item in value:
            _keys(item, found)
    return found


def _drills(value, found=None):
    found = [] if found is None else found
    if isinstance(value, dict):
        if set(value) == {'kind', 'params'}:
            found.append(value)
        else:
            for item in value.values():
                _drills(item, found)
    elif isinstance(value, (list, tuple)):
        for item in value:
            _drills(item, found)
    return found


@tagged('post_install', '-at_install')
class TestMarketing(SalesMirrorCase):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.marketing = new_test_user(cls.env, login='gss_marketing',
                                      groups='base.group_user,retail_smart_sales.group_marketing')
        cls.Sales = cls.env['retail.smart.sales'].with_user(cls.marketing)

    def test_the_allowed_pages_are_said_once(self):
        self.assertEqual(set(MARKETING_PARTS), {'own', 'offers', 'movers'})
        self.assertEqual(set(PART_GROUPS), set(PART_NAMES))
        self.assertEqual(self.Sales.get_options()['pages'], list(MARKETING_PAGES))
        self.assertIn('own', self.env['retail.smart.sales'].get_options()['pages'])
        self.assertEqual(self.env['retail.smart.sales'].get_options()['pages'], list(PAGES))

    def test_marketing_opens_its_three_pages_without_a_cost(self):
        for page in MARKETING_PAGES:
            for period in ('month', 'last_month'):
                data = self.Sales.get_page(page, {'period': period})
                self.assertFalse(_keys(data) & HIDDEN, (page, period))
                for drill in _drills(data):
                    rows = self.Sales.drill(drill['kind'], drill['params'])
                    self.assertFalse(_keys(rows) & HIDDEN, drill)
                    # One level further: what a row of the drill opens.
                    for deeper in _drills(rows['rows'])[:3]:
                        self.assertFalse(_keys(self.Sales.drill(deeper['kind'], deeper['params'])) & HIDDEN, deeper)

    def test_a_merged_page_shows_marketing_its_own_part_only(self):
        items = self.Sales.get_page('items', {'period': 'month'})
        self.assertEqual({s['part'] for s in items['sections'] if s.get('part')}, {'movers'})
        discounts = self.Sales.get_page('discounts', {'period': 'month'})
        self.assertEqual({s['part'] for s in discounts['sections'] if s.get('part')}, {'offers'})
        self.assertEqual([t['id'] for t in discounts['tabs']], ['offers'])
        admin = self.page('discounts')
        self.assertEqual([t['id'] for t in admin['tabs']], ['offers', 'cashiers', 'points'])

    def test_our_products_lose_the_margin_and_the_stock_for_marketing_only(self):
        mine = self.Sales.get_page('own', {'period': 'month'})
        admin = self.page('own')
        self.assertIn('margin', {k['key'] for k in admin['kpis']})
        self.assertIn('idle', {k['key'] for k in admin['kpis']})
        self.assertIn('running_out', {s['key'] for s in admin['sections']})
        self.assertFalse({'margin', 'idle'} & {k['key'] for k in mine['kpis']})
        self.assertNotIn('running_out', {s['key'] for s in mine['sections']})
        self.assertNotIn('margin', ' '.join(k['sub'] or '' for k in mine['kpis']))
        # Zaki says nothing on marketing's page about a figure it does not get.
        texts = ' '.join(n['text'] for n in self.section(mine, 'advice')['items'])
        self.assertNotIn('margin', texts)
        self.assertNotIn('450', texts)                   # ours sitting unsold, at cost

    def test_marketing_is_refused_every_other_page_and_drill(self):
        for page in set(PAGES) - set(MARKETING_PAGES):
            with self.assertRaises(AccessError, msg=page):
                self.Sales.get_page(page, {'period': 'month'})
        params = {'start': '2026-10-01', 'end': '2026-10-03', 'stores': None}
        for kind in ('margin_items', 'margin_depts', 'stock_items', 'docs', 'doc', 'shifts', 'branches', 'depts',
                     'supplier_balances'):
            with self.assertRaises(AccessError, msg=kind):
                self.Sales.drill(kind, params)
        for kind in ('margin', 'bad_cost', 'below_cost', 'all'):
            with self.assertRaises(AccessError, msg=kind):
                self.Sales.drill('lines', {**params, 'kind': kind})
        with self.assertRaises(AccessError):
            self.Sales.check_invoice({'day': '2026-10-03', 'doc_no': '7'})
        # An invoice opens without its cost.
        invoice = self.Sales.drill('lines', {**params, 'kind': 'below_price'})
        self.assertFalse(_keys(invoice) & HIDDEN)

    def test_the_headline_repeats_the_first_notes(self):
        page = self.page('own')
        notes = self.section(page, 'advice')['items']
        self.assertTrue(page['headline'])
        self.assertEqual(page['headline'], notes[:2])
        self.assertEqual(self.page('glossary')['headline'], [])

    def test_marketing_sees_its_menus_only(self):
        menus = self.env['ir.ui.menu'].with_user(self.marketing).load_web_menus(False)
        xmlids = {m['xmlid'] for m in menus.values() if isinstance(m, dict) and m.get('xmlid')}
        for xmlid in ('menu_smart_sales_root', 'menu_smart_sales_own', 'menu_smart_sales_items',
                      'menu_smart_sales_discounts'):
            self.assertIn(f'retail_smart_sales.{xmlid}', xmlids)
        for xmlid in ('menu_smart_sales_profit', 'menu_smart_sales_stock', 'menu_smart_sales_departments',
                      'menu_smart_sales_owner', 'menu_smart_sales_settings', 'menu_smart_sales_returns'):
            self.assertNotIn(f'retail_smart_sales.{xmlid}', xmlids)
        admin = {m.get('xmlid') for m in self.env['ir.ui.menu'].load_web_menus(False).values() if isinstance(m, dict)}
        self.assertIn('retail_smart_sales.menu_smart_sales_profit', admin)
        # Loyalty is a tab of the cashiers' page now, no menu of its own.
        self.assertIn('retail_smart_sales.menu_smart_sales_returns', admin)
        self.assertNotIn('retail_smart_sales.menu_smart_sales_loyalty', admin)

    def test_marketing_never_opens_how_a_balance_came_about(self):
        # Units of stock are stock: the trace and its movements are the administrator's.
        for kind in ('negative_trace', 'item_moves'):
            with self.subTest(drill=kind), self.assertRaises(AccessError):
                self.Sales.drill(kind, {'sto_id': 2, 'item_id': 22773, 'kinds': ['sold']})
        loyalty = self.env['retail.smart.sales'].with_user(self.marketing)
        with self.assertRaises(AccessError):
            loyalty.get_page('loyalty', {'period': 'month'})
        # The item drill marketing opens loses the balance's account with the balance.
        reva = self.Sales.drill('item', {'item_id': 22773, 'start': '2026-10-01', 'end': '2026-10-03'})
        self.assertFalse([r for r in reva['rows'] if (r.get('titles') or {}).get('balance')
                          or (r.get('drills') or {}).get('balance')])

    def test_an_item_at_a_glance_keeps_its_price_and_sales_for_marketing(self):
        params = {'item_id': 22773, 'start': '2026-10-01', 'end': '2026-10-03'}
        mine = {f['key'] for f in self.Sales.drill('item', params)['facts']}
        theirs = {f['key'] for f in self.env['retail.smart.sales'].drill('item', params)['facts']}
        self.assertEqual(theirs - mine, {'margin', 'balance'})
        self.assertIn('price_today', mine)

    def test_marketing_searches_and_opens_what_it_finds(self):
        # The box is on every reader's screen, and marketing's search raised AccessError.
        for term in ('سكر', '62810', '3'):
            with self.subTest(term=term):
                found = self.Sales.search_items(term, {'period': 'month'})
                self.assertTrue(found['groups'])
                self.assertFalse(_keys(found) & HIDDEN)
                for drill in _drills(found):
                    self.assertFalse(_keys(self.Sales.drill(drill['kind'], drill['params'])) & HIDDEN, drill)
