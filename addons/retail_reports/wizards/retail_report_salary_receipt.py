"""The salary receipt sheet, HR's paper form 3 «كشف استلام الراتب» (change 23): one line per
employee to sign when paid -- No., code, name, job, earnings, deductions, net, a box for the
signature and the notes -- a page per administration and section, headed with the month and the
time it was printed.

The earnings, deductions and net are the payslip's own (hr_payslip_form._retail_form_figures),
the same figures as form 4 and the payroll sheet, so the three agree to the piastre. As on the
payroll sheet, the payslip of somebody who left inside the month is not here: the End-of-Service
Settlement pays it. Pay readers only, like every payslip report (house rule 10).
"""
from odoo import _, api, fields, models

from ..models.hr_payslip_form import arabic_lang, month_label, org_of, printed_at


class RetailReportSalaryReceipt(models.TransientModel):
    _name = 'retail.report.salary.receipt'
    _inherit = 'retail.report.wizard'
    _description = "Salary Receipt Sheet"
    _report_xmlid = 'retail_reports.action_report_salary_receipt'
    _report_title = "Salary Receipt Sheet"
    _source_model = 'hr.payslip'

    payslip_run_id = fields.Many2one(
        'hr.payslip.run', string="Payroll Run",
        help="Only the payslips of this run. Empty means every payslip of the period.")
    unit_domain = fields.Binary(compute='_compute_unit_domain')
    unit_ids = fields.Many2many(
        'hr.department', 'retail_report_salary_receipt_unit_rel', 'wizard_id',
        'department_id', string="Departments or Sections",
        help="Only these departments or sections, with everything under them.")
    status = fields.Selection(
        [('done', "Confirmed only"), ('open', "Confirmed and still in draft")],
        string="Payslips", default='done', required=True,
        help="Confirmed payslips are what is paid; a draft can still change.")

    @api.depends('department_ids')
    @api.depends_context('uid')
    def _compute_unit_domain(self):
        for record in self:
            record.unit_domain = record._retail_unit_domain()

    def _payslips(self):
        self.ensure_one()
        states = ('done',) if self.status == 'done' else ('draft', 'verify', 'done')
        domain = [('date_to', '>=', self.date_from), ('date_to', '<=', self.date_to),
                  ('state', 'in', states), ('credit_note', '!=', True)]
        if self.payslip_run_id:
            domain.append(('payslip_run_id', '=', self.payslip_run_id.id))
        # The branch the month ended in, stored on the payslip, as the payroll sheet files it.
        for chosen in (self.department_ids, self.unit_ids):
            if chosen:
                domain.append(('retail_department_id', 'in',
                               chosen.sudo()._retail_subtree().ids))
        payslips = self._reader('hr.payslip').search(
            domain + self._employee_domain(branches=False), order='id').sudo()
        return payslips - payslips._retail_paid_by_settlement()

    def _receipt(self):
        """[{administration, section, rows, totals}], a page each, in name order."""
        self.ensure_one()
        lang = arabic_lang(self.env)
        payslips = self._payslips()
        if lang:
            payslips = payslips.with_context(lang=lang)
        figures = payslips._retail_form_figures()
        pages = {}
        for payslip in payslips:
            employee = payslip.employee_id
            branch, administration, section = org_of(
                self.env, payslip.retail_department_id or employee.department_id)
            page = pages.setdefault((administration.id, section.id), {
                'branch': branch.name or '', 'administration': administration.name or '',
                'section': section.name or '',
                'rows': []})
            corrections = round(sum(
                payslip._retail_corrections_paid_with().mapped('signed_amount')), 2)
            notes = [payslip._retail_payment_label() if payslip.retail_payment_hold
                     else '', payslip.retail_sheet_note or '',
                     _("With corrections of %(amount)s, paid %(paid)s",
                       amount='{:+,.2f}'.format(corrections),
                       paid='{:,.2f}'.format(figures[payslip.id]['net'] + corrections))
                     if corrections else '',
                     _("Draft") if payslip.state != 'done' else '']
            page['rows'].append({
                'date_to': payslip.date_to, 'month': month_label(payslip.date_to, lang),
                'code': employee.employee_code or '', 'name': employee.name,
                'job': employee.job_id.name or employee.job_title or '',
                'earnings': figures[payslip.id]['gross'],
                'deductions': figures[payslip.id]['deductions_total'],
                'net': figures[payslip.id]['net'],
                'notes': " - ".join(filter(None, notes)),
            })
        ordered = sorted(pages.values(), key=lambda p: (p['branch'], p['administration'], p['section']))
        for page in ordered:
            page['rows'].sort(key=lambda row: (row['name'], row['date_to']))
            page['totals'] = {key: round(sum(row[key] for row in page['rows']), 2)
                              for key in ('earnings', 'deductions', 'net')}
        return ordered

    def _sheet(self):
        """The shared sheet, for Excel and Word: every page's rows under its section."""
        pages = self._receipt()
        # Two months in one sheet print one person twice: each row then names its month, or it reads
        # as paid twice.
        months = list(dict.fromkeys(row['month'] for row in sorted(
            (row for page in pages for row in page['rows']), key=lambda row: row['date_to'])))
        keys = ('earnings', 'deductions', 'net')
        groups = [{'name': " - ".join(dict.fromkeys(
                       (page['branch'], page['administration'], page['section']))),
                   'rows': page['rows'], 'subtotal': page['totals']} for page in pages]
        totals = {key: round(sum(page['totals'][key] for page in pages), 2) for key in keys} \
            if pages else None
        return {
            'title': _("Salary Receipt Sheet"),
            'department_line': _("Human Resources - Payroll"),
            'filters': [self._period_filter(), *self._scope_filters()]
            + ([(_("Payroll Run"), self.payslip_run_id.sudo().display_name)]
               if self.payslip_run_id else []),
            'columns': [{'key': 'code', 'label': _("Code"), 'kind': 'text'},
                        {'key': 'name', 'label': _("Employee"), 'kind': 'text'},
                        {'key': 'job', 'label': _("Job"), 'kind': 'text'},
                        *([{'key': 'month', 'label': _("Month"), 'kind': 'text'}]
                          if len(months) > 1 else []),
                        {'key': 'earnings', 'label': _("Earnings"), 'kind': 'money'},
                        {'key': 'deductions', 'label': _("Deductions"), 'kind': 'money'},
                        {'key': 'net', 'label': _("Net"), 'kind': 'money'},
                        {'key': 'notes', 'label': _("Notes"), 'kind': 'text'}],
            'groups': groups, 'totals': totals,
            'empty': _("No payslips in this period."),
            'signatures': [_("Prepared by"), _("HR Manager"), _("Finance"),
                           _("General Manager")],
            'pages': pages,
            'month': " - ".join((months[0], months[-1])) if len(months) > 1
            else month_label(self.date_to, arabic_lang(self.env)),
            'by_month': len(months) > 1,
            'printed_at': printed_at(self.env),
        }


class ReportSalaryReceipt(models.AbstractModel):
    _name = 'report.retail_reports.report_salary_receipt'
    _inherit = 'retail.report.parser'
    _description = "Salary Receipt Sheet Values"
    _wizard_model = 'retail.report.salary.receipt'
