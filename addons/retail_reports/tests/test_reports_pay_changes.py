"""What changed somebody's pay by hand: the deductions HR waived and the wages HR changed. Both
are pay (house rule 10), so neither opens for a branch role, and each opens for exactly the
roles that read its own records."""
import base64
import io
import zipfile
from datetime import date, timedelta

from odoo import fields
from odoo.exceptions import AccessError
from odoo.tests import TransactionCase, tagged

from .test_reports import ReportFixtures


@tagged('post_install', '-at_install')
class TestPayChangesReports(ReportFixtures, TransactionCase):

    def setUp(self):
        super().setUp()
        self._build()
        self.finance = self._user_in('ar_hr.group_finance_manager', 'report.finance')
        self.operations = self._user_in('ar_hr.group_operations_manager', 'report.ops')
        self.accountant = self._user_in('ar_payroll.group_branch_accountant', 'report.acct')

    # ------------------------------------------------------------------ helpers

    def _day(self, employee, day, state, deduction_days, **values):
        return self.env['retail.attendance.day'].sudo().create({
            'employee_id': employee.id, 'date': date(2026, 8, day), 'state': state,
            'deduction_days': deduction_days, **values})

    def _waive(self, day, reason="The terminal was down."):
        return self.env['retail.deduction.waiver'].create(
            {'day_id': day.id, 'reason': reason})

    def _change(self, employee, old, new, state='approved'):
        change = self.env['retail.wage.change'].sudo().create({
            'version_id': employee.sudo().version_id.id, 'old_wage': old, 'new_wage': new})
        change.write({'gm_state': state, 'gm_approver': 'gm',
                      'gm_requested_by_id': self.hr.id})
        return change

    def _today(self, model, user, **values):
        """Wage changes are dated by when HR made them, which is now."""
        today = fields.Date.context_today(self.env['res.users'].with_user(user))
        return self._wizard(model, user, date_from=today - timedelta(days=1),
                            date_to=today + timedelta(days=1), **values)

    def _rows(self, sheet):
        return [row for group in sheet['groups'] for row in group['rows']]

    @staticmethod
    def _xlsx_text(action, env):
        attachment = env['ir.attachment'].browse(int(action['url'].split('/')[3].split('?')[0]))
        book = zipfile.ZipFile(io.BytesIO(base64.b64decode(attachment.datas)))
        return book.read('xl/sharedStrings.xml').decode()

    # ------------------------------------------------------------------ deductions waived

    def test_waivers_are_listed_per_branch_with_the_days_in_effect(self):
        late = self._waive(self._day(self.alice, 10, 'deduction', 0.5, deduction_step='half'))
        self._waive(self._day(self.carol, 12, 'absent', 1.5))
        refused = self._waive(self._day(self.bob, 14, 'deduction', 0.25, missing_punch=True))
        refused.sudo().with_context(retail_waiver_decision=True).write(
            {'state': 'refused', 'decided_by_id': self.gm.id})

        sheet = self._wizard('retail.report.waiver', self.hr)._sheet_values()

        by_branch = {group['name']: group for group in sheet['groups']}
        self.assertEqual(set(by_branch), {self.branch.name, self.other.name},
                         "a section is not a branch")
        self.assertNotIn(self.bob.name, self._names(sheet), "a refused waiver is not in effect")
        self.assertEqual(sheet['totals']['days'], 2.0)
        alice = next(row for row in self._rows(sheet) if row['name'] == self.alice.name)
        self.assertEqual(alice['days'], 0.5)
        self.assertIn("Lateness or early leaving", alice['waived'])
        self.assertEqual(alice['reason'], late.reason)
        self.assertEqual(alice['waived_by'], self.env.user.name)
        carol = next(row for row in self._rows(sheet) if row['name'] == self.carol.name)
        self.assertEqual(carol['waived'], "Absence")
        cards = {card['label']: card['value'] for card in sheet['cards']}
        self.assertEqual(cards['Waivers'], 2)
        self.assertEqual(cards['Days of pay waived'], '2')

        everything = self._wizard('retail.report.waiver', self.hr,
                                  status='all')._sheet_values()
        bob = next(row for row in self._rows(everything) if row['name'] == self.bob.name)
        self.assertEqual((bob['waived'], bob['decided_by']), ("Forgotten punch", self.gm.name))
        cards = {card['label']: card['value'] for card in everything['cards']}
        self.assertEqual((cards['Waivers'], cards['Days of pay waived'],
                          cards['Refused by the GM']), (3, '2', 1))

    def test_waivers_open_for_the_waivers_own_readers_only(self):
        self._waive(self._day(self.alice, 10, 'deduction', 0.5))
        for user in (self.hr, self.finance, self.gm, self.viewer, self.operations):
            sheet = self._wizard('retail.report.waiver', user)._sheet_values()
            self.assertIn(self.alice.name, self._names(sheet), user.login)
        for user in (self.leader, self.accountant):
            self.assertFalse(
                self.env['retail.report.waiver'].with_user(user).has_access('create'),
                user.login)
            with self.assertRaises(AccessError, msg=user.login):
                self._wizard('retail.report.waiver', user)

    def test_waivers_print_as_pdf_and_as_excel(self):
        self._waive(self._day(self.alice, 10, 'deduction', 0.5))
        wizard = self._wizard('retail.report.waiver', self.finance)
        report = self.env.ref(wizard._report_xmlid)
        pdf, _kind = self.env['ir.actions.report'].with_user(self.finance)._render_qweb_pdf(
            report.report_name, wizard.ids)
        self.assertTrue(pdf)
        html = self._html(wizard)
        self.assertIn(self.alice.name, html)
        self.assertIn('rc-titlebar', html)

        wizard.output_format = 'xlsx'
        action = wizard.action_print()
        self.assertEqual(action['type'], 'ir.actions.act_url')
        self.assertIn('download=true', action['url'])
        self.assertIn(self.alice.name, self._xlsx_text(action, self.env))

    # ------------------------------------------------------------------ wage changes

    def test_wage_changes_give_the_difference_and_the_approved_increase(self):
        job = self.env['hr.job'].create({'name': "Report Cashier"})
        self.alice.job_id = job
        self._change(self.alice, 5000.0, 5500.0)
        self._change(self.carol, 6000.0, 5700.0)
        self._change(self.bob, 4000.0, 9000.0, state='pending')

        sheet = self._today('retail.report.wage.change', self.hr)._sheet_values()

        self.assertEqual(self._names(sheet), {self.alice.name, self.carol.name},
                         "approved changes only, unless asked")
        alice = next(row for row in self._rows(sheet) if row['name'] == self.alice.name)
        self.assertEqual((alice['old'], alice['new'], alice['difference'], alice['percent']),
                         (5000.0, 5500.0, 500.0, 10.0))
        self.assertEqual(alice['job'], job.name)
        self.assertEqual(alice['asked_by'], self.hr.name)
        carol = next(row for row in self._rows(sheet) if row['name'] == self.carol.name)
        self.assertEqual(carol['percent'], -5.0)
        self.assertEqual(sheet['totals']['difference'], 200.0)
        branch_group = next(g for g in sheet['groups'] if g['name'] == self.branch.name)
        self.assertEqual(branch_group['subtotal']['difference'], 500.0)
        cards = {card['label']: card['value'] for card in sheet['cards']}
        self.assertEqual((cards['Changes'], cards['Monthly increase approved']), (2, 200.0))

        everything = self._today('retail.report.wage.change', self.hr,
                                 status='all')._sheet_values()
        cards = {card['label']: card['value'] for card in everything['cards']}
        self.assertEqual((cards['Changes'], cards['Monthly increase approved'],
                          cards['Waiting for approval']), (3, 200.0, 1))

        august = self._wizard('retail.report.wage.change', self.hr,
                              status='all')._sheet_values()
        self.assertFalse(self._rows(august), "dated by when HR made the change")

    def test_wage_changes_open_for_the_changes_own_readers_only(self):
        self._change(self.alice, 5000.0, 5500.0)
        for user in (self.hr, self.gm, self.viewer, self.operations):
            sheet = self._today('retail.report.wage.change', user)._sheet_values()
            self.assertIn(self.alice.name, self._names(sheet), user.login)
        for user in (self.leader, self.accountant, self.finance):
            self.assertFalse(
                self.env['retail.report.wage.change'].with_user(user).has_access('create'),
                user.login)
            with self.assertRaises(AccessError, msg=user.login):
                self._today('retail.report.wage.change', user)

    def test_wage_changes_print_as_pdf_and_as_excel(self):
        self._change(self.alice, 5000.0, 5500.0)
        wizard = self._today('retail.report.wage.change', self.gm)
        report = self.env.ref(wizard._report_xmlid)
        pdf, _kind = self.env['ir.actions.report'].with_user(self.gm)._render_qweb_pdf(
            report.report_name, wizard.ids)
        self.assertTrue(pdf)
        html = self._html(wizard)
        self.assertIn(self.alice.name, html)

        wizard.output_format = 'xlsx'
        action = wizard.action_print()
        self.assertEqual(action['type'], 'ir.actions.act_url')
        self.assertIn(self.alice.name, self._xlsx_text(action, self.env))

    # ------------------------------------------------------------------ menus

    def test_each_menu_carries_its_reports_access_groups(self):
        for menu, model in (('menu_report_waiver', 'retail.report.waiver'),
                            ('menu_report_wage_change', 'retail.report.wage.change')):
            access = self.env['ir.model.access'].search(
                [('model_id.model', '=', model)]).group_id
            self.assertEqual(self.env.ref('retail_reports.' + menu).group_ids, access, menu)
