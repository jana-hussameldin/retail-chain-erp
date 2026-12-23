from odoo import api, fields, models

# Imported from hr_employee and not the reverse: the import order decides the order Odoo sets the
# models up in, and this SQL view must be built after hr_employee has its columns.
from .hr_employee import readable_field_names, without_watch_only


class HrEmployeePublic(models.Model):
    """Expose the staff number to every internal user.

    hr.employee is readable only by HR and by the handful of supervision roles their record rules
    let through; everyone else silently falls back to this model. hr.employee.public is a SQL view
    (_auto = False) whose columns are generated from the fields declared on it -- see
    hr/models/hr_employee_public.py::_get_fields, which emits `e.<name>` for every stored field it
    finds here. Declaring the field is therefore the whole job: the column appears the next time
    init rebuilds the view, which happens when this module is installed or upgraded.

    readonly=True to match every other field on this model: the view has no write path, and the
    code is edited on hr.employee itself.
    """
    _inherit = 'hr.employee.public'

    employee_code = fields.Char(readonly=True)
    retail_is_executive = fields.Boolean(string="Senior Management", readonly=True)

    # House rule 10: outside HR, a colleague is a name, a job, a department and a face. Odoo's
    # public profile also hands every internal user the work email, phones, work address and work
    # location. HR reads hr.employee and is not affected; everybody keeps their own through My
    # Profile. work_location_name and work_location_type stay readable: the presence widget asks for
    # both on every card, and the location is the branch, which the department and the company
    # already name.
    work_email = fields.Char(groups="hr.group_hr_user")
    work_phone = fields.Char(groups="hr.group_hr_user")
    mobile_phone = fields.Char(groups="hr.group_hr_user")
    address_id = fields.Many2one(groups="hr.group_hr_user")
    work_location_id = fields.Many2one(groups="hr.group_hr_user")

    @api.model
    def name_search(self, name='', domain=None, operator='ilike', limit=100):
        return super().name_search(name, without_watch_only(self.env, domain), operator, limit)

    def get_avatar_card_data(self, fields):
        return super().get_avatar_card_data(readable_field_names(self, fields))
