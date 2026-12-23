"""Leave: the approved days each person took in the period, by type.

The annual balance is printed for the roles that read a person's file (HR, the General Manager,
senior management) and left out for anybody else (docs/reference/25-retail-reports.md).
"""
from odoo import _, fields, models


class RetailReportLeave(models.TransientModel):
    _name = 'retail.report.leave'
    _inherit = 'retail.report.wizard'
    _description = "Leave Report"
    _report_xmlid = 'retail_reports.action_report_leave'
    _report_title = "Leave Report"
    _source_model = 'hr.leave'

    leave_type_ids = fields.Many2many(
        'hr.leave.type', string="Leave Types", help="Only these types. Empty means every type.")
    show_balance = fields.Boolean(
        string="Annual Balance", default=True,
        help="Prints each person's annual leave left on the last day of the period.")

    def _sheet(self):
        # The branch the leave was taken in, stamped on it when it was made: by today's branch a
        # transfer moved past leave onto the new branch's sheet.
        domain = [('state', '=', 'validate'),
                  ('request_date_from', '<=', self.date_to),
                  ('request_date_to', '>=', self.date_from),
                  *self._employee_domain(department_field='department_id')]
        if self.leave_type_ids:
            domain.append(('holiday_status_id', 'in', self.leave_type_ids.ids))
        leaves = self._reader('hr.leave').search(domain, order='request_date_from')
        types = leaves.holiday_status_id.sudo().sorted('name')
        type_keys = {kind.id: 'type_%s' % kind.id for kind in types}
        with_balance = self.show_balance and self._may_read_personal()
        people = {}
        for leave in leaves:
            employee = leave.employee_id.sudo()
            branch = leave.sudo().department_id or employee.department_id
            row = people.setdefault((employee.id, branch.id), {
                '_branch': branch, '_employee': employee, 'name': employee.name,
                'job': employee.job_id.name or employee.job_title or '', 'requests': 0,
                'days': 0.0, **dict.fromkeys(type_keys.values(), 0.0)})
            row['requests'] += 1
            row['days'] += leave.number_of_days
            row[type_keys[leave.holiday_status_id.id]] += leave.number_of_days
        on = min(self.date_to, fields.Date.context_today(self))
        for row in people.values():
            employee = row.pop('_employee')
            if with_balance:
                balance = employee._retail_annual_balance_on(on)
                row['balance'] = '-' if balance is None else '%g' % round(balance, 2)
        keys = ['requests', 'days'] + list(type_keys.values())
        groups, totals = self._group_rows(list(people.values()), keys)
        columns = [
            {'key': 'name', 'label': _("Employee"), 'kind': 'text'},
            {'key': 'job', 'label': _("Job"), 'kind': 'text'},
        ] + [{'key': type_keys[kind.id], 'label': kind.name, 'kind': 'number'}
             for kind in types] + [
            {'key': 'days', 'label': _("Total Days"), 'kind': 'number'},
        ]
        if with_balance:
            columns.append({'key': 'balance', 'label': _("Annual Balance"), 'kind': 'text'})
        totals = totals or {}
        return {
            'title': _("Leave Report"),
            'department_line': _("Human Resources - Leave"),
            'filters': [self._period_filter(), *self._scope_filters(),
                        (_("Leave types"), ", ".join(self.leave_type_ids.sudo().mapped('name'))
                         or _("All types"))],
            'cards': [
                {'label': _("Employees"), 'value': len(leaves.employee_id)},
                {'label': _("Approved requests"), 'value': totals.get('requests', 0)},
                {'label': _("Days of leave"), 'value': '%g' % round(totals.get('days', 0), 2)},
            ],
            'columns': columns, 'groups': groups, 'totals': totals or None,
            'empty': _("No approved leave in this period."),
            'notes': [_("Approved leave only, counted in full when it overlaps the period. The "
                        "balance is the annual leave left on the last day of the period.")]
            if with_balance else [_("Approved leave only, counted in full when it overlaps the "
                                    "period.")],
        }


class ReportLeave(models.AbstractModel):
    _name = 'report.retail_reports.report_leave'
    _inherit = 'retail.report.parser'
    _description = "Leave Report Values"
    _wizard_model = 'retail.report.leave'
