"""Consecutive absence: every run of working days absent in a row (ar_leave's
retail.absence.streak) that overlaps the period, with what was decided about it.

Nothing about pay: the deduction an absence brings is the payroll's and is not read here. Opened to
the role ar_leave lets read the runs (HR): the General Manager, senior management and
operations hold no access to them, and a report never reads wider than its source -- unless the
owner gives an account the report's own group, which opens it to a role that reads
every branch and to nobody else.
"""
from odoo import _, fields, models


class RetailReportAbsenceStreak(models.TransientModel):
    _name = 'retail.report.absence.streak'
    _inherit = 'retail.report.wizard'
    _description = "Consecutive Absence Report"
    _report_xmlid = 'retail_reports.action_report_absence_streak'
    _report_title = "Consecutive Absence Report"
    _source_model = 'retail.absence.streak'
    _access_group = 'retail_reports.group_report_absence_streak'

    decision = fields.Selection(
        [('all', "Decided and still to decide"), ('open', "Still to decide"),
         ('decided', "Decided")],
        string="Runs", default='all', required=True)

    def _decision_label(self, streak):
        label = self._label(streak, 'state')
        leave_type = streak.state == 'leave' and streak.sudo().leave_id.holiday_status_id
        return "%s (%s)" % (label, leave_type.name) if leave_type else label

    def _sheet(self):
        domain = [('date_from', '<=', self.date_to), ('date_to', '>=', self.date_from)]
        if self.decision == 'open':
            domain.append(('state', '=', 'open'))
        elif self.decision == 'decided':
            domain.append(('state', '!=', 'open'))
        Streak = self._reader('retail.absence.streak')
        streaks = Streak.search(
            domain + self._employee_domain(department_field='department_id'),
            order='date_from, id')
        rows = []
        for streak in streaks:
            employee = streak.employee_id.sudo()
            handled_on = streak.handled_on and fields.Datetime.context_timestamp(
                self, streak.handled_on).date()
            rows.append({
                # The branch on the first day absent: a transfer since then leaves the run with
                # the branch it happened at.
                '_branch': streak.sudo().department_id or employee.department_id,
                'name': employee.name, 'job': employee.job_id.name or employee.job_title or '',
                'date_from': streak.date_from, 'date_to': streak.date_to,
                'days': streak.day_count, 'decision': self._decision_label(streak),
                'handled_by': streak.handled_by.sudo().name or '', 'handled_on': handled_on,
            })
        groups, totals = self._group_rows(rows, ['days'])
        for group in groups:
            group['rows'].sort(key=lambda row: (row['date_from'], row['name']))
        totals = totals or {}
        return {
            'title': _("Consecutive Absence Report"),
            'department_line': _("Human Resources - Attendance"),
            'filters': [self._period_filter(), *self._scope_filters(),
                        (_("Runs"), self._label(self, 'decision'))],
            'cards': [
                {'label': _("Runs of absence"), 'value': len(rows)},
                {'label': _("Employees"), 'value': len(streaks.employee_id)},
                {'label': _("Working days absent"), 'value': totals.get('days', 0)},
                {'label': _("Still to decide"),
                 'value': len(streaks.filtered(lambda s: s.state == 'open'))},
            ],
            'columns': [
                {'key': 'name', 'label': _("Employee"), 'kind': 'text'},
                {'key': 'job', 'label': _("Job"), 'kind': 'text'},
                {'key': 'date_from', 'label': _("First Absence"), 'kind': 'date'},
                {'key': 'date_to', 'label': _("Last Absence"), 'kind': 'date'},
                {'key': 'days', 'label': _("Working Days Absent"), 'kind': 'number'},
                {'key': 'decision', 'label': _("Decision"), 'kind': 'text'},
                {'key': 'handled_by', 'label': _("Decided By"), 'kind': 'text'},
                {'key': 'handled_on', 'label': _("Decided On"), 'kind': 'date'},
            ],
            'groups': groups, 'totals': totals or None,
            'empty': _("No runs of absence in this period."),
            'notes': [
                _("A run is %(days)s or more working days absent in a row with no approved "
                  "excuse; rest days neither break it nor count in it.",
                  days=Streak._retail_threshold()),
                _("A run is listed whole when any of its days falls in the period, and its "
                  "working days are counted whole too."),
            ],
        }


class ReportAbsenceStreak(models.AbstractModel):
    _name = 'report.retail_reports.report_absence_streak'
    _inherit = 'retail.report.parser'
    _description = "Consecutive Absence Report Values"
    _wizard_model = 'retail.report.absence.streak'
