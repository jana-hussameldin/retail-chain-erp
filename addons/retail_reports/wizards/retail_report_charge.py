"""Deductions and advances: every charge recorded against a person in the
period -- a till shortage, damaged goods, a penalty, an advance -- with what is repaid and what is
still owed, per branch.

Money from the first column to the last, so only the roles that read it open it (house rule 10); a
branch accountant reads his own branch through the record rules that already hold him there.
"""
from odoo import _, fields, models


class RetailReportCharge(models.TransientModel):
    _name = 'retail.report.charge'
    _inherit = 'retail.report.wizard'
    _description = "Deductions and Advances Report"
    _report_xmlid = 'retail_reports.action_report_charge'
    _report_title = "Deductions and Advances Report"
    _source_model = 'retail.salary.charge'

    charge_type = fields.Selection(
        [('all', "Deductions and advances"), ('deduction', "Deductions only"),
         ('advance', "Advances only")], string="Show", default='all', required=True)
    status = fields.Selection(
        [('approved', "Approved and in a payslip"), ('open', "Including those still waiting")],
        string="Status", default='approved', required=True,
        help="Approved charges are what payroll takes; those still waiting for approval are not "
             "owed yet.")

    def _states(self):
        return ('approved', 'posted') if self.status == 'approved' \
            else ('draft', 'to_approve', 'approved', 'posted')

    def _sheet(self):
        domain = [('date', '>=', self.date_from), ('date', '<=', self.date_to),
                  ('state', 'in', self._states())]
        if self.charge_type != 'all':
            domain.append(('charge_type', '=', self.charge_type))
        charges = self._reader('retail.salary.charge').search(
            domain + self._employee_domain(department_field='department_id'), order='date, id')
        rows = []
        for charge in charges:
            employee = charge.employee_id.sudo()
            # Repaid and owed are an advance's: a deduction is taken whole by a payslip, and its
            # status says whether one has.
            advance = charge.charge_type == 'advance'
            rows.append({
                # The branch on the charge's own date: a transfer leaves the past where it was.
                '_branch': charge.sudo().department_id or employee.department_id,
                'name': employee.name, 'date': charge.date,
                'kind': self._label(charge, 'charge_type'),
                'reason': self._label(charge, 'reason_type'),
                'amount': charge.amount,
                'installments': charge.installment_count or 1,
                'repaid': charge.amount_repaid if advance else None,
                'residual': charge.residual if advance else None,
                'state': self._label(charge, 'state'),
            })
        groups, totals = self._group_rows(rows, ['amount', 'repaid', 'residual'])
        for group in groups:
            group['rows'].sort(key=lambda row: (row['name'], row['date']))
        totals = totals or {}
        deductions = sum(c.amount for c in charges if c.charge_type == 'deduction')
        advances = sum(c.amount for c in charges if c.charge_type == 'advance')
        return {
            'title': _("Deductions and Advances Report"),
            'department_line': _("Human Resources - Payroll"),
            'filters': [self._period_filter(), *self._scope_filters(),
                        (_("Show"), self._label(self, 'charge_type')),
                        (_("Status"), self._label(self, 'status'))],
            'cards': [
                {'label': _("Employees"), 'value': len(charges.employee_id)},
                {'label': _("Deductions"), 'value': deductions, 'kind': 'money'},
                {'label': _("Advances"), 'value': advances, 'kind': 'money'},
                {'label': _("Advances still owed"), 'value': totals.get('residual', 0.0),
                 'kind': 'money'},
            ],
            'columns': [
                {'key': 'name', 'label': _("Employee"), 'kind': 'text'},
                {'key': 'date', 'label': _("Date"), 'kind': 'date'},
                {'key': 'kind', 'label': _("Type"), 'kind': 'text'},
                {'key': 'reason', 'label': _("Reason"), 'kind': 'text'},
                {'key': 'amount', 'label': _("Amount"), 'kind': 'money'},
                {'key': 'installments', 'label': _("Instalments"), 'kind': 'number'},
                {'key': 'repaid', 'label': _("Repaid"), 'kind': 'money'},
                {'key': 'residual', 'label': _("Still Owed"), 'kind': 'money'},
                {'key': 'state', 'label': _("Status"), 'kind': 'text'},
            ],
            'groups': groups, 'totals': totals or None,
            'empty': _("No deductions or advances in this period."),
            'notes': [_("Repaid and still owed are an advance's, as of today whatever the period: "
                        "an advance recorded in the period may be repaid after it. A deduction is "
                        "taken whole by a payslip, and its status says whether one has.")],
            'signatures': [_("Prepared by"), _("HR Manager"), _("Finance"),
                           _("General Manager")],
        }


class ReportCharge(models.AbstractModel):
    _name = 'report.retail_reports.report_charge'
    _inherit = 'retail.report.parser'
    _description = "Deductions and Advances Report Values"
    _wizard_model = 'retail.report.charge'
