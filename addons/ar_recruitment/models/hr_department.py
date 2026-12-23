from odoo import fields, models


class HrDepartment(models.Model):
    """The departments screen counts each department's hires and openings from its jobs, and the
    job's "Hired" figure is kept for recruitment: everybody else opening Departments -- the GM,
    a team leader, finance -- got an AccessError for a field they never asked for. The counts are
    totals, not anybody's record, so they are worked out as the system."""
    _inherit = 'hr.department'

    new_hired_employee = fields.Integer(compute_sudo=True)
    expected_employee = fields.Integer(compute_sudo=True)
