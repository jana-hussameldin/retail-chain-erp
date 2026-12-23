"""The letter to the bank for the month's salaries, on the letterhead.

HR writes the body -- the default asks the bank to debit the company's account and pay each
employee's net into their own -- and chooses what the amount covers: the net salaries, and on top
of them, as HR decides, the income tax, the employee's insurance share and the employer's. Each
amount is the confirmed payslips' own, the total is written out in words, and the list of names,
national IDs and accounts can go with it.

In the body, {الفترة} becomes the period, {الإجمالي} the total and {رقم الحساب} the company's
account, so the same wording serves every month.

HR, Finance, the General Manager and senior management only: it is everybody's pay.
"""
from markupsafe import Markup, escape

from odoo import _, api, fields, models
from odoo.exceptions import UserError

from ..models.retail_report_docx import (
    TOTAL_FILL, date_formatter, docx_download, docx_labels, letter_to_docx, money_formatter)
from ..models.retail_report_xlsx import xlsx_download

PARAM = 'retail_reports.bank_letter.'
REMEMBERED = ('bank_name', 'bank_branch', 'company_account', 'addressed_to')
# Who keeps the bank and the account for the next letter; anybody else prints without saving.
REMEMBER_GROUPS = ('hr.group_hr_user', 'ar_hr.group_finance_manager')
DEFAULT_BODY = (
    "<p>تحية طيبة وبعد،</p>"
    "<p>نرجو من سيادتكم التكرم بخصم مبلغ وقدره {الإجمالي} من حساب الشركة رقم {رقم الحساب} "
    'لديكم، وتحويل صافي رواتب العاملين عن الفترة {الفترة} إلى حساباتهم طبقًا للكشف المرفق، '
    "وسداد باقي المبالغ الموضحة أدناه إلى الجهات المختصة.</p>"
    "<p>وتفضلوا بقبول فائق الاحترام،</p>")


class RetailReportBankLetter(models.TransientModel):
    _name = 'retail.report.bank.letter'
    _inherit = 'retail.report.wizard'
    _description = "Bank Letter"
    _report_xmlid = 'retail_reports.action_report_bank_letter'
    _report_title = "Bank Letter"
    _source_model = 'hr.payslip'

    bank_name = fields.Char(string="Bank", required=True)
    bank_branch = fields.Char(string="Bank Branch")
    company_account = fields.Char(string="Company Account Number")
    addressed_to = fields.Char(string="Addressed To", default="السيد الأستاذ / مدير البنك")
    body = fields.Html(string="Letter", default=DEFAULT_BODY, sanitize=True,
                       help="{الفترة}, {الإجمالي} and {رقم الحساب} are filled in when printed.")
    add_net = fields.Boolean(string="Net Salaries", default=True)
    add_tax = fields.Boolean(string="Income Tax")
    add_insurance_employee = fields.Boolean(string="Insurance, Employee's Share")
    add_insurance_employer = fields.Boolean(string="Insurance, Employer's Share")
    attach_list = fields.Boolean(string="Attach the list of employees and accounts", default=True)
    only_transfer = fields.Boolean(
        string="Only those paid by bank transfer", default=True,
        help="The salaries the bank pays are those of employees whose payment method is Bank "
             "Transfer; those paid in cash stay out of the net and the list. Tax and insurance "
             "are everybody's.")

    @api.model
    def default_get(self, fields_list):
        values = super().default_get(fields_list)
        # The bank and the account are the same every month: the last letter's, kept.
        params = self.env['ir.config_parameter'].sudo()
        for name in REMEMBERED:
            remembered = params.get_param(PARAM + name)
            if remembered:
                values[name] = remembered
        return values

    def _payslips(self):
        payslips = self._reader('hr.payslip').search(
            [('date_to', '>=', self.date_from), ('date_to', '<=', self.date_to),
             ('state', '=', 'done'), ('credit_note', '!=', True)]
            + self._employee_domain(branches=False), order='id')
        # The branch the list prints each person under.
        return self._in_chosen_branches_on(payslips, lambda payslip: payslip.date_to)

    def _letter(self):
        """Everything the letter prints."""
        self.ensure_one()
        self._check_source()
        payslips = self._payslips().sudo()
        if not payslips:
            raise UserError(_("There is no confirmed payslip in this period for the branches "
                              "chosen: the letter is written from confirmed payslips only."))
        # The bank pays what the payroll sheet pays: not a month the End-of-Service Settlement
        # pays, nor a salary on hold. Tax and insurance are owed on them all the same.
        paid = (payslips - payslips._retail_paid_by_settlement()).filtered(
            lambda payslip: not payslip.retail_payment_hold)
        if self.only_transfer:
            paid = paid.filtered(self._paid_by_bank)
        lines = []
        if self.add_net:
            # What each payslip pays: its net, and a correction of it paid with it.
            lines.append((_("Net salaries of the employees"),
                          sum(p._retail_payable_amount() for p in paid)))
        if self.add_tax:
            lines.append((_("Salaries income tax"),
                          sum(p.retail_income_tax or 0.0 for p in payslips)))
        if self.add_insurance_employee:
            lines.append((_("Social insurance, employees' share"),
                          sum(p.retail_insurance_employee or 0.0 for p in payslips)))
        if self.add_insurance_employer:
            lines.append((_("Social insurance, employer's share"),
                          sum(p.retail_insurance_employer or 0.0 for p in payslips)))
        if not lines:
            raise UserError(_("Choose at least one amount for the letter to cover."))
        lines = [(label, round(amount, 2)) for label, amount in lines]
        total = round(sum(amount for _label, amount in lines), 2)
        currency = self.env.company.currency_id
        arabic = self.env['res.lang']._lang_get('ar_001')
        words = (currency.with_context(lang='ar_001') if arabic else currency).amount_to_text(total)
        period = "%s - %s" % (fields.Date.to_string(self.date_from),
                              fields.Date.to_string(self.date_to))
        # The body is sanitized HTML; what goes into it is text, escaped on the way in.
        body = Markup(self.body or '')
        for placeholder, value in (('{الفترة}', period),
                                   ('{الإجمالي}', "%s (%s)" % (currency.format(total), words)),
                                   ('{رقم الحساب}', self.company_account or '')):
            body = body.replace(placeholder, escape(value))
        # The payslips are read in sudo; the national ID and the account still go only to whoever
        # may read them on the file (operations reads pay, not identity documents or bank).
        Employee, Version = self.env['hr.employee'], self.env['hr.version']
        shows_id = Employee._has_field_access(Employee._fields['identification_id'], 'read')
        shows_account = Version._has_field_access(
            Version._fields['retail_bank_account_number'], 'read')
        people = []
        if self.attach_list:
            for payslip in paid.sorted(lambda p: p.employee_id.name or ''):
                employee = payslip.employee_id
                people.append({
                    'name': employee.name,
                    'national_id': (employee.identification_id or '') if shows_id else '',
                    'account': (self._version(payslip).retail_bank_account_number or '')
                    if shows_account else '',
                    'branch': self._branch_of(
                        employee._retail_filed_department_on(payslip.date_to)).name or '',
                    'net': payslip._retail_payable_amount()})
        return {'lines': lines, 'total': total, 'words': words, 'body': body,
                'people': people, 'period': period, 'currency': currency,
                'missing_accounts': sum(1 for person in people if not person['account'])
                if shows_account else 0}

    @staticmethod
    def _version(payslip):
        return payslip.contract_id or payslip.employee_id.version_id

    @classmethod
    def _paid_by_bank(cls, payslip):
        return cls._version(payslip).retail_payment_method == 'bank_transfer'

    def _sheet(self):
        # The letter has its own template; the shared sheet values carry the letterhead's parts.
        return {'title': _("Bank Letter"), 'department_line': _("Human Resources - Payroll"),
                'signatures': [_("HR Manager"), _("Finance Manager"), _("General Manager")]}

    def action_print(self):
        self.ensure_one()
        letter = self._letter()  # refuses here, before the PDF, when there is nothing to write
        # The saved account pre-fills the next letter, so only HR and finance change it.
        if self._has_any(REMEMBER_GROUPS):
            params = self.env['ir.config_parameter'].sudo()
            for name in REMEMBERED:
                params.set_param(PARAM + name, self[name] or '')
        if self.output_format == 'xlsx':
            return self._retail_list_xlsx(letter)
        if self.output_format == 'docx':
            return self._retail_letter_docx(letter)
        return self.env.ref(self._report_xmlid).report_action(self, config=False)

    def _retail_list_xlsx(self, letter):
        """In Excel it is the list the bank loads -- names, national IDs, accounts and nets --
        with the amounts the letter covers above it: a letter is not a spreadsheet."""
        sheet = self._sheet_values()
        currency = letter['currency']
        sheet.update({
            'title': 'كشف الرواتب المطلوب تحويلها',
            'filters': [("الفترة", letter['period']), ("البنك", self.bank_name)],
            'cards': [{'label': label, 'value': amount, 'kind': 'money'}
                      for label, amount in letter['lines']]
            + [{'label': "الإجمالي", 'value': letter['total'], 'kind': 'money'}],
            'columns': [{'key': 'name', 'label': "الاسم", 'kind': 'text'},
                        {'key': 'national_id', 'label': "الرقم القومي", 'kind': 'text'},
                        {'key': 'account', 'label': "رقم الحساب", 'kind': 'text'},
                        {'key': 'branch', 'label': "الفرع", 'kind': 'text'},
                        {'key': 'net', 'label': 'صافي الراتب', 'kind': 'money'}],
            'groups': [{'name': '', 'rows': letter['people'], 'subtotal': None}],
            'totals': {'net': sum(person['net'] for person in letter['people'])},
            'notes': ["%s موظف بدون رقم حساب في ملفه." % letter['missing_accounts']]
            if letter['missing_accounts'] else [],
            'empty': "لم يُطلب إرفاق الكشف.", 'currency': currency,
        })
        return xlsx_download(self, sheet, 'كشف الرواتب %s.xlsx' % letter['period'])

    def _retail_letter_docx(self, letter):
        """The letter in Word, worded as the PDF's, for a bank that wants its own changes made
        before it is signed."""
        sheet = self._sheet_values()
        money = money_formatter(letter['currency'])
        bank = "بنك %s" % self.bank_name + (" - فرع %s" % self.bank_branch if self.bank_branch
                                            else '')
        body = "<p><strong>%s</strong></p><p><strong>%s</strong></p>%s" % (
            escape(self.addressed_to or ''), escape(bank), letter['body'])

        def amounts(doc):
            rows = [[doc.cell("البيان", bold=True, align='center', fill='F4F5F7'),
                     doc.cell("المبلغ", bold=True, align='center', fill='F4F5F7')]]
            rows += [[doc.cell(label), doc.cell(money(amount), align='center')]
                     for label, amount in letter['lines']]
            rows.append([doc.cell("الإجمالي", bold=True, fill=TOTAL_FILL),
                         doc.cell(money(letter['total']), bold=True, align='center',
                                  fill=TOTAL_FILL)])
            return doc.table(rows, widths=[3, 2]) + doc.para(
                doc.run("فقط %s لا غير." % letter['words'], bold=True), align='center', before=120)

        def people(doc):
            if not letter['people']:
                return ''
            head = ["#", "الاسم", "الرقم القومي", "رقم الحساب", "الفرع", 'صافي الراتب']
            rows = [[doc.cell(label, bold=True, color='FFFFFF', fill='394152', align='center')
                     for label in head]]
            for index, person in enumerate(letter['people'], start=1):
                rows.append([doc.cell(index, align='center'), doc.cell(person['name']),
                             doc.cell(person['national_id'], align='center'),
                             doc.cell(person['account'] or '-', align='center'),
                             doc.cell(person['branch']),
                             doc.cell(money(person['net']), align='center')])
            rows.append([doc.cell(''), doc.cell("الإجمالي", bold=True, fill=TOTAL_FILL)]
                        + [doc.cell('', fill=TOTAL_FILL) for _i in range(3)]
                        + [doc.cell(money(sum(p['net'] for p in letter['people'])), bold=True,
                                    align='center', fill=TOTAL_FILL)])
            missing = doc.para(doc.run("%s موظف بدون رقم حساب في ملفه." % letter['missing_accounts'],
                                       color='B3261E')) if letter['missing_accounts'] else ''
            return ('<w:p><w:r><w:br w:type="page"/></w:r></w:p>'
                    + doc.para(doc.run('كشف الرواتب المطلوب تحويلها - %s' % letter['period'],
                                       bold=True, size=13), align='center')
                    + missing + doc.table(rows, widths=[1, 6, 4, 4, 3, 3], header_rows=1))

        labels = docx_labels(self.env, sheet['printed_on'], sheet['prepared_by'])
        labels['printed_date'] = date_formatter(self.env)(sheet['printed_on'])
        content = letter_to_docx(
            'خطاب تحويل الرواتب', [("الفترة", letter['period'])], body, labels,
            department_line=sheet['department_line'], logo=self.env.company.logo,
            signatures=["مدير الموارد البشرية", "المدير المالي", "المدير العام"],
            prepared_by=sheet['prepared_by'], extra=[amounts, people])
        return docx_download(self, content, "خطاب البنك %s.docx" % letter['period'])


class ReportBankLetter(models.AbstractModel):
    _name = 'report.retail_reports.report_bank_letter'
    _inherit = 'retail.report.parser'
    _description = "Bank Letter Values"
    _wizard_model = 'retail.report.bank.letter'

    @api.model
    def _get_report_values(self, docids, data=None):
        values = super()._get_report_values(docids, data)
        values['letters'] = {wizard.id: wizard._letter() for wizard in values['docs']}
        return values
