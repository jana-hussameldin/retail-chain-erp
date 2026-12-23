"""any list without a report of its own prints on the letterhead, with the
columns the person printing sees, the rows they may read, PDF or Excel."""
from odoo.exceptions import AccessError
from odoo.tests import TransactionCase, new_test_user, tagged


@tagged('post_install', '-at_install')
class TestPrintRecords(TransactionCase):

    def setUp(self):
        super().setUp()
        self.hr = new_test_user(self.env, login='rc_print_list_hr',
                                groups='base.group_user,hr.group_hr_user,'
                                       'hr_recruitment.group_hr_recruitment_user')
        Applicant = self.env['hr.applicant']
        self.applicants = Applicant.create([{'partner_name': "Print List One"},
                                            {'partner_name': "Print List Two"}])

    def _wizard(self, user, records):
        return self.env['retail.report.records'].with_user(user).with_context(
            active_model=records._name, active_ids=records.ids).create({})

    def test_the_rows_chosen_print_with_the_lists_columns(self):
        wizard = self._wizard(self.hr, self.applicants)
        self.assertEqual(wizard.row_count, 2)
        sheet = wizard._sheet_values()
        self.assertTrue(sheet['columns'])
        rows = [row for group in sheet['groups'] for row in group['rows']]
        self.assertEqual(len(rows), 2)
        html = self.env['ir.actions.report'].with_user(self.hr)._render_qweb_html(
            'retail_reports.report_records', wizard.ids)[0].decode()
        self.assertIn('rc-titlebar', html)

    def test_it_prints_as_excel_too(self):
        wizard = self._wizard(self.hr, self.applicants)
        wizard.output_format = 'xlsx'
        action = wizard.action_print()
        self.assertEqual(action['type'], 'ir.actions.act_url')

    def test_somebody_who_may_not_read_the_rows_prints_nothing_of_them(self):
        plain = new_test_user(self.env, login='rc_print_list_plain', groups='base.group_user')
        wizard = self._wizard(plain, self.applicants)
        with self.assertRaises(AccessError):
            wizard._sheet_values()

    def test_every_screen_without_a_report_offers_it(self):
        bound = self.env['ir.actions.act_window'].search([
            ('res_model', '=', 'retail.report.records'), ('binding_model_id', '!=', False)])
        models = set(bound.binding_model_id.mapped('model'))
        for model in ('retail.attendance.permission', 'retail.employee.transfer',
                      'retail.absence.streak', 'retail.wage.change',
                      'retail.final.settlement', 'retail.shift.roster', 'hr.applicant'):
            self.assertIn(model, models)
