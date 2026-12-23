"""The employee's own statement from their payslip: every line of the month,
where each deduction came from -- the day, the minutes, the reason -- and the article of the
Labour Law or the clause of the regulation behind it. It is the monthly payroll report's salary
statement (ar_payroll), printed for this one payslip."""
from odoo import _, models
from odoo.exceptions import UserError


class HrPayslipStatement(models.Model):
    _inherit = 'hr.payslip'

    def action_retail_print_statement(self):
        self.ensure_one()
        if self.state != 'done':
            raise UserError(_("The statement is printed from a confirmed payslip: what a draft "
                              "says can still change."))
        report = self.env['retail.salary.charge.report'].create({
            'date_from': self.date_from, 'date_to': self.date_to,
            'employee_ids': [(6, 0, self.employee_id.ids)], 'report_scope': 'statements'})
        return report.action_print()
