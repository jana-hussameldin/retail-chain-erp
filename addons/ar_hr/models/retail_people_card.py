"""The employee's card on the people board: the first letter of the name where
there is no photo, and years with the company, said the way HR says it, for HR only -- a branch
manager's card stays the name and the job (rule 10)."""
from dateutil.relativedelta import relativedelta

from odoo import _, api, fields, models


class HrEmployeePeopleCard(models.Model):
    _inherit = 'hr.employee'

    retail_initial = fields.Char(string="Initial", compute='_compute_retail_initial')
    retail_tenure_label = fields.Char(
        string="With us", compute='_compute_retail_tenure_label', groups='hr.group_hr_user')

    @api.depends('name')
    def _compute_retail_initial(self):
        for employee in self:
            employee.retail_initial = (employee.name or '?').strip()[:1]

    @api.depends('hire_date')
    def _compute_retail_tenure_label(self):
        today = self.env['res.company']._retail_today()
        for employee in self:
            hired = employee.hire_date
            if not hired or hired > today:
                employee.retail_tenure_label = False
                continue
            span = relativedelta(today, hired)
            if span.years:
                employee.retail_tenure_label = _("%s years with us", span.years)
            elif span.months:
                employee.retail_tenure_label = _("%s months with us", span.months)
            else:
                employee.retail_tenure_label = _("New this month")
