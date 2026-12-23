"""Applicants: the applications received in the period, by job, and where each one stands.

Open to Recruitment's own users (every HR officer is one), and to the General Manager and senior
management, whom ar_recruitment lets read every application. The report
follows that access, it does not widen it.
"""
from odoo import _, fields, models


class RetailReportApplicant(models.TransientModel):
    _name = 'retail.report.applicant'
    _inherit = 'retail.report.wizard'
    _description = "Applicants Report"
    _report_xmlid = 'retail_reports.action_report_applicant'
    _report_title = "Applicants Report"
    _source_model = 'hr.applicant'

    job_ids = fields.Many2many('hr.job', string="Jobs",
                               help="Only these jobs. Empty means every job.")
    status = fields.Selection(
        [('all', "Every application"), ('ongoing', "Ongoing"), ('hired', "Hired"),
         ('refused', "Refused")],
        string="Status", default='all', required=True)

    def _sheet(self):
        start, end = self._utc_bounds()
        domain = [('create_date', '>=', start), ('create_date', '<', end)]
        if self.department_ids:
            domain.append(('department_id', 'in',
                           self.department_ids.sudo()._retail_subtree().ids))
        if self.job_ids:
            domain.append(('job_id', 'in', self.job_ids.ids))
        if self.status != 'all':
            domain.append(('application_status', '=', self.status))
        applicants = self._reader('hr.applicant').search(domain, order='create_date, id')
        rows, by_status = [], {}
        for applicant in applicants:
            status = self._label(applicant, 'application_status')
            by_status[status] = by_status.get(status, 0) + 1
            rows.append({
                '_branch': applicant.department_id, 'name': applicant.partner_name
                or applicant.display_name, 'date': fields.Date.context_today(
                    self, applicant.create_date),
                'job': applicant.job_id.sudo().name or '',
                'stage': applicant.stage_id.sudo().name or '', 'status': status,
            })
        groups, _totals = self._group_rows(rows)
        for group in groups:
            group['rows'].sort(key=lambda row: (row['date'], row['name']))
            group['subtotal'] = {'name': _("%(count)s applications", count=len(group['rows']))}
        return {
            'title': _("Applicants Report"),
            'department_line': _("Human Resources - Recruitment"),
            'filters': [self._period_filter(),
                        (_("Branches"), ", ".join(self.department_ids.sudo().mapped('name'))
                         or _("All branches")),
                        (_("Jobs"), ", ".join(self.job_ids.sudo().mapped('name')) or _("All jobs")),
                        (_("Status"), self._label(self, 'status'))],
            'cards': [{'label': _("Applications"), 'value': len(rows)}] + [
                {'label': status, 'value': count} for status, count in sorted(by_status.items())],
            'columns': [
                {'key': 'date', 'label': _("Received"), 'kind': 'date'},
                {'key': 'name', 'label': _("Applicant"), 'kind': 'text'},
                {'key': 'job', 'label': _("Job"), 'kind': 'text'},
                {'key': 'stage', 'label': _("Stage"), 'kind': 'text'},
                {'key': 'status', 'label': _("Status"), 'kind': 'text'},
            ],
            'groups': groups,
            'empty': _("No applications in this period."),
            'signatures': [_("Prepared by"), _("HR Manager")],
        }


class ReportApplicant(models.AbstractModel):
    _name = 'report.retail_reports.report_applicant'
    _inherit = 'retail.report.parser'
    _description = "Applicants Report Values"
    _wizard_model = 'retail.report.applicant'
