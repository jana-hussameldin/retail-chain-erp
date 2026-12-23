"""Permissions: every permission to arrive late or leave early in the period, one line each, with
the minutes asked for.

Opened to the roles
ar_attendance lets read every branch's permissions (HR, operations, the General Manager, senior
management); not to finance or the branch accountant, who hold no rule on them. What a lateness or
a permission costs is the payroll's and is not read here.
"""
from odoo import _, fields, models


class RetailReportPermission(models.TransientModel):
    _name = 'retail.report.permission'
    _inherit = 'retail.report.wizard'
    _description = "Permissions Report"
    _report_xmlid = 'retail_reports.action_report_permission'
    _report_title = "Permissions Report"
    _source_model = 'retail.attendance.permission'

    status = fields.Selection(
        [('approved', "Approved only"), ('all', "Approved, requested and refused")],
        string="Permissions", default='approved', required=True,
        help="Only an approved permission covers its day; a requested one waits for HR and a "
             "refused one covers nothing.")
    kind = fields.Selection(
        [('all', "Every kind"), ('late', "Arriving late"), ('early', "Leaving early"),
         ('both', "Both")],
        string="Kind", default='all', required=True)

    def _sheet(self):
        domain = [('date', '>=', self.date_from), ('date', '<=', self.date_to)]
        if self.status == 'approved':
            domain.append(('state', '=', 'approved'))
        if self.kind != 'all':
            domain.append(('kind', '=', self.kind))
        permissions = self._reader('retail.attendance.permission').search(
            domain + self._employee_domain(department_field='department_id'), order='date, id')
        rows = []
        by_kind = dict.fromkeys(('late', 'early', 'both'), 0)
        for permission in permissions:
            employee = permission.employee_id.sudo()
            by_kind[permission.kind] += 1
            rows.append({
                # The branch on the day, as the attendance files it: a transfer since then leaves
                # the permission with the branch that granted it.
                '_branch': permission.sudo().department_id or employee.department_id,
                'name': employee.name, 'job': employee.job_id.name or employee.job_title or '',
                'date': permission.date, 'kind': self._label(permission, 'kind'),
                'minutes': permission.minutes, 'reason': permission.reason or '',
                'state': self._label(permission, 'state'),
            })
        groups, totals = self._group_rows(rows, ['minutes'])
        for group in groups:
            group['rows'].sort(key=lambda row: (row['date'], row['name']))
        totals = totals or {}
        kinds = dict(self.env['retail.attendance.permission']._fields['kind']
                     ._description_selection(self.env))
        notes = [_("Minutes are what the employee asked for. A permission recorded without them "
                   "shows a dash: the branch policy's own limit applies to it.")]
        if self.status == 'all':
            notes.append(_("Every status is listed and counted; only an approved permission "
                           "covers its day."))
        return {
            'title': _("Permissions Report"),
            'department_line': _("Human Resources - Attendance"),
            'filters': [self._period_filter(), *self._scope_filters(),
                        (_("Permissions"), self._label(self, 'status')),
                        (_("Kind"), self._label(self, 'kind'))],
            'cards': [
                {'label': _("Permissions"), 'value': len(rows)},
                {'label': _("Hours asked for"),
                 'value': '%g' % round(totals.get('minutes', 0) / 60.0, 2)},
            ] + [{'label': kinds[key], 'value': by_kind[key]} for key in ('late', 'early', 'both')],
            'columns': [
                {'key': 'date', 'label': _("Date"), 'kind': 'date'},
                {'key': 'name', 'label': _("Employee"), 'kind': 'text'},
                {'key': 'job', 'label': _("Job"), 'kind': 'text'},
                {'key': 'kind', 'label': _("Kind"), 'kind': 'text'},
                {'key': 'minutes', 'label': _("Minutes"), 'kind': 'number'},
                {'key': 'reason', 'label': _("Reason"), 'kind': 'text'},
                {'key': 'state', 'label': _("Status"), 'kind': 'text'},
            ],
            'groups': groups, 'totals': totals or None,
            'empty': _("No permissions in this period."),
            'notes': notes,
        }


class ReportPermission(models.AbstractModel):
    _name = 'report.retail_reports.report_permission'
    _inherit = 'retail.report.parser'
    _description = "Permissions Report Values"
    _wizard_model = 'retail.report.permission'
