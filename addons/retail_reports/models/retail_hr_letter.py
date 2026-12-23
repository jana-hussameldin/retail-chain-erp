"""HR letters: the salary certificate, the experience certificate and the
salary breakdown an employee asks HR for, printed on the shared letterhead with a reference number.

Each letter issued is kept -- who it was for, which kind, to whom it is addressed, who issued it
and when -- so a letter shown to a bank or an embassy can be traced back by its number. The figures
are read when the letter is issued and stored on it: a letter re-printed next year says what it
said the day it was signed, not today's wage.

HR only. A letter carries pay, a national ID and dates of employment (house rule 10).
"""
from lxml import html as lxml_html

from odoo import _, api, fields, models
from odoo.exceptions import UserError

from .retail_report_docx import date_formatter, docx_download, docx_labels, letter_to_docx

KINDS = [('salary', "Salary Certificate"), ('experience', "Experience Certificate"),
         ('breakdown', "Salary Breakdown")]


class RetailHrLetter(models.Model):
    _name = 'retail.hr.letter'
    _description = "HR Letter"
    _order = 'issued_on desc, id desc'
    _rec_name = 'number'

    number = fields.Char(readonly=True, copy=False, default='/')
    employee_id = fields.Many2one('hr.employee', required=True, ondelete='restrict', index=True)
    kind = fields.Selection(KINDS, string="Letter", required=True, default='salary')
    addressed_to = fields.Char(
        string="Addressed To", default="لمن يهمه الأمر",
        help="Who the letter is for -- a bank, an embassy -- or «لمن يهمه الأمر».")
    issued_on = fields.Date(default=fields.Date.context_today, readonly=True)
    issued_by = fields.Many2one('res.users', default=lambda self: self.env.user, readonly=True)
    company_id = fields.Many2one('res.company', default=lambda self: self.env.company,
                                 readonly=True)
    currency_id = fields.Many2one(related='company_id.currency_id')

    # As they stood the day it was issued.
    employee_name = fields.Char(readonly=True)
    national_id = fields.Char(readonly=True)
    job_name = fields.Char(readonly=True)
    branch_name = fields.Char(readonly=True)
    hire_date = fields.Date(readonly=True)
    left_on = fields.Date(readonly=True)
    basic_wage = fields.Monetary(readonly=True)
    transport = fields.Monetary(readonly=True)
    total_wage = fields.Monetary(readonly=True)

    @api.model_create_multi
    def create(self, vals_list):
        letters = super().create(vals_list)
        for letter in letters:
            letter._retail_stamp()
        return letters

    def _retail_stamp(self):
        """The number and the employee's figures, read once, when the letter is issued."""
        self.ensure_one()
        employee = self.employee_id.sudo()
        if not employee.hire_date:
            raise UserError(_("%(name)s has no hire date on file, which every letter states. "
                              "Record it first.", name=employee.name))
        version = employee.version_id
        basic = version.wage or 0.0
        transport = version.retail_transport_allowance or 0.0
        if self.kind in ('salary', 'breakdown') and not basic:
            raise UserError(_("%(name)s has no wage on file, so no salary letter can say what "
                              "they earn. Record it first.", name=employee.name))
        branch = employee.department_id
        while branch.parent_id and branch.parent_id != self.env.ref(
                'ar_hr.branches_department', raise_if_not_found=False):
            branch = branch.parent_id
        self.sudo().write({
            'number': self.env['ir.sequence'].sudo().next_by_code('retail.hr.letter') or '/',
            'employee_name': employee.name, 'national_id': employee.identification_id or '',
            'job_name': employee.job_id.name or employee.job_title or '',
            'branch_name': branch.name or '', 'hire_date': employee.hire_date,
            'left_on': employee.departure_date if not employee.active
            or (employee.departure_date and employee.departure_date <= self.issued_on) else False,
            'basic_wage': basic, 'transport': transport, 'total_wage': basic + transport,
        })

    def write(self, vals):
        # A letter issued is a record of what was signed: only who it is addressed to may be
        # corrected before it is printed again.
        if not self.env.su and set(vals) - {'addressed_to'}:
            raise UserError(_("An issued letter is not changed: issue a new one."))
        return super().write(vals)

    def _retail_amount_words(self):
        """The total in Arabic words, as the letter is Arabic; the reader's language on a
        database where Arabic is not installed."""
        self.ensure_one()
        arabic = self.env['res.lang']._lang_get('ar_001')
        currency = self.currency_id.with_context(lang='ar_001') if arabic else self.currency_id
        return currency.amount_to_text(self.total_wage)

    def action_print(self):
        self.ensure_one()
        return self.env.ref('retail_reports.action_report_hr_letter').report_action(
            self, config=False)

    def action_print_word(self):
        """The same letter in Word: its body is taken
        from the PDF's own rendering, so the wording is written once and the two never differ."""
        self.ensure_one()
        markup, _type = self.env['ir.actions.report']._render_qweb_html(
            'retail_reports.action_report_hr_letter', self.ids)
        tree = lxml_html.fromstring(markup)
        bodies = tree.xpath('//div[contains(concat(" ", @class, " "), " page ")]//div[@dir="rtl"]')
        body = lxml_html.tostring(bodies[0], encoding='unicode') if bodies else ''
        titles = {'salary': 'شهادة راتب', 'experience': "شهادة خبرة", 'breakdown': 'مفردات راتب'}
        shown = date_formatter(self.env)
        labels = docx_labels(self.env, self.issued_on, self.issued_by.name)
        labels['printed_date'] = shown(self.issued_on)
        content = letter_to_docx(
            titles[self.kind], [("رقم الخطاب", self.number), ("التاريخ", shown(self.issued_on))],
            body, labels, department_line="الموارد البشرية", logo=self.company_id.logo,
            signatures=["مدير الموارد البشرية", "ختم الشركة"], prepared_by=self.issued_by.name)
        return docx_download(self, content, "%s - %s.docx" % (self.number, self.employee_name))
