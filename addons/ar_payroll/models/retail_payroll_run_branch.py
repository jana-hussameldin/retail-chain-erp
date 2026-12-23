"""The run, branch by branch: whose month is closed, what still waits, and the way to close it
.

A run makes no payslip for a branch whose attendance month is not closed or that still has a
deduction, an advance or a violation waiting for a decision (_retail_not_ready). That rule
was only visible after the fact, as names in the «Left out» panel. Each branch of the run is now
a row saying where it stands, with a button opening that branch's month close.

Only which branches the run covers is stored. Whether each is ready is read live, from the same
_retail_not_ready the generating reads, so the row and the payslips cannot disagree.
"""
from odoo import _, api, fields, models


class RetailPayrollRunBranch(models.Model):
    _name = 'retail.payroll.run.branch'
    _description = 'Payroll Run Branch'
    _order = 'run_id, sequence, id'

    run_id = fields.Many2one('hr.payslip.run', required=True, ondelete='cascade', index=True)
    department_id = fields.Many2one('hr.department', string="Branch", required=True,
                                    ondelete='cascade')
    sequence = fields.Integer()
    employee_count = fields.Integer(string="Employees", compute='_compute_state')
    payslip_count = fields.Integer(string="Payslips", compute='_compute_state')
    close_id = fields.Many2one('retail.attendance.month.close', string="Month close",
                               compute='_compute_state')
    attendance_state = fields.Selection(
        [('closed', "Closed"), ('to_approve', "Waiting for the GM"), ('open', "Open"),
         ('none', "Not started")],
        string="Attendance month", compute='_compute_state')
    waiting = fields.Char(string="Still waiting", compute='_compute_state')
    is_ready = fields.Boolean(string="Ready", compute='_compute_state')

    _run_branch_unique = models.Constraint(
        'unique (run_id, department_id)',
        "A branch is listed once on a run.",
    )

    @api.depends_context('uid')
    def _compute_state(self):
        Close = self.env['retail.attendance.month.close'].sudo()
        for run in self.run_id:
            not_closed = run.NOT_READY_ATTENDANCE
            lines = self.filtered(lambda line, r=run: line.run_id == r)
            employees = run._retail_employees()
            not_ready = run._retail_not_ready(employees) if employees else {}
            closes = Close.search([('date_from', '<=', run.date_end),
                                   ('date_to', '>=', run.date_start)])
            company_wide = closes.filtered(lambda close: not close.department_id)[:1]
            slips = run.slip_ids.filtered(lambda slip: slip.state != 'cancel')
            by_branch = {}
            for employee in employees:
                branch = run._retail_branch_of(employee)
                by_branch[branch] = by_branch.get(branch, employees.browse()) | employee
            for line in lines:
                branch = line.department_id
                mine = by_branch.get(branch, employees.browse())
                reasons = not_ready.get(branch, set())
                close = closes.filtered(lambda c, b=branch: c.department_id == b)[:1] \
                    or company_wide
                line.employee_count = len(mine)
                line.payslip_count = len(slips.filtered(lambda slip, m=mine: slip.employee_id in m))
                line.close_id = close
                if not_closed not in reasons and (mine or close.state == 'closed'):
                    line.attendance_state = 'closed'
                else:
                    line.attendance_state = close.state if close and close.state != 'closed' \
                        else ('open' if close else 'none')
                line.waiting = run._retail_not_ready_text(
                    reasons - {not_closed}) or False
                line.is_ready = not reasons

    def action_open_close(self):
        """That branch's month close: the one there is, or one made for the run's month."""
        self.ensure_one()
        Close = self.env['retail.attendance.month.close']
        if self.close_id:
            self.close_id.check_access('read')
            return {'type': 'ir.actions.act_window', 'res_model': Close._name,
                    'res_id': self.close_id.id, 'view_mode': 'form',
                    'views': [(False, 'form')], 'target': 'current'}
        return Close._retail_open_cycle(self.department_id, self.run_id.date_start)


class HrPayslipRunBranches(models.Model):
    _inherit = 'hr.payslip.run'

    retail_branch_ids = fields.One2many('retail.payroll.run.branch', 'run_id',
                                            string="Branches in this run")
    retail_branch_ready_count = fields.Integer(string="Branches ready",
                                                   compute='_compute_retail_branch_ready')
    retail_branch_count = fields.Integer(string="Branches",
                                             compute='_compute_retail_branch_ready')

    def _compute_retail_branch_ready(self):
        for run in self:
            run.retail_branch_count = len(run.retail_branch_ids)
            run.retail_branch_ready_count = len(run.retail_branch_ids.filtered('is_ready'))

    @api.model_create_multi
    def create(self, vals_list):
        runs = super().create(vals_list)
        runs._retail_sync_branches()
        return runs

    def write(self, vals):
        result = super().write(vals)
        if {'date_start', 'date_end', 'retail_department_ids'} & set(vals):
            self._retail_sync_branches()
        return result

    def _retail_sync_branches(self):
        """One row for each branch the run pays: those of its employees, and the branches
        chosen on it even when nobody is in them yet. In sudo: the rows are bookkeeping of the
        run, which whoever may edit the run already edits."""
        Line = self.env['retail.payroll.run.branch'].sudo()
        for run in self.filtered(lambda r: r.state == 'draft' and r.date_start):
            scoped = run.with_context(allowed_company_ids=self.env.user.company_ids.ids)
            branches = self.env['hr.department'].sudo()
            for employee in scoped._retail_employees():
                branches |= scoped._retail_branch_of(employee)
            branches |= run.retail_department_ids.sudo()
            current = run.sudo().retail_branch_ids
            current.filtered(lambda line, b=branches: line.department_id not in b).unlink()
            have = current.exists().department_id
            ordered = branches.sorted(lambda d: d.name or '')
            Line.create([{'run_id': run.id, 'department_id': branch.id, 'sequence': index}
                         for index, branch in enumerate(ordered) if branch not in have])

    def action_retail_refresh_branches(self):
        self._retail_sync_branches()
        return True
