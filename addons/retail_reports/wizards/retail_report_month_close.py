"""The monthly attendance close: for each branch and each financial month of the period, whether
it is closed, waiting for the General Manager, open, or not prepared at all; who asked, who closed
it and when; and what the month holds -- its attendance days, the people they belong to, the days
of pay deducted and how many of those days are forgotten punches.

Read only, and nothing here can change a close: closing a month is the user's act alone (house
rule 1). The report reads the closes as they are and calls none of their buttons.

The same readers as the closes in ar_attendance: HR, finance (who reviews the close before the
payroll sheet), the General Manager (who closes it) and senior management. The operations manager
holds no access to the closes there, so not here either. Days deducted are pay derived, so no
branch role prints it (house rule 10). The owner opens it to operations, or to any other role
that reads every branch, with the report's own group; a branch role stays refused.

A close covers one branch or, with no branch, the whole company, over any dates HR chose; a month
of a branch is closed when closes that are closed cover every one of its days, and partly closed
when they cover some.
"""
from datetime import timedelta

from odoo import _, fields, models

STATE_RANK = {'open': 0, 'to_approve': 1, 'closed': 2}


class RetailReportMonthClose(models.TransientModel):
    _name = 'retail.report.month.close'
    _inherit = 'retail.report.wizard'
    _description = "Monthly Close Report"
    _report_xmlid = 'retail_reports.action_report_month_close'
    _report_title = "Monthly Close Report"
    _source_model = 'retail.attendance.month.close'
    _access_group = 'retail_reports.group_report_month_close'

    show = fields.Selection(
        [('all', "Every month"), ('open', "Only months not yet closed")],
        string="Show", default='all', required=True)

    def _branches(self):
        Department = self.env['hr.department'].sudo()
        branches = self.department_ids.sudo() or Department.search(
            Department._retail_branches_domain())
        bound = self._bound_departments()
        if bound is not None:
            branches = branches.filtered(lambda branch: branch in bound)
        return branches

    def _months(self):
        """The financial months (21st to 20th) the period touches, each whole: a month is closed
        whole or not at all."""
        company = self.env.company
        months, start = [], company._retail_financial_month(self.date_from)[0]
        while start <= self.date_to:
            month = company._retail_financial_month(start)
            months.append(month)
            start = month[1] + timedelta(days=1)
        return months

    def _held(self, branches, months):
        """{(branch id, month start): figures} from the attendance days of each branch's tree."""
        owner = {department.id: branch.id for branch in branches
                 for department in branch._retail_subtree()}
        Day = self._reader('retail.attendance.day')
        held = {}
        for month_from, month_to in months:
            for department, employee, forgotten, count, deducted in Day._read_group(
                    [('date', '>=', month_from), ('date', '<=', month_to),
                     ('department_id', 'in', list(owner))],
                    ['department_id', 'employee_id', 'missing_punch'],
                    ['__count', 'final_deduction_days:sum']):
                figures = held.setdefault((owner[department.id], month_from), {
                    'people': set(), 'days': 0, 'deducted': 0.0, 'forgotten': 0})
                figures['people'].add(employee.id)
                figures['days'] += count
                figures['deducted'] += deducted or 0.0
                if forgotten:
                    figures['forgotten'] += count
        return held

    def _when(self, moment):
        return fields.Datetime.context_timestamp(self, moment).strftime('%Y-%m-%d %H:%M') \
            if moment else ''

    def _sheet(self):
        branches = self._branches()
        months = self._months()
        closes = self._reader('retail.attendance.month.close').search(
            [('date_from', '<=', months[-1][1]), ('date_to', '>=', months[0][0])],
            order='date_from, id').sudo()
        held = self._held(branches, months)
        labels = {
            'closed': _("Closed"), 'partly': _("Partly closed"),
            'to_approve': _("Waiting for the GM"), 'open': _("Open"),
            'none': _("No close prepared"),
        }
        today = fields.Date.context_today(self)
        rows = []
        for branch in branches:
            for month_from, month_to in months:
                covering = closes.filtered(
                    lambda close: close.date_from <= month_to and close.date_to >= month_from
                    and (not close.department_id or branch in close.department_scope_ids))
                closed_days = set()
                for close in covering.filtered(lambda close: close.state == 'closed'):
                    day = max(close.date_from, month_from)
                    while day <= min(close.date_to, month_to):
                        closed_days.add(day)
                        day += timedelta(days=1)
                length = (month_to - month_from).days + 1
                if len(closed_days) == length:
                    state = 'closed'
                elif closed_days:
                    state = 'partly'
                elif covering:
                    state = max(covering.mapped('state'), key=STATE_RANK.get)
                else:
                    state = 'none'
                # The close a reader would open for this month: the furthest along, a branch's
                # own before the company-wide one.
                close = max(covering, key=lambda c: (STATE_RANK[c.state], bool(c.department_id)),
                            default=closes.browse())
                figures = held.get((branch.id, month_from), {})
                rows.append({
                    '_branch': branch, '_from': month_from,
                    'month': "%s - %s" % (fields.Date.to_string(month_from),
                                          fields.Date.to_string(month_to)),
                    'state': labels[state],
                    'close': close.display_name if close else '',
                    'requested': close.close_requested_by_id.name or '',
                    'closed_by': close.closed_by.name or '',
                    'closed_on': self._when(close.closed_on),
                    'people': len(figures.get('people', ())),
                    'days': figures.get('days', 0),
                    'deducted': round(figures.get('deducted', 0.0), 2),
                    'forgotten': figures.get('forgotten', 0),
                    '_state': state,
                    '_tone': 'warn' if state != 'closed' and month_to < today else None,
                })
        counts = {state: len([row for row in rows if row['_state'] == state]) for state in labels}
        if self.show == 'open':
            rows = [row for row in rows if row['_state'] != 'closed']
        groups, totals = self._group_rows(rows, ['days', 'deducted', 'forgotten'])
        for group in groups:
            group['rows'].sort(key=lambda row: row['_from'])
            for row in group['rows']:
                row.pop('_from')
                row.pop('_state')
        totals = totals or {}
        return {
            'title': _("Monthly Close Report"),
            'department_line': _("Human Resources - Attendance"),
            'filters': [self._period_filter(),
                        (_("Branches"), ", ".join(self.department_ids.sudo().mapped('name'))
                         or _("All branches")),
                        (_("Show"), self._label(self, 'show'))],
            'cards': [
                {'label': _("Branch months"), 'value': sum(counts.values())},
                {'label': _("Closed"), 'value': counts['closed']},
                {'label': _("Waiting for the GM"), 'value': counts['to_approve'],
                 'tone': 'warn' if counts['to_approve'] else None},
                {'label': _("Open or not prepared"),
                 'value': counts['open'] + counts['none'] + counts['partly']},
                {'label': _("Days of pay deducted"),
                 'value': '%g' % round(totals.get('deducted', 0), 2)},
            ],
            'columns': [
                {'key': 'month', 'label': _("Financial Month"), 'kind': 'text'},
                {'key': 'state', 'label': _("Status"), 'kind': 'text'},
                {'key': 'close', 'label': _("Close"), 'kind': 'text'},
                {'key': 'requested', 'label': _("Requested By"), 'kind': 'text'},
                {'key': 'closed_by', 'label': _("Closed By"), 'kind': 'text'},
                {'key': 'closed_on', 'label': _("Closed On"), 'kind': 'text'},
                {'key': 'people', 'label': _("Employees"), 'kind': 'number'},
                {'key': 'days', 'label': _("Attendance Days"), 'kind': 'number'},
                {'key': 'deducted', 'label': _("Days Deducted"), 'kind': 'number'},
                {'key': 'forgotten', 'label': _("Forgotten Punch Days"), 'kind': 'number'},
            ],
            'groups': groups, 'totals': totals or None,
            'empty': _("No branch month in this period."),
            'notes': [
                _("A month of a branch is closed when closed closes cover all its days, its own "
                  "or the company's; the close named is the one furthest along. Highlighted: a "
                  "month already over that is not closed."),
                _("Employees, days, days deducted and forgotten punches are the attendance days "
                  "the month holds today for the branch and everything under it; a closed month's "
                  "do not move. This report only reads: closing a month is done on the close "
                  "itself."),
            ],
            'signatures': [_("Prepared by"), _("HR Manager"), _("Finance"),
                           _("General Manager")],
        }


class ReportMonthClose(models.AbstractModel):
    _name = 'report.retail_reports.report_month_close'
    _inherit = 'retail.report.parser'
    _description = "Monthly Close Report Values"
    _wizard_model = 'retail.report.month.close'
