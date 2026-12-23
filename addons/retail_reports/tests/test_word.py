"""every report in Word too, on the same template -- the letterhead, the title,
the cards, the table by branch with its totals, the notes and the signatures -- and the letters."""
import base64
from datetime import date

from odoo.tests import TransactionCase, new_test_user, tagged

from odoo.addons.ar_payroll.tests.test_payroll_end_to_end import MONTH_FROM, MONTH_TO, PayrollCase

from ..models.retail_report_docx import DOCX, check_docx, sheet_to_docx

LABELS = {'company': "Retail Chain", 'printed_on': "Printed 14/10/2026", 'printed_date': "14/10/2026",
          'page': "Page", 'footer': "Retail Chain - Confidential", 'branch_total': "Branch total",
          'total': "Total", 'signature': "Signature and date"}


def _sheet(columns=3):
    keys = [('name', "Employee", 'text'), ('days', "Days", 'number'), ('pay', "Pay", 'money')]
    keys += [('extra%s' % n, "Extra %s" % n, 'number') for n in range(columns - 3)]
    row = {'name': "أحمد\x07 علي", 'days': 2.5, 'pay': 1500.0}
    return {
        'title': "تقرير تجربة", 'department_line': "الموارد البشرية",
        'filters': [("الفترة", "2026-09-01 - 2026-09-30")],
        'cards': [{'label': "الموظفين", 'value': 1}, {'label': "المبلغ", 'value': 1500.0,
                                                      'kind': 'money', 'tone': 'bad'}],
        'caption': None, 'columns': [{'key': k, 'label': label, 'kind': kind}
                                     for k, label, kind in keys],
        'groups': [{'name': "المعادي", 'rows': [row], 'subtotal': {'days': 2.5, 'pay': 1500.0}}],
        'totals': {'days': 2.5, 'pay': 1500.0}, 'empty': "لا شيء",
        'notes': ["الأيام المعتمدة فقط."], 'signatures': ["أعدّه", "مدير الموارد البشرية"],
        'printed_on': date(2026, 10, 14), 'prepared_by': "HR",
    }


@tagged('post_install', '-at_install')
class TestWordSheet(TransactionCase):

    def test_the_sheet_is_laid_out_as_the_pdf_lays_it_out(self):
        document = check_docx(sheet_to_docx(_sheet(), LABELS, rtl=True))
        for expected in ("تقرير تجربة", "المعادي", "Branch total المعادي", "Total", "1,500.00",
                         "2.5", "الأيام المعتمدة فقط.", "مدير الموارد البشرية", "الموظفين"):
            self.assertIn(expected, document)
        self.assertIn('<w:bidiVisual/>', document, "the table runs right to left in Arabic")
        self.assertIn('<w:rtl/>', document)
        self.assertIn('<w:tblHeader/>', document, "the column heads repeat on every page")
        self.assertNotIn('\x07', document, "a control character would make Word refuse the file")
        self.assertNotIn('orient="landscape"', document)

    def test_a_wide_sheet_turns_the_page(self):
        document = check_docx(sheet_to_docx(_sheet(columns=10), LABELS))
        self.assertIn('orient="landscape"', document)
        self.assertNotIn('<w:bidiVisual/>', document)

    def test_an_empty_sheet_says_why(self):
        sheet = dict(_sheet(), groups=[], totals=None)
        self.assertIn("لا شيء", check_docx(sheet_to_docx(sheet, LABELS, rtl=True)))

    def test_any_list_prints_in_word(self):
        user = new_test_user(self.env, login='rc_word_list_hr',
                             groups='base.group_user,hr.group_hr_user,'
                                    'hr_recruitment.group_hr_recruitment_user')
        applicants = self.env['hr.applicant'].create([{'partner_name': "Word List One"}])
        wizard = self.env['retail.report.records'].with_user(user).with_context(
            active_model='hr.applicant', active_ids=applicants.ids).create({'output_format': 'docx'})
        self.assertIn("Word List One", _download(self.env, wizard.action_print()))


def _download(env, action):
    """The text of the Word file an action hands to the browser."""
    attachment = env['ir.attachment'].browse(int(action['url'].split('/')[3].split('?')[0]))
    assert attachment.mimetype == DOCX, attachment.mimetype
    assert attachment.name.endswith('.docx'), attachment.name
    return check_docx(base64.b64decode(attachment.datas))


@tagged('post_install', '-at_install')
class TestWordReports(PayrollCase):

    def setUp(self):
        super().setUp()
        self.hr = new_test_user(self.env, login='rc_word_hr',
                                groups='base.group_user,hr.group_hr_user')
        self.period = {'date_from': MONTH_FROM, 'date_to': MONTH_TO,
                       'department_ids': [(6, 0, self.branch.ids)]}

    def _confirmed(self, wage):
        payslip = self._payslip(self._employee(wage=wage))
        payslip.compute_sheet()
        payslip.action_payslip_done()
        return payslip

    def test_every_report_prints_in_word_and_word_has_no_preview(self):
        wizard = self.env['retail.report.leave'].with_user(self.hr).create(
            dict(self.period, output_format='docx'))
        for action in (wizard.action_print(), wizard.action_preview()):
            self.assertEqual(action['type'], 'ir.actions.act_url')
            document = _download(self.env, action)
            self.assertIn(wizard._sheet_values()['title'], document)

    def test_the_bank_letter_in_word_and_its_list_in_excel(self):
        payslip = self._confirmed(6000.0)
        payslip.employee_id.version_id.sudo().write({
            'retail_payment_method': 'bank_transfer',
            'retail_bank_account_number': "EG3800190005"})
        letter = self.env['retail.report.bank.letter'].with_user(self.hr).create(
            dict(self.period, bank_name="بنك مصر", company_account="1234567890",
                 output_format='docx'))

        document = _download(self.env, letter.action_print())
        for expected in ("خطاب تحويل الرواتب", "بنك مصر", "1234567890", "EG3800190005",
                         payslip.employee_id.name, "المدير المالي"):
            self.assertIn(expected, document)
        self.assertNotIn("{", document.split('<w:body>')[1].split('<w:sectPr')[0].replace(
            '{:', ''), "the placeholders are filled in")

        letter.output_format = 'xlsx'
        action = letter.action_print()
        attachment = self.env['ir.attachment'].browse(int(action['url'].split('/')[3].split('?')[0]))
        self.assertTrue(attachment.name.endswith('.xlsx'))

    def test_an_hr_letter_in_word_says_what_the_pdf_says(self):
        employee = self._employee(wage=6000.0, transport=400.0, start=date(2024, 3, 1))
        letter = self.env['retail.hr.letter'].with_user(self.hr).create(
            {'employee_id': employee.id, 'kind': 'salary', 'addressed_to': "بنك مصر"})

        document = _download(self.env, letter.action_print_word())
        for expected in ("شهادة راتب", employee.name, employee.identification_id, "بنك مصر",
                         letter.number, "ختم الشركة"):
            self.assertIn(expected, document)
