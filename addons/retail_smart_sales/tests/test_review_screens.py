"""The review screens rebuilt for the owner: any competitor price file dropped in Odoo,
read whatever its columns, compared at once by barcode and suggested by name and size; and the
review lists' chips.

On tests/common.py's chain, whose backup ends on 4 October, plus the sunflower oil of test_market
(900,, 80 at the chain) and oil 600 at 35 from 2 October, whose
barcode 6281006666666 a Carrefour file carries.
"""
import base64
import builtins
import io
from decimal import Decimal
from unittest.mock import patch

import psycopg2

from odoo.exceptions import UserError

from ..models.core import price_file
from ..models.core.sections import _comma
from .common import D_OCT, LAST, SalesMirrorCase

FILE = """Item Description,EAN,سعر البيع,Old Price,العبوة,تاريخ
زيت عباد,6281006666666,32.50,35,1 لتر,2026-10-03
زيت عباد شمس كريستال ممتاز,,78,,1 لتر,2026-10-04
,,,,,
"""


class TestPriceFile(SalesMirrorCase):
    """Reading a file, whatever its shape."""

    def test_columns_are_read_by_their_headers_and_a_second_price_is_the_one_before_the_discount(self):
        rows = price_file.read_rows(FILE.encode(), 'carrefour.csv')
        at, columns = price_file.detect(rows)
        self.assertEqual(at, 0)
        roles = {c['header']: (c['role'], c['sure'], c['why']) for c in columns}
        self.assertEqual(roles['Item Description'], ('product', True, ''))
        self.assertEqual(roles['EAN'], ('barcode', True, ''))
        self.assertEqual(roles['سعر البيع'], ('price', True, ''))
        # Kept beside the price paid, never read as a price of its own.
        self.assertEqual(roles['Old Price'], ('was', True, ''))
        self.assertEqual(roles['العبوة'], ('size', True, ''))
        self.assertEqual(roles['تاريخ'], ('date', True, ''))

    def test_a_file_without_headers_is_read_from_its_cells(self):
        rows = [['زيت عباد الشمس كريستال', '1 لتر', 78.5, '6281006666666'],
                ['سكر الاسره ابيض', '1 كجم', 31, '6281009876543']]
        at, columns = price_file.detect(rows)
        self.assertEqual(at, -1)
        self.assertEqual([c['role'] for c in columns], ['product', 'size', 'price', 'barcode'])
        self.assertTrue(all(not c['sure'] for c in columns))
        found, errors, skipped = price_file.offers(rows, at, {c['index']: c['role'] for c in columns},
                                                   competitor='Seoudi', day=D_OCT, today=LAST)
        self.assertEqual((len(found), errors, skipped), (2, [], 0))
        self.assertEqual((found[0]['price'], found[0]['barcode'], found[0]['line']),
                         (Decimal('78.50'), '06281006666666', 1))

    def test_an_xlsx_with_a_title_above_its_header(self):
        import openpyxl
        book = openpyxl.Workbook()
        sheet = book.active
        sheet.append(['أسعار هايبر وان أكتوبر'])
        sheet.append([])
        sheet.append(['الصنف', 'السعر', 'الباركود'])
        sheet.append(['مكرونة الملكة قلم 400 جم', '14,50 جنيه', 6223000410028])
        buffer = io.BytesIO()
        book.save(buffer)
        rows = price_file.read_rows(buffer.getvalue(), 'hyperone.xlsx')
        at, columns = price_file.detect(rows)
        self.assertEqual(at, 2)
        found, errors, _skipped = price_file.offers(rows, at, {c['index']: c['role'] for c in columns},
                                                    competitor='Hyper One', day=D_OCT, today=LAST)
        self.assertEqual(errors, [])
        self.assertEqual((found[0]['price'], found[0]['barcode']), (Decimal('14.50'), '06223000410028'))

    def test_a_csv_saved_on_an_arabic_windows(self):
        rows = price_file.read_rows('الصنف;السعر\nسكر;31\n'.encode('cp1256'), 'list.csv')
        self.assertEqual(rows, [['الصنف', 'السعر'], ['سكر', '31']])

    def test_a_bad_price_names_its_line_and_nothing_is_kept(self):
        rows = [['الصنف', 'السعر'], ['سكر', 'مفيش'], ['زيت', '1500000']]
        found, errors, _skipped = price_file.offers(rows, 0, {0: 'product', 1: 'price'}, competitor='X', today=LAST)
        self.assertEqual(found, [])
        self.assertEqual([line for line, _why in errors], [2, 3])

    @staticmethod
    def _pdf(lines):
        from reportlab.pdfgen import canvas
        buffer = io.BytesIO()
        page = canvas.Canvas(buffer)
        for i, line in enumerate(lines):
            page.drawString(40, 800 - 20 * i, line)
        page.save()
        return buffer.getvalue()

    def test_a_pdf_price_list_is_read_line_by_line(self):
        """A printed list: the barcode, the price as the last number and the product as the rest; the
        title, the date and the page number are no prices, and every column is asked about."""
        rows = price_file.read_rows(self._pdf([
            'Carrefour prices of 21/10/2026', 'Crystal sunflower oil 1 L    89.95    6223000410028',
            'Sugar 1 kg    31.00', 'Page 1']), 'carrefour.pdf')
        self.assertEqual(rows, [['Crystal sunflower oil 1 L', '89.95', '6223000410028'], ['Sugar 1 kg', '31.00', '']])
        at, columns = price_file.detect(rows)
        self.assertEqual(at, -1)
        self.assertEqual([c['role'] for c in columns], ['product', 'price', 'barcode'])
        self.assertTrue(all(not c['sure'] for c in columns))
        found, errors, _skipped = price_file.offers(rows, at, {c['index']: c['role'] for c in columns},
                                                    competitor='Carrefour', day=D_OCT, today=LAST)
        self.assertEqual((errors, [o['price'] for o in found]), ([], [Decimal('89.95'), Decimal('31.00')]))

    def test_a_pdf_table_with_a_header_is_read_as_a_sheet(self):
        rows = price_file.read_rows(self._pdf([
            'Product        Size        Price        Barcode',
            'Crystal oil        1 L        89.95        6223000410028']), 'list.pdf')
        at, columns = price_file.detect(rows)
        self.assertEqual(at, 0)
        self.assertEqual({c['header']: c['role'] for c in columns},
                         {'Product': 'product', 'Size': 'size', 'Price': 'price', 'Barcode': 'barcode'})
        self.assertTrue(all(c['sure'] for c in columns))

    def test_a_scanned_pdf_says_so(self):
        from reportlab.pdfgen import canvas
        buffer = io.BytesIO()
        canvas.Canvas(buffer).save()
        with self.assertRaisesRegex(price_file.FileError, 'scanned') as caught:
            price_file.read_rows(buffer.getvalue(), 'scan.pdf')
        # Said as it is, not wrapped in.
        self.assertNotIn('does not open', str(caught.exception))

    def test_a_server_without_the_pdf_reader_asks_for_excel_instead(self):
        real_import = builtins.__import__

        def without_pdfminer(name, *args, **kwargs):
            if name.startswith('pdfminer'):
                raise ImportError(name)
            return real_import(name, *args, **kwargs)

        with patch('builtins.__import__', without_pdfminer), \
                self.assertRaisesRegex(price_file.FileError, 'Excel or CSV') as caught:
            price_file.read_rows(b'%PDF-1.4', 'list.pdf')
        self.assertNotIn('does not open', str(caught.exception))

    def test_a_pdf_reader_from_before_its_security_fixes_is_not_used(self):
        import pdfminer
        with patch.object(pdfminer, '__version__', '20231228'), \
                self.assertRaisesRegex(price_file.FileError, 'Excel or CSV'):
            price_file.read_rows(self._pdf(['Crystal oil        89.95']), 'list.pdf')

    def test_no_number_and_no_excel_error_is_a_price(self):
        for cell in ('nan', 'NaN', True, '#N/A'):
            with self.assertRaises(ValueError):
                price_file.price_of(cell)

    def test_a_product_is_kept_under_its_barcode_or_its_words_and_size(self):
        self.assertEqual(price_file.product_key({'barcode': '06281006666666', 'name': 'x'}), 'b:06281006666666')
        self.assertEqual(price_file.product_key({'barcode': None, 'name': 'زيت عباد', 'size': '1 لتر'}),
                         price_file.product_key({'barcode': None, 'name': 'زيت  عبّاد', 'size': '1000 مل'}))


    def test_one_name_typed_two_ways_is_one_name(self):
        from ..models.review.merges import _same_name
        self.assertEqual(_same_name('سكر الأسرة  1 كجم'), _same_name('سكر الاسره 1 كجم'))
        self.assertNotEqual(_same_name('سكر الأسرة 1 كجم'), _same_name('سكر الأسرة 2 كجم'))


class TestPriceUpload(SalesMirrorCase):
    """A file dropped on the competitor links list, end to end."""

    @classmethod
    def _fill(cls):
        super()._fill()
        cnx = psycopg2.connect(cls.dsn)
        cur = cnx.cursor()
        cur.execute("INSERT INTO item (item_id, name, sector_id, dept_id) VALUES "
                    "(900, 'زيت عباد الشمس كريستال 1 لتر', 2, 31)")
        cur.execute("INSERT INTO item_price (cip_id, item_id, unit_id, price, price_date, sto_id) VALUES "
                    "(90, 900, 1, 80, '2026-09-01', 0), (92, 600, 1, 35, '2026-10-02', 0)")
        cur.execute("INSERT INTO sales_day_item VALUES (%s, 2, 900, 1, 3, 228, 0, 0)", (D_OCT,))
        cnx.commit()
        cnx.close()

    def _wizard(self, content=FILE, name='carrefour prices.csv'):
        return self.env['retail.sales.market.import'].create({
            'file': base64.b64encode(content.encode()), 'file_name': name})

    def test_a_row_that_cannot_be_read_is_said_in_arabic(self):
        # The reasons were English inside the Arabic message:.
        self.env['res.lang']._activate_lang('ar_001')
        self.env['retail.sales.competitor'].create({'name': 'Carrefour'})
        wizard = self._wizard("Item Description,سعر البيع,تاريخ\nزيت عباد,0,2026-10-03\n").with_context(lang='ar_001')
        wizard.action_read()
        with self.assertRaises(UserError) as raised:
            wizard.action_save()
        message = str(raised.exception)
        self.assertIn("السعر 0 ليس سعر رف", message)
        self.assertNotIn("shelf price", message)
        self.assertEqual(_comma(wizard.env), "، ")

    def test_the_file_is_read_then_saved_linked_and_suggested(self):
        carrefour = self.env['retail.sales.competitor'].create({'name': 'Carrefour'})
        wizard = self._wizard()
        wizard.action_read()
        self.assertEqual(wizard.step, 'check')
        self.assertEqual(wizard.competitor_id, carrefour)          # from the file's name
        self.assertFalse(wizard.needs_day)
        self.assertEqual(wizard.unsure, 0)
        wizard.area = 'مدينة نصر - القاهرة'
        wizard.action_save()
        prices = self.env['retail.sales.market.price'].search([])
        self.assertEqual(sorted(prices.mapped('price')), [32.5, 78.0])
        # Oil was 35 before Carrefour's offer: kept beside the 32.50 paid; the area said beside it.
        self.assertEqual(sorted(prices.mapped('regular_price')), [0.0, 35.0])
        self.assertEqual(carrefour.area, 'مدينة نصر - القاهرة')
        # The barcode is compared at once, on the page.
        page = self.page('market')
        compared = {(r['item_id'], r['competitor_id']): r for r in self.section(page, 'prices')['rows']}
        oil = compared[600, 'carrefour']
        self.assertEqual((oil['price'], oil['price_today'], oil['source']), (32.5, 35.0, 'File'))
        self.assertEqual((oil['regular_price'], oil['area']), (35.0, 'مدينة نصر - القاهرة'))
        # The name and size wait for the administrator.
        link = self.env['retail.sales.market.link'].search([])
        self.assertEqual((link.item_id, link.state, link.competitor), (900, 'pending', 'carrefour'))
        link.action_approve()
        page = self.page('market')
        self.assertIn((900, 'carrefour'), {(r['item_id'], r['competitor_id']) for r in self.section(page, 'prices')['rows']})

    def test_the_same_day_again_replaces_its_price(self):
        self.env['retail.sales.competitor'].create({'name': 'Carrefour'})
        for content in (FILE, FILE.replace('32.50', '31.00')):
            wizard = self._wizard(content)
            wizard.action_read()
            wizard.action_save()
        prices = self.env['retail.sales.market.price'].search([('barcode', '=', '06281006666666')])
        self.assertEqual(prices.mapped('price'), [31.0])

    def test_a_file_without_a_competitor_asks_whose_it_is(self):
        wizard = self._wizard(name='prices.csv')
        wizard.action_read()
        self.assertTrue(wizard.needs_competitor)
        with self.assertRaises(UserError):
            wizard.action_save()
        wizard.competitor_id = self.env['retail.sales.competitor']._named('Seoudi')
        wizard.action_save()
        self.assertEqual(self.env['retail.sales.market.price'].search_count([]), 2)

    def test_a_bad_row_saves_nothing(self):
        wizard = self._wizard(FILE + 'سكر,,غالي,,1 كجم,2026-10-03\n', name='carrefour.csv')
        wizard.competitor_id = self.env['retail.sales.competitor']._named('Carrefour')
        wizard.action_read()
        with self.assertRaisesRegex(UserError, 'line 5'):
            wizard.action_save()
        self.assertFalse(self.env['retail.sales.market.price'].search([]))

    def test_the_prices_are_kept_with_the_mirror_down(self):
        wizard = self._wizard(name='carrefour.csv')
        wizard.competitor_id = self.env['retail.sales.competitor']._named('Carrefour')
        wizard.action_read()
        Links = type(self.env['retail.sales.market.link'])
        with patch.object(Links, '_retail_sync_market_links', side_effect=UserError("mirror down")):
            wizard.action_save()
        self.assertEqual(self.env['retail.sales.market.price'].search_count([]), 2)

    def test_the_owner_corrects_a_column(self):
        wizard = self._wizard(name='carrefour.csv')
        wizard.competitor_id = self.env['retail.sales.competitor']._named('Carrefour')
        wizard.action_read()
        old = wizard.column_ids.filtered(lambda c: c.header == 'Old Price')
        old.role = 'ignore'
        self.assertTrue(old.sure)
        self.assertEqual(wizard.unsure, 0)

    def test_the_template_downloads(self):
        action = self.env['retail.sales.market.price'].action_download_template()
        attachment = self.env['ir.attachment'].browse(int(action['url'].split('/')[3].split('?')[0]))
        rows = price_file.read_rows(base64.b64decode(attachment.datas), attachment.name)
        at, columns = price_file.detect(rows)
        self.assertEqual({c['role'] for c in columns},
                         {'competitor', 'product', 'size', 'price', 'was', 'barcode', 'date'})
        self.assertTrue(all(c['sure'] for c in columns))

    def test_the_lists_say_how_many_wait(self):
        self.env['retail.sales.competitor'].create({'name': 'Carrefour'})
        wizard = self._wizard()
        wizard.action_read()
        wizard.action_save()
        got = self.env['retail.sales.market.link'].review_counts()
        self.assertEqual(got['counts'], {'pending': 1, 'approved': 0, 'rejected': 0})
        cards = {c['label']: c['value'] for c in got['cards']}
        self.assertEqual((cards['Competitor prices'], cards['Linked by barcode']), (2, 1))
        self.assertEqual(self.env['retail.sales.family'].review_counts()['cards'], [])

    def test_only_the_administrator_drops_a_file(self):
        from odoo.tests.common import new_test_user
        clerk = new_test_user(self.env, 'gss_clerk_prices', groups='base.group_user')
        with self.assertRaises(Exception):
            self.env['retail.sales.market.price'].with_user(clerk).action_upload()


class TestReviewAccess(SalesMirrorCase):
    """The owner and senior management (FULL: the CEO group, the executive viewer) open and decide the
    review lists as the administrator does: the stagnant page's «Match them» opens one."""

    def test_the_ceo_opens_and_decides_every_review_list(self):
        from odoo.tests.common import new_test_user
        ceo = new_test_user(self.env, 'gss_ceo_review', groups='base.group_user,ar_hr.group_ceo')
        self.env['retail.sales.merge']._retail_sync_merges()
        self.env['retail.sales.family']._retail_sync_families()
        for model in ('retail.sales.family', 'retail.sales.merge', 'retail.sales.market.link'):
            self.env[model].with_user(ceo).review_counts()
        for model in ('retail.sales.market.price', 'retail.sales.competitor'):
            self.env[model].with_user(ceo).search([])
        merge = self.env['retail.sales.merge'].with_user(ceo).search([], limit=1)
        if merge:
            merge.action_approve()
            self.assertEqual(merge.decided_by.id, ceo.id)
        self.env['retail.sales.market.import'].with_user(ceo).create({})
