"""The employee register: who works where, in which job.

The code, the hire date and whether the person is leaving are read only for the roles that read a
person's file, and not even computed for anybody else. The same roles may print the register as
of another day; anybody else gets today's, since a register as of any day they chose would tell
them when each person joined and left.

Insured or not for the same roles, cash or bank for the roles that read the contract's pay, each with its filter and count; on a past day the payment is that day's contract's.
"""
from odoo import _, fields, models
from odoo.addons.ar_hr.models.hr_employee import without_watch_only

# An employee with no insurance status is not insured, as payroll treats them.
INSURANCE_FILTER = [('all', "All"), ('insured', "Insured"), ('uninsured', "Not Insured")]
PAYMENT_FILTER = [('all', "All"), ('cash', "Cash"), ('bank_transfer', "Bank Transfer")]


class RetailReportEmployee(models.TransientModel):
    _name = 'retail.report.employee'
    _inherit = 'retail.report.wizard'
    _description = "Employee Register"
    _report_xmlid = 'retail_reports.action_report_employee'
    _report_title = "Employee Register"
    _source_model = 'hr.employee'

    job_ids = fields.Many2many('hr.job', string="Jobs",
                               help="Only these jobs. Empty means every job.")
    as_of = fields.Date(
        string="As of", default=fields.Date.context_today,
        help="Everybody employed on this day, including people who have left since.")
    insurance = fields.Selection(
        INSURANCE_FILTER, string="Insurance Status", default='all', required=True,
        help=(
            "Only the insured, or only the uninsured. An employee whose file does not say "
            "is not insured, as payroll treats them."))
    payment = fields.Selection(
        PAYMENT_FILTER, string="Salary Payment", default='all', required=True,
        help=(
            "Only those paid in cash, or only those paid by bank transfer, as their "
            "contract says on the register's day."))

    def _sheet(self):
        personal = self._may_read_personal()
        payment = self._may_read_payment()
        today = fields.Date.context_today(self)
        on = self.as_of if personal and self.as_of else today
        # A past day by the branch of that day: by today's, a person moved since was on his new
        # branch's register of a day he still worked at the old one.
        dated = on < today
        employees, branch_of = self._employees_on(on, dated)
        if personal and self.insurance != 'all':
            employees = employees.filtered(
                lambda e: (e.retail_insurance_status or 'uninsured') == self.insurance)
        paid_by = self._paid_by_on(employees, on if dated else None) if payment else {}
        if payment and self.payment != 'all':
            employees = employees.filtered(lambda e: paid_by[e.id] == self.payment)
        payment_labels = dict(self._fields['payment']._description_selection(self.env))
        rows = []
        for employee in employees:
            row = self._row(employee, branch_of[employee.id], personal and on, dated)
            if payment:
                way = paid_by[employee.id]
                row['payment'] = payment_labels[way] if way else _("Not recorded")
            if row.get('file') or (payment and not paid_by[employee.id]):
                row['_tone'] = 'warn'
            rows.append(row)
        # Counted before the rows are grouped: _group_rows takes each row's branch away.
        counts = {
            'insured': sum(1 for e in employees if e.retail_insurance_status == 'insured'),
            'cash': sum(1 for e in employees if paid_by.get(e.id) == 'cash'),
            'bank': sum(1 for e in employees if paid_by.get(e.id) == 'bank_transfer'),
            'to_correct': sum(1 for row in rows if row.get('file')),
        }
        groups, _totals = self._group_rows(rows)
        for group in groups:
            group['subtotal'] = {'name': _("%(count)s employees", count=len(group['rows']))}
        filters = [(_("As of"), fields.Date.to_string(on)), *self._scope_filters(),
                   (_("Jobs"), ", ".join(self.job_ids.sudo().mapped('name')) or _("All jobs"))]
        cards = [{'label': _("Employees"), 'value': len(rows)},
                 {'label': _("Branches"), 'value': len(groups)}]
        if counts['to_correct']:
            cards.append({'label': _("Files to Correct"), 'value': counts['to_correct'],
                          'tone': 'warn'})
        notes = []
        if personal:
            filters.append((_("Insurance Status"), self._label(self, 'insurance')))
            cards += [{'label': _("Insured"), 'value': counts['insured']},
                      {'label': _("Not Insured"), 'value': len(rows) - counts['insured']}]
            if dated:
                notes.append(_("Insurance is as it stands today: the file keeps no date for it."))
        if payment:
            filters.append((_("Salary Payment"), self._label(self, 'payment')))
            cards += self._payment_cards(counts, len(rows))
            if dated:
                notes.append(_("The salary payment is the contract's on %(day)s.",
                               day=fields.Date.to_string(on)))
        return {
            'title': _("Employee Register"),
            'filters': filters,
            'cards': cards,
            'notes': notes,
            'columns': self._columns(personal, payment, counts['to_correct']),
            'groups': groups,
            'empty': _("No employees in this scope."),
            'signatures': [_("Prepared by"), _("HR Manager")],
        }

    def _employees_on(self, on, dated):
        """Who the register lists on `on`, and the branch each of them was in that day."""
        today = fields.Date.context_today(self)
        # Senior management runs the company rather than works in it, and the owner and the CCO
        # only watch it: out of every employee list.
        domain = without_watch_only(self.env, [('retail_is_executive', '=', False)]
                                    + self._employee_domain(field=None, branches=not dated))
        if on >= today:
            domain.append(('active', '=', True))
        if self.job_ids:
            domain.append(('job_id', 'in', self.job_ids.ids))
        employees = self._reader('hr.employee').search(domain).sudo()
        if dated:
            employees = employees.filtered(
                # An archived record with no last day on file would otherwise count as employed
                # for ever, on every past day.
                lambda e: e._retail_employed_on(on)
                and (e.active or e._retail_employment_window()[1]))
        else:
            # Today's register is everybody on the books. A contract that ended on paper or starts
            # later is a file to correct, written beside the name; only a departure recorded takes
            # somebody off.
            employees = employees.filtered(
                lambda e: not e.departure_date or e.departure_date >= on)
        branch_of = {employee.id: employee._retail_department_on(on) if dated
                     else employee.department_id for employee in employees}
        if dated and self.department_ids:
            chosen = self.department_ids.sudo()._retail_subtree()
            employees = employees.filtered(lambda e: branch_of[e.id] in chosen)
        return employees, branch_of

    def _row(self, employee, department, personal_on, dated):
        """One person's line; their file only when `personal_on` (the register's day) is given."""
        row = {
            '_branch': department, 'name': employee.name,
            'job': employee.job_id.name or employee.job_title or '',
            'department': department.name or '',
        }
        if personal_on:
            row.update({
                'code': employee.employee_code or '',
                'hired': employee._retail_employment_window()[0] or '',
                'status': self._label(employee, 'retail_employment_status'),
                'insurance': _("Insured") if employee.retail_insurance_status == 'insured'
                else _("Not Insured"),
            })
            if not dated:
                row['file'] = self._file_to_correct(employee, personal_on)
        return row

    # Methods, not static: _ finds the reader's language through `self`.
    def _payment_cards(self, counts, everybody):
        cards = [{'label': _("Paid in Cash"), 'value': counts['cash']},
                 {'label': _("Paid by Bank"), 'value': counts['bank']}]
        unrecorded = everybody - counts['cash'] - counts['bank']
        if unrecorded:
            cards.append({'label': _("Payment Not Recorded"), 'value': unrecorded,
                          'tone': 'warn'})
        return cards

    def _columns(self, personal, payment, to_correct):
        shown = (('code', _("Code"), 'text', personal), ('name', _("Employee"), 'text', True),
                 ('job', _("Job"), 'text', True), ('department', _("Department"), 'text', True),
                 ('hired', _("Hired On"), 'date', personal), ('status', _("Status"), 'text', personal),
                 ('insurance', _("Insurance Status"), 'text', personal),
                 ('payment', _("Salary Payment"), 'text', payment),
                 ('file', _("File to Correct"), 'text', to_correct))
        return [{'key': key, 'label': label, 'kind': kind}
                for key, label, kind, show in shown if show]

    def _file_to_correct(self, employee, on):
        """What in this person's file says they do not work here on `on`, though they do."""
        version = employee.version_id
        notes = []
        if employee.hire_date and employee.hire_date > on:
            notes.append(_("Hired from %(day)s", day=employee.hire_date))
        if version.contract_date_start and version.contract_date_start > on:
            notes.append(_("Contract starts on %(day)s", day=version.contract_date_start))
        if version.contract_date_end and version.contract_date_end < on:
            notes.append(_("Contract ended on %(day)s", day=version.contract_date_end))
        return " · ".join(notes)


class ReportEmployee(models.AbstractModel):
    _name = 'report.retail_reports.report_employee'
    _inherit = 'retail.report.parser'
    _description = "Employee Register Values"
    _wizard_model = 'retail.report.employee'
