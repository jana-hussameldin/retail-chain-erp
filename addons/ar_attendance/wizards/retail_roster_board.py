"""The week as a grid: the branch's people down the side, the seven days
across, each day coloured by its shift.

The roster was a list of a thousand rows, one per person per day, where a missing day or a whole
week copied forward by the system looked like any other line. Here a gap is an empty red cell and
a copied week is dashed, at a glance. The grid only shows: every change still goes through
"Assign Shifts" (wizards/retail_shift_assignment_wizard.py), which carries the week lock, the
deadline and whose order it is, so nothing here can write around them.

Who sees which branch is the assignment screen's own rule (retail.roster.entry.mixin): HR and
operations, any branch -- and of its people the name and the job.
"""
from datetime import timedelta

from odoo import _, api, fields, models


class RetailRosterBoard(models.AbstractModel):
    _name = 'retail.roster.board'
    _inherit = ['retail.roster.entry.mixin']
    _description = "Weekly Roster Grid"

    @api.model
    def retail_roster_board(self, department_id=False, week_start=False):
        """{branches, department_id, week_start, days, rows, locked, can_edit} for the grid."""
        Department = self.env['hr.department']
        branches = Department.search(self._branch_domain(), order='name')
        department = branches.filtered(lambda b: b.id == department_id)[:1] or branches[:1]
        Roster = self.env['retail.shift.roster']
        week = Roster._snap_to_saturday(
            fields.Date.to_date(week_start) if week_start else self._default_week_start())
        dates = [week + timedelta(days=offset) for offset in range(7)]
        today = fields.Date.context_today(self)
        # The day names as the assignment screen already translates them, Saturday first.
        day_names = [label for _key, label in self.env['retail.shift.assignment.line']
                     ._fields['rest_day']._description_selection(self.env)]
        result = {
            'branches': [{'id': b.id, 'name': b.name} for b in branches],
            'department_id': department.id,
            'week_start': fields.Date.to_string(week),
            'week_label': _("%(start)s to %(end)s",
                            start=dates[0].strftime('%d/%m'), end=dates[-1].strftime('%d/%m')),
            'days': [{'date': fields.Date.to_string(day), 'name': day_names[index],
                      'day': day.day, 'today': day == today}
                     for index, day in enumerate(dates)],
            'rows': [],
            'locked': bool(department) and Roster._retail_week_closed(week),
            'can_edit': self._may_assign(department),
        }
        if not department:
            return result
        employees = self._branch_employees(department).sorted('name')
        lines = Roster.sudo().search([('employee_id', 'in', employees.ids),
                                      ('date', '>=', dates[0]), ('date', '<=', dates[-1])])
        by_cell = {(line.employee_id.id, line.date): line for line in lines}
        leaves = self.env['hr.leave'].sudo().search([
            ('employee_id', 'in', employees.ids), ('state', '=', 'validate'),
            ('request_date_from', '<=', dates[-1]), ('request_date_to', '>=', dates[0])])
        on_leave = {(leave.employee_id.id, day)
                    for leave in leaves for day in dates
                    if leave.request_date_from <= day <= leave.request_date_to}
        families = dict(self.env['retail.shift.type']._fields['shift_family']
                        ._description_selection(self.env))
        for employee in employees:
            cells = []
            for day in dates:
                line = by_cell.get((employee.id, day))
                temporary = bool(line and line.is_temporary)
                cell = {'date': fields.Date.to_string(day), 'temporary': temporary,
                        'title': _("Copied forward by the system: HR have not confirmed it")
                        if temporary else ''}
                if (employee.id, day) in on_leave:
                    cell.update(state='leave', label=_("On leave"))
                elif not line:
                    cell.update(state='missing', label=_("Not set"))
                elif line.is_rest:
                    cell.update(state='rest', label=_("Rest"))
                else:
                    shift = line.shift_type_id
                    # The shift's kind and its hours: its own name repeats the hours in English.
                    cell.update(state='shift', label=families.get(shift.shift_family, shift.name),
                                family=shift.shift_family, title=cell['title'] or shift.name,
                                hours=_("%(start)s to %(end)s", start=_clock(shift.hour_from),
                                        end=_clock(shift.hour_to)),
                                supervisor=line.is_shift_supervisor)
                cells.append(cell)
            result['rows'].append({
                'id': employee.id, 'name': employee.name,
                'job': employee.job_id.name or employee.job_title or '',
                'cells': cells,
                'missing': sum(cell['state'] == 'missing' for cell in cells),
            })
        missing = sum(row['missing'] for row in result['rows'])
        result['summary'] = _("%(week)s · %(count)s employees", week=result['week_label'],
                              count=len(result['rows']))
        result['missing_label'] = missing and _("%s days not set yet", missing)
        return result


def _clock(hour):
    """16.5 as 4:30, the way the branches say it: a 12-hour clock without AM or PM."""
    hours, minutes = int(hour) % 24, round((hour % 1) * 60)
    return "%d:%02d" % (hours % 12 or 12, minutes) if minutes else str(hours % 12 or 12)
