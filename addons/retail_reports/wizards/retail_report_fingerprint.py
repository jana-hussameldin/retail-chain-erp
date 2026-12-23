"""The employee fingerprint report («تقرير بصمة الموظف», form 2): one line per person per day, as
the attendance days hold it -- the shift, the two scans, lateness, overtime, the leave, errand,
permission and absence of the day, whether it was entered by hand, and the hours worked.

Read from the judged days (retail.attendance.day) and nothing else, so the sheet says what the
payslip counts; it judges nothing itself. Overtime is the hours put forward or approved on the
day's attendance, as the employee's month summary counts it.

«بدل راحة» is the day off taken for a weekly rest day worked (ar_leave,
retail_rest_compensation.py), marked there and not under Leave. «إيقاف» (suspension) waits for
HR to say what it is and is left out. «إجازة وردية» (shift day off) is printed as the day's rest
day, which is what the form's ticks fall on.

The motammem column is printed once the days carry it (motammem_minutes).

The employee code is a person's file and is left out for a role that does not read one (house
rule 10).
"""
from datetime import timedelta

from odoo import _, api, fields, models

from odoo.addons.ar_leave.models.retail_public_holiday import REST_LEAVE_XMLID

# The overtime a day counts: put forward or approved, not refused (retail_month_summary.py).
OVERTIME_COUNTED = ('draft', 'proposed', 'approved')


class RetailReportFingerprint(models.TransientModel):
    _name = 'retail.report.fingerprint'
    _inherit = 'retail.report.wizard'
    _description = "Employee Fingerprint Report"
    _report_xmlid = 'retail_reports.action_report_fingerprint'
    _report_title = "Employee Fingerprint Report"
    _source_model = 'retail.attendance.day'

    unit_domain = fields.Binary(compute='_compute_unit_domain')
    unit_ids = fields.Many2many(
        'hr.department', 'retail_report_fingerprint_unit_rel', string="Work Units",
        help="Only these sections of the branches (tills, stores...). Empty means every one.")

    @api.depends('department_ids')
    @api.depends_context('uid')
    def _compute_unit_domain(self):
        for record in self:
            record.unit_domain = record._retail_unit_domain()

    def _overtime(self, days):
        """{(employee id, day): hours} for the days on the sheet, in one query."""
        if not days:
            return {}
        groups = self._reader('hr.attendance')._read_group(
            [('employee_id', 'in', days.employee_id.ids),
             ('retail_shift_day', '>=', self.date_from),
             ('retail_shift_day', '<=', self.date_to),
             ('retail_overtime_state', 'in', OVERTIME_COUNTED)],
            ['employee_id', 'retail_shift_day:day'], ['retail_overtime_hours:sum'])
        return {(employee.id, fields.Date.to_date(day)): hours or 0.0
                for employee, day, hours in groups}

    def _rest_compensation(self, days):
        """{(employee id, day)} taken off as a compensatory rest day, in one query."""
        taken = set()
        for leave in self.env['hr.leave'].sudo().search([
                ('employee_id', 'in', days.employee_id.ids), ('state', '=', 'validate'),
                ('holiday_status_id', '=', self.env.ref(REST_LEAVE_XMLID).id),
                ('request_date_from', '<=', self.date_to),
                ('request_date_to', '>=', self.date_from)]):
            span = (leave.request_date_to - leave.request_date_from).days + 1
            taken.update((leave.employee_id.id, leave.request_date_from + timedelta(days=n))
                         for n in range(span))
        return taken

    def _shift_label(self, day):
        """The day's shift as a person reads it: its name, never its code --
        «ADMIN_DAY» told a manager nothing -- and a day with no shift says so in words, a rest day
        as a day off, so an empty cell never stands for two different things."""
        shift = day.shift_type_id.sudo()
        if shift:
            return shift.name or shift.code or ''
        if day.state == 'rest':
            return _("Day off")
        return _("No shift")

    def _clock(self, moment):
        return fields.Datetime.context_timestamp(self, moment).strftime('%H:%M') if moment else ''

    def _sheet(self):
        personal = self._may_read_personal()
        Day = self.env['retail.attendance.day']
        motammem = 'motammem_minutes' in Day._fields
        domain = [('date', '>=', self.date_from), ('date', '<=', self.date_to)]
        domain += self._employee_domain(department_field='department_id')
        if self.unit_ids:
            domain.append(('department_id', 'in', self.unit_ids.sudo()._retail_subtree().ids))
        days = self._reader('retail.attendance.day').search(domain, order='date, id')
        overtime = self._overtime(days)
        rest_compensation = self._rest_compensation(days)
        rows = []
        for day in days:
            employee = day.employee_id.sudo()
            compensated = day.state == 'leave' and (employee.id, day.date) in rest_compensation
            row = {
                '_branch': day.sudo().department_id or employee.department_id,
                'date': day.date,
                'shift': self._shift_label(day),
                'code': employee.employee_code or '',
                'name': employee.name,
                'check_in': self._clock(day.actual_check_in),
                'check_out': self._clock(day.actual_check_out),
                'late': day.late_minutes if day.late_arrival else 0,
                'overtime': round(overtime.get((employee.id, day.date), 0.0), 2),
                'leave': 1 if day.state == 'leave' and not compensated else 0,
                'mission': 1 if day.state == 'mission' or day.mission_id else 0,
                'permission': 1 if day.permission_used else 0,
                'absent': 1 if day.state == 'absent' else 0,
                'rest': 1 if day.state == 'rest' else 0,
                'rest_compensation': 1 if compensated else 0,
                'manual': 1 if day.by_hand_label or day.hr_decision else 0,
                'worked': round(day.worked_hours or 0.0, 2),
                '_tone': 'bad' if day.state == 'absent' else None,
            }
            if motammem:
                row['motammem'] = day.motammem_minutes or 0
            rows.append(row)
        sums = ['late', 'overtime', 'leave', 'mission', 'permission', 'absent', 'rest',
                'rest_compensation', 'manual', 'worked'] + (['motammem'] if motammem else [])
        groups, totals = self._group_rows(rows, sums)
        totals = totals or {}
        columns = [
            {'key': 'date', 'label': _("Date"), 'kind': 'date'},
            {'key': 'shift', 'label': _("Shift"), 'kind': 'text'},
            {'key': 'code', 'label': _("Code"), 'kind': 'text'},
            {'key': 'name', 'label': _("Employee"), 'kind': 'text'},
            {'key': 'check_in', 'label': _("In"), 'kind': 'text'},
            {'key': 'check_out', 'label': _("Out"), 'kind': 'text'},
            {'key': 'late', 'label': _("Late (min)"), 'kind': 'number'},
            {'key': 'overtime', 'label': _("Overtime (h)"), 'kind': 'number'},
            {'key': 'motammem', 'label': _("Motammem (min)"), 'kind': 'number'},
            {'key': 'leave', 'label': _("Leave"), 'kind': 'number'},
            {'key': 'mission', 'label': _("Errand"), 'kind': 'number'},
            {'key': 'permission', 'label': _("Permission"), 'kind': 'number'},
            {'key': 'absent', 'label': _("Absent"), 'kind': 'number'},
            {'key': 'rest', 'label': _("Shift Day Off"), 'kind': 'number'},
            {'key': 'rest_compensation', 'label': _("Compensatory Rest"), 'kind': 'number'},
            {'key': 'manual', 'label': _("Manual"), 'kind': 'number'},
            {'key': 'worked', 'label': _("Worked Hours"), 'kind': 'number'},
        ]
        if not personal:
            columns = [column for column in columns if column['key'] != 'code']
            for row in rows:
                row.pop('code')
        if not motammem:
            columns = [column for column in columns if column['key'] != 'motammem']
        filters = [self._period_filter(), *self._scope_filters()]
        if self.unit_ids:
            units = self.unit_ids.sudo().with_context(retail_with_branch=True)
            filters.append((_("Work Units"), ", ".join(units.mapped('display_name'))))
        return {
            'title': _("Employee Fingerprint Report"),
            'department_line': _("Human Resources - Attendance"),
            'filters': filters,
            'cards': [
                {'label': _("Days"), 'value': len(rows)},
                {'label': _("Employees"), 'value': len(days.employee_id)},
                {'label': _("Minutes late"), 'value': totals.get('late', 0)},
                {'label': _("Days absent"), 'value': totals.get('absent', 0),
                 'tone': 'bad' if totals.get('absent') else None},
                {'label': _("Overtime hours"), 'value': '%g' % round(totals.get('overtime', 0), 2)},
                {'label': _("Worked hours"), 'value': '%g' % round(totals.get('worked', 0), 2)},
            ],
            'columns': columns,
            'groups': groups, 'totals': totals or None,
            'empty': _("No attendance days in this period."),
            'notes': [
                _("One line per person per day, as the attendance days hold it. A 1 in Leave, "
                  "Errand, Permission, Absent, Shift Day Off, Compensatory Rest or Manual marks "
                  "the day; the totals "
                  "count them. Late is the minutes after the shift start on a day past the grace "
                  "period; overtime is the hours put forward or approved."),
                _("Compensatory Rest is a day taken off for a weekly rest day worked, and is not "
                  "counted under Leave. The rest day worked shows no overtime once HR gives the "
                  "day off instead of the money."),
                _("Suspension is not printed yet: HR has still to say what it is."),
            ],
        }


class ReportFingerprint(models.AbstractModel):
    _name = 'report.retail_reports.report_fingerprint'
    _inherit = 'retail.report.parser'
    _description = "Employee Fingerprint Report Values"
    _wizard_model = 'retail.report.fingerprint'
