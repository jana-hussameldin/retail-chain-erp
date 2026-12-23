"""Payroll corrections: every correction recorded in the period, to Excel or PDF.

One row a correction: whose pay, which payslip it corrects, which way the money goes and how much,
why, who recorded and approved it, and where it is now -- waiting for the next payslip, on it, or
paid with it (or with the leaver's final settlement). The totals give what is owed to employees,
what is owed by them, and the net.

Pay from the first figure to the last, so the readers are those of the corrections themselves:
HR, the General Manager, senior management and the finance manager.
"""
from odoo import _, fields, models


class RetailReportPayrollCorrection(models.TransientModel):
    _name = 'retail.report.payroll.correction'
    _inherit = 'retail.report.wizard'
    _description = "Payroll Corrections Report"
    _report_xmlid = 'retail_reports.action_report_payroll_correction'
    _report_title = "Payroll Corrections Report"
    _source_model = 'retail.payroll.correction'

    status = fields.Selection(
        [('approved', "Approved only"), ('all', "Including drafts and cancelled")],
        string="Corrections", default='approved', required=True)

    def _sheet(self):
        domain = [('date', '>=', self.date_from), ('date', '<=', self.date_to)]
        if self.status == 'approved':
            domain.append(('state', '=', 'approved'))
        corrections = self._reader('retail.payroll.correction').search(
            domain + self._employee_domain(department_field='department_id'),
            order='date, id')
        rows = []
        for correction in corrections:
            correction = correction.sudo()
            employee = correction.employee_id
            payslip = correction.corrected_payslip_id
            owed_to = correction.amount if correction.direction == 'to_employee' else 0.0
            carried = (correction.payslip_id or correction.final_settlement_id
                       or correction.paid_with_payslip_id)
            rows.append({
                '_branch': correction.department_id,
                '_tone': 'warn' if correction.stage in ('draft', 'cancel') else None,
                '_counts': correction.state == 'approved',
                'ref': correction.name,
                'date': correction.date,
                'code': employee.employee_code or '',
                'name': employee.name,
                'corrected': payslip.display_name or '',
                'to_employee': owed_to,
                'from_employee': correction.amount - owed_to,
                'reason': correction.reason or '',
                'recorded_by': correction.create_uid.name or '',
                'approved_by': correction.approved_by_id.name or '',
                'stage': self._label(correction, 'stage'),
                'carried': carried.display_name or '',
            })
        # Only approved corrections change anybody's pay: a draft or a cancelled one listed with
        # them is not added to the totals, so the totals and the cards say the same.
        groups, _totals = self._group_rows(rows)
        keys = ('to_employee', 'from_employee')
        for group in groups:
            group['subtotal'] = {key: sum(row[key] for row in group['rows'] if row['_counts'])
                                 for key in keys}
        totals = {key: sum(group['subtotal'][key] for group in groups)
                  for key in keys} if groups else None
        approved = corrections.filtered(lambda c: c.state == 'approved').sudo()
        owed_to = sum(approved.filtered(lambda c: c.direction == 'to_employee').mapped('amount'))
        owed_by = sum(approved.filtered(lambda c: c.direction == 'from_employee').mapped('amount'))
        notes = [_("Approved, a correction goes on the employee's next payslip -- added when it "
                   "is owed to them, taken off when it is owed by them -- or on their final "
                   "settlement if they have left.")]
        if self.status != 'approved':
            notes.append(_("Drafts and cancelled corrections are listed in colour and are not "
                           "added to the totals."))
        return {
            'title': _("Payroll Corrections Report"),
            'department_line': _("Human Resources - Payroll"),
            'filters': [self._period_filter(), *self._scope_filters(),
                        (_("Corrections"), self._label(self, 'status'))],
            'cards': [
                {'label': _("Approved Corrections"), 'value': len(approved)},
                {'label': _("Owed to employees"), 'value': owed_to, 'kind': 'money'},
                {'label': _("Owed by employees"), 'value': owed_by, 'kind': 'money'},
                {'label': _("Net effect on pay"), 'value': owed_to - owed_by, 'kind': 'money'},
            ],
            'columns': [
                {'key': 'ref', 'label': _("Reference"), 'kind': 'text'},
                {'key': 'date', 'label': _("Recorded On"), 'kind': 'date'},
                {'key': 'code', 'label': _("Code"), 'kind': 'text'},
                {'key': 'name', 'label': _("Employee"), 'kind': 'text'},
                {'key': 'corrected', 'label': _("Payslip Corrected"), 'kind': 'text'},
                {'key': 'to_employee', 'label': _("Owed to the Employee"), 'kind': 'money'},
                {'key': 'from_employee', 'label': _("Owed by the Employee"), 'kind': 'money'},
                {'key': 'reason', 'label': _("Reason"), 'kind': 'text'},
                {'key': 'recorded_by', 'label': _("Recorded By"), 'kind': 'text'},
                {'key': 'approved_by', 'label': _("Approved By"), 'kind': 'text'},
                {'key': 'stage', 'label': _("Where It Is"), 'kind': 'text'},
                {'key': 'carried', 'label': _("Paid With"), 'kind': 'text'},
            ],
            'groups': groups, 'totals': totals or None,
            'empty': _("No correction was recorded in this period."),
            'notes': notes,
        }


class ReportPayrollCorrection(models.AbstractModel):
    _name = 'report.retail_reports.report_payroll_correction'
    _inherit = 'retail.report.parser'
    _description = "Payroll Corrections Report Values"
    _wizard_model = 'retail.report.payroll.correction'
