#!/usr/bin/env python3
"""Tests for the market-price agent, without the network.

    python market_agent/test_market.py

The sites are replaced by pages and robots.txt files built in the test; retail_sales is a real
PostgreSQL database, as for pos_sync_agent. MARKET_TEST_DSN (else TRUE5_TEST_DSN, else the local
socket) points at a server where the current user may create databases; set, an unreachable one
fails the tests, unset, they are skipped.
"""
import gzip
import http.server
import io
import json
import os
import sys
import tempfile
import threading
import unittest
import urllib.error
from datetime import date, timedelta
from decimal import Decimal
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parent))

import agent  # noqa: E402
import fetch  # noqa: E402
import store  # noqa: E402
from sites import SITES, Offer, Site, SitemapSite, file_import, gtin, key_of  # noqa: E402
from sites import schema_org, sitemap  # noqa: E402

NAMED_DSN = os.environ.get('MARKET_TEST_DSN') or os.environ.get('TRUE5_TEST_DSN')
DSN = NAMED_DSN or 'host=/var/run/postgresql dbname=postgres user=root'
TEST_DB = 'retail_market_test'
TODAY = date.today()
UA = agent.USER_AGENT.format(contact='prices@retail.example')
UA = agent.USER_AGENT.format(contact='prices@retail.example')
SPELLINGS = {'carrefour': 'carrefour', 'carrefour egypt': 'carrefour', 'كارفور': 'carrefour',
             'seoudi': 'seoudi', 'سعودي': 'seoudi'}


def _settings(tmp, **site):
    base = {'code': 'seoudi', 'name': 'Seoudi', 'aliases': ['سعودي'], 'enabled': False, 'base_url': '',
            'terms_confirmed_by': '', 'terms_confirmed_on': None, 'permission': '', 'kind': 'chain'}
    return {'dsn': _test_dsn(), 'contact': 'prices@retail.example', 'user_agent': UA, 'delay': 10,
            'daily_pages': 5,
            'inbox': Path(tmp) / 'inbox',
            'sites': [{**base, 'code': 'carrefour', 'name': 'Carrefour Egypt', 'aliases': ['كارفور']}, {**base, **site}]}


def _sheet(folder, name, text):
    path = Path(folder) / name
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding='utf-8-sig')
    return path


class Barcodes(unittest.TestCase):

    def test_a_valid_barcode_is_kept_as_fourteen_digits(self):
        self.assertEqual(gtin('6221007015130'), '06221007015130')
        self.assertEqual(gtin('٦٢٢١٠٠٧٠١٥١٣٠'), '06221007015130')
        self.assertEqual(gtin(6221007015130.0), '06221007015130')     # how Excel keeps it

    def test_a_wrong_check_digit_is_refused_not_dropped(self):
        with self.assertRaises(ValueError):
            gtin('6221007015131')
        with self.assertRaises(ValueError):
            gtin('1023')
        self.assertIsNone(gtin(''))

    def test_a_key_is_the_same_however_it_was_typed(self):
        self.assertEqual(key_of('زيت  عباد', '1 لتر'), key_of('زيت عباد', '1   لتر'))
        self.assertNotEqual(key_of('زيت عباد', '1 لتر'), key_of('زيت عباد', '800 مل'))


class Sheets(unittest.TestCase):

    def setUp(self):
        self.tmp = tempfile.mkdtemp()

    def test_a_sheet_in_english_or_arabic_headers(self):
        path = _sheet(self.tmp, 'a.csv', "competitor,product,size,price,barcode,date\n"
                                         "Carrefour Egypt,زيت عباد الشمس,1 لتر,72.50,6221007015130,2026-10-15\n"
                                         "سعودي,سكر,1 كجم,٣٥,,\n")
        offers, errors = file_import.read(path, SPELLINGS, TODAY)
        self.assertEqual(errors, [])
        oil, sugar = offers
        self.assertEqual((oil.competitor_id, oil.product_key, oil.price, oil.observed_on),
                         ('carrefour', '06221007015130', Decimal('72.50'), date(2026, 10, 15)))
        self.assertEqual((sugar.competitor_id, sugar.price, sugar.observed_on, sugar.barcode, sugar.source),
                         ('seoudi', Decimal('35'), TODAY, None, 'staff'))
        self.assertEqual(sugar.product_key, key_of('سكر', '1 كجم'))
        arabic = _sheet(self.tmp, 'b.csv', "المنافس,الصنف,السعر,التاريخ,المصدر\nكارفور,سكر,34.75,15/10/2026,ملف\n")
        offers, errors = file_import.read(arabic, SPELLINGS, TODAY)
        self.assertEqual((errors, offers[0].observed_on, offers[0].source), ([], date(2026, 10, 15), 'file'))

    def test_one_bad_row_and_nothing_of_the_file_is_read(self):
        path = _sheet(self.tmp, 'bad.csv', "competitor,product,price,barcode,date\n"
                                           "carrefour,سكر,35,,\n"
                                           "lulu,سكر,35,,\n"
                                           "carrefour,زيت,abc,,\n"
                                           "carrefour,ملح,5.123,,\n"
                                           "carrefour,أرز,30,6221007015131,\n"
                                           f"carrefour,شاي,30,,{TODAY + timedelta(days=1)}\n"
                                           "carrefour,سكر,36,,\n")
        offers, errors = file_import.read(path, SPELLINGS, TODAY)
        self.assertEqual(offers, [])
        self.assertEqual([e.split(':')[0] for e in errors],
                         [f'bad.csv line {n}' for n in (3, 4, 5, 6, 7, 8)])
        self.assertIn('lulu', errors[0])
        self.assertIn('line 2 already', errors[5])

    def test_a_sheet_without_a_price_column_says_so(self):
        offers, errors = file_import.read(_sheet(self.tmp, 'c.csv', "competitor,product\nseoudi,سكر\n"),
                                          SPELLINGS, TODAY)
        self.assertEqual(offers, [])
        self.assertIn('price', errors[0])

    def test_an_xlsx_sheet(self):
        try:
            import openpyxl
        except ImportError:
            self.skipTest('openpyxl is not installed')
        book = openpyxl.Workbook()
        sheet = book.active
        sheet.append(['competitor', 'product', 'size', 'price', 'barcode', 'date'])
        sheet.append(['Seoudi', 'زيت عباد', '800 مل', 59.5, 6221007015130, date(2026, 10, 14)])
        path = Path(self.tmp) / 'd.xlsx'
        book.save(path)
        offers, errors = file_import.read(path, SPELLINGS, TODAY)
        self.assertEqual(errors, [])
        self.assertEqual((offers[0].price, offers[0].barcode, offers[0].observed_on),
                         (Decimal('59.5'), '06221007015130', date(2026, 10, 14)))


class Gate(unittest.TestCase):

    def site(self, code='seoudi', **kw):
        return {'code': code, 'enabled': True, 'base_url': 'https://shop.example', 'terms_confirmed_by': 'Owner',
                'terms_confirmed_on': date(2026, 10, 1), 'permission': '', **kw}

    def gate(self, site, contact='prices@retail.example'):
        return (agent.gate(site, contact) or ('read',))[0]

    def test_every_site_ships_disabled(self):
        settings = agent.load_config(Path(__file__).resolve().parent / 'config.example.ini')
        self.assertEqual(sorted(s['code'] for s in settings['sites']), sorted(SITES))
        self.assertEqual({s['code']: self.gate(s) for s in settings['sites']}, {code: 'disabled' for code in SITES})
        by_code = {s['code']: s for s in settings['sites']}
        self.assertEqual({c for c, s in by_code.items() if s['render_resources'] == 'full'}, {'kheirzaman'})
        self.assertEqual({c for c, s in by_code.items() if s['render'] == 'browser'}, {'fergany', 'kheirzaman'})
        # The owner's choice of El Fergany's Nasr City branch, picked in the browser.
        self.assertEqual(by_code['fergany']['area'], 'مدينة نصر - القاهرة')
        self.assertEqual(fetch.choose_steps(by_code['fergany']['choose'])[-2:],
                         [('select', '.beanches-box select#Branches', 'مدينة نصر'),
                          ('click', '.beanches-box button.branch-btn:not([disabled])', None)])
        self.assertEqual(settings['user_agent'], 'PriceCheck/1.0 (+)')

    def test_the_first_thing_missing_is_the_reason(self):
        self.assertEqual(self.gate(self.site(enabled=False)), 'disabled')
        self.assertEqual(self.gate(self.site(terms_confirmed_by='')), 'terms_unconfirmed')
        self.assertEqual(self.gate(self.site(), contact=''), 'no_contact')
        self.assertEqual(self.gate(self.site(base_url='')), 'no_address')
        with patch.dict(SITES, {'stub': Site}):
            self.assertEqual(self.gate(self.site('stub')), 'not_built')
        self.assertEqual(self.gate(self.site()), 'read')
        self.assertEqual(self.gate(self.site(code='lulu')), 'unknown')

    def test_a_permission_stands_for_terms_not_yet_read(self):
        unread = self.site(terms_confirmed_by='', terms_confirmed_on=None)
        self.assertEqual(self.gate(unread), 'terms_unconfirmed')
        self.assertEqual(self.gate({**unread, 'permission': 'email from Seoudi, 2026-10-20'}), 'read')

    def test_a_site_forbidden_by_its_terms_is_refused_unless_a_permission_is_recorded(self):
        # A site whose terms forbid automated reading stays refused until a permission is recorded.
        with patch.dict(SITES, {'carrefour': Forbidden}):
            # Enabled by someone, and even with terms «confirmed»: still refused.
            self.assertEqual(self.gate(self.site('carrefour')), 'forbidden_by_terms')
            self.assertEqual(self.gate(self.site('carrefour', enabled=False)), 'forbidden_by_terms')
            allowed = self.site('carrefour', permission='written, store management, 2026-10-17',
                                terms_confirmed_by='', terms_confirmed_on=None)
            self.assertEqual(self.gate(allowed), 'read')
            self.assertEqual(self.gate({**allowed, 'enabled': False}), 'disabled')
        self.assertFalse(SITES['carrefour'].forbidden_by_terms)

    def test_the_sites_chosen_with_the_owner_share_the_generic_adapter(self):
        # Spinneys, Talabat Mart, Breadfast, BIM and Kazyon dropped.
        self.assertEqual(set(SITES), {'fergany', 'carrefour', 'metro', 'kheirzaman', 'seoudi', 'hyperone'})
        self.assertTrue(all(issubclass(adapter, SitemapSite) for adapter in SITES.values()))
        with self.assertRaises(NotImplementedError):
            Site().start_urls('https://shop.example')
        carrefour = SITES['carrefour']()
        self.assertTrue(carrefour.is_product('https://www.carrefouregypt.com/mafegy/ar/milk/almarai-1l/p/12345'))
        self.assertFalse(carrefour.is_product('https://www.carrefouregypt.com/mafegy/en/milk/almarai-1l/p/12345'))
        self.assertFalse(carrefour.is_product('https://www.carrefouregypt.com/mafegy/ar/c/FEGY1000000'))
        # config.ini may say otherwise once the first probe has shown the addresses.
        english = SITES['carrefour']({'language_path': '/mafegy/en/'})
        self.assertTrue(english.is_product('https://www.carrefouregypt.com/mafegy/en/milk/almarai-1l/p/12345'))
        seoudi = SITES['seoudi']({'product_pattern': r'\.html$'})
        self.assertTrue(seoudi.is_product('https://seoudi.example/oil-1l.html'))

    def test_the_addresses_seen_on_each_site(self):
        """What each site's pages looked like from a browser (the modules say more)."""
        seoudi, metro, kz, fergany = SITES['seoudi'](), SITES['metro'](), SITES['kheirzaman'](), SITES['fergany']()
        self.assertTrue(seoudi.is_product('https://seoudisupermarket.com/en/milka-white-chocolate-100-g'))
        self.assertFalse(seoudi.is_product('https://seoudisupermarket.com/en/dairy-eggs-cheese/milk-cream'))
        self.assertTrue(fergany.is_listing('https://elfergany.com/categories/herbalist-department'))
        self.assertFalse(fergany.is_listing('https://elfergany.com/branches'))
        self.assertTrue(metro.is_product('https://www.metro-markets.com/product/Almarai-Full-Fat-Milk---1L/25802'))
        self.assertTrue(metro.is_listing('https://www.metro-markets.com/categoryl1/Dairy/6'))
        self.assertFalse(metro.is_listing('https://www.metro-markets.com/product/Almarai-Full-Fat-Milk---1L/25802'))
        self.assertTrue(kz.is_product('https://www.kheirzaman.com/product/845/x'))
        self.assertTrue(kz.is_listing('https://www.kheirzaman.com/category/1/3/x'))
        self.assertEqual((kz.render, fergany.render, metro.render, seoudi.render), (True, True, False, False))
        # config.ini may turn the browser on or off for a site.
        self.assertFalse(SITES['kheirzaman']({'render': 'http'}).render)
        self.assertTrue(SITES['seoudi']({'render': 'browser'}).render)


class Forbidden(SitemapSite):
    code = 'carrefour'
    forbidden_by_terms = True


class _Response(io.BytesIO):
    def __enter__(self):
        return self

    def __exit__(self, *exc):
        self.close()


class FakeWeb:
    """A site: {url: bytes, an HTTP status, or a list of those answered in turn (the last one kept)};
    a status as (status, headers) sends headers too. Remembers what was asked and with which
    User-Agent."""

    def __init__(self, pages):
        self.pages, self.asked = pages, []

    def __call__(self, request, timeout=None):
        self.asked.append((request.full_url, request.get_header('User-agent')))
        found = self.pages.get(request.full_url, 404)
        if isinstance(found, list):
            found = found.pop(0) if len(found) > 1 else found[0]
        if isinstance(found, tuple):
            raise urllib.error.HTTPError(request.full_url, found[0], 'status', found[1], None)
        if isinstance(found, int):
            raise urllib.error.HTTPError(request.full_url, found, 'status', {}, None)
        return _Response(found)


class Clock:
    def __init__(self):
        self.now, self.slept = 0.0, []

    def sleep(self, seconds):
        self.slept.append(seconds)
        self.now += seconds


ROBOTS = b"User-agent: *\nDisallow: /private/\nCrawl-delay: 20\n"


class Fetching(unittest.TestCase):

    def fetcher(self, pages, budget=10):
        clock = Clock()
        web = FakeWeb(pages)
        return fetch.Fetcher('https://shop.example', UA, 10, budget, opener=web,
                             sleep=clock.sleep, clock=lambda: clock.now), web, clock

    def test_robots_txt_is_obeyed_and_its_crawl_delay_kept(self):
        f, web, clock = self.fetcher({'https://shop.example/robots.txt': ROBOTS, 'https://shop.example/a': b'A',
                                      'https://shop.example/b': b'B'})
        self.assertFalse(f.allowed('https://shop.example/private/x'))
        self.assertFalse(f.allowed('https://elsewhere.example/a'))
        with self.assertRaises(fetch.Refused):
            f.fetch('https://shop.example/private/x')
        self.assertEqual((f.fetch('https://shop.example/a'), f.fetch('https://shop.example/b')), (b'A', b'B'))
        self.assertEqual(clock.slept, [20.0])
        # One honest name on every request, robots.txt included.
        self.assertEqual({agent_ for _url, agent_ in web.asked}, {'PriceCheck/1.0 (+prices@retail.example)'})
        self.assertNotIn('https://shop.example/private/x', [u for u, _a in web.asked])

    def test_no_robots_txt_allows_everything_and_an_unreadable_one_nothing(self):
        f, _web, _clock = self.fetcher({'https://shop.example/a': b'A'})
        self.assertEqual(f.fetch('https://shop.example/a'), b'A')
        self.assertTrue(f.robots_missing)
        f, _web, _clock = self.fetcher({'https://shop.example/robots.txt': 500})
        with self.assertRaises(fetch.Refused):
            f.read_robots()

    def test_the_site_with_or_without_www(self):
        f, _web, _clock = self.fetcher({'https://shop.example/robots.txt': b''})
        self.assertTrue(f.allowed('https://www.shop.example/a'))
        self.assertFalse(f.allowed('https://shop.example.evil/a'))

    def test_a_short_retry_after_is_waited_out_once(self):
        f, web, clock = self.fetcher({'https://shop.example/robots.txt': b'',
                                      'https://shop.example/a': [(429, {'Retry-After': '30'}), b'A'],
                                      'https://shop.example/b': [(503, {'Retry-After': '30'}),
                                                                 (503, {'Retry-After': '30'})],
                                      'https://shop.example/c': (429, {'Retry-After': '3600'}),
                                      'https://shop.example/d': (403, {'Retry-After': '1'}),
                                      'https://shop.example/e': 429})
        self.assertEqual(f.fetch('https://shop.example/a'), b'A')
        self.assertEqual(clock.slept, [30])
        for page in 'bcde':
            with self.assertRaises(fetch.Blocked):
                f.fetch(f'https://shop.example/{page}')
        self.assertEqual([u for u, _a in web.asked].count('https://shop.example/b'), 2)
        self.assertEqual(f.pages, 5)

    def test_certificates_are_checked_by_the_system_when_truststore_is_there(self):
        injected = []
        fake = type(sys)('truststore')
        fake.inject_into_ssl = lambda: injected.append(True)
        with patch.dict(sys.modules, {'truststore': fake}):
            self.assertTrue(fetch.use_system_certificates())
        self.assertEqual(injected, [True])
        with patch.dict(sys.modules, {'truststore': None}):
            self.assertFalse(fetch.use_system_certificates())

    def test_retry_after_as_a_number_or_a_date(self):
        self.assertEqual(fetch.retry_after({'Retry-After': '120'}), 120)
        self.assertEqual(fetch.retry_after({'Retry-After': 'Wed, 21 Oct 2026 07:28:30 GMT'},
                                           now=lambda: 1792567680.0), 30)
        self.assertIsNone(fetch.retry_after({'Retry-After': 'soon'}))
        self.assertIsNone(fetch.retry_after({}))

    def test_the_budget_and_a_site_turning_us_away(self):
        f, _web, _clock = self.fetcher({'https://shop.example/robots.txt': b'', 'https://shop.example/a': b'A',
                                        'https://shop.example/busy': 429}, budget=2)
        with self.assertRaises(fetch.Blocked):
            f.fetch('https://shop.example/busy')
        f.fetch('https://shop.example/a')
        with self.assertRaises(fetch.Refused) as spent:
            f.fetch('https://shop.example/a')
        self.assertNotIsInstance(spent.exception, fetch.Blocked)

    def test_a_challenge_page_is_a_block_and_a_login_captcha_is_not(self):
        f, _web, _clock = self.fetcher({
            'https://shop.example/robots.txt': b'',
            'https://shop.example/wall': b'<html><title>Just a moment...</title><div id="cf-challenge"></div>',
            'https://shop.example/page': b'<html><form class="login"><div class="g-recaptcha"></div></form>'})
        with self.assertRaises(fetch.Blocked):
            f.fetch('https://shop.example/wall')
        self.assertIn(b'recaptcha', f.fetch('https://shop.example/page'))


class _Site(http.server.BaseHTTPRequestHandler):
    """A real site on 127.0.0.1, for what only the real opener does: redirects and long answers."""
    big = b''

    def do_GET(self):
        port = self.server.server_address[1]
        targets = {'/home': f'http://127.0.0.1:{port}/a', '/away': f'http://localhost:{port}/a',
                   '/hidden': '/private/x'}
        if self.path in targets:
            self.send_response(302)
            self.send_header('Location', targets[self.path])
            self.end_headers()
            return
        # ROBOTS without its crawl-delay, which would make every second fetch here wait 20 seconds.
        body = {'/robots.txt': b'User-agent: *\nDisallow: /private/\n', '/a': b'A', '/private/x': b'secret',
                '/big': self.big}.get(self.path)
        self.send_response(200 if body is not None else 404)
        self.end_headers()
        self.wfile.write(body or b'')

    def log_message(self, *args):
        pass


class Redirects(unittest.TestCase):
    """A redirect is followed only to a page the agent would have read anyway, and no answer is read
    past MAX_BYTES."""

    def setUp(self):
        self.server = http.server.ThreadingHTTPServer(('127.0.0.1', 0), _Site)
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        self.base = f'http://127.0.0.1:{self.server.server_address[1]}'
        self.fetcher = fetch.Fetcher(self.base, UA, 0, 10)

    def tearDown(self):
        self.server.shutdown()
        self.server.server_close()

    def test_a_redirect_on_the_same_site_is_followed(self):
        self.assertEqual(self.fetcher.fetch(f'{self.base}/home'), b'A')

    def test_a_redirect_to_another_host_is_not(self):
        with self.assertRaises(urllib.error.HTTPError) as caught:
            self.fetcher.fetch(f'{self.base}/away')
        self.assertEqual(caught.exception.code, 302)

    def test_a_redirect_to_a_page_robots_txt_refuses_is_not(self):
        with self.assertRaises(urllib.error.HTTPError):
            self.fetcher.fetch(f'{self.base}/hidden')

    def test_an_answer_past_the_ceiling_is_not_read(self):
        with patch.object(fetch, 'MAX_BYTES', 1000), patch.object(_Site, 'big', b'x' * 1001):
            with self.assertRaises(fetch.Refused):
                self.fetcher.fetch(f'{self.base}/big')
        with patch.object(fetch, 'MAX_BYTES', 1000), patch.object(_Site, 'big', b'x' * 1000):
            self.assertEqual(len(self.fetcher.fetch(f'{self.base}/big')), 1000)


class Shop(Site):
    """A built adapter over FakeWeb pages: «name|price» lines, «next:<url>» for the next page."""
    code = 'seoudi'
    built = True

    def start_urls(self, base_url):
        return [base_url + '/list/1', base_url + '/private/list']

    def parse(self, url, body, today):
        offers, more = [], []
        for line in body.decode().splitlines():
            if line.startswith('next:'):
                more.append(line[5:])
            else:
                name, price = line.split('|')
                offers.append(Offer('seoudi', name, name, Decimal(price), today))
        return offers, more


SHOP = {'https://shop.example/robots.txt': ROBOTS,
        'https://shop.example/list/1': 'سكر|35\nnext:https://shop.example/list/2'.encode(),
        'https://shop.example/list/2': 'زيت|72.5'.encode()}
ENABLED = {'enabled': True, 'base_url': 'https://shop.example', 'terms_confirmed_by': 'Owner',
           'terms_confirmed_on': date(2026, 10, 1)}


class ReadingASite(unittest.TestCase):

    def test_a_built_site_is_read_page_by_page_within_robots_txt(self):
        clock = Clock()
        with patch.dict(SITES, {'seoudi': Shop}):
            offers, pages, status, message = agent.read_site(
                {'code': 'seoudi', **ENABLED}, {'user_agent': UA, 'delay': 10}, 10, TODAY,
                opener=FakeWeb(SHOP), sleep=clock.sleep)
        self.assertEqual((status, pages), ('ok', 2))
        self.assertEqual(sorted((o.name, o.price) for o in offers), [('زيت', Decimal('72.5')), ('سكر', Decimal('35'))])
        self.assertIn('1 page(s) robots.txt does not allow', message)

    def test_a_dry_run_reads_robots_txt_and_nothing_else(self):
        web = FakeWeb(SHOP)
        with patch.dict(SITES, {'seoudi': Shop}), tempfile.TemporaryDirectory() as tmp:
            self.assertEqual(agent.dry_run(_settings(tmp, **ENABLED), [], opener=web), 0)
        self.assertEqual([u for u, _a in web.asked], ['https://shop.example/robots.txt'])


# --------------------------------------------------------------------------- the generic adapter

def _barcode(twelve):
    """A valid GTIN-13 from its first twelve digits."""
    total = sum(int(d) * (3 if i % 2 else 1) for i, d in enumerate(twelve))
    return twelve + str((10 - total % 10) % 10)


def _ld(*objects):
    return ''.join(f'<script type="application/ld+json">{json.dumps(o, ensure_ascii=False)}</script>'
                   for o in objects)


def _product(name, price, currency='EGP', **more):
    return {'@context': 'https://schema.org', '@type': 'Product', 'name': name,
            'offers': {'@type': 'Offer', 'price': price, 'priceCurrency': currency,
                       'availability': 'https://schema.org/InStock'}, **more}


def _html(head='', body=''):
    return f'<!doctype html><html><head><title>x</title>{head}</head><body>{body}</body></html>'.encode()


OIL = _barcode('622100701513')
PAGE_JSON_LD = _html(_ld({'@type': 'BreadcrumbList'},
                         _product('زيت عباد الشمس 1 لتر', '72.50', gtin13=OIL, sku='CR-1', brand={'name': 'كريستال'})))
PAGE_GRAPH = _html(_ld({'@context': 'https://schema.org', '@graph': [
    {'@type': 'WebPage', 'name': 'page'},
    {'@type': ['Product'], 'name': 'Sugar 1 kg', 'sku': 'S-9',
     'offers': [{'@type': 'Offer', 'price': 35, 'priceCurrency': 'EGP'}]}]}))
PAGE_MICRODATA = _html(body="""
<div itemscope itemtype="https://schema.org/Product">
  <h1 itemprop="name">  أرز مصري
     5 كجم </h1>
  <meta itemprop="gtin13" content="%s">
  <span itemprop="sku">R-5</span>
  <div itemprop="offers" itemscope itemtype="https://schema.org/Offer">
    <span itemprop="price" content="١٢٠٫٧٥">١٢٠٫٧٥ ج.م</span>
    <meta itemprop="priceCurrency" content="EGP">
    <link itemprop="availability" href="https://schema.org/OutOfStock">
  </div>
</div>""" % _barcode('622100000001'))
PAGE_OG = _html('<meta property="og:title" content="Tea 100 bags">'
                '<meta property="product:price:amount" content="1,045.00">'
                '<meta property="product:price:currency" content="EGP">')
PAGE_NO_PRICE = _html(_ld({'@type': 'Product', 'name': 'Rice', 'offers': {'@type': 'Offer', 'price': '0',
                                                                        'priceCurrency': 'EGP'}}))
PAGE_DOLLARS = _html(_ld(_product('Rice', '3.10', 'USD')))
PAGE_TWO = _html(_ld(_product('Rice', '30'), _product('Pasta', '20')))
PAGE_NOTHING = _html(body='<h1>About us</h1>')


class ProductPages(unittest.TestCase):

    def test_json_ld_product(self):
        found = schema_org.parse(PAGE_JSON_LD, 'https://shop.example/p/oil')
        self.assertEqual((found.name, found.price, found.currency, found.barcode, found.sku, found.availability,
                          found.how),
                         ('كريستال زيت عباد الشمس 1 لتر', Decimal('72.50'), 'EGP', '0' + OIL, 'CR-1', 'InStock',
                          'json-ld'))
        if schema_org.pack_size:
            self.assertEqual(found.size_text, '1000 ml')

    def test_json_ld_inside_a_graph_and_an_array_of_offers(self):
        found = schema_org.parse(PAGE_GRAPH)
        self.assertEqual((found.name, found.price, found.barcode, found.sku), ('Sugar 1 kg', Decimal('35.00'), None,
                                                                             'S-9'))

    def test_microdata_when_there_is_no_json_ld(self):
        found = schema_org.parse(PAGE_MICRODATA)
        self.assertEqual((found.name, found.price, found.currency, found.sku, found.availability, found.how),
                         ('أرز مصري 5 كجم', Decimal('120.75'), 'EGP', 'R-5', 'OutOfStock', 'microdata'))
        self.assertEqual(found.barcode, '0' + _barcode('622100000001'))

    def test_open_graph_as_the_last_resort(self):
        found = schema_org.parse(PAGE_OG)
        self.assertEqual((found.name, found.price, found.how), ('Tea 100 bags', Decimal('1045.00'), 'open-graph'))

    def test_no_price_is_a_reason_never_a_zero(self):
        for page, reason in ((PAGE_NO_PRICE, 'no_price'), (PAGE_DOLLARS, 'not_egp'), (PAGE_TWO, 'several_products'),
                             (PAGE_NOTHING, 'no_product_data')):
            with self.assertRaises(schema_org.Skipped) as skipped:
                schema_org.parse(page)
            self.assertEqual(skipped.exception.reason, reason)

    def test_a_brand_given_as_a_code_is_not_put_before_the_name(self):
        # Carrefour: «brand»: «food_el_gawhara».
        coded = schema_org.parse(_html(_ld(_product('الجوهرة شاي اسود - 40 جم', '12.50', brand='food_el_gawhara'))))
        self.assertEqual(coded.name, 'الجوهرة شاي اسود - 40 جم')
        named = schema_org.parse(_html(_ld(_product('Rice 1 kg', '30', brand={'name': 'Doha'}))))
        self.assertEqual(named.name, 'Doha Rice 1 kg')

    def test_a_wrong_barcode_is_dropped_not_the_price(self):
        found = schema_org.parse(_html(_ld(_product('Rice', '30', gtin13='6221007015131'))))
        self.assertEqual((found.price, found.barcode), (Decimal('30.00'), None))


def _sitemap(*urls, index=False):
    tag, entry = ('sitemapindex', 'sitemap') if index else ('urlset', 'url')
    locs = ''.join(f'<{entry}><loc>{u}</loc></{entry}>' for u in urls)
    return f'<?xml version="1.0" encoding="UTF-8"?><{tag} xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">' \
           f'{locs}</{tag}>'.encode()


BASE = 'https://shop.example'


def _catalogue(count, secret=(), gz_from=None):
    """A shop of `count` product pages /p/item-NN behind a sitemap index: products in two sitemaps,
    the second gzipped, plus a sitemap of other pages. robots.txt disallows /p/secret-."""
    names = [f'{BASE}/p/item-{n:03d}' for n in range(count)]
    half = count // 2 if gz_from is None else gz_from
    pages = {
        f'{BASE}/robots.txt': f"User-agent: *\nDisallow: /p/secret-\nSitemap: {BASE}/sitemap_index.xml\n".encode(),
        f'{BASE}/sitemap_index.xml': _sitemap(f'{BASE}/sitemap-pages.xml', f'{BASE}/sitemap-products-1.xml',
                                              f'{BASE}/sitemap-products-2.xml.gz', index=True),
        f'{BASE}/sitemap-pages.xml': _sitemap(f'{BASE}/about', f'{BASE}/c/oils'),
        f'{BASE}/sitemap-products-1.xml': _sitemap(*names[:half], *[f'{BASE}/p/secret-{s}' for s in secret]),
        f'{BASE}/sitemap-products-2.xml.gz': gzip.compress(_sitemap(*names[half:])),
    }
    for n, url in enumerate(names):
        pages[url] = _html(_ld(_product(f'Item {n}', f'{10 + n}.50', sku=f'SKU-{n}')))
    for s in secret:
        pages[f'{BASE}/p/secret-{s}'] = _html(_ld(_product('Secret', '1')))
    return pages, names


class Chain(SitemapSite):
    code = 'seoudi'


def _night(pages, state, day, budget):
    """One night of the generic adapter over FakeWeb pages; (offers, status, message, product urls asked)."""
    clock = Clock()
    web = FakeWeb(pages)
    fetcher = fetch.Fetcher(BASE, UA, 5, budget, opener=web, sleep=clock.sleep, clock=lambda: clock.now)
    fetcher.read_robots()
    offers, status, message = Chain().collect(fetcher, state, day)
    return offers, status, message, [u for u, _a in web.asked if '/p/' in u], web


class Sitemaps(unittest.TestCase):

    def test_an_index_a_plain_sitemap_and_a_gzipped_one(self):
        self.assertEqual(sitemap.read_sitemap(_sitemap(f'{BASE}/a.xml', index=True)), ('index', [f'{BASE}/a.xml']))
        self.assertEqual(sitemap.read_sitemap(_sitemap(f'{BASE}/p/1')), ('urlset', [f'{BASE}/p/1']))
        self.assertEqual(sitemap.read_sitemap(gzip.compress(_sitemap(f'{BASE}/p/2'))), ('urlset', [f'{BASE}/p/2']))
        with self.assertRaises(ValueError):
            sitemap.read_sitemap(b'<html>not a sitemap</html>')
        # An entity bomb never reaches the parser: a sitemap has no DTD.
        bomb = b'<?xml version="1.0"?><!DOCTYPE u [<!ENTITY a "aaaa">]><urlset>&a;</urlset>'
        with self.assertRaisesRegex(ValueError, 'DTD'):
            sitemap.read_sitemap(bomb)

    def test_disallowed_product_pages_are_never_fetched_nor_kept(self):
        pages, names = _catalogue(6, secret=('a', 'b'))
        state = sitemap.CrawlState()
        offers, status, message, asked, web = _night(pages, state, date(2026, 10, 20), 50)
        self.assertEqual(status, 'ok')
        self.assertEqual(sorted(asked), names)
        self.assertFalse(any('secret' in u for u, _a in web.asked))
        self.assertFalse(any('secret' in u for u in state.pages))
        self.assertEqual(sorted(o.price for o in offers), [Decimal(f'{10 + n}.50') for n in range(6)])
        self.assertEqual({o.product_key for o in offers}, {f'SKU-{n}' for n in range(6)})
        self.assertNotIn('about', ' '.join(state.pages))

    def test_the_rotation_walks_the_whole_catalogue_over_days(self):
        pages, names = _catalogue(12)
        state, day, seen = sitemap.CrawlState(), date(2026, 10, 20), []
        # Night 1: the index and its three sitemaps take 4 of the 10 pages.
        _o, _s, _m, asked, _w = _night(pages, state, day, 10)
        self.assertEqual(asked, names[:6])
        seen.append(asked)
        # Night 2: no sitemap is due; the six never read first, then the oldest, by address.
        _o, _s, _m, asked, _w = _night(pages, state, day + timedelta(days=1), 10)
        self.assertEqual(asked, names[6:] + names[:4])
        # Night 3 goes on where night 2 stopped.
        _o, _s, _m, asked, _w = _night(pages, state, day + timedelta(days=2), 4)
        self.assertEqual(asked, names[4:8])
        # A second run the same night reads nothing it read already that day.
        _o, _s, _m, asked, _w = _night(pages, state, day + timedelta(days=2), 4)
        self.assertEqual(asked, names[8:12])
        # A week on, the sitemaps are read again.
        _o, _s, _m, _asked, web = _night(pages, state, day + timedelta(days=7), 10)
        self.assertIn(f'{BASE}/sitemap_index.xml', [u for u, _a in web.asked])

    def test_the_pages_never_read_take_a_category_at_a_time_in_turn(self):
        shop = 'https://www.carrefouregypt.com/mafegy/ar'
        plugs = [f'{shop}/plugs/plug-{n}/p/{n}' for n in range(4)]
        oil = [f'{shop}/oil/oil-{n}/p/{10 + n}' for n in range(2)]
        day = date(2026, 10, 27)
        read = sitemap.Page(f'{shop}/rice/rice/p/99', listed_on=day, last_fetched=date(2026, 10, 20), seq=1)
        state = sitemap.CrawlState([sitemap.Page(u, listed_on=day) for u in plugs + oil] + [read])
        order = [p.url for p in state.rotation(day, lambda url: True)]
        self.assertEqual(order, [oil[0], plugs[0], oil[1], plugs[1], plugs[2], plugs[3], read.url])
        self.assertEqual(sitemap.category_of(f'{BASE}/p/1'), '')
        # The shop's own path is never a category.
        self.assertEqual(sitemap.category_of(f'{shop}/p/7', '/mafegy/ar'), '')
        self.assertEqual(sitemap.category_of(f'{shop}/oil/oil-1/p/10', '/mafegy/ar'), 'oil')
        self.assertEqual(sitemap.SitemapSite({'language_path': '/mafegy/ar'}).category_of(f'{shop}/p/7'), '')

    def test_only_the_categories_chosen_are_read(self):
        """config.ini names the categories worth
        reading, or those never read."""
        shop = 'https://www.carrefouregypt.com/mafegy/ar'
        tea, fryer = f'{shop}/loose-tea/gawhara-40g/p/1', f'{shop}/air-fryer/kenwood-5l/p/2'
        chosen = sitemap.SitemapSite({'categories': 'loose-tea,\n  white-sugar  rice'})
        self.assertEqual((chosen.is_product(tea), chosen.is_product(fryer)), (True, False))
        skipped = sitemap.SitemapSite({'skip_categories': 'AIR-FRYER, plugs'})
        self.assertEqual((skipped.is_product(tea), skipped.is_product(fryer)), (True, False))
        self.assertTrue(sitemap.SitemapSite({}).is_product(fryer))

    def test_pages_linked_to_our_items_come_first_oldest_first(self):
        pages, names = _catalogue(8)
        old = date(2026, 10, 1)
        state = sitemap.CrawlState([sitemap.Page(u, listed_on=old, last_fetched=old, seq=n)
                                    for n, u in enumerate(names)],
                                   [sitemap.SitemapFile(f'{BASE}/sitemap_index.xml', old, 'ok', True)])
        for n, seq in ((5, 5), (2, 100), (7, 50)):
            state.pages[names[n]].linked = True
            state.pages[names[n]].seq = seq
        _o, _s, message, asked, _w = _night(pages, state, date(2026, 10, 20), 3)
        self.assertEqual(asked, [names[5], names[7], names[2]])
        self.assertIn('3 linked page(s)', message)

    def test_the_daily_budget_counts_every_page(self):
        pages, names = _catalogue(300)
        offers, status, message, asked, web = _night(pages, sitemap.CrawlState(), date(2026, 10, 20), 200)
        # robots.txt, then the index and its three sitemaps, then 196 product pages: 200 pages.
        self.assertEqual(len(web.asked), 201)
        self.assertEqual((len(asked), len(offers), status), (196, 196, 'ok'))
        self.assertIn('the daily budget of 200 pages is spent', message)

    def test_a_block_keeps_what_was_priced_before_it(self):
        pages, names = _catalogue(6)
        pages[names[3]] = 429
        offers, status, message, asked, _w = _night(pages, sitemap.CrawlState(), date(2026, 10, 20), 50)
        self.assertEqual((status, len(offers), asked), ('blocked', 3, names[:4]))
        self.assertIn('429', message)

    def test_a_page_gone_or_without_a_price_is_skipped_with_its_reason(self):
        pages, names = _catalogue(4)
        pages[names[0]] = 404
        pages[names[1]] = PAGE_DOLLARS
        state = sitemap.CrawlState()
        offers, status, message, _asked, _w = _night(pages, state, date(2026, 10, 20), 50)
        self.assertEqual((status, len(offers)), ('ok', 2))
        self.assertEqual((state.pages[names[0]].last_result, state.pages[names[1]].last_result), ('http_404', 'not_egp'))
        self.assertIn('1 not_egp', message)


class Probing(unittest.TestCase):

    def settings(self, tmp, **site):
        return _settings(tmp, **{**ENABLED, 'enabled': False, **site})

    def probe(self, settings, code, pages):
        web = FakeWeb(pages)
        with patch.object(agent, '_today_so_far', return_value=(None, 0)), \
                self.assertLogs('retail.market', 'INFO') as logs:
            code = agent.probe(settings, code, opener=web, sleep=Clock().sleep)
        return code, '\n'.join(logs.output), web

    def test_a_probe_prints_what_three_pages_give_and_writes_nothing(self):
        pages, names = _catalogue(10)
        pages[names[1]] = PAGE_NO_PRICE
        with tempfile.TemporaryDirectory() as tmp, patch.dict(SITES, {'seoudi': Chain}):
            exit_code, out, web = self.probe(self.settings(tmp), 'seoudi', pages)
        self.assertEqual(exit_code, 0)
        self.assertIn('Item 0 | 10.50 EGP', out)
        self.assertIn('skipped, no_price', out)
        self.assertIn('Item 2 | 12.50 EGP', out)
        self.assertIn('an index of 3 sitemap(s)', out)
        product_pages = [u for u, _a in web.asked if '/p/' in u]
        self.assertEqual(product_pages, names[:3])
        self.assertLessEqual(len(web.asked) - 1, agent.PROBE_PAGES)

    def test_a_probe_obeys_the_gate_except_enabled(self):
        pages, _names = _catalogue(4)
        with tempfile.TemporaryDirectory() as tmp, patch.dict(SITES, {'carrefour': Forbidden}):
            exit_code, out, web = self.probe(self.settings(tmp), 'carrefour', pages)
            self.assertEqual((exit_code, web.asked), (1, []))
            self.assertIn('forbidden_by_terms', out)
            exit_code, out, web = self.probe(self.settings(tmp, terms_confirmed_by=''), 'seoudi', pages)
            self.assertEqual((exit_code, web.asked), (1, []))
            self.assertIn('terms_unconfirmed', out)



# --------------------------------------------------------------------------- the browser, category pages, selectors

class FakeBrowser:
    """Scrapling's browser in the tests: {url: bytes, a status, or (status, bytes, final url)}."""

    def __init__(self, pages):
        self.pages, self.asked, self.closed = pages, [], False

    def __call__(self, url):
        self.asked.append(url)
        found = self.pages.get(url, 404)
        if isinstance(found, tuple):
            return found
        if isinstance(found, int):
            return found, b'', url
        return 200, found, url

    def close(self):
        self.closed = True


class Rendering(unittest.TestCase):

    def fetcher(self, pages, rendered):
        clock = Clock()
        browser = FakeBrowser(rendered)
        f = fetch.Fetcher(BASE, UA, 5, 10, opener=FakeWeb(pages), sleep=clock.sleep, clock=lambda: clock.now,
                          browser=browser)
        return f, browser, clock

    def test_only_pages_asked_with_render_go_through_the_browser(self):
        f, browser, clock = self.fetcher({f'{BASE}/robots.txt': b'User-agent: *\nDisallow: /private/\n',
                                          f'{BASE}/plain': b'P'},
                                         {f'{BASE}/drawn': b'<h4>Drawn</h4>'})
        self.assertEqual(f.fetch(f'{BASE}/plain'), b'P')
        self.assertEqual(f.fetch(f'{BASE}/drawn', render=True), b'<h4>Drawn</h4>')
        self.assertEqual(browser.asked, [f'{BASE}/drawn'])
        # The same rules: robots.txt, the delay, the budget.
        with self.assertRaises(fetch.Refused):
            f.fetch(f'{BASE}/private/x', render=True)
        self.assertEqual((clock.slept, f.pages), ([5.0], 2))

    def test_render_all_reads_robots_txt_and_sitemaps_through_the_browser_too(self):
        # Carrefour: anything but a browser gets an empty page.
        rendered = {f'{BASE}/robots.txt': b'User-agent: *\nDisallow: /private/\nSitemap: https://shop.example/s.xml\n',
                    f'{BASE}/s.xml': _sitemap(f'{BASE}/p/1')}
        browser = FakeBrowser(rendered)
        web = FakeWeb({f'{BASE}/robots.txt': b'<html><body><p></p></body></html>'})
        f = fetch.Fetcher(BASE, UA, 0, 10, opener=web, sleep=Clock().sleep, browser=browser, render_all=True)
        self.assertEqual(f.sitemaps(), [f'{BASE}/s.xml'])
        self.assertEqual(sitemap.read_sitemap(f.fetch(f'{BASE}/s.xml')), ('urlset', [f'{BASE}/p/1']))
        self.assertFalse(f.allowed(f'{BASE}/private/x'))
        self.assertEqual((browser.asked, web.asked), ([f'{BASE}/robots.txt', f'{BASE}/s.xml'], []))

    def test_a_drawn_page_that_turns_us_away_is_a_block(self):
        f, _browser, _clock = self.fetcher({f'{BASE}/robots.txt': b''}, {
            f'{BASE}/wall': b'<div id="cf-challenge">Checking your browser</div>',
            f'{BASE}/no': 403,
            f'{BASE}/gone': 404,
            f'{BASE}/away': (200, b'x', 'https://elsewhere.example/x')})
        for page in ('wall', 'no'):
            with self.assertRaises(fetch.Blocked):
                f.fetch(f'{BASE}/{page}', render=True)
        for page in ('gone', 'away'):
            with self.assertRaises(urllib.error.HTTPError):
                f.fetch(f'{BASE}/{page}', render=True)

    def test_the_browser_hides_nothing(self):
        """What Scrapling's browser is opened with: our name, no referer made up, no challenge
        solved, no fingerprint noise, one try. Scrapling is replaced by a stand-in that records it."""
        opened = {}
        self.assertTrue(fetch.Browser(UA)._full is False)

        class Session:
            def __init__(self, **kwargs):
                opened.update(kwargs)

            def start(self):
                opened['started'] = True

            def fetch(self, url):
                return type('Page', (), {'status': 200, 'body': '<h4>x</h4>', 'url': url})()

            def close(self):
                opened['closed'] = True

        module = type(sys)('scrapling.fetchers')
        module.StealthySession = Session
        with patch.dict(sys.modules, {'scrapling': type(sys)('scrapling'), 'scrapling.fetchers': module}):
            browser = fetch.Browser(UA)
            self.assertEqual(browser(f'{BASE}/p/1'), (200, b'<h4>x</h4>', f'{BASE}/p/1'))
            browser.close()
        self.assertEqual({k: opened[k] for k in ('useragent', 'google_search', 'solve_cloudflare', 'hide_canvas',
                                                 'retries', 'started', 'closed')},
                         {'useragent': UA, 'google_search': False, 'solve_cloudflare': False, 'hide_canvas': False,
                          'retries': 1, 'started': True, 'closed': True})
        self.assertNotIn('proxy', opened)
        # Images, fonts and stylesheets left out unless the site needs them (Kheir Zaman).
        self.assertTrue(opened['disable_resources'])
        with patch.dict(sys.modules, {'scrapling': type(sys)('scrapling'), 'scrapling.fetchers': module}):
            fetch.Browser(UA, full=True)(f'{BASE}/p/1')
        self.assertFalse(opened['disable_resources'])

    def test_without_scrapling_a_browser_site_is_refused_with_the_reason(self):
        with patch.dict(sys.modules, {'scrapling': None, 'scrapling.fetchers': None}):
            with self.assertRaises(fetch.Refused) as refused:
                fetch.Browser(UA)(f'{BASE}/p/1')
        self.assertIn('scrapling install', str(refused.exception))


def _shop_page(*links, body=''):
    return _html(body=''.join(f'<a href="{href}">x</a>' for href in links) + body)


class Listed(SitemapSite):
    """A shop with no sitemap: its home page and category pages /cat/<n> link to products /item/<n>."""
    code = 'seoudi'
    product_pattern = r'^/item/\d+$'
    listing_pattern = r'^/cat/'


def _listed_shop():
    product = {n: _html(_ld(_product(f'Item {n}', f'{n}.25', sku=f'I-{n}'))) for n in range(1, 6)}
    pages = {f'{BASE}/robots.txt': b'User-agent: *\nDisallow: /item/5\n',
             f'{BASE}/': _shop_page('/cat/a', '/item/1', '/about', 'mailto:x@y', '#top', 'https://elsewhere.example/cat/z'),
             f'{BASE}/cat/a': _shop_page('/item/2', '/item/3#reviews', '/cat/b', '/item/5'),
             f'{BASE}/cat/b': _shop_page('/item/4', '/cat/a')}
    pages.update({f'{BASE}/item/{n}': page for n, page in product.items()})
    return pages


class CategoryPages(unittest.TestCase):

    def night(self, pages, state, day, budget=50, site=Listed):
        clock = Clock()
        web = FakeWeb(pages)
        fetcher = fetch.Fetcher(BASE, UA, 5, budget, opener=web, sleep=clock.sleep, clock=lambda: clock.now)
        fetcher.read_robots()
        offers, status, message = site().collect(fetcher, state, day)
        return offers, status, message, [u for u, _a in web.asked]

    def test_links_absolute_once_without_their_fragment(self):
        self.assertEqual(sitemap.links(_shop_page('/a', 'b#x', '/a#y', 'tel:1', 'https://o.example/c'), f'{BASE}/cat/'),
                         [f'{BASE}/a', f'{BASE}/cat/b', 'https://o.example/c'])

    def test_a_shop_with_no_sitemap_is_walked_through_its_category_pages(self):
        pages, state, day = _listed_shop(), sitemap.CrawlState(), date(2026, 10, 25)
        offers, status, message, asked = self.night(pages, state, day)
        self.assertEqual(status, 'ok')
        self.assertEqual(sorted(o.product_key for o in offers), ['I-1', 'I-2', 'I-3', 'I-4'])
        # robots.txt's /item/5 is never asked for, nor another host's category, nor /about.
        self.assertNotIn(f'{BASE}/item/5', asked)
        self.assertFalse(any('elsewhere' in u or u.endswith('/about') for u in asked))
        self.assertEqual(asked.count(f'{BASE}/cat/a'), 1)
        self.assertEqual({s.url for s in state.sitemaps.values()}, {f'{BASE}/', f'{BASE}/cat/a', f'{BASE}/cat/b'})
        # The next night reads no category page again: they are due once a week.
        _o, _s, _m, asked = self.night(pages, state, day + timedelta(days=1))
        self.assertFalse(any('/cat/' in u for u in asked))

    def test_a_shop_with_a_sitemap_keeps_reading_it(self):
        pages, names = _catalogue(4)

        class Both(Chain):
            listing_pattern = r'^/c/'

        offers, _status, _message, asked = self.night(pages, sitemap.CrawlState(), date(2026, 10, 25), site=Both)
        self.assertEqual(len(offers), 4)
        self.assertNotIn(f'{BASE}/', asked)

    def test_a_browser_site_draws_its_category_and_product_pages(self):
        pages = _listed_shop()
        robots = {f'{BASE}/robots.txt': pages.pop(f'{BASE}/robots.txt')}
        browser = FakeBrowser(pages)

        class Drawn(Listed):
            render = True

        clock = Clock()
        fetcher = fetch.Fetcher(BASE, UA, 5, 50, opener=FakeWeb(robots), sleep=clock.sleep,
                                clock=lambda: clock.now, browser=browser)
        fetcher.read_robots()
        offers, status, _message = Drawn().collect(fetcher, sitemap.CrawlState(), date(2026, 10, 25))
        self.assertEqual((status, len(offers)), ('ok', 4))
        self.assertIn(f'{BASE}/cat/b', browser.asked)

    def test_read_site_closes_the_browser(self):
        pages = _listed_shop()
        browser = FakeBrowser({})
        with patch.dict(SITES, {'seoudi': Listed}), patch.object(fetch, 'Browser', return_value=browser):
            fetcher_class = fetch.Fetcher

            def with_browser(*args, **kwargs):
                return fetcher_class(*args, browser=browser, **kwargs)

            with patch.object(fetch, 'Fetcher', side_effect=with_browser):
                _offers, _pages, status, _message = agent.read_site(
                    {'code': 'seoudi', **ENABLED}, {'user_agent': UA, 'delay': 0}, 50, TODAY,
                    opener=FakeWeb(pages), sleep=Clock().sleep)
        self.assertEqual(status, 'ok')
        self.assertTrue(browser.closed)


def _scrapling_parser():
    try:
        import scrapling.parser  # noqa: F401
    except ImportError:
        return False
    return True


KZ_PAGE = _html(body="""
<div class="product-page">
  <h4>كلوجز نودلز بالخضروات - 110 جرام</h4>
  <div class="price-holder"><p class="price-after"><span class="price-before">9.99 جم</span> 7.99 <span>جم</span></p></div>
</div>
<h4 class="section-title">منتجات ذات صله</h4>
<div class="price-holder"><p class="price-after">12.50 <span>جم</span></p></div>""")


class Selectors(unittest.TestCase):

    def site(self, **settings):
        return SITES['kheirzaman'](settings)

    @unittest.skipUnless(_scrapling_parser(), 'scrapling is not installed')
    def test_the_first_name_and_price_the_selectors_find(self):
        found = self.site().parse_page(KZ_PAGE, f'{BASE}/product/1/x')
        self.assertEqual((found.name, found.price, found.currency, found.how),
                         ('كلوجز نودلز بالخضروات - 110 جرام', Decimal('7.99'), 'EGP', 'css'))

    @unittest.skipUnless(_scrapling_parser(), 'scrapling is not installed')
    def test_nothing_where_the_selectors_point_is_a_reason(self):
        with self.assertRaises(schema_org.Skipped) as skipped:
            self.site(price_css='.no-such-price').parse_page(KZ_PAGE, f'{BASE}/product/1/x')
        self.assertEqual(skipped.exception.reason, 'no_price')

    def test_schema_org_data_wins_over_the_selectors(self):
        found = self.site().parse_page(PAGE_JSON_LD, f'{BASE}/product/1/x')
        self.assertEqual((found.price, found.how), (Decimal('72.50'), 'json-ld'))

    def test_without_scrapling_the_page_is_skipped_with_the_reason(self):
        with patch.dict(sys.modules, {'scrapling': None, 'scrapling.parser': None}):
            with self.assertRaises(schema_org.Skipped) as skipped:
                self.site().parse_page(KZ_PAGE, f'{BASE}/product/1/x')
        self.assertEqual(skipped.exception.reason, 'no_parser')



# --------------------------------------------------------------------------- the owner's choices of

class ChoosingTheBranch(unittest.TestCase):

    def test_the_steps_as_config_ini_writes_them(self):
        self.assertEqual(fetch.choose_steps('select #City = القاهرة | click button.save'),
                         [('select', '#City', 'القاهرة'), ('click', 'button.save', None)])
        self.assertEqual(fetch.choose_steps(''), [])
        for wrong in ('pick #City', 'select #City', 'click'):
            with self.assertRaises(ValueError):
                fetch.choose_steps(wrong)

    def test_the_branch_is_picked_once_on_the_first_page(self):
        done, fetched = [], []

        class Page:
            def select_option(self, selector, label):
                done.append(('select', selector, label))

            def locator(self, selector):
                # The button's own click from inside the page: a banner over it takes a pointer click.
                class Found:
                    first = None

                    def evaluate(self, script):
                        done.append(('click', selector, script))
                found = Found()
                found.first = found
                return found

            def wait_for_timeout(self, ms):
                pass

        class Session:
            def __init__(self, **kwargs):
                pass

            def start(self):
                pass

            def fetch(self, url, page_action=None, **more):
                fetched.append((url, more))
                if page_action:
                    page_action(Page())
                return type('Drawn', (), {'status': 200, 'body': b'x', 'url': url})()

        module = type(sys)('scrapling.fetchers')
        module.StealthySession = Session
        with patch.dict(sys.modules, {'scrapling': type(sys)('scrapling'), 'scrapling.fetchers': module}):
            browser = fetch.Browser(UA, 'select #Branches = مدينة نصر - القاهرة | click text=save', wait=5)
            browser(f'{BASE}/categories/a')
            browser(f'{BASE}/categories/b')
        self.assertEqual(done, [('select', '#Branches', 'مدينة نصر - القاهرة'),
                                ('click', 'text=save', 'button => button.click()')])
        # Each page let draw for render_wait's 5 seconds (Kheir Zaman).
        self.assertEqual([more for _url, more in fetched], [{'wait': 5000}, {'wait': 5000}])


FERGANY_REAL = _html(body="""
<div class="product-box-two"><a href="/habayeb-sugar-1-kg"><div class="product-link"><div class="product-content">
  <span class="pro-cat">مواد غذائية</span><div class="product-name">حبايب سكر 1ك</div>
  <div class="product-price"><span class="regular-price">26.99 جنية</span></div></div></div></a>
  <div class="product-card-actions"><div class="product-card-cart"><span>أضف للسلة</span></div></div></div>""")
FERGANY_LIKE = _html(body="""
<a href="/categories/rice">أرز</a>
<div class="product-card"><a href="/products/rice-1kg"><h3 class="title">أرز الضحى 1 كجم</h3></a>
  <span class="price">31.95 ج.م</span><del class="old">36.00 ج.م</del></div>
<div class="product-card"><a href="/products/oil-1l"><h3 class="title">زيت كريستال 1 لتر</h3></a>
  <span class="price">84.50 ج.م</span></div>
<div class="product-card advert"><h3 class="title">عرض الأسبوع</h3></div>""")


class CardShop(SitemapSite):
    code = 'seoudi'
    render = False
    listing_pattern = r'^/categories/'
    product_pattern = r'^/products/'
    card_css = '.product-card'
    name_css = '.title'
    price_css = '.price'
    was_css = '.old'


@unittest.skipUnless(_scrapling_parser(), 'scrapling is not installed')
class CategoryCards(unittest.TestCase):

    def test_every_priced_card_once_with_its_price_before_the_discount(self):
        offers = CardShop().card_offers(FERGANY_LIKE, f'{BASE}/categories/x', TODAY)
        self.assertEqual([(o.product_key, o.name, o.price, o.regular_price) for o in offers],
                         [('/products/rice-1kg', 'أرز الضحى 1 كجم', Decimal('31.95'), Decimal('36.00')),
                          ('/products/oil-1l', 'زيت كريستال 1 لتر', Decimal('84.50'), None)])

    def test_el_ferganys_card_as_it_is_whatever_it_calls_the_pound(self):
        class Fergany(SitemapSite):
            code = 'fergany'
            card_css, name_css, price_css = 'div.product-box-two', '.product-name', '.product-price .regular-price'

        offers = Fergany().card_offers(FERGANY_REAL, 'https://elfergany.com/categories/food-products', TODAY)
        self.assertEqual([(o.product_key, o.name, o.price) for o in offers],
                         [('/habayeb-sugar-1-kg', 'حبايب سكر 1ك', Decimal('26.99'))])
        # Two figures in one price element is no price to guess between.
        two = FERGANY_REAL.replace('26.99 جنية'.encode(), '29.99 26.99 جنية'.encode())
        self.assertEqual(Fergany().card_offers(two, 'https://elfergany.com/', TODAY), [])

    def test_a_card_shop_is_priced_from_its_category_pages_every_day(self):
        pages = {f'{BASE}/robots.txt': b'', f'{BASE}/': _shop_page('/categories/x'),
                 f'{BASE}/categories/x': FERGANY_LIKE, f'{BASE}/categories/rice': FERGANY_LIKE}
        state = sitemap.CrawlState()
        for day in (date(2026, 10, 25), date(2026, 10, 26)):
            clock, web = Clock(), FakeWeb(pages)
            fetcher = fetch.Fetcher(BASE, UA, 1, 50, opener=web, sleep=clock.sleep, clock=lambda: clock.now)
            fetcher.read_robots()
            offers, status, message = CardShop().collect(fetcher, state, day)
            asked = [u for u, _a in web.asked]
            self.assertEqual((status, sorted(o.product_key for o in offers)), ('ok', ['/products/oil-1l',
                                                                                    '/products/rice-1kg']))
            # No product page is read, and every category page is read again the next day.
            self.assertFalse(any('/products/' in u for u in asked))
            self.assertIn(f'{BASE}/categories/rice', asked)
            self.assertIn('card price(s)', message)

    def test_a_probe_that_finds_no_card_says_what_shows_a_price(self):
        class Unset(CardShop):
            card_css = '.nothing-here'

        state, lines = sitemap.CrawlState(), []
        pages = {f'{BASE}/robots.txt': b'', f'{BASE}/': FERGANY_LIKE}
        fetcher = fetch.Fetcher(BASE, UA, 0, 8, opener=FakeWeb(pages), sleep=Clock().sleep)
        fetcher.read_robots()
        lines, priced = Unset().probe(fetcher, TODAY)
        self.assertEqual(priced, 0)
        self.assertTrue(any('span.price' in line for line in lines), lines)


class PriceBeforeTheDiscount(unittest.TestCase):

    def test_from_the_schema_org_strikethrough_price(self):
        page = _html(_ld(_product('Rice', '30', offers={
            '@type': 'Offer', 'price': '30', 'priceCurrency': 'EGP',
            'priceSpecification': [{'@type': 'UnitPriceSpecification', 'priceType': 'https://schema.org/StrikethroughPrice',
                                    'price': '36'}]})))
        found = schema_org.parse(page)
        self.assertEqual((found.price, found.regular_price), (Decimal('30.00'), Decimal('36.00')))
        self.assertIsNone(schema_org.parse(PAGE_JSON_LD).regular_price)

    def test_from_a_sheet(self):
        with tempfile.TemporaryDirectory() as tmp:
            good = _sheet(tmp, 'a.csv', "المنافس,الصنف,السعر,قبل الخصم\nكارفور,لبن,36.95,41.50\nكارفور,سكر,35,\n")
            offers, errors = file_import.read(good, SPELLINGS, TODAY)
            self.assertEqual((errors, [(o.price, o.regular_price) for o in offers]),
                             ([], [(Decimal('36.95'), Decimal('41.50')), (Decimal('35'), None)]))
            bad = _sheet(tmp, 'b.csv', "competitor,product,price,was\ncarrefour,milk,40,38\n")
            _offers, errors = file_import.read(bad, SPELLINGS, TODAY)
            self.assertIn('not above the price', errors[0])


def _database_available():
    try:
        store.connect(DSN).close()
        return True
    except Exception:  # noqa: BLE001
        return False


def _test_dsn():
    return ' '.join(p for p in DSN.split() if not p.startswith('dbname=')) + f' dbname={TEST_DB}'


@unittest.skipUnless(NAMED_DSN or _database_available(), f"no PostgreSQL at {DSN!r}")
class Runs(unittest.TestCase):

    @classmethod
    def setUpClass(cls):
        admin = store.connect(DSN)
        admin.autocommit = True
        admin.cursor().execute(f"DROP DATABASE IF EXISTS {TEST_DB}")
        admin.close()

    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.pg = store.connect(_test_dsn())
        with store.transaction(self.pg) as cur:
            cur.execute("DROP SCHEMA public CASCADE")
            cur.execute("CREATE SCHEMA public")

    def tearDown(self):
        self.pg.close()

    def _all(self, sql):
        cur = self.pg.cursor()
        cur.execute(sql)
        rows = [tuple(r) for r in cur.fetchall()]
        self.pg.commit()
        return rows

    def test_an_inbox_sheet_is_written_once_and_set_aside(self):
        settings = _settings(self.tmp)
        _sheet(settings['inbox'], 'survey.csv', "competitor,product,size,price,barcode,date\n"
                                                "carrefour,زيت عباد,1 لتر,72.50,6221007015130,2026-10-15\n"
                                                "seoudi,سكر,1 كجم,35,,2026-10-15\n")
        self.assertEqual(agent.run(settings), 0)
        self.assertEqual(self._all("SELECT competitor_id, product_key, observed_on, price, source FROM market_price "
                                   "ORDER BY 1"),
                         [('carrefour', '06221007015130', date(2026, 10, 15), Decimal('72.50'), 'staff'),
                          ('seoudi', key_of('سكر', '1 كجم'), date(2026, 10, 15), Decimal('35.00'), 'staff')])
        self.assertEqual(list(settings['inbox'].glob('*.csv')), [])
        self.assertEqual(len(list((settings['inbox'] / 'imported').glob('*survey.csv'))), 1)
        # Neither site is read, each saying why on the run; the sheet counts for each competitor it names.
        self.assertEqual(self._all("SELECT competitor_id, source, status, prices_new FROM market_run_source "
                                   "ORDER BY source DESC, competitor_id"),
                         [('carrefour', 'site', 'disabled', 0), ('seoudi', 'site', 'disabled', 0),
                          ('carrefour', 'file', 'imported', 1), ('seoudi', 'file', 'imported', 1)])

    def test_the_area_and_the_price_before_the_discount_are_kept(self):
        settings = _settings(self.tmp, area='Downtown')
        sheet = _sheet(self.tmp, 'offer.csv', "competitor,product,price,was,date\n"
                                              "seoudi,لبن,36.95,41.50,2026-10-15\n")
        self.assertEqual(agent.run(settings, [sheet], read_sites=False), 0)
        self.assertEqual(self._all("SELECT price, regular_price FROM market_price"),
                         [(Decimal('36.95'), Decimal('41.50'))])
        self.assertEqual(self._all("SELECT competitor_id, area FROM market_competitor ORDER BY 1"),
                         [('carrefour', None), ('seoudi', 'Downtown')])

    def test_a_price_history_is_kept_and_never_rewritten(self):
        settings = _settings(self.tmp)
        first = _sheet(self.tmp, 'one.csv', "competitor,product,price,barcode,date\n"
                                            "carrefour,زيت,72.50,6221007015130,2026-10-15\n")
        self.assertEqual(agent.run(settings, [first], read_sites=False), 0)
        self.assertEqual(agent.run(settings, [first], read_sites=False), 0)
        same_day = _sheet(self.tmp, 'two.csv', "competitor,product,price,barcode,date\n"
                                               "carrefour,زيت عباد,75,6221007015130,2026-10-15\n"
                                               "carrefour,زيت عباد,74,6221007015130,2026-10-16\n")
        self.assertEqual(agent.run(settings, [same_day], read_sites=False), 0)
        self.assertEqual(self._all("SELECT observed_on, price FROM market_price ORDER BY 1"),
                         [(date(2026, 10, 15), Decimal('72.50')), (date(2026, 10, 16), Decimal('74.00'))])
        self.assertEqual(self._all("SELECT name FROM market_product"), [('زيت عباد',)])
        # A sheet named by hand reads no site and stays where it was.
        self.assertTrue(first.exists())
        self.assertEqual(self._all("SELECT DISTINCT source FROM market_run_source"), [('file',)])

    def test_a_rejected_sheet_writes_nothing_and_says_why(self):
        settings = _settings(self.tmp)
        _sheet(settings['inbox'], 'typo.csv', "competitor,product,price\ncarrefour,زيت,72.50\nlulu,سكر,35\n")
        self.assertEqual(agent.run(settings), 1)
        self.assertEqual(self._all("SELECT count(*) FROM market_price"), [(0,)])
        errors = list((settings['inbox'] / 'rejected').glob('*typo.csv.errors.txt'))
        self.assertIn('lulu', errors[0].read_text(encoding='utf-8'))
        self.assertEqual(self._all("SELECT status FROM market_run ORDER BY run_id DESC LIMIT 1"), [('failed',)])

    def test_a_built_and_enabled_site_is_collected_within_its_daily_budget(self):
        settings = _settings(self.tmp, **ENABLED)
        clock = Clock()
        with patch.dict(SITES, {'seoudi': Shop}):
            self.assertEqual(agent.run(settings, opener=FakeWeb(SHOP), sleep=clock.sleep), 0)
            self.assertEqual(self._all("SELECT status, pages, prices_new FROM market_run_source "
                                       "WHERE competitor_id = 'seoudi'"), [('ok', 2, 2)])
            self.assertEqual(self._all("SELECT DISTINCT source FROM market_price"), [('site',)])
            self.assertEqual(self._all("SELECT site_enabled FROM market_competitor ORDER BY competitor_id"),
                             [(False,), (True,)])
            # Two pages a day, both read already: the next run that day reads none.
            settings['daily_pages'] = 2
            agent.run(settings, opener=FakeWeb(SHOP), sleep=clock.sleep)
        self.assertEqual(self._all("SELECT status FROM market_run_source WHERE competitor_id = 'seoudi' "
                                   "ORDER BY run_id DESC LIMIT 1"), [('budget_spent',)])

    def test_a_site_that_blocks_us_is_left_alone_for_the_day(self):
        settings = _settings(self.tmp, **ENABLED)
        web = FakeWeb({**SHOP, 'https://shop.example/list/2': 429})
        with patch.dict(SITES, {'seoudi': Shop}):
            self.assertEqual(agent.run(settings, opener=web, sleep=Clock().sleep), 0)
            asked = len(web.asked)
            # The page read before the block is kept; the reason is on the run.
            status, new, message = self._all("SELECT status, prices_new, message FROM market_run_source "
                                             "WHERE competitor_id = 'seoudi'")[0]
            self.assertEqual((status, new), ('blocked', 1))
            self.assertIn('429', message)
            # The next run that day asks the site nothing at all, not even robots.txt.
            agent.run(settings, opener=web, sleep=Clock().sleep)
        self.assertEqual(len(web.asked), asked)
        status, message = self._all("SELECT status, message FROM market_run_source WHERE competitor_id = 'seoudi' "
                                    "ORDER BY run_id DESC LIMIT 1")[0]
        self.assertEqual(status, 'blocked')
        self.assertIn('earlier today', message)

    def test_a_sitemap_site_remembers_its_pages_and_refreshes_ours_first(self):
        pages, names = _catalogue(6)
        ours = _barcode('622100701599')
        pages[names[4]] = _html(_ld(_product('زيت 1 لتر', '80', gtin13=ours, sku='X')))
        settings = _settings(self.tmp, **ENABLED)
        settings['daily_pages'] = 50
        with patch.dict(SITES, {'seoudi': Chain}):
            self.assertEqual(agent.run(settings, opener=FakeWeb(pages), sleep=Clock().sleep), 0)
        self.assertEqual(self._all("SELECT count(*), count(*) FILTER (WHERE last_result = 'ok') FROM market_page"),
                         [(6, 6)])
        self.assertEqual(self._all("SELECT product_key, barcode FROM market_product WHERE name = 'زيت 1 لتر'"),
                         [('0' + ours, '0' + ours)])
        self.assertEqual(self._all("SELECT count(*) FROM market_sitemap WHERE last_read IS NOT NULL"), [(4,)])
        # True5's item codes are in the same database: the page whose barcode is one of ours is linked.
        with store.transaction(self.pg) as cur:
            cur.execute("CREATE TABLE item_code (ic_id bigint PRIMARY KEY, item_id integer, code text)")
            cur.execute("INSERT INTO item_code VALUES (1, 7, %s), (2, 8, '1023')", (ours,))
        state = store.load_crawl(self.pg, 'seoudi')
        self.assertEqual([p.url for p in state.pages.values() if p.linked], [names[4]])
        self.assertEqual(sorted(p.seq for p in state.pages.values()), [1, 2, 3, 4, 5, 6])
        self.assertEqual(state.seq, 6)

    def test_a_delivery_apps_prices_are_written_as_the_apps(self):
        settings = _settings(self.tmp, **ENABLED, kind='delivery_app')
        with patch.dict(SITES, {'seoudi': Shop}):
            agent.run(settings, opener=FakeWeb(SHOP), sleep=Clock().sleep)
        self.assertEqual(self._all("SELECT DISTINCT source FROM market_price"), [('app',)])
        self.assertEqual(self._all("SELECT kind FROM market_competitor WHERE competitor_id = 'seoudi'"),
                         [('delivery_app',)])


if __name__ == '__main__':
    unittest.main(verbosity=2)
