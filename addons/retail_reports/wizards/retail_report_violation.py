"""Violations of the work regulation: one line per violation, with the penalty in days of pay.

Days, never money: the days are what the regulation says and what was signed off; the
pound figure is the wage over again (house rule 10) and stays with the payroll report.
"""
from odoo import _, fields, models


class RetailReportViolation(models.TransientModel):
    _name = 'retail.report.violation'
    _inherit = 'retail.report.wizard'
    _description = "Violations Report"
    _report_xmlid = 'retail_reports.action_report_violation'
    _report_title = "Violations Report"
    _source_model = 'retail.violation'

    status = fields.Selection(
        [('approved', "Approved only"), ('open', "Approved and still waiting")],
        string="Violations", default='approved', required=True)

    def _sheet(self):
        states = ('approved',) if self.status == 'approved' else ('draft', 'to_approve', 'approved')
        violations = self._reader('retail.violation').search(
            [('date', '>=', self.date_from), ('date', '<=', self.date_to),
             ('state', 'in', states)] + self._employee_domain(department_field='department_id'),
            order='date, id')
        rows = []
        for violation in violations:
            employee = violation.employee_id.sudo()
            rows.append({
                '_branch': violation.sudo().department_id or employee.department_id, 'name': employee.name,
                'date': violation.date, 'violation': self._label(violation, 'violation_type'),
                'penalty': violation.penalty_summary or '',
                'days': violation.hr_days if violation.penalty_days_by_hr
                else violation.penalty_days,
                'state': self._label(violation, 'state'),
            })
        groups, totals = self._group_rows(rows, ['days'])
        for group in groups:
            group['rows'].sort(key=lambda row: (row['date'], row['name']))
        totals = totals or {}
        return {
            'title': _("Violations Report"),
            'department_line': _("Human Resources - Violations"),
            'filters': [self._period_filter(), *self._scope_filters(),
                        (_("Violations"), self._label(self, 'status'))],
            'cards': [
                {'label': _("Violations"), 'value': len(rows)},
                {'label': _("Employees"), 'value': len(violations.employee_id)},
                {'label': _("Days of pay deducted"),
                 'value': '%g' % round(totals.get('days', 0), 2)},
            ],
            'columns': [
                {'key': 'date', 'label': _("Date"), 'kind': 'date'},
                {'key': 'name', 'label': _("Employee"), 'kind': 'text'},
                {'key': 'violation', 'label': _("Violation"), 'kind': 'text'},
                {'key': 'penalty', 'label': _("Penalty"), 'kind': 'text'},
                {'key': 'days', 'label': _("Days Deducted"), 'kind': 'number'},
                {'key': 'state', 'label': _("Status"), 'kind': 'text'},
            ],
            'groups': groups, 'totals': totals or None,
            'empty': _("No violations in this period."),
        }


class ReportViolation(models.AbstractModel):
    _name = 'report.retail_reports.report_violation'
    _inherit = 'retail.report.parser'
    _description = "Violations Report Values"
    _wizard_model = 'retail.report.violation'
