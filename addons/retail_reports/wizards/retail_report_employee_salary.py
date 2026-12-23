"""Employee salaries: what everybody is paid as their file stands today, not a month's payslips --
the name, the job, the hire date, the branch, the wage and the transport allowance.

Pay from the first figure to the last (house rule 10): its readers are those of the wage changes.
"""
from odoo import _, fields, models
from odoo.addons.ar_hr.models.hr_employee import without_watch_only


class RetailReportEmployeeSalary(models.TransientModel):
    _name = 'retail.report.employee.salary'
    _inherit = 'retail.report.wizard'
    _description = "Employee Salaries Report"
    _report_xmlid = 'retail_reports.action_report_employee_salary'
    _report_title = "Employee Salaries Report"
    _source_model = 'retail.wage.change'

    def _sheet(self):
        today = fields.Date.context_today(self)
        # Everybody on the books today, as the employee register lists them.
        employees = self._reader('hr.employee').search(without_watch_only(
            self.env, [('retail_is_executive', '=', False), ('active', '=', True)]
            + self._employee_domain(field=None))).sudo().filtered(
                lambda e: not e.departure_date or e.departure_date >= today)
        rows = [{
            '_branch': employee.department_id, 'name': employee.name,
            'code': employee.employee_code or '', 'job': employee.job_id.name or '',
            'hired': employee.hire_date,
            'wage': employee.wage, 'transport': employee.retail_transport_allowance or None,
            '_tone': None if employee.wage else 'warn',
        } for employee in employees]
        groups, totals = self._group_rows(rows, ['wage', 'transport'])
        totals = totals or {}
        cards = [
            {'label': _("Employees"), 'value': len(rows)},
            {'label': _("Total Wages"), 'value': totals.get('wage', 0.0), 'kind': 'money'},
            {'label': _("Total Transport Allowances"), 'value': totals.get('transport', 0.0),
             'kind': 'money'},
        ]
        missing = sum(1 for row in rows if not row['wage'])
        if missing:
            cards.append({'label': _("No wage on file"), 'value': missing, 'tone': 'warn'})
        return {
            'title': _("Employee Salaries Report"),
            'department_line': _("Human Resources - Payroll"),
            'filters': [(_("As of"), fields.Date.to_string(today)), *self._scope_filters()],
            'cards': cards,
            'columns': [
                {'key': 'code', 'label': _("Employee Code"), 'kind': 'text'},
                {'key': 'name', 'label': _("Employee"), 'kind': 'text'},
                {'key': 'job', 'label': _("Job Position"), 'kind': 'text'},
                {'key': 'hired', 'label': _("Hire Date"), 'kind': 'date'},
                {'key': 'wage', 'label': _("Wage"), 'kind': 'money'},
                {'key': 'transport', 'label': _("Transport Allowance"), 'kind': 'money'},
            ],
            'groups': groups, 'totals': totals or None,
            'empty': _("Nobody on the books in the chosen branches."),
        }

    def _retail_file_stem(self, sheet):
        return "%s %s" % (sheet['title'], fields.Date.context_today(self))


class ReportEmployeeSalary(models.AbstractModel):
    _name = 'report.retail_reports.report_employee_salary'
    _inherit = 'retail.report.parser'
    _description = "Employee Salaries Report Values"
    _wizard_model = 'retail.report.employee.salary'
