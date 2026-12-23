"""Tasks and directives: the work given in the period with a due date -- who was given it, who
gave it, when it was due, where it stands and whether it ran late.

Two kinds of record print on one sheet, because they answer the same question and a branch reads
both as "work from the management": a task (ar_hr, retail.assigned.task) is given to one
person, a directive (ar_payroll, retail.directive) to a branch, and a missed directive becomes
the regulation's violation on whoever was running the branch. A "Show" choice prints one or both.

Each is read the way its own screen reads it, never wider:
  * a task is seen by the one given it and the one who gave it, nobody else -- not HR, not the
    General Manager. So tasks are read as the printer, never with
    sudo: each person prints the tasks they gave and were given.
  * a directive is seen by the management, operations and HR in full.

Groups: the roles that give and receive both (HR, operations, the General Manager, senior
management). Finance gives neither, so it has no entry.
"""
from odoo import _, fields, models


class RetailReportTask(models.TransientModel):
    _name = 'retail.report.task'
    _inherit = 'retail.report.wizard'
    _description = "Tasks and Directives Report"
    _report_xmlid = 'retail_reports.action_report_task'
    _report_title = "Tasks and Directives Report"
    _source_model = 'retail.assigned.task'

    show = fields.Selection(
        [('all', "Tasks and directives"), ('task', "Tasks given to people"),
         ('directive', "Directives sent to branches")],
        string="Show", default='all', required=True,
        help="A task is given to one person; a directive to a branch, and missed it becomes a "
             "violation on whoever was running the branch.")
    status = fields.Selection(
        [('all', "All"), ('open', "Still open"), ('late', "Late only")],
        string="Status", default='all', required=True)

    # ------------------------------------------------------------------ reading

    def _local_date(self, moment):
        return fields.Datetime.context_timestamp(self, moment).date() if moment else False

    def _task_users(self):
        """The users whose tasks the chosen scope covers, or None for no limit beyond what the
        printer may read anyway."""
        if not (self.department_ids or self.employee_ids
                or self._bound_departments() is not None):
            return None
        people = self.env['hr.employee'].sudo().with_context(active_test=False).search(
            self._employee_domain(field=None))
        return people.user_id

    def _tasks(self, start, end):
        # As the printer, always: ar_hr shows a task to its two people only.
        domain = [('create_date', '>=', start), ('create_date', '<', end)]
        users = self._task_users()
        if users is not None:
            domain.append(('user_id', 'in', users.ids))
        if self.status == 'open':
            domain.append(('state', '=', 'open'))
        return self.env['retail.assigned.task'].search(domain, order='create_date, id')

    def _directives(self, start, end):
        Directive = self.env['retail.directive']
        # A directive is the branch's, not anybody's: chosen people leave the directives out.
        if self.employee_ids or not Directive.has_access('read'):
            return Directive.browse()
        domain = [('create_date', '>=', start), ('create_date', '<', end)]
        if self.department_ids:
            domain.append(('department_id', 'in',
                           self.department_ids.sudo()._retail_subtree().ids))
        bound = self._bound_departments()
        if bound is not None:
            domain.append(('department_id', 'in', bound.ids))
        if self.status == 'open':
            domain.append(('state', '=', 'open'))
        return self._reader('retail.directive').search(domain, order='create_date, id')

    # ------------------------------------------------------------------ the rows

    def _task_row(self, task, today):
        employee = task.user_id._retail_own_employee()
        due = task.date_deadline
        done = self._local_date(task.done_on)
        late = bool(due) and ((task.state == 'open' and due < today)
                              or (task.state == 'done' and done and done > due))
        return {
            '_branch': employee.department_id, 'name': task.user_id.name,
            'kind': _("Task"), 'task': task.name, 'by': task.assigned_by_id.name or '',
            'given': self._local_date(task.create_date), 'due': due or '',
            'state': self._label(task, 'state'), 'done': done or '',
            '_late': late, '_state': task.state,
        }

    def _directive_row(self, directive, now):
        late = directive.state == 'missed' or (
            directive.state == 'open' and directive.deadline < now) or (
            directive.state == 'done' and directive.done_on
            and directive.done_on > directive.deadline)
        return {
            '_branch': directive.department_id, 'name': directive.department_id.name,
            'kind': _("Directive"), 'task': directive.name,
            'by': directive.sender_id.name or '',
            'given': self._local_date(directive.create_date),
            'due': self._local_date(directive.deadline),
            'state': self._label(directive, 'state'),
            'done': self._local_date(directive.done_on) or '',
            '_late': late, '_state': directive.state,
        }

    def _sheet(self):
        start, end = self._utc_bounds()
        today = fields.Date.context_today(self)
        now = fields.Datetime.now()
        rows = []
        if self.show in ('all', 'task'):
            rows += [self._task_row(task, today) for task in self._tasks(start, end)]
        if self.show in ('all', 'directive'):
            rows += [self._directive_row(directive, now)
                     for directive in self._directives(start, end)]
        if self.status == 'late':
            rows = [row for row in rows if row['_late']]
        states = [row['_state'] for row in rows]
        late = sum(1 for row in rows if row['_late'])
        for row in rows:
            done = row.pop('_state') == 'done'
            row['late'] = _("Late") if row['_late'] else (_("On time") if done else '')
            if row.pop('_late'):
                row['_tone'] = 'bad'
        groups, _totals = self._group_rows(rows)
        for group in groups:
            group['rows'].sort(key=lambda row: (row['given'], row['name']))
            group['subtotal'] = {'name': _("%(count)s given", count=len(group['rows']))}
        columns = [{'key': 'name', 'label': _("Given To"), 'kind': 'text'}]
        if self.show == 'all':
            columns.append({'key': 'kind', 'label': _("Type"), 'kind': 'text'})
        columns += [
            {'key': 'task', 'label': _("Task"), 'kind': 'text'},
            {'key': 'by', 'label': _("Given By"), 'kind': 'text'},
            {'key': 'given', 'label': _("Given On"), 'kind': 'date'},
            {'key': 'due', 'label': _("Due"), 'kind': 'date'},
            {'key': 'state', 'label': _("Status"), 'kind': 'text'},
            {'key': 'done', 'label': _("Done On"), 'kind': 'date'},
            {'key': 'late', 'label': _("On Time"), 'kind': 'text'},
        ]
        notes = [_("Counted by the day the work was given. Late: still open past its due date, "
                   "done after it, or a directive missed. A task is printed for the one who gave "
                   "it and the one given it only, as its own screen shows it.")]
        if self.employee_ids and self.show != 'task':
            notes.append(_("Directives are left out when people are chosen: a directive is sent "
                           "to a branch, not to a person."))
        return {
            'title': _("Tasks and Directives Report"),
            'filters': [self._period_filter(), *self._scope_filters(),
                        (_("Show"), self._label(self, 'show')),
                        (_("Status"), self._label(self, 'status'))],
            'cards': [
                {'label': _("Given"), 'value': len(rows)},
                {'label': _("Done"), 'value': states.count('done')},
                {'label': _("Still open"), 'value': states.count('open')},
                {'label': _("Late"), 'value': late, 'tone': 'bad' if late else None},
            ],
            'columns': columns, 'groups': groups,
            'empty': _("No tasks or directives in this period."),
            'notes': notes,
        }


class ReportTask(models.AbstractModel):
    _name = 'report.retail_reports.report_task'
    _inherit = 'retail.report.parser'
    _description = "Tasks and Directives Report Values"
    _wizard_model = 'retail.report.task'
