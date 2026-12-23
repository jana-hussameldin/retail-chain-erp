"""Smart Sales on paper, against the made-up chain of retail_smart_sales/tests/common.py: every
report prints, the sheet is the screen's own figures, Excel carries numbers, and the noon send
reaches every administrator's chat with the PDF."""
import io
from datetime import date, datetime
from unittest.mock import patch

import openpyxl

from odoo.exceptions import AccessError, UserError
from odoo.tests import tagged
from odoo.tests.common import new_test_user

from odoo.addons.retail_reports.wizards.retail_report_sales import SALES_REPORTS, SENT_PARAM, _plain
from odoo.addons.retail_smart_sales.tests.common import D_OCT, LAST, SALES, SalesMirrorCase

OCTOBER = {'date_from': date(2026, 10, 1), 'date_to': D_OCT}


@tagged('post_install', '-at_install')
class TestSalesReports(SalesMirrorCase):

    def _wizard(self, **values):
        return self.env['retail.report.sales'].create({**OCTOBER, **values})

    def test_a_time_on_paper_reads_on_the_12_hour_clock(self):
        """The screen reads the pages'
        21:30 itself; the paper and the sheet print the text as it comes."""
        self.assertEqual(_plain("sold on 2026-10-21 21:30 and 2026-10-22 00:05"),
                         "sold on 21/10/2026 9:30 م and 22/10/2026 12:05 ص")
        self.assertEqual(_plain("2026-10-21"), "2026-10-21", "a day alone is left as it is")

    def test_every_sales_report_prints_on_the_shared_layout(self):
        for kind in SALES_REPORTS:
            with self.subTest(report=kind):
                wizard = self._wizard(report_kind=kind)
                html, _type = self.env['ir.actions.report']._render_qweb_html(
                    'retail_reports.action_report_sales', wizard.ids)
                self.assertIn(b'rc-report', html)
                self.assertTrue(wizard._sheet_values()['columns'], kind)

    def test_the_owner_sheet_is_the_screen(self):
        sheet = self._wizard(report_kind='owner')._sheet_values()
        self.assertEqual(sheet['cards'][0]['value'], '413')
        rows = sheet['groups'][0]['rows']
        self.assertEqual(sum(row['net'] for row in rows), 413.0)
        self.assertIn('زايد', [row['name'] for row in rows])
        # The name of whoever printed it, nobody's approval.
        self.assertEqual(sheet['signatures'], ["Prepared by"])
        self.assertEqual(sheet['prepared_by'], self.env.user.name)

    def test_a_branch_filter_reaches_the_sheet(self):
        giza = self.env['retail.sales.store'].search([('sto_id', '=', 3)]).department_id
        sheet = self._wizard(report_kind='owner', department_ids=[(6, 0, giza.ids)])._sheet_values()
        self.assertEqual([row['name'] for row in sheet['groups'][0]['rows']], ['الجيزة'])

    def test_a_branch_no_store_is_linked_to_says_so(self):
        # Production before its stores were linked: every branch printed an empty sheet.
        head_office = self.env['hr.department'].create({'name': 'الإدارة التجريبية'})
        with self.assertRaisesRegex(UserError, 'الإدارة التجريبية'):
            self._wizard(report_kind='owner', department_ids=[(6, 0, head_office.ids)])._sheet_values()

    def test_the_form_offers_the_linked_branches_only(self):
        linked = self.env['retail.sales.store'].search([('department_id', '!=', False)]).department_id
        offered = self.env['hr.department'].search(self._wizard().branch_domain)
        self.assertEqual(offered, linked)

    def test_excel_carries_the_figures_as_numbers(self):
        action = self._wizard(report_kind='owner').action_excel()
        attachment = self.env['ir.attachment'].browse(int(action['url'].split('/')[3].split('?')[0]))
        self.assertTrue(attachment.name.endswith('.xlsx'))
        cells = [cell for row in openpyxl.load_workbook(io.BytesIO(attachment.raw)).active.iter_rows(values_only=True)
                 for cell in row]
        self.assertIn(278, cells)          # store 2's net sales, a number and not the text "278"
        self.assertIn('زايد', cells)

    def test_each_file_carries_its_report_its_days_and_its_branch(self):
        # The owner: every file was saved under one name; each now says what it is.
        sales = self._wizard(report_kind='owner')
        self.assertEqual(sales._retail_file_name(), 'Sales report 2026-10-01 to 2026-10-03')
        discounts = self._wizard(report_kind='discounts')
        self.assertEqual(discounts._retail_file_name(), "Cashiers' discounts report 2026-10-01 to 2026-10-03")
        giza = self.env['retail.sales.store'].search([('sto_id', '=', 3)]).department_id
        one = self._wizard(report_kind='offers', department_ids=[(6, 0, giza.ids)])
        self.assertEqual(one._retail_file_name(), f'Discounts report, {giza.name}, 2026-10-01 to 2026-10-03')
        report = self.env.ref('retail_reports.action_report_sales')
        self.assertIn('_retail_file_name', report.print_report_name)
        excel = self.env['ir.attachment'].browse(int(sales.action_excel()['url'].split('/')[3].split('?')[0]))
        self.assertEqual(excel.name, 'Sales report 2026-10-01 to 2026-10-03.xlsx')
        page = self.env['retail.report.sales'].action_excel_page(
            'discounts', {'period': 'month', 'branch_ids': giza.ids}, 'Discounts: offers / cashiers?')
        name = self.env['ir.attachment'].browse(int(page['url'].split('/')[3].split('?')[0])).name
        self.assertTrue(name.startswith(f'Discounts offers cashiers, {giza.name}, '), name)
        self.assertFalse(set(name) & set('\\/:*?"<>|'))

    def test_a_sheet_is_numbers_to_calculate_on(self):
        """numbers only, the units in the header, an empty figure 0, a filter."""
        from ..wizards.retail_report_sales import _Book
        out = io.BytesIO()
        book = _Book(out, True, 'Unit')
        book.grid({'kind': 'table', 'title': 'Items', 'columns': [
            ('name', 'Item', 'text'), ('qty', 'Sold', 'qty'), ('net', 'Net', 'money'), ('growth', 'Growth', 'delta')],
            'rows': [{'name': 'Rice', 'qty': 12.5, 'qty_unit': 'kg', 'net': 300.0, 'growth': 12.5},
                     {'name': 'Oil', 'qty': 3, 'qty_unit': 'piece', 'net': None, 'growth': None}]})
        book.close()
        sheet = openpyxl.load_workbook(io.BytesIO(out.getvalue())).active
        rows = list(sheet.iter_rows(min_row=4, values_only=True))
        self.assertEqual(rows[0], ('Item', 'Sold', 'Sold - Unit', 'Net', 'Growth'))
        self.assertEqual(rows[1], ('Rice', 12.5, 'kg', 300, 12.5))
        # An empty sum is 0; an empty change is no comparison, left blank, never «0%».
        self.assertEqual(rows[2], ('Oil', 3, 'piece', 0, None))
        self.assertEqual(sheet.auto_filter.ref, 'A4:E6')

    def test_any_page_goes_to_excel_a_table_a_sheet(self):
        Wizard = self.env['retail.report.sales']
        page = self.env['retail.smart.sales'].get_page('owner', {'period': 'month'})
        action = Wizard.action_excel_page('owner', {'period': 'month'}, 'Owner dashboard')
        attachment = self.env['ir.attachment'].browse(int(action['url'].split('/')[3].split('?')[0]))
        book = openpyxl.load_workbook(io.BytesIO(attachment.raw))
        tables = [s for s in page['sections'] if s['kind'] in ('table', 'matrix')]
        self.assertEqual(len(book.sheetnames), 1 + len(tables))
        first = [c for row in book.worksheets[0].iter_rows(values_only=True) for c in row]
        self.assertIn('Owner dashboard', first)
        self.assertIn(413, first)          # the net sales card, a number
        branches = [c for row in book['Branches'].iter_rows(values_only=True) for c in row]
        self.assertIn('زايد', branches)
        self.assertIn(278, branches)
        manager = new_test_user(self.env, login='gsr_excel', groups='base.group_user,hr.group_hr_user')
        with self.assertRaises(AccessError):
            Wizard.with_user(manager).action_excel_page('owner', {'period': 'month'})

    def test_a_drill_goes_to_excel_every_row_under_its_name_and_days(self):
        Wizard = self.env['retail.report.sales']
        sales = self.env['retail.smart.sales']
        net = next(k for k in sales.get_page('owner', {'period': 'month'}, part='owner')['kpis'] if k['key'] == 'net')
        drill = net['drill']
        shown = sales.drill(drill['kind'], drill['params'])
        action = Wizard.action_excel_drill(drill['kind'], drill['params'], 'Net sales by branch')
        attachment = self.env['ir.attachment'].browse(int(action['url'].split('/')[3].split('?')[0]))
        start, end = drill['params']['start'], drill['params']['end']
        self.assertEqual(attachment.name, f'Net sales by branch {start} to {end}.xlsx')
        book = openpyxl.load_workbook(io.BytesIO(attachment.raw))
        self.assertEqual(len(book.sheetnames), 2)
        cells = [c for row in book.worksheets[1].iter_rows(values_only=True) for c in row]
        for row in shown['rows']:
            self.assertIn(row['branch'], cells)
            self.assertIn(row['net'], cells)
        self.assertEqual(sales.get_options()['printing']['excel_drill_method'], 'action_excel_drill')
        manager = new_test_user(self.env, login='gsr_excel_drill', groups='base.group_user,hr.group_hr_user')
        with self.assertRaises(AccessError):
            Wizard.with_user(manager).action_excel_drill(drill['kind'], drill['params'])

    def test_a_drill_with_no_days_goes_to_excel_for_the_administrator(self):
        # An invoice carries no period: the file was refused for want of the wizard's dates.
        admin = self.env.ref('base.user_admin')
        Wizard = self.env['retail.report.sales'].with_user(admin)
        params = {'month': f'{SALES[0][0]:%y_%m}', 'sth_id': 1}
        action = Wizard.action_excel_drill('invoice', params, 'Invoice 1')
        attachment = self.env['ir.attachment'].browse(int(action['url'].split('/')[3].split('?')[0]))
        self.assertTrue(attachment.exists())
        self.assertEqual(attachment.name, 'Invoice 1.xlsx')
        self.assertTrue(openpyxl.load_workbook(io.BytesIO(attachment.raw)).sheetnames)

    def test_only_the_administrator_prints_sales(self):
        manager = new_test_user(self.env, login='gsr_gm', groups='base.group_user,hr.group_hr_user')
        with self.assertRaises(AccessError):
            self.env['retail.report.sales'].with_user(manager).create(OCTOBER)
        with self.assertRaises(AccessError):
            self.env['retail.report.sales'].with_user(manager).action_send_daily_now()

    def test_senior_management_prints_sales_but_does_not_send(self):
        for groups in ('base.group_user,ar_hr.group_ceo', 'base.group_user,ar_hr.group_executive_viewer'):
            senior = new_test_user(self.env, login='gsr_senior_%s' % groups[-6:], groups=groups)
            wizard = self.env['retail.report.sales'].with_user(senior).create(OCTOBER)
            html, _type = self.env['ir.actions.report'].with_user(senior)._render_qweb_html(
                'retail_reports.action_report_sales', wizard.ids)
            self.assertTrue(html, groups)
            printing = self.env['retail.smart.sales'].with_user(senior)._printing_options()
            self.assertEqual(printing['action'], 'retail_reports.action_sales_report', groups)
            self.assertNotIn('send_method', printing, groups)
            menu = self.env.ref('retail_reports.menu_smart_sales_reports')
            self.assertIn(menu.id, self.env['ir.ui.menu'].with_user(senior)._visible_menu_ids(), groups)
            with self.assertRaises(AccessError):
                self.env['retail.report.sales'].with_user(senior).action_send_daily_now()

    def test_the_dashboard_offers_print_and_send(self):
        printing = self.env['retail.smart.sales'].get_options()['printing']
        self.assertEqual(printing['action'], 'retail_reports.action_sales_report')
        self.assertTrue(self.env.ref(printing['action']))

    def _noon(self, day, hour=12):
        Wizard = self.env['retail.report.sales']
        tz = self.env['ar.daily.attendance']._local_timezone()
        moment = datetime(day.year, day.month, day.day, hour, 15, tzinfo=tz)
        with patch.object(type(Wizard), '_retail_now', lambda self: moment):
            return Wizard._cron_retail_sales_daily()

    def test_the_noon_send_waits_for_a_whole_day(self):
        Params = self.env['ir.config_parameter'].sudo()
        Params.set_param(SENT_PARAM, '')
        # The backup's last day still has a shift open: the day after it, yesterday is not whole yet.
        self.assertFalse(self._noon(date(2026, 10, 5)))
        self.assertFalse(Params.get_param(SENT_PARAM))
        self.assertFalse(self._noon(LAST, hour=9))       # before noon
        self.assertTrue(self._noon(LAST))                # yesterday, the 3rd, is whole
        self.assertEqual(Params.get_param(SENT_PARAM), LAST.isoformat())
        self.assertFalse(self._noon(LAST))               # once a day

    def test_the_noon_send_reaches_every_administrator_with_the_pdf(self):
        admin = self.env.ref('base.user_admin')
        told = self.env['retail.report.sales']._retail_send_sales(D_OCT)
        self.assertIn(admin, told)
        message = self.env['mail.message'].search(
            [('model', '=', 'discuss.channel'), ('attachment_ids', '!=', False),
             ('author_id', '=', self.env.ref('base.partner_root').id)], order='id desc', limit=1)
        chat = self.env['discuss.channel'].browse(message.res_id)
        self.assertIn(admin.partner_id, chat.channel_member_ids.partner_id)
        self.assertEqual(message.attachment_ids.mimetype, 'application/pdf')
