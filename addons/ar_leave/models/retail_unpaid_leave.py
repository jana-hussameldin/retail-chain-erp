"""Why an unpaid leave is taken.

Labour Law 14/2025 gives one unpaid leave as a right: a working mother's leave to care for her
child, Article 57 -- after a year of service, up to two years at a time, at most three times in her
service, two years apart. Any other unpaid leave is an agreement between the company and the
employee, so it only has to say what it is for. The reason is chosen from the three, and the
payroll sheet prints it next to the days.
"""
from dateutil.relativedelta import relativedelta

from odoo import _, api, fields, models
from odoo.exceptions import ValidationError

from .retail_leave_policy import ACTIVE_STATES

UNPAID_XMLID = 'ar_leave.leave_type_unpaid'
CHILDCARE_SERVICE_MONTHS = 12
CHILDCARE_MAX_YEARS = 2
CHILDCARE_MAX_TIMES = 3
CHILDCARE_GAP_YEARS = 2


class HrLeave(models.Model):
    _inherit = 'hr.leave'

    retail_is_unpaid = fields.Boolean(compute='_compute_retail_is_unpaid')
    retail_unpaid_reason = fields.Selection(
        [('childcare', "Childcare (Labour Law, Article 57)"),
         ('personal', "Personal circumstances"),
         ('other', "Other")],
        string="Reason for Unpaid Leave", tracking=True,
        help="Childcare is the one unpaid leave the law gives as a right, and its conditions are "
             "checked. Any other unpaid leave is agreed with the company.")
    retail_unpaid_details = fields.Char(
        string="Details", tracking=True,
        help="What the leave is for, in a few words. Required when the reason is Other.")

    @api.depends('holiday_status_id')
    def _compute_retail_is_unpaid(self):
        unpaid = self.env.ref(UNPAID_XMLID, raise_if_not_found=False)
        for leave in self:
            leave.retail_is_unpaid = bool(unpaid) and leave.holiday_status_id == unpaid

    @api.constrains('holiday_status_id', 'retail_unpaid_reason', 'retail_unpaid_details',
                    'employee_id', 'request_date_from', 'request_date_to', 'state')
    def _check_retail_unpaid_reason(self):
        for leave in self.filtered('retail_is_unpaid'):
            if leave.state not in ACTIVE_STATES:
                continue
            if not leave.retail_unpaid_reason:
                raise ValidationError(_("Say why the unpaid leave is taken: childcare, personal "
                                        "circumstances, or other."))
            if leave.retail_unpaid_reason == 'other' \
                    and not (leave.retail_unpaid_details or '').strip():
                raise ValidationError(_("Write what the unpaid leave is for when the reason is "
                                        "Other."))
            if leave.retail_unpaid_reason == 'childcare':
                leave._retail_check_childcare()

    def _retail_check_childcare(self):
        self.ensure_one()
        employee = self.employee_id.sudo()
        start = self.request_date_from
        end = self.request_date_to or start
        if not (start and employee):
            return
        if employee.sex and employee.sex != 'female':
            raise ValidationError(_("Childcare leave under Article 57 is the working mother's "
                                    "leave; %(employee)s is not recorded as female.",
                                    employee=employee.name))
        if not employee.hire_date:
            raise ValidationError(_("Childcare leave is due after a year of service (Article 57), "
                                    "and %(employee)s has no hire date on file. HR records it "
                                    "first.", employee=employee.name))
        if start < employee.hire_date + relativedelta(months=CHILDCARE_SERVICE_MONTHS):
            raise ValidationError(_("Childcare leave is due after a year of service (Article 57). "
                                    "%(employee)s joined on %(hired)s.", employee=employee.name,
                                    hired=employee.hire_date))
        if end > start + relativedelta(years=CHILDCARE_MAX_YEARS) - relativedelta(days=1):
            raise ValidationError(_("Childcare leave is up to two years at a time (Article 57)."))
        earlier = self.sudo().search([
            ('id', '!=', self.id), ('employee_id', '=', employee.id),
            ('holiday_status_id', '=', self.holiday_status_id.id),
            ('retail_unpaid_reason', '=', 'childcare'), ('state', 'in', ACTIVE_STATES),
            ('request_date_from', '<', start)], order='request_date_to desc')
        if self._retail_occurrences(earlier) >= CHILDCARE_MAX_TIMES:
            raise ValidationError(_("Childcare leave is granted at most three times during "
                                    "service (Article 57), and %(employee)s has had it already.",
                                    employee=employee.name))
        last = earlier[:1]
        if last and start < (last.request_date_to or last.request_date_from) \
                + relativedelta(years=CHILDCARE_GAP_YEARS):
            raise ValidationError(_("Two childcare leaves are at least two years apart (Article "
                                    "57); the last one ended on %(end)s.",
                                    end=last.request_date_to or last.request_date_from))
