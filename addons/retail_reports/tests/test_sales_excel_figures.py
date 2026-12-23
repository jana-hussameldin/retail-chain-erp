"""Every workbook Smart Sales hands out -- each page's, each drill's, each report's -- is opened
here cell by cell: a figure is a number, a date or a time, never a text that mixes digits and words."""
import io
import re
from datetime import date, datetime, time

import openpyxl

from odoo.tests import tagged

from odoo.addons.retail_reports.wizards.retail_report_sales import SALES_REPORTS, _excel_value
from odoo.addons.retail_smart_sales.models.core.model import DRILLS, PAGES
from odoo.addons.retail_smart_sales.tests.common import D_OCT, SalesMirrorCase

OCTOBER = {'date_from': date(2026, 10, 1), 'date_to': D_OCT}
MARKS = re.compile('[\u2066-\u2069\u200e\u200f]')
NUMBER = r'[+-]?\d[\d,]*(?:\.\d+)?%?'
# A figure written as words: «3.00 قطعة», «273 EGP», «12 م», «+4.5%», «1 of 3», «زايد 84.0, الجيزة 105.0».
MIXED = (re.compile(rf'^{NUMBER}\s*\S{{1,12}}$'), re.compile(rf'^\S{{1,12}}\s+{NUMBER}$'),
         re.compile(r'\d+ (?:of|من) \d+'), re.compile(rf'\S+ {NUMBER},\s*\S+ {NUMBER}'))


def _drills(node, found):
    if isinstance(node, dict):
        if node.get('kind') in DRILLS and isinstance(node.get('params'), dict):
            found.setdefault(node['kind'], node['params'])
        for value in node.values():
            _drills(value, found)
    elif isinstance(node, (list, tuple)):
        for value in node:
            _drills(value, found)


@tagged('post_install', '-at_install')
class TestSalesExcelFigures(SalesMirrorCase):

    def _book(self, action):
        attachment = self.env['ir.attachment'].browse(int(action['url'].split('/')[3].split('?')[0]))
        return openpyxl.load_workbook(io.BytesIO(attachment.raw))

    def _words_holding_figures(self, origin, book):
        found = []
        for ws in book.worksheets:
            for row in ws.iter_rows():
                for cell in row:
                    if not isinstance(cell.value, str) or cell.font.b:
                        continue        # a title, a header or a label: the words that name the figures
                    text = MARKS.sub('', cell.value).strip()
                    if _excel_value(text)[0] or any(pattern.search(text) for pattern in MIXED):
                        found.append(f'{origin} [{ws.title}] {cell.coordinate}: {cell.value!r}')
        return found

    def test_every_sales_workbook_writes_figures_as_figures(self):
        Wizard = self.env['retail.report.sales']
        sales = self.env['retail.smart.sales']
        drills, found = {}, []
        for page in PAGES:
            _drills(sales.get_page(page, {'period': 'month'}), drills)
            found += self._words_holding_figures(
                f'page {page}', self._book(Wizard.action_excel_page(page, {'period': 'month'}, page)))
        for kind, params in sorted(drills.items()):
            _drills(sales.drill(kind, params), drills)
            found += self._words_holding_figures(f'drill {kind}', self._book(Wizard.action_excel_drill(kind, params)))
        for kind in SALES_REPORTS:
            wizard = Wizard.create({**OCTOBER, 'report_kind': kind})
            found += self._words_holding_figures(f'report {kind}', self._book(wizard.action_excel()))
            # The form's «Excel» output is the same workbook.
            wizard.output_format = 'xlsx'
            found += self._words_holding_figures(f'printed {kind}', self._book(wizard.action_print()))
        self.assertGreater(len(drills), 20, "the pages open most drills: the walk found too few to stand for them")
        self.assertEqual(found, [])

    def test_a_text_the_screen_wrote_is_read_as_the_figure_it_is(self):
        self.assertEqual(_excel_value('2026-10-21'), ('day', date(2026, 10, 21)))
        self.assertEqual(_excel_value('21/10/2026 9:30 م'), ('moment', datetime(2026, 10, 21, 21, 30)))
        self.assertEqual(_excel_value('2026-10-22 00:05'), ('moment', datetime(2026, 10, 22, 0, 5)))
        self.assertEqual(_excel_value('12 ص'), ('hour', time(0)))
        self.assertEqual(_excel_value('12 م'), ('hour', time(12)))
        self.assertEqual(_excel_value('\u200e-1,742\u200e'), ('figure', -1742))
        self.assertEqual(_excel_value('+4.5%'), ('percent', 4.5))
        for words in ('سكر', 'زيت 1 لتر', 'True5', 'P5', '2026-13-40', '007', '6281001234567890'):
            self.assertIsNone(_excel_value(words)[0], words)

    def test_the_figures_the_screen_writes_as_words_are_numbers(self):
        Wizard = self.env['retail.report.sales']
        # «زايد 84.0, الجيزة 105.0» is a price column a branch.
        items = self._book(Wizard.action_excel_page('items', {'period': 'month'}, 'Items'))
        sheet = items['One item, a different price']
        header = [cell.value for cell in sheet[4]]
        prices = [i for i, label in enumerate(header) if label and label.startswith('Price - ')]
        self.assertEqual(len(prices), 2, header)
        self.assertEqual(sorted(sheet.cell(5, i + 1).value for i in prices), [84, 105])
        # «1 of 3» is the rank and the branches it is ranked among.
        sales, drills = self.env['retail.smart.sales'], {}
        _drills(sales.get_page('owner', {'period': 'month'}), drills)
        for kind, params in list(drills.items()):
            _drills(sales.drill(kind, params), drills)
        first = self._book(Wizard.action_excel_drill('branch', drills['branch'])).worksheets[0]
        facts = {row[0].value: row[1].value for row in first.iter_rows() if row[0].value}
        self.assertIsInstance(facts['Rank among the branches'], int)
        self.assertIsInstance(facts['Branches ranked'], int)
        # A card's change is a percentage to calculate on, never «+175.3%».
        owner = self._book(Wizard.action_excel_page('owner', {'period': 'month'}, 'Owner')).worksheets[0]
        net_row = next(row for row in owner.iter_rows() if row[0].value == 'Net sales')
        self.assertEqual((net_row[1].value, net_row[2].value, net_row[2].number_format),
                         (413, 175.3, '+0.0"%";-0.0"%";0"%"'))
        days = {row[0].value: row[1].value for row in owner.iter_rows() if row[0].value in ('From', 'To')}
        self.assertEqual(days, {'From': datetime(2026, 10, 1), 'To': datetime(2026, 10, 3)})
