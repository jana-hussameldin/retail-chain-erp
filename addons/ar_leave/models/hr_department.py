"""A new branch manager changes who approves two people's leave: the old manager's and the new
one's.

leave_manager_id is a stored field, recomputed when an EMPLOYEE's own record changes. A branch
manager's own leave is the General Manager's and everybody else's in the branch is HR's, so a new
hr.department.manager_id moves both without touching either record.
"""
from odoo import models


class HrDepartment(models.Model):
    _inherit = 'hr.department'

    def write(self, vals):
        result = super().write(vals)
        if 'manager_id' in vals:
            affected = self.env['hr.employee'].sudo().search(
                [('department_id', 'child_of', self.ids)])
            if affected:
                affected._compute_leave_manager()
        return result
