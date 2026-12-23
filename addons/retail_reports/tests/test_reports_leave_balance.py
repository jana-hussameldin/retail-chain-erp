"""The leave reports beside Leave: the annual balance and its carry-over as ar_leave counts them,
sick leave in the pay bands ar_payroll deducts, and the official holiday balance paid in cash --
none of them a branch's to print (house rule 10)."""
from datetime import date, timedelta
from unittest.mock import patch

from odoo import fields
from odoo.exceptions import AccessError
from odoo.tests import TransactionCase, tagged

from .test_reports import ReportFixtures

LEAVE_REPORTS = ('retail.report.leave.balance', 'retail.report.sick.leave',
                 'retail.report.holiday.cash')


class LeaveReportCase(ReportFixtures, TransactionCase):

    def setUp(self):
        super().setUp()
        self._build()
        self.finance = self._user_in('ar_hr.group_finance_manager', 'report.finance')
        self.ops = self._user_in('ar_hr.group_operations_manager', 'report.operations')

    def _leave(self, employee, xmlid, start, end):
        attachment = self.env['ir.attachment'].create({'name': 'note.pdf', 'datas': 'bm90ZQ=='})
        return self.env['hr.leave'].sudo().with_context(leave_skip_state_check=True).create({
            'employee_id': employee.id, 'holiday_status_id': self.env.ref(xmlid).id,
            'request_date_from': start, 'request_date_to': end, 'state': 'validate',
            'supported_attachment_ids': [(6, 0, attachment.ids)]})

    def _row(self, sheet, employee):
        return next(row for group in sheet['groups'] for row in group['rows']
                    if row['name'] == employee.name)

    def _keys(self, sheet):
        return [column['key'] for column in sheet['columns']]

    def _xlsx_url(self, wizard):
        wizard.output_format = 'xlsx'
        action = wizard.action_print()
        self.assertEqual(action['type'], 'ir.actions.act_url')
        self.assertIn('download=true', action['url'])


@tagged('post_install', '-at_install')
class TestLeaveBalanceReports(LeaveReportCase):

    # ------------------------------------------------------------------ balance and carry-over

    def test_the_balance_is_ar_leaves_own_with_the_carry_over(self):
        on = date(2026, 8, 31)
        taken = self._leave(self.alice, 'ar_leave.leave_type_annual', date(2026, 8, 11),
                            date(2026, 8, 11))
        Carryover = self.env['retail.leave.carryover']
        # Bob's leave year runs from 1 May: five days carried into it, decided.
        Carryover.create({'employee_id': self.bob.id, 'year_start': date(2025, 5, 1),
                          'year_end': date(2026, 4, 30), 'next_year_start': date(2026, 5, 1),
                          'days': 5.0, 'decision': 'carry', 'state': 'decided',
                          'decided_on': fields.Datetime.now()})
        # Carol's last year left three days nobody has decided on yet.
        Carryover.create({'employee_id': self.carol.id, 'year_start': date(2025, 1, 1),
                          'year_end': date(2025, 12, 31), 'next_year_start': date(2026, 1, 1),
                          'days': 3.0})

        sheet = self._wizard('retail.report.leave.balance', self.hr)._sheet_values()

        alice, bob, carol = (self._row(sheet, e) for e in (self.alice, self.bob, self.carol))
        self.assertEqual(alice['year'], "2026-03-01 - 2026-12-31")
        self.assertEqual(alice['due'], 21.0)
        self.assertEqual(alice['taken'], taken.number_of_days)
        self.assertEqual(alice['left'], self.alice._retail_annual_balance_on(on))
        self.assertEqual((bob['carried'], bob['left']), (5.0, 26.0))
        self.assertEqual((carol['pending'], carol['carried']), (3.0, 0.0),
                         "undecided days are in no balance yet")
        self.assertEqual(alice['holiday'], self.alice._retail_holiday_available(2026))
        branch = next(g for g in sheet['groups'] if g['name'] == self.branch.name)
        self.assertEqual(branch['subtotal']['carried'], 5.0, "a section is not a branch")
        self.assertIn(('Balance on', '2026-08-31'), sheet['filters'])

    def test_somebody_with_no_hire_date_has_no_balance_and_is_counted(self):
        self.carol.sudo().hire_date = False
        sheet = self._wizard('retail.report.leave.balance', self.hr)._sheet_values()
        carol = self._row(sheet, self.carol)
        self.assertIsNone(carol['left'])
        self.assertEqual(carol['year'], "No hire date on file")
        unknown = [row for g in sheet['groups'] for row in g['rows'] if row['due'] is None]
        self.assertIn(carol, unknown)
        self.assertIn(len(unknown), [card['value'] for card in sheet['cards']
                                     if card['label'] == "No hire date on file"])

    def test_the_holiday_column_is_printed_only_when_asked(self):
        sheet = self._wizard('retail.report.leave.balance', self.hr,
                             show_holiday=False)._sheet_values()
        self.assertNotIn('holiday', self._keys(sheet))
        self.assertNotIn('holiday', self._row(sheet, self.alice))

    def test_the_balance_is_a_persons_file(self):
        """HR, the General Manager, senior management and operations; nobody else opens it."""
        for user in (self.gm, self.viewer, self.ops):
            sheet = self._wizard('retail.report.leave.balance', user)._sheet_values()
            self.assertTrue({self.alice.name, self.carol.name} <= self._names(sheet), user.name)
        for user in (self.leader, self.finance):
            with self.assertRaises(AccessError, msg=user.name):
                self._wizard('retail.report.leave.balance', user)

    # ------------------------------------------------------------------ sick leave

    def _band(self, sheet, label):
        return next(column['key'] for column in sheet['columns'] if column['label'] == label)

    def test_sick_days_fall_in_the_bands_the_payslip_deducts(self):
        self._leave(self.alice, 'ar_leave.leave_type_sick', date(2026, 8, 3), date(2026, 8, 5))
        # Bob's leave year starts on 1 May: 90 days of sick leave to 29 July use the first tier.
        self._leave(self.bob, 'ar_leave.leave_type_sick', date(2026, 5, 1), date(2026, 7, 29))
        self._leave(self.bob, 'ar_leave.leave_type_sick', date(2026, 8, 3), date(2026, 8, 4))
        self._leave(self.carol, 'ar_leave.leave_type_annual', date(2026, 8, 12),
                    date(2026, 8, 12))

        sheet = self._wizard('retail.report.sick.leave', self.hr)._sheet_values()

        at_75, at_85 = self._band(sheet, "At 75%"), self._band(sheet, "At 85%")
        unpaid = self._band(sheet, "Unpaid")
        self.assertEqual(self._names(sheet), {self.alice.name, self.bob.name},
                         "sick leave in the period only")
        alice, bob = self._row(sheet, self.alice), self._row(sheet, self.bob)
        self.assertEqual((alice['days'], alice['in_year'], alice[at_75], alice[at_85]),
                         (3.0, 3, 3.0, 0.0))
        self.assertEqual((bob['days'], bob['in_year'], bob[at_75], bob[at_85], bob[unpaid]),
                         (2.0, 92, 0.0, 2.0, 0.0))
        self.assertEqual(sheet['totals']['days'], 5.0)
        payslip = self.env['hr.payslip'].new({'employee_id': self.bob.id})
        self.assertEqual(payslip._retail_sick_share_unpaid(date(2026, 8, 3)), 0.15)
        self.assertNotIn("Full Pay (No Hire Date)", [c['label'] for c in sheet['columns']])

    def test_sick_leave_with_no_hire_date_is_paid_in_full(self):
        self.carol.sudo().hire_date = False
        self._leave(self.carol, 'ar_leave.leave_type_sick', date(2026, 8, 10), date(2026, 8, 10))
        sheet = self._wizard('retail.report.sick.leave', self.hr)._sheet_values()
        carol = self._row(sheet, self.carol)
        self.assertEqual(carol[self._band(sheet, "Full Pay (No Hire Date)")], 1.0)
        self.assertIsNone(carol['in_year'])

    def test_sick_leave_stays_with_the_branch_it_was_taken_in(self):
        """Review, by today's branch a person moved since fell out of his old
        branch's sheet and onto the new one's."""
        self._leave(self.alice, 'ar_leave.leave_type_sick', date(2026, 8, 3), date(2026, 8, 5))
        self._move(self.alice, self.other, date(2026, 9, 1))

        old = self._wizard('retail.report.sick.leave', self.hr,
                           department_ids=[(6, 0, self.branch.ids)])._sheet_values()
        new = self._wizard('retail.report.sick.leave', self.hr,
                           department_ids=[(6, 0, self.other.ids)])._sheet_values()

        self.assertEqual(self._by_branch(old), [(self.branch.name, [self.alice.name])])
        self.assertNotIn(self.alice.name, self._names(new))

    def test_sick_leave_is_never_a_branchs(self):
        self._leave(self.alice, 'ar_leave.leave_type_sick', date(2026, 8, 3), date(2026, 8, 5))
        for user in (self.finance, self.gm, self.viewer, self.ops):
            sheet = self._wizard('retail.report.sick.leave', user)._sheet_values()
            self.assertIn(self.alice.name, self._names(sheet), user.name)
        with self.assertRaises(AccessError):
            self._wizard('retail.report.sick.leave', self.leader)

    # ------------------------------------------------------------------ holiday cash-out

    def _commit_tracking(self):
        # Who decided is read from the tracked state, which Odoo writes when each step's
        # transaction commits: one step per request in real use, so one here too.
        self.env.flush_all()
        self.env.cr.precommit.run()

    def _paid_request(self, earlier_days=0.0):
        # The day as Finance prints it: the sheet counts a request's day in the printer's time zone
        # (Cairo when none is set), and from 9 p.m. UTC that is already tomorrow.
        today = fields.Date.context_today(self.env['hr.employee'].with_context(tz=self.finance.tz or 'Africa/Cairo'))
        person = self._employee(self.branch, hire_date=date(2020, 1, 1),
                                retail_insurance_status='uninsured',
                                private_phone='01012345678')
        structure = self.env.ref('ar_payroll.structure_retail')
        person.sudo().write({'wage': 9000.0, 'contract_date_start': date(2020, 1, 1),
                             'struct_id': structure.id})
        Request = self.env['retail.holiday.cash.request']
        paid = Request.with_user(self.hr).create(
            {'employee_id': person.id, 'year': today.year, 'days': 2.0, 'reason': "Asked"})
        refused = Request.with_user(self.hr).create(
            {'employee_id': self.carol.id, 'year': today.year, 'days': 1.0, 'reason': "Asked"})
        if earlier_days:
            paid |= Request.with_user(self.hr).create(
                {'employee_id': person.id, 'year': today.year, 'days': earlier_days,
                 'reason': "Asked"})
        (paid | refused).with_user(self.hr).action_submit()
        self._commit_tracking()
        paid.with_user(self.gm).action_approve()
        refused.with_user(self.gm)._retail_gm_refuse("Take the day off instead")
        self._commit_tracking()
        slip = self.env['hr.payslip'].create({
            'employee_id': person.id, 'date_from': date(2026, 7, 21),
            'date_to': date(2026, 8, 20), 'contract_id': person.sudo().version_id.id,
            'struct_id': structure.id})
        slip.compute_sheet()
        slip.action_payslip_done()
        self._commit_tracking()
        return person, paid, slip, today

    def test_holiday_cash_prints_the_payslips_amount_and_who_decided(self):
        with patch.object(type(self.env['hr.employee']), '_retail_holiday_earned',
                          lambda employee, year: 3.0):
            person, paid, slip, today = self._paid_request()
        self.assertEqual(paid.state, 'paid')

        # A day either side: the period is read in the printer's time zone and `today` is the
        # test's, which differ around midnight (the test failed after 21:00 UTC).
        around = {'date_from': today - timedelta(days=1), 'date_to': today + timedelta(days=1)}
        sheet = self._wizard('retail.report.holiday.cash', self.finance,
                             **around)._sheet_values()

        self.assertEqual(self._names(sheet), {person.name}, "approved and paid only")
        row = self._row(sheet, person)
        line = sum(slip.line_ids.filtered(lambda l: l.code == 'HOLIDAY_CASH').mapped('total'))
        self.assertAlmostEqual(line, 600.0, places=2)
        self.assertEqual((row['days'], row['amount']), (2.0, line))
        self.assertEqual(row['sent_by'], self.hr.name)
        self.assertEqual(row['decided_by'], self.gm.name)
        self.assertEqual(sheet['totals']['amount'], line)

        every = self._wizard('retail.report.holiday.cash', self.hr, status='all',
                             **around)._sheet_values()
        carol = self._row(every, self.carol)
        self.assertIsNone(carol['amount'])
        self.assertIn("Take the day off instead", carol['state'])
        self.assertEqual(carol['decided_by'], self.gm.name)

    def test_holiday_cash_card_pays_only_the_requests_on_the_sheet(self):
        # Two requests paid on one payslip, one raised in an earlier month: the card summed both.
        with patch.object(type(self.env['hr.employee']), '_retail_holiday_earned',
                          lambda employee, year: 3.0):
            person, paid, slip, today = self._paid_request(earlier_days=1.0)
        self.assertEqual(set(paid.mapped('state')), {'paid'})
        earlier = paid.filtered(lambda r: r.days == 1.0)
        self.env.cr.execute("UPDATE retail_holiday_cash_request SET create_date = %s "
                            "WHERE id = %s", (today - timedelta(days=60), earlier.id))
        earlier.invalidate_recordset(['create_date'])

        around = {'date_from': today - timedelta(days=1), 'date_to': today + timedelta(days=1)}
        sheet = self._wizard('retail.report.holiday.cash', self.finance,
                             **around)._sheet_values()

        line = sum(slip.line_ids.filtered(lambda l: l.code == 'HOLIDAY_CASH').mapped('total'))
        self.assertEqual(self._row(sheet, person)['days'], 2.0)
        self.assertAlmostEqual(sheet['totals']['amount'], round(line * 2 / 3, 2))
        card = next(c for c in sheet['cards'] if c['label'] == "Amount paid")
        self.assertAlmostEqual(card['value'], sheet['totals']['amount'])

    def test_holiday_cash_is_money_its_source_lets_read(self):
        """Senior management has no access line on the requests, so not on their report either;
        operations has the report as one of the roles given every report."""
        for user in (self.gm, self.ops):
            self.assertTrue(self._wizard('retail.report.holiday.cash', user)._sheet_values())
        for user in (self.leader, self.viewer):
            with self.assertRaises(AccessError, msg=user.name):
                self._wizard('retail.report.holiday.cash', user)

    # ------------------------------------------------------------------ all three

    def test_each_prints_on_the_shared_layout_and_as_excel(self):
        self._leave(self.alice, 'ar_leave.leave_type_sick', date(2026, 8, 3), date(2026, 8, 5))
        for model in LEAVE_REPORTS:
            wizard = self._wizard(model, self.hr)
            html = self._html(wizard)
            self.assertIn('rc-titlebar', html, model)
            self.assertIn('Printed by', html, model)
            self.assertEqual(wizard.action_print()['report_type'], 'qweb-pdf', model)
            self.assertEqual(wizard.action_preview()['report_type'], 'qweb-html', model)
            # Under tests Odoo hands back the HTML the PDF is made from (no wkhtmltopdf run).
            content, _kind = self.env['ir.actions.report'].with_user(self.hr)._render_qweb_pdf(
                wizard._report_xmlid, wizard.ids)
            self.assertTrue(content, model)
            self._xlsx_url(wizard)

    def test_a_plain_user_opens_none_and_the_menus_follow_the_access(self):
        plain = self._user_in('base.group_user', 'report.plain.leave')
        for model in LEAVE_REPORTS:
            with self.assertRaises(AccessError, msg=model):
                self._wizard(model, plain)
        menus = {'menu_report_leave_balance', 'menu_report_sick_leave', 'menu_report_holiday_cash'}
        expected = {
            self.hr: menus, self.gm: menus,
            self.viewer: {'menu_report_leave_balance', 'menu_report_sick_leave'},
            self.finance: {'menu_report_sick_leave', 'menu_report_holiday_cash'},
            self.ops: menus, self.leader: set(), plain: set(),
        }
        ids = {name: self.env.ref('retail_reports.%s' % name).id for name in menus}
        for user, names in expected.items():
            visible = self.env['ir.ui.menu'].with_user(user)._visible_menu_ids()
            self.assertEqual({name for name, menu in ids.items() if menu in visible}, names,
                             user.name)
            for name in names:
                model = self.env.ref('retail_reports.%s' % name).action.res_model
                self.assertTrue(self._wizard(model, user)._sheet_values()['title'], name)

    def test_the_administrator_opens_all_three(self):
        admin = self.env.ref('base.user_admin')
        for model in LEAVE_REPORTS:
            self.assertTrue(self._wizard(model, admin)._sheet_values()['title'], model)

    def test_a_wizard_is_read_only_by_the_person_who_made_it(self):
        for model in LEAVE_REPORTS:
            wizard = self._wizard(model, self.hr)
            with self.assertRaises(AccessError, msg=model):
                wizard.with_user(self.gm).read(['date_from'])
