"""The month on the employee's card: days absent and minutes late this
financial month, beside the permission balance already there. A team
leader reads it for their own people, whom alone their access reaches."""
from odoo import api, fields, models

# Senior management too: they read every branch's attendance already.
READERS = ('hr.group_hr_user,ar_hr.group_team_leader,'
           'ar_hr.group_ceo,ar_hr.group_executive_viewer')


class HrEmployeeMonthOnCard(models.Model):
    _inherit = 'hr.employee'

    retail_month_absent_days = fields.Integer(
        string="Absent this month", compute='_compute_retail_month_on_card', groups=READERS)
    retail_month_late_minutes = fields.Integer(
        string="Counted minutes late this month", compute='_compute_retail_month_on_card',
        groups=READERS)
    # «المتمم» beside the lateness, not inside it: two different figures.
    retail_month_motammem_minutes = fields.Integer(
        string="Time not worked this month", compute='_compute_retail_month_on_card',
        groups=READERS)

    @api.depends_context('uid')
    def _compute_retail_month_on_card(self):
        date_from, date_to = self.env['res.company']._retail_financial_month()
        Day = self.env['retail.attendance.day'].sudo()
        span = [('employee_id', 'in', self.ids), ('date', '>=', date_from), ('date', '<=', date_to)]
        absent = dict(Day._read_group(span + [('state', '=', 'absent')],
                                      ['employee_id'], ['__count']))
        # The minutes the rules act on (excess_minutes), not the raw ones before grace: the
        # figure the month close and the deductions read, so the card agrees with them.
        minutes = {employee: (late, motammem) for employee, late, motammem in Day._read_group(
            span, ['employee_id'], ['excess_minutes:sum', 'motammem_minutes:sum'])}
        for employee in self:
            late, motammem = minutes.get(employee, (0, 0))
            employee.retail_month_absent_days = absent.get(employee, 0)
            employee.retail_month_late_minutes = late or 0
            employee.retail_month_motammem_minutes = motammem or 0
