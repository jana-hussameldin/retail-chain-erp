"""Smart Sales on paper and in the chat, against the review's findings (round 4, g7): the send is
counted and never goes out half a day in, each administrator gets his own report whatever the
sender ticked, the noon send retries only who failed and says so when it gives up, and the sheet
prints what the page really read."""
import io
import json
from datetime import date, datetime
from unittest.mock import patch

import openpyxl

from odoo.exceptions import UserError
from odoo.tests import Form, tagged
from odoo.tests.common import TransactionCase, new_test_user
from odoo.tools import mute_logger
from odoo.tools.convert import convert_file

from odoo.addons.retail_reports.wizards.retail_report_sales import (
    NOON_CRON, NOON_CRON_MADE, SALES_REPORTS, SENT_PARAM, TOLD_PARAM,
)
from odoo.addons.retail_smart_sales.tests.common import D_OCT, LAST, SalesMirrorCase

OCTOBER = {'date_from': date(2026, 10, 1), 'date_to': D_OCT}
# Where the send logs the administrators it failed for: expected in the tests that make it fail.
SENDER = 'odoo.addons.retail_reports.wizards.retail_report_sales'


@tagged('post_install', '-at_install')
class TestG7Send(SalesMirrorCase):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.Wizard = cls.env['retail.report.sales']
        cls.admin = cls.env.ref('base.user_admin')
        cls.second = new_test_user(cls.env, login='g7_second_admin', name='zz second administrator',
                                   groups='base.group_user,base.group_system')

    def _at(self, day, hour=12, minute=15):
        tz = self.env['ar.daily.attendance']._local_timezone()
        moment = datetime(day.year, day.month, day.day, hour, minute, tzinfo=tz)
        return patch.object(type(self.Wizard), '_retail_now', lambda self: moment)

    def _noon(self, day, hour=12, minute=15):
        with self._at(day, hour, minute):
            return self.Wizard._cron_retail_sales_daily()

    def _render_failing_for(self, *users):
        """Patches the PDF so that it fails for `users` and records who it was rendered for, and in
        which context."""
        original = type(self.Wizard)._retail_sales_pdf
        failing = {user.id for user in users}
        rendered = []

        def render(wizard, day):
            rendered.append((wizard.env.uid, dict(wizard.env.context)))
            if wizard.env.uid in failing:
                raise UserError("the PDF engine is down")
            return original(wizard, day)
        return patch.object(type(self.Wizard), '_retail_sales_pdf', render), rendered

    def _messages(self, user):
        chats = self.env['discuss.channel'].sudo().search([
            ('channel_type', '=', 'chat'), ('channel_member_ids.partner_id', '=', user.partner_id.id)])
        return self.env['mail.message'].sudo().search(
            [('model', '=', 'discuss.channel'), ('res_id', 'in', chats.ids)], order='id')

    # ------------------------------------------------------------------ send now (C11, R40, R52, R61, R62)

    def test_send_now_counts_who_got_it(self):
        recipients = self.Wizard._retail_sales_recipients()
        with self._at(LAST):
            result = self.Wizard.with_user(self.admin).action_send_daily_now()
        self.assertEqual(result, {'sent': len(recipients), 'recipients': len(recipients)})
        self.assertGreaterEqual(len(recipients), 2)

    @mute_logger(SENDER)
    def test_send_now_reports_nobody_when_every_render_fails(self):
        recipients = self.Wizard._retail_sales_recipients()
        failing, _rendered = self._render_failing_for(*recipients)
        with self._at(LAST), failing:
            result = self.Wizard.with_user(self.admin).action_send_daily_now()
        self.assertEqual(result, {'sent': 0, 'recipients': len(recipients)})

    def test_send_now_never_sends_a_day_still_being_sold(self):
        # On the 5th, yesterday is the 4th, whose shift is still open in the backup.
        before = len(self._messages(self.admin))
        with self._at(date(2026, 10, 5)), self.assertRaises(UserError):
            self.Wizard.with_user(self.admin).action_send_daily_now()
        self.assertEqual(len(self._messages(self.admin)), before)

    def test_send_now_renders_each_administrator_in_his_own_companies(self):
        main = self.env.company
        branch = self.env['res.company'].create({'name': 'G7 branch company'})
        self.admin.write({'company_ids': [(4, branch.id)], 'tz': 'Africa/Cairo'})
        self.second.write({'company_id': main.id, 'company_ids': [(6, 0, main.ids)], 'tz': 'Europe/London'})
        spy, rendered = self._render_failing_for()
        with self._at(LAST), spy:
            # The sender has ticked a branch company the second administrator is not in.
            result = self.Wizard.with_user(self.admin).with_context(
                allowed_company_ids=[branch.id, main.id], tz='Africa/Cairo').action_send_daily_now()
        self.assertEqual(result['sent'], result['recipients'])
        self.assertTrue(self._messages(self.second).attachment_ids)
        context = dict(rendered)[self.second.id]
        self.assertEqual(context['allowed_company_ids'], main.ids)
        self.assertEqual(context['tz'], 'Europe/London')

    # ------------------------------------------------------------------ the noon send (U24, U10, U23)

    @mute_logger(SENDER)
    def test_the_noon_send_retries_only_the_administrator_who_failed(self):
        Params = self.env['ir.config_parameter'].sudo()
        Params.set_param(SENT_PARAM, '')
        failing, rendered = self._render_failing_for(self.second)
        with failing:
            told = self._noon(LAST)
        self.assertIn(self.admin, told)
        self.assertNotIn(self.second, told)
        # Somebody had it, but not everybody: the day is not done.
        self.assertNotEqual(Params.get_param(SENT_PARAM), LAST.isoformat())
        spy, rendered = self._render_failing_for()
        with spy:
            told = self._noon(LAST, minute=30)
        self.assertEqual(told, self.second)
        self.assertEqual([uid for uid, _context in rendered], [self.second.id])
        self.assertEqual(Params.get_param(SENT_PARAM), LAST.isoformat())
        self.assertEqual(Params.get_param(TOLD_PARAM).split(':')[0], LAST.isoformat())
        self.assertEqual(len(self._messages(self.admin).attachment_ids), 1)

    def test_a_report_that_never_came_is_said_to_be_late(self):
        Params = self.env['ir.config_parameter'].sudo()
        Params.set_param(SENT_PARAM, '')
        # The 6th: yesterday, the 5th, never reached the backup, whole only up to the 3rd.
        self.assertFalse(self._noon(date(2026, 10, 6), hour=17, minute=45))
        before = len(self._messages(self.admin))
        self.assertFalse(self._noon(date(2026, 10, 6), hour=18, minute=0))
        late = self._messages(self.admin)[before:]
        self.assertEqual(len(late), 1)
        self.assertIn('2026-10-05', late.body)
        self.assertIn('2026-10-03', late.body)
        self.assertFalse(late.attachment_ids)
        self.assertEqual(Params.get_param(SENT_PARAM), '2026-10-06')
        self.assertFalse(self._noon(date(2026, 10, 6), hour=18, minute=15))
        self.assertEqual(len(self._messages(self.admin)), before + 1)

    def test_nobody_is_told_late_once_everybody_has_it(self):
        self.env['ir.config_parameter'].sudo().set_param(SENT_PARAM, '')
        self.assertTrue(self._noon(LAST))
        before = len(self._messages(self.admin))
        self.assertFalse(self._noon(LAST, hour=18))
        self.assertEqual(len(self._messages(self.admin)), before)

    def test_the_pdf_in_the_chat_carries_the_figures(self):
        told = self.Wizard._retail_send_sales(D_OCT, self.admin)
        self.assertEqual(told, self.admin)
        attachment = self._messages(self.admin).attachment_ids
        self.assertEqual(len(attachment), 1)
        # Under test the report engine hands back the HTML it would print: the day's 413 is in it.
        self.assertIn(b'413', attachment.raw)
        self.assertIn(b'rc-report', attachment.raw)

    @mute_logger(SENDER)
    def test_one_failure_keeps_the_live_notice_of_those_already_sent(self):
        """U10: a later administrator's rollback does not take back the bus notices queued for the
        earlier ones: each savepoint that closes flushes its own notices into bus.bus first."""
        Bus = self.env['bus.bus'].sudo()
        last = Bus.search([], order='id desc', limit=1).id or 0
        failing, _rendered = self._render_failing_for(self.second)
        with failing:
            told = self.Wizard._retail_send_sales(D_OCT, self.admin | self.second)
        self.assertEqual(told, self.admin)
        chat = self.env['discuss.channel'].browse(self._messages(self.admin)[-1:].res_id)
        channels = [json.loads(row.channel) for row in Bus.search([('id', '>', last)])]
        self.assertIn(['discuss.channel', chat.id], [channel[1:3] for channel in channels])

    # ------------------------------------------------------------------ the wizard's dates (R40)

    def test_the_default_period_stops_at_the_last_whole_day(self):
        # On the 5th the clock's yesterday is the 4th, still being sold in the backup.
        with self._at(date(2026, 10, 5)):
            wizard = self.Wizard.create({})
            self.assertEqual((wizard.date_from, wizard.date_to), (date(2026, 10, 1), D_OCT))
            wizard.action_previous_month()
        self.assertEqual((wizard.date_from, wizard.date_to), (date(2026, 9, 1), date(2026, 9, 30)))

    def test_an_unreachable_mirror_does_not_stop_the_form(self):
        def unreachable(self):
            raise UserError("The sales mirror cannot be reached")
        with self._at(date(2026, 10, 5)), patch.object(
                type(self.env['retail.smart.sales']), '_complete_through', unreachable):
            wizard = self.Wizard.create({})
        self.assertEqual(wizard.date_to, LAST)


@tagged('post_install', '-at_install')
class TestG7Sheet(SalesMirrorCase):

    def _wizard(self, **values):
        return self.env['retail.report.sales'].create({**OCTOBER, **values})

    def _html(self, wizard):
        html, _type = self.env['ir.actions.report']._render_qweb_html(
            'retail_reports.action_report_sales', wizard.ids)
        return html.decode()

    def _excel(self, wizard):
        action = wizard.action_excel()
        attachment = self.env['ir.attachment'].browse(int(action['url'].split('/')[3].split('?')[0]))
        return openpyxl.load_workbook(io.BytesIO(attachment.raw)).active

    # ------------------------------------------------------------------ the days printed (R39, R26)

    def test_a_page_that_ignores_the_period_prints_the_days_it_read(self):
        september = {'date_from': date(2026, 9, 1), 'date_to': date(2026, 9, 30)}
        for kind in ('forecast', 'stagnant', 'negatives', 'reorder'):
            with self.subTest(report=kind):
                wizard = self._wizard(report_kind=kind, **september)
                self.assertFalse(wizard.reads_period)
                when = wizard._sheet_values()['filters'][0][1]
                self.assertNotIn('2026-09-01', when)
                self.assertIn('2026-10-0', when)
        when = self._wizard(report_kind='forecast', **september)._sheet_values()['filters'][0][1]
        self.assertEqual(when, self.page('forecast')['scope_note'])
        self.assertIn('2026-10-04', self._wizard(report_kind='negatives')._sheet_values()['filters'][0][1])

    def test_a_period_page_prints_the_days_it_was_compared_with(self):
        wizard = self._wizard(report_kind='owner')
        self.assertTrue(wizard.reads_period)
        when = wizard._sheet_values()['filters'][0][1]
        for day in ('2026-10-01', '2026-10-03', '2026-09-01', '2026-09-03'):
            self.assertIn(day, when)
        self.assertIn('the same days last month', when)
        self.assertIn(when, self._html(wizard))

    def test_the_previous_month_prints_against_the_whole_month_before_it(self):
        """-- the «previous month» button's 1-30 September against 1-31
        August, as the screen's last month, never 1-30 August."""
        wizard = self._wizard(report_kind='owner')
        wizard.action_previous_month()
        self.assertEqual((wizard.date_from, wizard.date_to), (date(2026, 9, 1), date(2026, 9, 30)))
        when = wizard._sheet_values()['filters'][0][1]
        self.assertIn('compared with the whole month before: 2026-08-01 to 2026-08-31', when)
        self.assertEqual(when, self.page('owner', period='last_month')['scope_note'])

    # ------------------------------------------------------------------ the table's own title (R41, U26)

    def test_every_report_prints_its_section_under_its_own_title(self):
        for kind, (page_name, part, key) in SALES_REPORTS.items():
            if kind == 'weekly':
                continue  # several pages on one sheet: test_weekly_sales.py
            with self.subTest(report=kind):
                page = self.env['retail.smart.sales'].get_page(page_name, {
                    'period': 'custom', 'date_from': '2026-10-01', 'date_to': '2026-10-03'}, part=part)
                section = self.section(page, key)
                # The part is on its page: the screen shows the same section the paper prints.
                whole = self.env['retail.smart.sales'].get_page(page_name, {
                    'period': 'custom', 'date_from': '2026-10-01', 'date_to': '2026-10-03'})
                if kind != 'scorecard':      # folded into the owner's branch table on screen
                    self.assertIn(key, [s['key'] for s in whole['sections']])
                sheet = self._wizard(report_kind=kind)._sheet_values()
                self.assertEqual(sheet['caption'], section['title'])
                # The owner's report adds the best of the same days.
                best = 4 if kind == 'owner' else 0
                self.assertEqual(len(sheet['cards']), len(page['kpis']) + best)
                self.assertEqual(len(sheet['groups'][0]['rows']), len(section['rows']))

    def test_below_zero_prints_every_one_of_them(self):
        wizard = self._wizard(report_kind='negatives')
        sheet = wizard._sheet_values()
        self.assertEqual(sheet['caption'], 'The biggest negative balances')
        # Every item below zero on paper, branch by branch, not the screen's forty.
        said = "all 1 store items below zero, branch by branch, each in its item's own unit"
        self.assertEqual(sheet['caption_sub'], said)
        # A balance below zero is a quantity on paper too, never money, beside what the item sold
        # for.
        self.assertEqual([c['key'] for c in sheet['columns']], ['name', 'item', 'sold', 'balance', 'last_purchase',
                                                                 'last_sale'])
        self.assertNotIn('.00', str(sheet['groups'][0]['rows'][0]['balance']))
        html = self._html(wizard)
        self.assertIn('The biggest negative balances', html)
        self.assertIn('all 1 store items below zero', html)
        self.assertNotIn('opens them all', html)

    def test_paper_never_tells_the_reader_to_click(self):
        for kind in SALES_REPORTS:
            with self.subTest(report=kind):
                self.assertNotIn('click', self._html(self._wizard(report_kind=kind)).lower())
        self.assertEqual(self._wizard(report_kind='departments')._sheet_values()['caption_sub'], 'net sales')

    def test_the_rows_the_sub_calls_red_are_red(self):
        wizard = self._wizard(report_kind='reorder')
        sheet = wizard._sheet_values()
        self.assertEqual([row['_tone'] for row in sheet['groups'][0]['rows']], ['warn'])
        self.assertIn('rc-row-warn', self._html(wizard))
        cells = [cell for row in self._excel(wizard).iter_rows() for cell in row if cell.value == 'سكر']
        self.assertTrue(cells)
        # The report's Excel is the page's (figures only): a row's colour is its fill.
        self.assertEqual(cells[0].fill.fgColor.rgb, 'FFFCEBD0')
        self.assertIn('rc-row-bad', self._html(self._wizard(report_kind='own')))

    # ------------------------------------------------------------------ the cards (U25)

    def test_a_card_keeps_its_growth_and_its_line(self):
        wizard = self._wizard(report_kind='owner')
        net = wizard._sheet_values()['cards'][0]
        self.assertEqual((net['value'], net['delta'], net['delta_tone']), ('413', '+175.3%', 'ok'))
        # The days compared named: 1-3 October against 1-3 September.
        self.assertEqual(net['sub'], 'vs the same days last month')
        html = self._html(wizard)
        self.assertIn('+175.3%', html)
        self.assertIn('vs the same days last month', html)
        cards = {row[0].value: row[1] for row in self._excel(wizard).iter_rows() if row[0].value}
        self.assertEqual((cards['Net sales'].value, cards['Net sales'].data_type), (413, 'n'))
        self.assertEqual(cards['Returns'].value, 2.36)

    def test_every_card_is_printed_however_many(self):
        Wizard = self.env['retail.report.sales']
        original = type(Wizard)._page

        def ten_cards(wizard):
            page = original(wizard)
            page['kpis'] = [dict(kpi, key=f'k{i}', label=f'card {i}')
                            for i, kpi in enumerate((page['kpis'] * 2)[:10])]
            return page
        wizard = self._wizard(report_kind='owner')
        with patch.object(type(Wizard), '_page', ten_cards):
            sheet = wizard._sheet_values()
            html = self._html(wizard)
        # Ten of the page's and the four best of the same days.
        self.assertEqual([len(row) for row in sheet['card_rows']], [8, 6])
        self.assertIn('card 9', html)

    # ------------------------------------------------------------------ signs in an Arabic sentence (U17)

    def test_a_signed_figure_in_a_note_keeps_its_sign_in_place(self):
        notes = self._wizard(report_kind='owner')._sheet_values()['notes']
        signed = [note for note in notes if '+175.3%' in note]
        self.assertTrue(signed)
        self.assertIn('\u200e+175.3%\u200e', signed[0])
        self.assertFalse(any('\u2066' in note or '\u2069' in note for note in notes))

    # ------------------------------------------------------------------ Excel (U4)

    def test_excel_never_turns_a_name_into_a_formula(self):
        branch = self.env['hr.department'].create({'name': '=HYPERLINK("http://x.example","x")'})
        # A branch is printed only with a store linked to it (_stores_for): the made-up chain's store 9.
        self.env['retail.sales.store'].create({'sto_id': 9, 'name': 'مخزن جديد', 'kind': 'branch',
                                                   'department_id': branch.id})
        wizard = self._wizard(report_kind='owner', department_ids=[(6, 0, branch.ids)])
        cells = [cell for row in self._excel(wizard).iter_rows() for cell in row
                 if isinstance(cell.value, str) and cell.value.startswith('=HYPERLINK')]
        self.assertTrue(cells)
        self.assertEqual({cell.data_type for cell in cells}, {'s'})


@tagged('post_install', '-at_install')
class TestG7NoonCron(TransactionCase):
    """R33: the noon cron is made once per database, so one deleted to stop the report stays gone."""

    def _upgrade(self):
        # What the next -u does with the file that seeds the cron.
        convert_file(self.env, 'retail_reports', 'views/retail_report_sales_views.xml', {},
                     mode='update')

    def _crons(self):
        return self.env['ir.cron'].with_context(active_test=False).search(
            [('code', 'like', '_cron_retail_sales_daily')])

    def test_the_upgrade_made_the_cron_and_marked_it(self):
        cron = self.env.ref(NOON_CRON)
        self.assertEqual((cron.model_id.model, cron.interval_number, cron.interval_type),
                         ('retail.report.sales', 15, 'minutes'))
        self.assertTrue(self.env['ir.config_parameter'].sudo().get_param(NOON_CRON_MADE))

    def test_a_cron_deleted_on_purpose_stays_deleted(self):
        self.env.ref(NOON_CRON).unlink()
        self._upgrade()
        self.assertFalse(self._crons())

    def test_a_database_without_it_gets_it_once(self):
        Params = self.env['ir.config_parameter'].sudo()
        self.env.ref(NOON_CRON).unlink()
        Params.set_param(NOON_CRON_MADE, False)
        self._upgrade()
        self.assertEqual(self._crons(), self.env.ref(NOON_CRON))
        self.assertTrue(self.env.ref(NOON_CRON).active)
        self._upgrade()
        self.assertEqual(len(self._crons()), 1)

    def test_a_database_that_had_it_before_the_mark_keeps_its_own(self):
        Params = self.env['ir.config_parameter'].sudo()
        cron = self.env.ref(NOON_CRON)
        cron.active = False
        Params.set_param(NOON_CRON_MADE, False)
        self._upgrade()
        self.assertEqual(self._crons(), cron)
        self.assertFalse(cron.active)
        self.assertTrue(Params.get_param(NOON_CRON_MADE))


@tagged('post_install', '-at_install')
class TestG7Switcher(SalesMirrorCase):
    """Each branch department belongs to its branch company. An administrator who narrowed the
    company switcher to head office still prints the branch he chose, as the screen shows it."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.main = cls.env.company
        branch_company = cls.env['res.company'].create({'name': 'G7 Giza company'})
        cls.admin = cls.env.ref('base.user_admin')
        cls.admin.write({'company_ids': [(4, branch_company.id)]})
        cls.giza = cls.env['retail.sales.store'].search([('sto_id', '=', 3)]).department_id
        cls.giza.sudo().company_id = branch_company
        cls.Wizard = cls.env['retail.report.sales'].with_user(cls.admin).with_context(
            allowed_company_ids=cls.main.ids)

    def test_the_sheet_prints_the_branch_chosen_outside_the_switcher(self):
        wizard = self.Wizard.create({**OCTOBER, 'report_kind': 'owner',
                                     'department_ids': [(6, 0, self.giza.ids)]})
        wizard.invalidate_recordset()
        sheet = wizard._sheet_values()
        self.assertEqual([row['name'] for row in sheet['groups'][0]['rows']], ['الجيزة'])
        self.assertEqual(sheet['filters'][1][1], 'الجيزة')

    def test_the_form_keeps_the_branch_the_screen_printed(self):
        # As the screen's Print button opens it: the branch on screen is outside the switcher.
        form = Form(self.Wizard.with_context(
            default_department_ids=self.giza.ids, default_report_kind='owner',
            default_date_from='2026-10-01', default_date_to='2026-10-03'))
        self.assertEqual(form.department_ids.ids, self.giza.ids)
        wizard = form.save()
        self.assertEqual(wizard.sudo().department_ids, self.giza)
        data = wizard.web_read({'department_ids': {'fields': {'display_name': {}}}})
        self.assertEqual([line['id'] for line in data[0]['department_ids']], self.giza.ids)
