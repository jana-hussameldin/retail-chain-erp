"""Resignations and clearance: every notice given in the period, the last working day it names,
where it stands, and what the person still has to hand back before HR clears them (clauses 25 and
27 of the work regulation).

A resignation is a person's file, so the same three roles as the Departures report read it: HR,
the General Manager and senior management.

No amount is printed: what is owed on leaving is the final settlement's, and the end-of-service
bonus has no rule yet (house rule 8). The settlement date is clause 25's, the 10th after the financial month of the
last working day, as the resignation itself stores it.
"""
from odoo import _, fields, models
from odoo.exceptions import AccessError


class RetailReportResignation(models.TransientModel):
    _name = 'retail.report.resignation'
    _inherit = 'retail.report.wizard'
    _description = "Resignations and Clearance Report"
    _report_xmlid = 'retail_reports.action_report_resignation'
    _report_title = "Resignations and Clearance Report"
    _source_model = 'retail.resignation'

    status = fields.Selection(
        [('given', "Given (withdrawn left out)"), ('pending', "Still to clear"),
         ('all', "All, drafts and withdrawn included")],
        string="Resignations", default='given', required=True,
        help="Still to clear: submitted or accepted, and the person not yet signed off by HR.")

    def _check_source(self):
        super()._check_source()
        # A printed register of them is a person's file.
        if not self._may_read_personal() and not self._given_every_report():
            raise AccessError(_("Resignations are read by HR and senior management only."))

    def _states(self):
        return {'given': ('submitted', 'accepted', 'cleared'),
                'pending': ('submitted', 'accepted'),
                'all': ('draft', 'submitted', 'accepted', 'cleared', 'cancelled')}[self.status]

    def _sheet(self):
        resignations = self._reader('retail.resignation').search(
            [('submitted_on', '>=', self.date_from), ('submitted_on', '<=', self.date_to),
             ('state', 'in', self._states())]
            + self._employee_domain(department_field='department_id'),
            order='submitted_on, id')
        today = fields.Date.context_today(self)
        rows = []
        for resignation in resignations:
            employee = resignation.employee_id.sudo()
            custody = resignation.custody_ids
            out = custody.filtered(lambda item: not item.returned)
            row = {
                '_branch': resignation.department_id or employee.department_id,
                'name': employee.name,
                'job': employee.job_id.name or employee.job_title or '',
                'given': resignation.submitted_on, 'last': resignation.last_working_day,
                'settlement': resignation.settlement_date,
                'state': self._label(resignation, 'state'),
                'items': len(custody), 'out': len(out),
                'outstanding': ", ".join(out.mapped('name')),
            }
            # Past the last day and still holding something: what HR chases first.
            if out and resignation.state in ('submitted', 'accepted') \
                    and resignation.last_working_day < today:
                row['_tone'] = 'bad'
            rows.append(row)
        groups, totals = self._group_rows(rows, ['items', 'out'])
        for group in groups:
            group['rows'].sort(key=lambda row: (row['given'], row['name']))
        totals = totals or {}
        accepted = resignations.filtered(lambda r: r.state == 'accepted')
        return {
            'title': _("Resignations and Clearance Report"),
            'filters': [self._period_filter(), *self._scope_filters(),
                        (_("Resignations"), self._label(self, 'status'))],
            'cards': [
                {'label': _("Resignations"), 'value': len(rows)},
                {'label': _("Accepted, waiting for clearance"), 'value': len(accepted)},
                {'label': _("Cleared"),
                 'value': len(resignations.filtered(lambda r: r.state == 'cleared'))},
                {'label': _("Custody items still out"), 'value': totals.get('out', 0),
                 'tone': 'bad' if totals.get('out') else None},
            ],
            'columns': [
                {'key': 'name', 'label': _("Employee"), 'kind': 'text'},
                {'key': 'job', 'label': _("Job"), 'kind': 'text'},
                {'key': 'given', 'label': _("Notice Given"), 'kind': 'date'},
                {'key': 'last', 'label': _("Last Working Day"), 'kind': 'date'},
                {'key': 'settlement', 'label': _("Settlement On"), 'kind': 'date'},
                {'key': 'state', 'label': _("Status"), 'kind': 'text'},
                {'key': 'items', 'label': _("Custody Items"), 'kind': 'number'},
                {'key': 'out', 'label': _("Still Out"), 'kind': 'number'},
                {'key': 'outstanding', 'label': _("Items Still Out"), 'kind': 'text'},
            ],
            'groups': groups, 'totals': totals or None,
            'empty': _("No resignations in this period."),
            'notes': [_("Counted by the day the notice was given. Clause 27: everything in the "
                        "person's custody is handed back before HR clears them; a line in red is "
                        "past its last working day with something still out. The settlement date "
                        "is clause 25's, the 10th after the financial month of the last working "
                        "day; the amounts are the final settlement's and are not printed here.")],
            'signatures': [_("Prepared by"), _("HR Manager"), _("General Manager")],
        }


class ReportResignation(models.AbstractModel):
    _name = 'report.retail_reports.report_resignation'
    _inherit = 'retail.report.parser'
    _description = "Resignations and Clearance Report Values"
    _wizard_model = 'retail.report.resignation'
