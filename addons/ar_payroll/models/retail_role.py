from odoo import api, models

# Placed after the Team Leader, ahead of the roles that have nothing to do with pay.
_AFTER = 'ar_hr.group_team_leader'

PAYROLL_ROLES = [
    ('ar_payroll.group_branch_accountant', "Branch Accountant",
     "Records deductions and advances for their own branch. Nobody else may."),
    # Ours, not OCA's payroll.group_payroll_user: that group implies HR Manager, so appointing it
    # here handed out the right to delete employees as a side effect. Every HR officer already
    # holds this one; the row is for somebody outside HR who runs payroll.
    ('ar_payroll.group_payroll_officer', "Payroll Officer",
     "Generates and confirms payslips and reads wages. Every HR officer holds it."),
    ('payroll.group_payroll_manager', "Payroll Manager",
     "Payslips plus the salary structures and rules behind them."),
]


class RetailRoleAssignWizard(models.TransientModel):
    _inherit = 'retail.role.assign.wizard'

    @api.model
    def _retail_roles(self):
        roles = super()._retail_roles()
        position = next(
            (index + 1 for index, (xmlid, _n, _d) in enumerate(roles) if xmlid == _AFTER),
            len(roles))
        return roles[:position] + PAYROLL_ROLES + roles[position:]
