"""Official errands: every errand that falls in the period, one line each, with its days inside
the period, where to and why.

Opened to the roles
ar_attendance lets read every branch's errands (HR, operations, the General Manager, senior
management); finance and the branch accountant hold no rule on them. Nothing here is paid: an
errand only keeps a day from being judged as an absence.
"""
from odoo import _, fields, models


class RetailReportMission(models.TransientModel):
    _name = 'retail.report.mission'
    _inherit = 'retail.report.wizard'
    _description = "Official Errands Report"
    _report_xmlid = 'retail_reports.action_report_mission'
    _report_title = "Official Errands Report"
    _source_model = 'retail.attendance.mission'

    status = fields.Selection(
        [('recorded', "Recorded only"), ('all', "Recorded, requested and cancelled")],
        string="Errands", default='recorded', required=True,
        help="Only a recorded errand covers its days; a requested one waits for HR and a "
             "cancelled one covers nothing.")
    extent = fields.Selection(
        [('all', "Full and half days"), ('full', "Full days only"), ('half', "Half days only")],
        string="Extent", default='all', required=True)

    def _days_in_period(self, mission):
        if mission.mission_type == 'half':
            return 0.5
        first = max(mission.date_from, self.date_from)
        last = min(mission.date_to, self.date_to)
        return (last - first).days + 1

    def _sheet(self):
        domain = [('date_from', '<=', self.date_to), ('date_to', '>=', self.date_from)]
        if self.status == 'recorded':
            domain.append(('state', '=', 'recorded'))
        if self.extent != 'all':
            domain.append(('mission_type', '=', self.extent))
        missions = self._reader('retail.attendance.mission').search(
            domain + self._employee_domain(department_field='department_id'),
            order='date_from, id')
        halves = {'first_half': _("Half day, first half"),
                  'second_half': _("Half day, second half")}
        rows = []
        for mission in missions:
            employee = mission.employee_id.sudo()
            rows.append({
                # The branch on the errand's first day: a transfer since then leaves it with the
                # branch that sent him.
                '_branch': mission.sudo().department_id or employee.department_id,
                'name': employee.name, 'date_from': mission.date_from,
                'date_to': mission.date_to,
                'extent': halves.get(mission.half_period) if mission.mission_type == 'half'
                else self._label(mission, 'mission_type'),
                'days': self._days_in_period(mission),
                'destination': mission.destination or '', 'reason': mission.reason or '',
                'state': self._label(mission, 'state'),
            })
        groups, totals = self._group_rows(rows, ['days'])
        for group in groups:
            group['rows'].sort(key=lambda row: (row['date_from'], row['name']))
        totals = totals or {}
        notes = [_("Days are the errand's calendar days inside the period; a half-day errand "
                   "counts as half a day.")]
        if self.status == 'all':
            notes.append(_("Every status is listed and counted; only a recorded errand covers "
                           "its days."))
        return {
            'title': _("Official Errands Report"),
            'department_line': _("Human Resources - Attendance"),
            'filters': [self._period_filter(), *self._scope_filters(),
                        (_("Errands"), self._label(self, 'status')),
                        (_("Extent"), self._label(self, 'extent'))],
            'cards': [
                {'label': _("Errands"), 'value': len(rows)},
                {'label': _("Employees"), 'value': len(missions.employee_id)},
                {'label': _("Days on errand"), 'value': '%g' % round(totals.get('days', 0), 2)},
                {'label': _("Half-day errands"),
                 'value': len(missions.filtered(lambda m: m.mission_type == 'half'))},
            ],
            'columns': [
                {'key': 'date_from', 'label': _("From"), 'kind': 'date'},
                {'key': 'date_to', 'label': _("To"), 'kind': 'date'},
                {'key': 'name', 'label': _("Employee"), 'kind': 'text'},
                {'key': 'extent', 'label': _("Extent"), 'kind': 'text'},
                {'key': 'days', 'label': _("Days"), 'kind': 'number'},
                {'key': 'destination', 'label': _("Destination"), 'kind': 'text'},
                {'key': 'reason', 'label': _("Reason"), 'kind': 'text'},
                {'key': 'state', 'label': _("Status"), 'kind': 'text'},
            ],
            'groups': groups, 'totals': totals or None,
            'empty': _("No official errands in this period."),
            'notes': notes,
        }


class ReportMission(models.AbstractModel):
    _name = 'report.retail_reports.report_mission'
    _inherit = 'retail.report.parser'
    _description = "Official Errands Report Values"
    _wizard_model = 'retail.report.mission'
