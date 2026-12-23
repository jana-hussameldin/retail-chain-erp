"""Travel allowances: every journey claimed in the period and what it is paid.

Money from the first column to the last, so no branch role prints it (house rule 10): HR, the
operations manager who approves the journeys, finance, the General Manager and senior management.
"""
from odoo import _, fields, models


class RetailReportTravel(models.TransientModel):
    _name = 'retail.report.travel'
    _inherit = 'retail.report.wizard'
    _description = "Travel Allowances Report"
    _report_xmlid = 'retail_reports.action_report_travel'
    _report_title = "Travel Allowances Report"
    _source_model = 'retail.travel.allowance.request'

    status = fields.Selection(
        [('owed', "Approved and paid"), ('open', "Submitted, approved and paid")],
        string="Requests", default='owed', required=True,
        help="Approved and paid requests are what the company owes or has paid; submitted ones "
             "still wait for the operations manager.")

    def _sheet(self):
        states = ('approved', 'paid') if self.status == 'owed' \
            else ('submitted', 'approved', 'paid')
        # The branch the request was made in, as the overtime report does: by today's branch a
        # transfer moved past journeys onto the new branch's sheet.
        requests = self._reader('retail.travel.allowance.request').search(
            [('date_from', '<=', self.date_to), ('date_to', '>=', self.date_from),
             ('state', 'in', states)] + self._employee_domain(department_field='department_id'),
            order='date_from, id')
        rows = []
        for request in requests:
            employee = request.employee_id.sudo()
            if request.travel_type == 'branch':
                route = "%s - %s" % (request.from_department_id.sudo().name or '',
                                     request.to_department_id.sudo().name or '')
            else:
                route = request.governorate_id.sudo().display_name or ''
            rows.append({
                '_branch': request.sudo().department_id or employee.department_id,
                'name': employee.name,
                'date': request.date_from, 'kind': self._label(request, 'travel_type'),
                'route': route, 'days': request.days, 'amount': request.total_amount,
                'state': self._label(request, 'state'),
            })
        groups, totals = self._group_rows(rows, ['days', 'amount'])
        for group in groups:
            group['rows'].sort(key=lambda row: (row['date'], row['name']))
        totals = totals or {}
        return {
            'title': _("Travel Allowances Report"),
            'department_line': _("Human Resources - Travel"),
            'filters': [self._period_filter(), *self._scope_filters(),
                        (_("Requests"), self._label(self, 'status'))],
            'cards': [
                {'label': _("Requests"), 'value': len(rows)},
                {'label': _("Days away"), 'value': totals.get('days', 0)},
                {'label': _("Total allowances"), 'value': totals.get('amount', 0.0),
                 'kind': 'money'},
            ],
            'columns': [
                {'key': 'date', 'label': _("From"), 'kind': 'date'},
                {'key': 'name', 'label': _("Employee"), 'kind': 'text'},
                {'key': 'kind', 'label': _("Journey"), 'kind': 'text'},
                {'key': 'route', 'label': _("Route"), 'kind': 'text'},
                {'key': 'days', 'label': _("Days"), 'kind': 'number'},
                {'key': 'amount', 'label': _("Amount"), 'kind': 'money'},
                {'key': 'state', 'label': _("Status"), 'kind': 'text'},
            ],
            'groups': groups, 'totals': totals or None,
            'empty': _("No travel allowances in this period."),
            'signatures': [_("Prepared by"), _("Operations Manager"), _("Accounts Manager"),
                           _("General Manager")],
        }


class ReportTravel(models.AbstractModel):
    _name = 'report.retail_reports.report_travel'
    _inherit = 'retail.report.parser'
    _description = "Travel Allowances Report Values"
    _wizard_model = 'retail.report.travel'
