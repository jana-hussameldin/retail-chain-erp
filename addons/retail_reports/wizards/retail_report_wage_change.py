"""Wage changes: every change made to a wage in the period -- the old and the new figure, the
difference, the contract it is written on and whether it was approved.

Pay from the first figure to the last (house rule 10), so the readers are exactly those of
retail.wage.change itself: HR, the General Manager and senior management. The finance
manager reads today's wage on the contract but holds no access line on the changes, operations
and the branch roles read neither, and a printed sheet must not reach further than its screen.
The owner opens it further himself with the report's own group: to a role that reads
every branch, such as finance; never to a branch role (house rule 10), group or not.
"""
from odoo import _, fields, models


class RetailReportWageChange(models.TransientModel):
    _name = 'retail.report.wage.change'
    _inherit = 'retail.report.wizard'
    _description = "Wage Changes Report"
    _report_xmlid = 'retail_reports.action_report_wage_change'
    _report_title = "Wage Changes Report"
    _source_model = 'retail.wage.change'
    _access_group = 'retail_reports.group_report_wage_change'

    status = fields.Selection(
        [('approved', "Approved only"), ('all', "Including waiting and refused")],
        string="Changes", default='approved', required=True,
        help="HR's own change applies at once; one made by anybody else keeps the old wage on "
             "the contract until HR approves it.")

    def _sheet(self):
        start, end = self._utc_bounds()
        # The wage alone: the same changes now hold the transport allowance too, and its figures
        # read as a wage would skew the difference and the percent.
        domain = [('create_date', '>=', start), ('create_date', '<', end),
                  ('field_name', '=', 'wage')]
        if self.status == 'approved':
            domain.append(('gm_state', '=', 'approved'))
        # The department on the contract the wage is written on, which a transfer since then
        # leaves where it was.
        changes = self._reader('retail.wage.change').search(
            domain + self._employee_domain(department_field='version_id.department_id'),
            order='create_date, id')
        rows = []
        for change in changes:
            version = change.version_id.sudo()
            employee = change.employee_id.sudo()
            difference = change.new_wage - change.old_wage
            rows.append({
                '_branch': version.department_id or employee.department_id,
                'name': employee.name,
                'date': fields.Date.context_today(self, change.create_date),
                'job': (version.job_id or employee.job_id).name or '',
                'old': change.old_wage, 'new': change.new_wage, 'difference': difference,
                'percent': round(difference / change.old_wage * 100, 1)
                if change.old_wage else None,
                'version_from': version.date_version,
                'asked_by': change.gm_requested_by_id.sudo().name or change.create_uid.sudo().name,
                'state': self._label(change, 'gm_state') or _("Waiting for approval"),
                'note': change.gm_note or '',
            })
        groups, totals = self._group_rows(rows, ['old', 'new', 'difference'])
        for group in groups:
            group['rows'].sort(key=lambda row: (row['date'], row['name']))
        approved = changes.filtered(lambda change: change.gm_state == 'approved')
        # HR's own change applies at once and is listed as approved, so the only figure left out is
        # a wage typed where there was none.
        notes = [_("A wage entered where there was none is not listed: that is the file being "
                   "completed, not a change."),
                 _("An approved change is written on the contract shown, from the date that "
                   "contract starts; a payslip already confirmed keeps what it paid.")]
        if self.status == 'all':
            notes.append(_("The totals add every line shown, waiting and refused included; the "
                           "card counts only approved changes."))
        return {
            'title': _("Wage Changes Report"),
            'department_line': _("Human Resources - Payroll"),
            'filters': [self._period_filter(), *self._scope_filters(),
                        (_("Changes"), self._label(self, 'status'))],
            'cards': [
                {'label': _("Changes"), 'value': len(rows)},
                {'label': _("Employees"), 'value': len(changes.employee_id)},
                {'label': _("Monthly increase approved"),
                 'value': sum(c.new_wage - c.old_wage for c in approved), 'kind': 'money'},
                {'label': _("Waiting for approval"),
                 'value': len(changes.filtered(lambda change: change.gm_state == 'pending'))},
            ],
            'columns': [
                {'key': 'date', 'label': _("Asked on"), 'kind': 'date'},
                {'key': 'name', 'label': _("Employee"), 'kind': 'text'},
                {'key': 'job', 'label': _("Job Position"), 'kind': 'text'},
                {'key': 'old', 'label': _("Old Wage"), 'kind': 'money'},
                {'key': 'new', 'label': _("New Wage"), 'kind': 'money'},
                {'key': 'difference', 'label': _("Difference"), 'kind': 'money'},
                # 'number', not 'delta': the Excel copy writes only text, number, money and date.
                {'key': 'percent', 'label': _("Change %"), 'kind': 'number'},
                {'key': 'version_from', 'label': _("Contract From"), 'kind': 'date'},
                {'key': 'asked_by', 'label': _("Changed by"), 'kind': 'text'},
                {'key': 'state', 'label': _("Status"), 'kind': 'text'},
                {'key': 'note', 'label': _("Approver's Note"), 'kind': 'text'},
            ],
            'groups': groups, 'totals': totals or None,
            'empty': _("No wage was changed in this period."),
            'notes': notes,
        }


class ReportWageChange(models.AbstractModel):
    _name = 'report.retail_reports.report_wage_change'
    _inherit = 'retail.report.parser'
    _description = "Wage Changes Report Values"
    _wizard_model = 'retail.report.wage.change'
