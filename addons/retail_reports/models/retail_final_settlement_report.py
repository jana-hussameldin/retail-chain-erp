"""The end-of-service settlement on paper, for the person leaving to sign.

Printed from the settlement itself (its Print menu), on the same layout as every other report.
The gratuity is printed as the figure HR entered: its rules have not been issued yet (house rule 8),
and the note beside it says where it came from.
"""
from odoo import _, api, fields, models


class ReportFinalSettlement(models.AbstractModel):
    _name = 'report.retail_reports.report_final_settlement'
    _description = "End-of-Service Settlement Values"

    @api.model
    def _sheet(self, settlement):
        employee = settlement.employee_id.sudo()
        money = [
            ('final_payslip_net', _("Last month's net pay")),
            ('leave_cash_amount', _("Unused annual leave paid out")),
            ('gratuity_amount', _("End-of-service gratuity")),
            ('other_additions', _("Other additions")),
            ('payroll_correction_amount', _("Payroll corrections")),
            ('advance_residual', _("Advances still owed (deducted)")),
            ('deductions_amount', _("Recorded deductions not taken yet (deducted)")),
            ('other_deductions', _("Other deductions")),
        ]
        rows = [{'field': field, 'item': label, 'amount': settlement[field]} for field, label in money]
        notes = []
        if settlement.final_month_paid == 'paid':
            # Paid with the month's payroll: shown, and not paid again.
            rows[0]['amount'] = 0.0
            notes.append(_("Last month's net pay (%(net)s) was already paid with the month's "
                           "payroll.", net='{:,.2f}'.format(settlement.final_payslip_net)))
        if settlement.leave_days_unused:
            notes.append(_("Unused annual leave: %(days)s days.",
                           days='%g' % round(settlement.leave_days_unused, 2)))
        if settlement.gratuity_note:
            notes.append(_("Gratuity: %(note)s", note=settlement.gratuity_note))
        if settlement.other_note:
            notes.append(_("Other amounts: %(note)s", note=settlement.other_note))
        return {
            'title': _("End-of-Service Settlement"),
            'department_line': _("Human Resources - Payroll"),
            'filters': [
                (_("Reference"), settlement.name or ''),
                (_("Employee"), employee.name),
                (_("Code"), employee.employee_code or ''),
                (_("Branch"), settlement.department_id.sudo().name or ''),
                (_("Last working day"), fields.Date.to_string(settlement.last_working_day)
                 if settlement.last_working_day else ''),
                (_("Reason"), settlement.departure_reason_id.sudo().name or ''),
                (_("Status"), dict(settlement._fields['state']._description_selection(
                    self.env)).get(settlement.state, '')),
            ],
            'cards': [{'label': _("Total payable"), 'value': settlement.total_amount,
                       'kind': 'money'}],
            'columns': [
                {'key': 'item', 'label': _("Item"), 'kind': 'text'},
                {'key': 'amount', 'label': _("Amount"), 'kind': 'money'},
            ],
            'groups': [{'name': False, 'rows': rows, 'subtotal': None}],
            'totals': {'item': _("Total payable"), 'amount': settlement.total_amount},
            'empty': '', 'notes': notes,
            'signatures': [_("Prepared by"), _("Employee"), _("HR Manager"),
                           _("Accounts Manager"), _("General Manager")],
            'printed_on': fields.Date.context_today(self),
            'prepared_by': self.env.user.name,
            'currency': settlement.currency_id or self.env.company.currency_id,
        }

    @api.model
    def _get_report_values(self, docids, data=None):
        settlements = self.env['retail.final.settlement'].browse(docids)
        return {
            'doc_ids': settlements.ids, 'doc_model': 'retail.final.settlement',
            'docs': settlements,
            'sheets': {settlement.id: self._sheet(settlement) for settlement in settlements},
        }
