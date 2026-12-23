"""Leave balance and carry-over: each person's annual leave on the last day of the period -- due in
the leave year, carried in from the last one, adjusted by HR, taken, and left -- with the days of
last year still waiting for HR's carry-or-pay decision, and the official holiday balance beside it.

Every figure is ar_leave's own (_retail_annual_entitlement_on, _carried_into, _adjusted_in,
_taken_between, _balance_on, _holiday_available), so the sheet cannot differ from the Annual Leave
tab on the employee or from what a leave request is checked against.

A person's file: HR, the General Manager and senior management -- the three ar_leave lets read the
Annual Leave tab and the carry-over decisions. Not operations or finance, whose
screens show no balance.
"""
from odoo import _, fields, models
from odoo.addons.ar_hr.models.hr_employee import without_watch_only


class RetailReportLeaveBalance(models.TransientModel):
    _name = 'retail.report.leave.balance'
    _inherit = 'retail.report.wizard'
    _description = "Leave Balance and Carry-over Report"
    _report_xmlid = 'retail_reports.action_report_leave_balance'
    _report_title = "Leave Balance and Carry-over"
    _source_model = 'retail.leave.carryover'

    show_holiday = fields.Boolean(
        string="Official Holiday Balance", default=True,
        help="Also prints each person's official holiday balance of the year.")

    def _sheet(self):
        today = fields.Date.context_today(self)
        # A day still to come would accrue a first year's days nobody has served yet.
        on = min(self.date_to, today)
        # Senior management runs the company rather than works in it, and the owner and the CCO
        # only watch it: out of every employee list, as in the employee register.
        domain = without_watch_only(self.env, [('retail_is_executive', '=', False)]
                                    + self._employee_domain(field=None))
        if on >= today:
            domain.append(('active', '=', True))
        employees = self._reader('hr.employee').search(domain).sudo().filtered(
            lambda e: e._retail_employed_on(on)
            and (e.active or e._retail_employment_window()[1]))
        waiting = {}
        for decision in self.env['retail.leave.carryover'].sudo().search(
                [('employee_id', 'in', employees.ids), ('state', '=', 'pending')]):
            waiting[decision.employee_id.id] = waiting.get(decision.employee_id.id, 0.0) \
                + decision.days
        rows = []
        for employee in employees:
            row = {'_branch': employee.department_id, 'name': employee.name,
                   'pending': waiting.get(employee.id, 0.0)}
            due = employee._retail_annual_entitlement_on(on)
            if due is None:
                row.update({'year': _("No hire date on file"), 'due': None, 'carried': None,
                            'adjusted': None, 'taken': None, 'left': None})
            else:
                start, end = employee._retail_leave_year_of(on)
                carried = employee._retail_annual_carried_into(start)
                adjusted = employee._retail_annual_adjusted_in(start, end)
                taken = employee._retail_annual_taken_between(start, end)
                row.update({
                    'year': "%s - %s" % (fields.Date.to_string(start), fields.Date.to_string(end)),
                    'due': due,
                    'carried': carried, 'adjusted': adjusted, 'taken': taken,
                    'left': due + carried + adjusted - taken,
                })
            if self.show_holiday:
                row['holiday'] = employee._retail_holiday_available(on.year)
            rows.append(row)
        keys = ['due', 'carried', 'adjusted', 'taken', 'left', 'pending']
        if self.show_holiday:
            keys.append('holiday')
        unknown = sum(1 for row in rows if row['due'] is None)
        groups, totals = self._group_rows(rows, keys)
        totals = totals or {}
        columns = [
            {'key': 'name', 'label': _("Employee"), 'kind': 'text'},
            {'key': 'year', 'label': _("Leave Year"), 'kind': 'text'},
            {'key': 'due', 'label': _("Due"), 'kind': 'number'},
            {'key': 'carried', 'label': _("Carried In"), 'kind': 'number'},
            {'key': 'adjusted', 'label': _("Adjusted by HR"), 'kind': 'number'},
            {'key': 'taken', 'label': _("Taken"), 'kind': 'number'},
            {'key': 'left', 'label': _("Left"), 'kind': 'number'},
            {'key': 'pending', 'label': _("Awaiting Decision"), 'kind': 'number'},
        ]
        if self.show_holiday:
            columns.append({'key': 'holiday', 'label': _("Official Holidays Left"),
                            'kind': 'number'})
        cards = [
            {'label': _("Employees"), 'value': len(rows)},
            {'label': _("Annual days left"), 'value': '%g' % round(totals.get('left', 0), 2)},
            {'label': _("Carried in"), 'value': '%g' % round(totals.get('carried', 0), 2)},
            {'label': _("Awaiting a carry-or-pay decision"),
             'value': sum(1 for row in rows if row['pending']),
             'tone': 'warn' if any(row['pending'] for row in rows) else None,
             'sub': _("people")},
        ]
        if unknown:
            cards.append({'label': _("No hire date on file"), 'value': unknown, 'tone': 'bad'})
        notes = [
            _("Annual leave on %(day)s, in the leave year printed beside each person (the calendar "
              "year from 2027): due, plus days carried in and HR's adjustments, less annual leave taken or "
              "requested in the leave year, requests still waiting included -- the balance a new "
              "request is checked against.", day=fields.Date.to_string(on)),
            _("Awaiting decision: days left unused at the end of an earlier leave year that HR "
              "has not yet carried or paid in cash; they count in no other column until "
              "decided."),
        ]
        if self.show_holiday:
            notes.append(_("Official holidays left in %(year)s: days earned up to today, adjusted "
                           "by HR, less days taken off for them or paid in cash. They lapse at "
                           "the end of the calendar year.", year=on.year))
        if unknown:
            notes.append(_("A dash under Due means no hire date is on file: there is no leave "
                           "year, so no balance can be worked out until HR records it."))
        return {
            'title': _("Leave Balance and Carry-over"),
            'department_line': _("Human Resources - Leave"),
            'filters': [(_("Balance on"), fields.Date.to_string(on)), *self._scope_filters()],
            'cards': cards,
            'columns': columns, 'groups': groups, 'totals': totals or None,
            'empty': _("Nobody employed on this day in the chosen branches."),
            'notes': notes,
        }


class ReportLeaveBalance(models.AbstractModel):
    _name = 'report.retail_reports.report_leave_balance'
    _inherit = 'retail.report.parser'
    _description = "Leave Balance and Carry-over Report Values"
    _wizard_model = 'retail.report.leave.balance'
