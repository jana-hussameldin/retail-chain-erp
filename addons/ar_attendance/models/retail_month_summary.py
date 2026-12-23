from odoo import _, fields, models


class HrEmployeeMonthSummary(models.Model):
    """One person's month in a few numbers: pick an employee on any attendance
    list and their days, lateness, deductions and overtime for the month on screen appear above
    it, without opening four screens to add them up."""
    _inherit = 'hr.employee'

    def retail_month_summary(self, date_from, date_to):
        """[{key, label, value, tone}] for this employee between the two dates (inclusive).

        Readable by whoever can read the employee -- a team leader sees their own people -- and then
        counted in sudo, because a team leader reads attendance through record rules that the
        counts below do not need to re-apply. No money: hours, minutes and days only."""
        self.ensure_one()
        self.check_access('read')
        date_from = fields.Date.to_date(date_from)
        date_to = fields.Date.to_date(date_to)
        employee = self.sudo()
        in_period = [('employee_id', '=', employee.id),
                     ('date', '>=', date_from), ('date', '<=', date_to)]
        days = self.env['retail.attendance.day'].sudo().search(in_period)
        present = self.env['ar.daily.attendance'].sudo().search_count(in_period)
        overtime = self.env['hr.attendance'].sudo().search([
            ('employee_id', '=', employee.id),
            ('retail_shift_day', '>=', date_from), ('retail_shift_day', '<=', date_to),
            ('retail_overtime_state', 'in', ('draft', 'proposed', 'approved'))])
        late = sum(days.filtered('late_arrival').mapped('late_minutes'))
        totals = self.env['retail.attendance.day']._retail_ladder_totals(days)
        hours = sum(overtime.mapped('retail_overtime_hours'))
        lines = [
            {'key': 'present', 'label': _("Days attended"), 'value': present, 'tone': 'success'},
            {'key': 'absent', 'label': _("Absences"), 'value': totals['absent'],
             'tone': 'danger' if totals['absent'] else 'neutral'},
            {'key': 'late_days', 'label': _("Late days"), 'value': totals['late_days'],
             'tone': 'warning' if totals['late_days'] else 'neutral'},
            {'key': 'late', 'label': _("Minutes late"), 'value': late,
             'tone': 'warning' if late else 'neutral'},
            {'key': 'forgotten', 'label': _("Forgotten punches"), 'value': totals['forgotten'],
             'tone': 'warning' if totals['forgotten'] else 'neutral'},
        ]
        # The ladder in order: the balance the first late days spent, the warnings once it ran
        # out, then the days deducted.
        if totals['permission_left'] is not None:
            lines.append({'key': 'permission_left', 'label': _("Permission minutes left"),
                          'value': totals['permission_left'],
                          'tone': 'neutral' if totals['permission_left'] else 'warning'})
        lines += [
            {'key': 'warnings', 'label': _("Warnings"), 'value': totals['warnings'],
             'tone': 'warning' if totals['warnings'] else 'neutral'},
            {'key': 'deducted', 'label': _("Days deducted"),
             'value': "%g" % totals['deduction_days'],
             'tone': 'danger' if totals['deduction_days'] else 'neutral'},
            {'key': 'overtime', 'label': _("Overtime hours"), 'value': "%g" % round(hours, 2),
             'tone': 'success' if hours else 'neutral'},
        ]
        return lines + employee._retail_month_summary_extra(date_from, date_to)

    def _retail_month_summary_extra(self, date_from, date_to):
        """More lines from modules that know more -- ar_leave adds the leave balance."""
        return []

    def action_retail_attendance_calendar(self):
        """This employee's attendance days on a month calendar, opening on the current financial
        month, with the list and the month's buttons one tab away."""
        self.ensure_one()
        action = self.env['ir.actions.act_window']._for_xml_id(
            'ar_attendance.action_attendance_day')
        start = self.env.company._retail_financial_month()[0]
        action.update({
            'name': _("Attendance Calendar: %(name)s", name=self.name),
            'domain': [('employee_id', '=', self.id)],
            'views': [(self.env.ref('ar_attendance.view_attendance_day_calendar').id, 'calendar'),
                      (self.env.ref('ar_attendance.view_attendance_day_list').id, 'list'),
                      (False, 'form')],
            'context': {'initial_date': fields.Date.to_string(start),
                        'search_default_employee_id': self.id,
                        'retail_quick_months': 1, 'retail_quick_summary': 1},
        })
        return action
