"""Overtime: the hours each person worked past the shift end, and what they cost.

Read from the attendance records ar_attendance judged (_reader says who reads which). The pay
column is asked of the field itself: whoever ar_attendance lets read the overtime amount gets it,
anybody else the hours and never the money (house rule 10).
"""
from odoo import _, fields, models


class RetailReportOvertime(models.TransientModel):
    _name = 'retail.report.overtime'
    _inherit = 'retail.report.wizard'
    _description = "Overtime Report"
    _report_xmlid = 'retail_reports.action_report_overtime'
    _report_title = "Overtime Report"
    _source_model = 'hr.attendance'

    approval = fields.Selection(
        [('approved', "Approved only"), ('open', "Approved and still waiting")],
        string="Overtime", default='approved', required=True,
        help="Approved overtime is what payroll pays; the hours still waiting for "
             "approval are not yet owed.")

    def _states(self):
        return ('approved',) if self.approval == 'approved' else ('draft', 'proposed', 'approved')

    def _sheet(self):
        Attendance = self._reader('hr.attendance')
        # The shift's own day and the branch it was worked at, as the payslip and the month close
        # count them: by check-in time a night shift could land in the other month, and by the
        # employee's branch today a transfer moved its overtime with him.
        records = Attendance.search(
            [('retail_shift_day', '>=', self.date_from),
             ('retail_shift_day', '<=', self.date_to),
             ('retail_overtime_state', 'in', self._states()),
             ('retail_overtime_hours', '>', 0)]
            + self._employee_domain(department_field='department_id'),
            order='retail_shift_day, check_in')
        # Asked as the printer, never of the reader: under sudo every field reads.
        mine = self.env['hr.attendance']
        with_pay = mine._has_field_access(mine._fields['retail_overtime_amount'], 'read')
        people = {}
        for record in records:
            employee = record.employee_id.sudo()
            branch = record.sudo().department_id or employee.department_id
            row = people.setdefault((employee.id, branch.id), {
                '_branch': branch, 'name': employee.name,
                'job': employee.job_id.name or employee.job_title or '',
                'days': set(), 'hours': 0.0, 'waiting': 0.0, 'amount': 0.0})
            # Days, not records: two overtime records on one shift day are one day.
            row['days'].add(record.retail_shift_day)
            if record.retail_overtime_state == 'approved':
                row['hours'] += record.retail_overtime_hours
            else:
                row['waiting'] += record.retail_overtime_hours
            if with_pay and record.retail_overtime_state == 'approved':
                row['amount'] += record.retail_overtime_amount
        for row in people.values():
            row['days'] = len(row['days'])
        keys = ['days', 'hours', 'waiting'] + (['amount'] if with_pay else [])
        groups, totals = self._group_rows(list(people.values()), keys)
        columns = [
            {'key': 'name', 'label': _("Employee"), 'kind': 'text'},
            {'key': 'job', 'label': _("Job"), 'kind': 'text'},
            {'key': 'days', 'label': _("Days"), 'kind': 'number'},
            {'key': 'hours', 'label': _("Approved Hours"), 'kind': 'number'},
        ]
        if self.approval == 'open':
            columns.append({'key': 'waiting', 'label': _("Hours Waiting"), 'kind': 'number'})
        if with_pay:
            columns.append({'key': 'amount', 'label': _("Overtime Pay"), 'kind': 'money'})
        totals = totals or {}
        cards = [
            {'label': _("Employees"), 'value': sum(len(g['rows']) for g in groups)},
            {'label': _("Approved hours"), 'value': '%g' % round(totals.get('hours', 0), 2)},
        ]
        if with_pay:
            cards.append({'label': _("Overtime pay"), 'value': totals.get('amount', 0.0),
                          'kind': 'money'})
        notes = [_("Hours are whole hours past the shift end, as approved by the General Manager; "
                   "the pay is what the payslip adds for them.")]
        if with_pay and totals.get('amount'):
            # Written out as well, as a payment order is: a figure alone is easy to alter.
            notes.append(_("Total overtime pay: %(amount)s (%(words)s).",
                           amount=self.env.company.currency_id.format(totals['amount']),
                           words=self.env.company.currency_id.amount_to_text(totals['amount'])))
        return {
            'title': _("Overtime Report"),
            'department_line': _("Human Resources - Attendance"),
            'filters': [self._period_filter(), *self._scope_filters(),
                        (_("Overtime"), self._label(self, 'approval'))],
            'cards': cards, 'columns': columns, 'groups': groups, 'totals': totals or None,
            'empty': _("No overtime in this period."),
            'notes': notes,
            # The owner signs the overtime too, by hand on the printed sheet.
            'signatures': [_("Prepared by"), _("Operations Manager"), _("General Manager"),
                           _("Chief Executive Officer")],
        }


class ReportOvertime(models.AbstractModel):
    _name = 'report.retail_reports.report_overtime'
    _inherit = 'retail.report.parser'
    _description = "Overtime Report Values"
    _wizard_model = 'retail.report.overtime'
