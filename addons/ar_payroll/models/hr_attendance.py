from odoo import fields, models


class HrAttendance(models.Model):
    _inherit = 'hr.attendance'

    # Approved overtime is collected by any later payslip, not only the one whose month holds the
    # shift day -- hours approved after that payslip was confirmed would otherwise never be paid
    # -- so which payslip paid them has to be written down, or the next one would pay them again.
    retail_payslip_id = fields.Many2one(
        'hr.payslip', string="Overtime Paid On", readonly=True, copy=False,
        ondelete='set null', index='btree_not_null',
        groups='hr.group_hr_user,ar_payroll.group_payroll_officer,payroll.group_payroll_user')

    def _retail_overtime_restamp_excluded(self):
        """Overtime already paid on a confirmed payslip is settled, and a change of multiplier must
        never reach back into it.

        The test is the payslip, not the attendance month: payroll collects approved overtime by
        shift day between a payslip's date_from and date_to, so an attendance inside the period of
        a done, non-refund payslip of the same employee is money that has left. One search
        for all the employees involved, then the matching is done in memory.
        """
        excluded = super()._retail_overtime_restamp_excluded()
        if not self:
            return excluded
        settled = self.env['hr.payslip'].sudo().search([
            ('employee_id', 'in', self.employee_id.ids),
            ('state', '=', 'done'),
            ('credit_note', '!=', True),
        ])
        periods = {}
        for payslip in settled:
            periods.setdefault(payslip.employee_id.id, []).append(
                (payslip.date_from, payslip.date_to))
        for attendance in self:
            day = attendance.retail_shift_day
            if day and any(start <= day <= end
                           for start, end in periods.get(attendance.employee_id.id, ())):
                excluded |= attendance
        return excluded
