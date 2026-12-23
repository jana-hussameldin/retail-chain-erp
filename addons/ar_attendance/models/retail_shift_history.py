"""One person's shifts over a year. The figures are the shift entry's (retail.shift.entry.retail_shift_history),
shown by the screen ar_attendance.ShiftHistory; this is the way in from the employee's file."""
from odoo import _, models


class HrEmployeeShiftHistory(models.Model):
    _inherit = 'hr.employee'

    def action_retail_shift_history(self):
        self.ensure_one()
        return {
            'type': 'ir.actions.client', 'tag': 'retail_shift_history',
            'name': _("Shifts of %(name)s", name=self.name),
            'params': {'employee_id': self.id},
        }
