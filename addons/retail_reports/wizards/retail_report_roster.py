"""Shifts and roster: per branch and person, the days the period had a shift for them, by shift
family, the rest days, the days nobody said anything about, and who has no schedule at all.

Every day is answered the way the attendance engine answers it (_retail_expected_shift): the
roster row first, a rest day being an answer, then the branch's fixed shift, then nothing. So the
sheet says what the engine judged against, and a head office on one fixed shift is not reported as
unscheduled for having no roster rows. The days nobody answered are the point of the report: nothing is judged on them and their scans wait in review.

Names, jobs and day counts only. Finance holds no access to the roster and does not get it here
either.
"""
from datetime import timedelta

from odoo import _, fields, models
from odoo.addons.ar_hr.models.hr_employee import without_watch_only

# The order the families are printed in: a day's own order, the office last.
FAMILIES = ('morning', 'split', 'evening', 'night', 'fixed')


class RetailReportRoster(models.TransientModel):
    _name = 'retail.report.roster'
    _inherit = 'retail.report.wizard'
    _description = "Shifts and Roster Report"
    _report_xmlid = 'retail_reports.action_report_roster'
    _report_title = "Shifts and Roster Report"
    _source_model = 'retail.shift.roster'

    show = fields.Selection(
        [('all', "Everybody"), ('unscheduled', "Only people with days nobody rostered")],
        string="Show", default='all', required=True)

    def _in_scope(self, department, chosen, bound):
        return (chosen is None or department.id in chosen) and (
            bound is None or department.id in bound)

    def _people(self):
        """Everybody employed on some day of the period in the chosen branches, plus whoever has
        a roster row there (a person transferred out since still worked those days here)."""
        domain = without_watch_only(self.env, [('retail_is_executive', '=', False)]
                                    + self._employee_domain(field=None))
        # An archived record with no last day on file would otherwise count as employed for ever.
        return self._reader('hr.employee').search(domain).sudo().filtered(
            lambda e: self._employed_in_period(e)
            and (e.active or e._retail_employment_window()[1]))

    def _employed_in_period(self, employee):
        start, end = employee._retail_employment_window()
        return (not start or start <= self.date_to) and (not end or end >= self.date_from)

    def _sheet(self):
        chosen = set(self.department_ids.sudo()._retail_subtree().ids) \
            if self.department_ids else None
        bound = self._bound_departments()
        bound = set(bound.ids) if bound is not None else None
        rosters = self._reader('retail.shift.roster').search(
            [('date', '>=', self.date_from), ('date', '<=', self.date_to)]
            + self._employee_domain(department_field='department_id'))
        people = self._people() | rosters.employee_id.sudo()
        # Which days of these people the roster puts in another branch: they are that branch's
        # days, neither scheduled nor missing here. Asked of every row, as the system.
        elsewhere = {(row['employee_id'][0], row['date']) for row in self.env[
            'retail.shift.roster'].sudo().search_read(
            [('employee_id', 'in', people.ids), ('date', '>=', self.date_from),
             ('date', '<=', self.date_to), ('id', 'not in', rosters.ids)],
            ['employee_id', 'date'])}
        row_of = {(row.employee_id.id, row.date): row.sudo() for row in rosters}
        Policy = self.env['retail.branch.policy'].sudo()
        policies, in_force = {}, {}
        days = [self.date_from + timedelta(days=n)
                for n in range((self.date_to - self.date_from).days + 1)]
        lines = {}
        for employee in people:
            window = employee._retail_employment_window()
            for day in days:
                if (window[0] and day < window[0]) or (window[1] and day > window[1]):
                    continue
                line = row_of.get((employee.id, day))
                if line:
                    department = line.department_id or employee.department_id
                elif (employee.id, day) in elsewhere:
                    continue
                else:
                    department = employee.department_id
                    if not self._in_scope(department, chosen, bound):
                        continue
                if department.id not in policies:
                    policies[department.id] = Policy._for_department(department)
                shift, source = employee._retail_expected_shift(
                    day, policy=policies[department.id],
                    roster=line or self.env['retail.shift.roster'], in_force=in_force)
                branch = self._branch_of(department)
                row = lines.setdefault((employee.id, branch.id), {
                    '_branch': branch, 'name': employee.name,
                    'job': employee.job_id.name or employee.job_title or '',
                    'scheduled': 0, 'rest': 0, 'unset': 0, 'copied': 0,
                    **{family: 0 for family in FAMILIES}})
                if source in ('roster', 'fixed') and shift:
                    row['scheduled'] += 1
                    row[shift.sudo().shift_family or 'fixed'] += 1
                elif source == 'rest':
                    row['rest'] += 1
                else:
                    row['unset'] += 1
                if line and line.is_temporary:
                    row['copied'] += 1
        rows = list(lines.values())
        nobody = [row for row in rows if not row['scheduled'] and not row['rest']]
        unset_people = len([row for row in rows if row['unset']])
        if self.show == 'unscheduled':
            rows = [row for row in rows if row['unset']]
        for row in rows:
            if not row['scheduled'] and not row['rest']:
                row['_tone'] = 'bad'
            elif row['unset']:
                row['_tone'] = 'warn'
        families = [family for family in FAMILIES if any(row[family] for row in rows)]
        keys = ['scheduled', 'rest', 'unset', 'copied'] + families
        groups, totals = self._group_rows(rows, keys)
        family_label = dict(self.env['retail.shift.type']._fields['shift_family']
                            ._description_selection(self.env))
        totals = totals or {}
        return {
            'title': _("Shifts and Roster Report"),
            'department_line': _("Human Resources - Attendance"),
            'filters': [self._period_filter(), *self._scope_filters(),
                        (_("Show"), self._label(self, 'show'))],
            'cards': [
                {'label': _("Employees"), 'value': len(lines)},
                {'label': _("With a schedule"), 'value': len(lines) - len(nobody)},
                {'label': _("With no schedule at all"), 'value': len(nobody),
                 'tone': 'bad' if nobody else None},
                {'label': _("With days nobody rostered"), 'value': unset_people,
                 'tone': 'warn' if unset_people else None},
                {'label': _("Days nobody rostered"), 'value': totals.get('unset', 0)},
            ],
            'columns': [
                {'key': 'name', 'label': _("Employee"), 'kind': 'text'},
                {'key': 'job', 'label': _("Job"), 'kind': 'text'},
            ] + [{'key': family, 'label': family_label.get(family, family), 'kind': 'number'}
                 for family in families] + [
                {'key': 'scheduled', 'label': _("Days on Shift"), 'kind': 'number'},
                {'key': 'rest', 'label': _("Rest Days"), 'kind': 'number'},
                {'key': 'unset', 'label': _("Not Rostered"), 'kind': 'number'},
                {'key': 'copied', 'label': _("Copied Forward"), 'kind': 'number'},
            ],
            'groups': groups, 'totals': totals or None,
            'empty': _("Nobody in this scope in this period."),
            'notes': [
                _("Each day counts as the attendance engine reads it: the roster row, then the "
                  "branch's fixed shift. Not rostered: nobody said what the person works that day, "
                  "so nothing is judged and the scans wait in review. Red: no schedule on any day "
                  "of the period."),
                _("Copied forward: the system repeated last week because no roster was entered in "
                  "time, and nothing is deducted on it until HR confirm the week."),
            ],
            'signatures': [_("Prepared by"), _("Operations Manager"), _("HR Manager")],
        }


class ReportRoster(models.AbstractModel):
    _name = 'report.retail_reports.report_roster'
    _inherit = 'retail.report.parser'
    _description = "Shifts and Roster Report Values"
    _wizard_model = 'retail.report.roster'
