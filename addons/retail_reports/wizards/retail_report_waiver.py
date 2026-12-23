"""Deductions waived: every attendance deduction HR took off a payslip in the period -- the day,
what the rules charged it for, the days of pay waived, the reason written down, who waived it and
whether the General Manager let it stand.

Days of pay are pay (house rule 10), so the readers are those of the waivers themselves: HR,
finance, the General Manager and senior management. Operations and the branch roles hold no
access line on retail.deduction.waiver, and a printed sheet must not reach further than the
screen it is made from.
"""
from odoo import _, fields, models


class RetailReportWaiver(models.TransientModel):
    _name = 'retail.report.waiver'
    _inherit = 'retail.report.wizard'
    _description = "Deductions Waived Report"
    _report_xmlid = 'retail_reports.action_report_waiver'
    _report_title = "Deductions Waived Report"
    _source_model = 'retail.deduction.waiver'

    status = fields.Selection(
        [('confirmed', "In effect only"), ('all', "Including waiting and refused")],
        string="Waivers", default='confirmed', required=True,
        help="A waiver is in effect from the moment HR makes it; one the General Manager refused "
             "put the deduction back on the payslip.")

    def _waived_what(self, day):
        """What the rules charged the day for, in the words the attendance screen uses."""
        if day.state == 'absent':
            return _("Absence")
        what = _("Forgotten punch") if day.missing_punch else _("Lateness or early leaving")
        if day.deduction_step:
            what = "%s (%s)" % (what, self._label(day, 'deduction_step'))
        return what

    def _sheet(self):
        domain = [('date', '>=', self.date_from), ('date', '<=', self.date_to)]
        if self.status == 'confirmed':
            domain.append(('state', '=', 'confirmed'))
        # The day's own branch, stamped on its date: a transfer leaves the past where it was.
        waivers = self._reader('retail.deduction.waiver').search(
            domain + self._employee_domain(department_field='day_id.department_id'),
            order='date, id')
        rows = []
        for waiver in waivers:
            day = waiver.day_id.sudo()
            employee = waiver.employee_id.sudo()
            rows.append({
                '_branch': day.department_id or employee.department_id,
                'name': employee.name, 'date': waiver.date,
                'waived': self._waived_what(day),
                'days': waiver.days_waived,
                'reason': waiver.reason or '',
                'waived_by': waiver.waived_by.sudo().name or '',
                'decided_by': waiver.decided_by_id.sudo().name or '',
                'state': self._label(waiver, 'state'),
            })
        groups, totals = self._group_rows(rows, ['days'])
        for group in groups:
            group['rows'].sort(key=lambda row: (row['date'], row['name']))
        in_effect = waivers.filtered(lambda waiver: waiver.state == 'confirmed')
        notes = [_("Days of pay as the rules charged the day when it was waived. The day itself "
                   "keeps the rules' verdict; only the payslip stops counting it.")]
        if self.status == 'all':
            notes.append(_("The totals add every line shown, waiting and refused included; the "
                           "card counts only the waivers in effect."))
        return {
            'title': _("Deductions Waived Report"),
            'department_line': _("Human Resources - Payroll"),
            'filters': [self._period_filter(), *self._scope_filters(),
                        (_("Waivers"), self._label(self, 'status'))],
            'cards': [
                {'label': _("Waivers"), 'value': len(rows)},
                {'label': _("Employees"), 'value': len(waivers.employee_id)},
                {'label': _("Days of pay waived"),
                 'value': '%g' % round(sum(in_effect.mapped('days_waived')), 2)},
                {'label': _("Refused by the GM"),
                 'value': len(waivers.filtered(lambda waiver: waiver.state == 'refused'))},
            ],
            'columns': [
                {'key': 'date', 'label': _("Day"), 'kind': 'date'},
                {'key': 'name', 'label': _("Employee"), 'kind': 'text'},
                {'key': 'waived', 'label': _("Deduction Waived"), 'kind': 'text'},
                {'key': 'days', 'label': _("Days Waived"), 'kind': 'number'},
                {'key': 'reason', 'label': _("Reason"), 'kind': 'text'},
                {'key': 'waived_by', 'label': _("Waived by"), 'kind': 'text'},
                {'key': 'decided_by', 'label': _("Decided by"), 'kind': 'text'},
                {'key': 'state', 'label': _("Status"), 'kind': 'text'},
            ],
            'groups': groups, 'totals': totals or None,
            'empty': _("No deduction was waived in this period."),
            'notes': notes,
        }


class ReportWaiver(models.AbstractModel):
    _name = 'report.retail_reports.report_waiver'
    _inherit = 'retail.report.parser'
    _description = "Deductions Waived Report Values"
    _wizard_model = 'retail.report.waiver'
