from odoo import api, models

from odoo.addons.ar_attendance.models.day_memo import day_memo


class RetailAttendanceDay(models.Model):
    _inherit = 'retail.attendance.day'

    @api.model
    def _retail_on_leave(self, employee, day):
        # Not a leave HR's decision on the day recorded: the decision puts the leave on the day
        # itself, and the automatic judgment kept beside it says what the day would be without.
        memo = day_memo(self.env)
        if memo is not None:
            key = ('leaves', employee.id)
            if key not in memo:
                self._retail_memo_leaves(employee, memo)
            return any(first and last and first <= day <= last for first, last in memo[key])
        return bool(self.env['hr.leave'].sudo().search_count([
            ('employee_id', '=', employee.id),
            ('state', '=', 'validate'),
            ('retail_day_decision_id', '=', False),
            ('request_date_from', '<=', day),
            ('request_date_to', '>=', day),
        ], limit=1))

    @api.model
    def _retail_memo_leaves(self, employees, memo):
        """Every approved leave of `employees` into the memo, in one query: a sheet of the
        whole company read them one person at a time."""
        found = {employee.id: [] for employee in employees}
        for leave in self.env['hr.leave'].sudo().search([
                ('employee_id', 'in', employees.ids), ('state', '=', 'validate'),
                ('retail_day_decision_id', '=', False)]):
            found[leave.employee_id.id].append((leave.request_date_from, leave.request_date_to))
        memo.update({('leaves', employee_id): leaves for employee_id, leaves in found.items()})


class HrEmployee(models.Model):
    _inherit = 'hr.employee'

    @api.model
    def _retail_on_leave_ids(self, employees, day):
        leaves = self.env['hr.leave'].sudo().search([
            ('employee_id', 'in', employees.ids),
            ('state', '=', 'validate'),
            ('request_date_from', '<=', day),
            ('request_date_to', '>=', day),
        ])
        return set(leaves.employee_id.ids)
