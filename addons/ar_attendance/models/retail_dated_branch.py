"""Attendance kept in the branch it was worked in after a transfer. See
ar_hr/models/retail_employee_transfer.py for the rule."""
from datetime import UTC

from odoo import api, fields, models


class HrAttendanceDatedBranch(models.Model):
    _name = 'hr.attendance'
    _inherit = ['hr.attendance', 'retail.dated.branch.mixin']
    _retail_branch_date = 'check_in'

    # Odoo's own field is related to the employee's current department and stored, so it followed
    # every transfer back through the whole history. related=None, because a field redefined in an
    # inheriting class keeps the attributes it does not name, and a related field ignores its
    # compute: without it this was still Odoo's field.
    department_id = fields.Many2one(
        'hr.department', related=None, compute='_compute_retail_dated_branch', store=True,
        index=True, readonly=True, string="Department")

    def _retail_branch_day(self):
        # The day on the branch's clock, not UTC's: a 01:30 arrival on the day of a transfer was
        # filed under the branch the person had just left.
        self.ensure_one()
        if not self.check_in:
            return False
        tz = self.env['hr.employee']._punch_activity_timezone()
        return self.check_in.replace(tzinfo=UTC).astimezone(tz).date()


class RetailTransferClosedMonth(models.Model):
    _inherit = 'retail.employee.transfer'

    @api.model
    def _retail_month_settled(self, employee, departments, date_from, date_to):
        """A month closed for either branch is final: its close has stamped and
        counted the days, so a transfer neither takes them out of the branch left nor adds any to
        the branch joined. The company-wide close holds every branch's days."""
        if super()._retail_month_settled(employee, departments, date_from, date_to):
            return True
        closes = self.env['retail.attendance.month.close'].sudo().search([
            ('state', '=', 'closed'), ('date_from', '<=', date_to),
            ('date_to', '>=', date_from)])
        return any(not close.department_id or close.department_scope_ids & departments
                   for close in closes)


class HrEmployeeDatedHistory(models.Model):
    _inherit = 'hr.employee'

    def _retail_has_dated_history(self):
        return super()._retail_has_dated_history() or bool(
            self.env['retail.attendance.day'].sudo().search_count(
                [('employee_id', 'in', self.ids)], limit=1))
