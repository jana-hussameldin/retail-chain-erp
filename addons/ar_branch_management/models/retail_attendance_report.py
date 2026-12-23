from odoo import models


class RetailAttendanceReport(models.TransientModel):
    _inherit = 'retail.attendance.report'

    def _scope_employees(self, days):
        """Only the people of the branches ticked in the company switcher, the same branches
        whose days the sheet reads (branch_company_rules.xml).

        The people are listed with sudo and the days are read through the rules, so a branch
        left unticked printed its whole staff with no day at all: present 0, rate 0.0%, every
        due day neither there nor absent.
        """
        employees = super()._scope_employees(days)
        ticked = self.env.companies
        return days.employee_id.sudo() | employees.filtered(
            lambda employee: not employee.department_id.branch_company_owner_id
            or employee.department_id.branch_company_owner_id in ticked)

    def _report_sheet(self):
        """The scope names the ticked branches when only some are ticked: it read "All branches"
        over a sheet of two. Branches picked on the report itself
        are named as before."""
        sheet = super()._report_sheet()
        if self.department_ids:
            return sheet
        branches = self.env['hr.department'].sudo().search([('branch_company_id', '!=', False)])
        ticked = branches.filtered(lambda branch: branch.branch_company_id in self.env.companies)
        if ticked != branches:
            sheet['scope'] = ", ".join(ticked.mapped('name')) \
                or ", ".join(self.env.companies.sudo().mapped('name'))
        return sheet
