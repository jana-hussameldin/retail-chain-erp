"""Departures: who left in the period, from which branch, and why.

Who left and when is HR's own data: HR, the General Manager and senior management read it, the
same three the analytics People page opens to. The departure date is a field of HR officers only,
so the General Manager could not even search on it as himself; the report checks the role first
and then reads with sudo, limited to the scope chosen on the wizard.
"""
from odoo import _, models
from odoo.exceptions import AccessError
from odoo.addons.ar_hr.models.hr_employee import without_watch_only

DEPARTURE_READERS = ('base.group_system', 'hr.group_hr_user', 'ar_hr.group_ceo',
                     'ar_hr.group_executive_viewer')


class RetailReportDeparture(models.TransientModel):
    _name = 'retail.report.departure'
    _inherit = 'retail.report.wizard'
    _description = "Departures Report"
    _report_xmlid = 'retail_reports.action_report_departure'
    _report_title = "Departures Report"

    def _check_source(self):
        if not self._has_any(DEPARTURE_READERS) and not self._given_every_report():
            raise AccessError(_("Departures are read by HR and senior management only."))

    def _sheet(self):
        left = self.env['hr.employee'].sudo().with_context(active_test=False).search(
            without_watch_only(self.env, [
                ('departure_date', '>=', self.date_from), ('departure_date', '<=', self.date_to),
                ('retail_is_executive', '=', False)] + self._employee_domain(field=None)),
            order='departure_date')
        rows = []
        reasons = {}
        for employee in left:
            reason = employee.departure_reason_id.name or _("Not given")
            reasons[reason] = reasons.get(reason, 0) + 1
            start = employee._retail_employment_window()[0]
            rows.append({
                '_branch': employee.department_id, 'name': employee.name,
                'code': employee.employee_code or '',
                'job': employee.job_id.name or employee.job_title or '',
                'hired': start or '', 'left': employee.departure_date, 'reason': reason,
                'months': round((employee.departure_date - start).days / 30.44, 1)
                if start and start <= employee.departure_date else '',
            })
        groups, _totals = self._group_rows(rows)
        for group in groups:
            group['rows'].sort(key=lambda row: (row['left'], row['name']))
            group['subtotal'] = {'name': _("%(count)s left", count=len(group['rows']))}
        return {
            'title': _("Departures Report"),
            'filters': [self._period_filter(), *self._scope_filters()],
            'cards': [{'label': _("People who left"), 'value': len(rows)}] + [
                {'label': reason, 'value': count}
                for reason, count in sorted(reasons.items(), key=lambda item: -item[1])[:4]],
            'columns': [
                {'key': 'code', 'label': _("Code"), 'kind': 'text'},
                {'key': 'name', 'label': _("Employee"), 'kind': 'text'},
                {'key': 'job', 'label': _("Job"), 'kind': 'text'},
                {'key': 'hired', 'label': _("Hired On"), 'kind': 'date'},
                {'key': 'left', 'label': _("Last Day"), 'kind': 'date'},
                {'key': 'months', 'label': _("Months of Service"), 'kind': 'number'},
                {'key': 'reason', 'label': _("Reason"), 'kind': 'text'},
            ],
            'groups': groups,
            'empty': _("Nobody left in this period."),
            'signatures': [_("Prepared by"), _("HR Manager"), _("General Manager")],
        }


class ReportDeparture(models.AbstractModel):
    _name = 'report.retail_reports.report_departure'
    _inherit = 'retail.report.parser'
    _description = "Departures Report Values"
    _wizard_model = 'retail.report.departure'
