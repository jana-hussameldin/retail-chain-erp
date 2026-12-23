"""Payslips of the period: one line per person, from basic pay to net, per
branch -- the month as the payslips themselves hold it.

Every figure comes from the payslip's own row in the monthly report (_retail_report_figures),
so this sheet, the monthly payroll report and the payslip cannot give three different nets. HR,
Finance, the General Manager and senior management only: pay is nobody else's (house rule 10).

Cash or bank beside each person, from the payslip's own contract, with what each way pays in all
: what finance draws in cash and what goes to the bank that month.
"""
from odoo import _, fields, models

PAYMENT_FILTER = [('all', "All"), ('cash', "Cash"), ('bank_transfer', "Bank Transfer")]
from .retail_report_bank_letter import RetailReportBankLetter

MONEY = ('basic', 'allowances', 'overtime', 'gross', 'absence', 'lateness', 'missing_punch',
         'manual_day', 'penalties', 'recorded_deductions', 'manual_deductions', 'insurance',
         'advances', 'deductions', 'net')
# Portrait A4: the PDF carries the deductions in three sums, every one of them in Excel and line by
# line on the employee's statement.
ATTENDANCE = ('absence', 'lateness', 'missing_punch', 'penalties')
# A deduction recorded as anything but a penalty is not an attendance deduction.
OTHER = ('manual_day', 'recorded_deductions', 'manual_deductions', 'insurance')
COMPACT = ('basic', 'allowances', 'overtime', 'gross', 'attendance', 'advances', 'other',
           'deductions', 'net')


class RetailReportPayslip(models.TransientModel):
    _name = 'retail.report.payslip'
    _inherit = 'retail.report.wizard'
    _description = "Payslips Report"
    _report_xmlid = 'retail_reports.action_report_payslip'
    _report_title = "Payslips Report"
    _source_model = 'hr.payslip'

    status = fields.Selection(
        [('done', "Confirmed only"), ('open', "Confirmed and still in draft")],
        string="Payslips", default='done', required=True,
        help="Confirmed payslips are what is paid; a draft can still change.")
    detail = fields.Selection(
        [('people', "Every employee"), ('totals', "Totals only, one line per branch")],
        string="Show", default='people', required=True,
        help="Each branch's headcount and sums, and the grand total, on one page.")
    payment = fields.Selection(
        PAYMENT_FILTER, string="Salary Payment", default='all', required=True,
        help="Only the payslips paid in cash, or only those paid by bank transfer, as the "
             "payslip's contract says.")

    def _sheet(self):
        states = ('done',) if self.status == 'done' else ('draft', 'verify', 'done')
        payslips = self._reader('hr.payslip').search(
            [('date_to', '>=', self.date_from), ('date_to', '<=', self.date_to),
             ('state', 'in', states)] + self._employee_domain(branches=False),
            order='date_to, id')
        payslips = self._in_chosen_branches_on(payslips, lambda payslip: payslip.date_to)
        # The same contract the bank letter reads, so the two never disagree on who is paid how.
        paid_by = {payslip.id: self._paid_by(RetailReportBankLetter._version(payslip.sudo()))
                   for payslip in payslips}
        if self.payment != 'all':
            payslips = payslips.filtered(lambda payslip: paid_by[payslip.id] == self.payment)
        payment_labels = dict(self._fields['payment']._description_selection(self.env))
        rows, by_way = [], {'cash': 0.0, 'bank_transfer': 0.0, False: 0.0}
        unrecorded = 0
        for payslip in payslips:
            payslip = payslip.sudo()
            employee = payslip.employee_id
            figures = payslip._retail_report_figures()
            way = paid_by[payslip.id]
            by_way[way] += figures.get('net', 0.0)
            unrecorded += not way
            row = {
                # The branch the month ended in, as the payroll sheet and the files read it.
                '_branch': employee._retail_filed_department_on(payslip.date_to)
                or employee.department_id,
                'name': employee.name,
                'job': employee.job_id.name or employee.job_title or '',
                **{key: figures.get(key, 0.0) for key in MONEY},
                'attendance': round(sum(figures.get(key, 0.0) for key in ATTENDANCE), 2),
                'other': round(sum(figures.get(key, 0.0) for key in OTHER), 2),
                'state': self._label(payslip, 'state'),
                'payment': payment_labels[way] if way else _("Not recorded"),
            }
            if not way:
                row['_tone'] = 'warn'
            rows.append(row)
        compact = self.output_format != 'xlsx'
        keys = COMPACT if compact else MONEY
        groups, totals = self._group_rows(rows, list(keys))
        if self.detail == 'totals':
            # One row per branch, its subtotal, under a single heading-less group.
            groups = [{'name': False, 'subtotal': None, 'rows': [
                dict(group['subtotal'], name=group['name'], count=len(group['rows']))
                for group in groups]}]
            totals = dict(totals or {}, count=len(rows))
        totals = totals or {}
        labels = [
            ('basic', _("Basic")), ('allowances', _("Allowances")), ('overtime', _("Overtime")),
            ('gross', _("Gross")), ('absence', _("Absence and Leave")),
            ('lateness', _("Lateness and Time Not Worked")), ('missing_punch', _("Forgotten Punches")),
            ('manual_day', _("Manual Deduction on Attendance Days")),
            ('penalties', _("Penalties")),
            ('recorded_deductions', _("Other Recorded Deductions")),
            ('manual_deductions', _("Other Deductions")),
            ('insurance', _("Insurance")), ('advances', _("Advances")),
            ('deductions', _("Total Deductions")), ('net', _("Net")),
        ]
        labels += [('attendance', _("Attendance Deductions")), ('other', _("Other"))]
        labels = dict(labels)
        columns = [{'key': 'name', 'label': _("Branch") if self.detail == 'totals'
                    else _("Employee"), 'kind': 'text'}]
        if self.detail == 'totals':
            columns.append({'key': 'count', 'label': _("Employees"), 'kind': 'number'})
        else:
            if not compact:
                columns.append({'key': 'job', 'label': _("Job"), 'kind': 'text'})
            columns.append({'key': 'payment', 'label': _("Salary Payment"), 'kind': 'text'})
        columns += [{'key': key, 'label': labels[key], 'kind': 'money'} for key in keys]
        if not compact and self.detail != 'totals':
            columns.append({'key': 'state', 'label': _("Status"), 'kind': 'text'})
        notes = []
        if compact:
            notes.append(_("Attendance deductions are absence, lateness, forgotten punches and "
                           "penalties; other is recorded deductions that are not penalties, "
                           "manual deductions and insurance. Each one is in the Excel copy, and "
                           "line by line on the employee's statement."))
        if self.status == 'open':
            notes.append(_("Draft payslips can still change: this sheet is not a payment order "
                           "until every line on it is confirmed."))
        if totals.get('net'):
            currency = self.env.company.currency_id
            notes.append(_("Total net: %(amount)s (%(words)s).",
                           amount=currency.format(totals['net']),
                           words=currency.amount_to_text(totals['net'])))
        return {
            'title': _("Payslips Report"),
            'department_line': _("Human Resources - Payroll"),
            'filters': [self._period_filter(), *self._scope_filters(),
                        (_("Payslips"), self._label(self, 'status')),
                        (_("Show"), self._label(self, 'detail')),
                        (_("Salary Payment"), self._label(self, 'payment'))],
            'cards': [
                {'label': _("Payslips"), 'value': len(payslips)},
                {'label': _("Gross"), 'value': totals.get('gross', 0.0), 'kind': 'money'},
                {'label': _("Total deductions"), 'value': totals.get('deductions', 0.0),
                 'kind': 'money'},
                {'label': _("Net"), 'value': totals.get('net', 0.0), 'kind': 'money'},
                {'label': _("Net in Cash"), 'value': round(by_way['cash'], 2), 'kind': 'money'},
                {'label': _("Net by Bank"), 'value': round(by_way['bank_transfer'], 2),
                 'kind': 'money'},
            ] + ([{'label': _("Payment Not Recorded"), 'value': unrecorded, 'tone': 'warn'}]
                 if unrecorded else []),
            'columns': columns, 'groups': groups, 'totals': totals or None,
            'empty': _("No payslips in this period."),
            'notes': notes,
            'signatures': [_("Prepared by"), _("HR Manager"), _("Finance"),
                           _("General Manager")],
        }


class ReportPayslip(models.AbstractModel):
    _name = 'report.retail_reports.report_payslip'
    _inherit = 'retail.report.parser'
    _description = "Payslips Report Values"
    _wizard_model = 'retail.report.payslip'
