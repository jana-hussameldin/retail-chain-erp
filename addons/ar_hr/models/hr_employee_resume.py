from odoo import api, models


class HrEmployeeResume(models.Model):
    """The "internal resume" hr_skills puts on every employee page: one line per job held here,
    with the contract start and end dates of each.

    hr_skills checks only that the reader may open the employee's public card -- which every
    colleague may -- and then reads the contracts as superuser. So every login, a team leader's
    included, read anybody's hire and contract-end dates (rule 10). Those lines are HR's and
    management's, and the employee's own.
    """
    _inherit = 'hr.employee'

    @api.model
    def get_internal_resume_lines(self, res_id, res_model):
        if not res_id:
            return []
        employee_id = (self.env['res.users'].browse(res_id).employee_id.id
                       if res_model == 'res.users' else res_id)
        user = self.env.user
        own = self.env['hr.employee'].sudo().browse(employee_id).user_id == user
        if not (own or user._is_superuser()
                or user.has_group('hr.group_hr_user')
                or user.has_group('ar_hr.group_ceo')
                or user.has_group('ar_hr.group_executive_viewer')):
            return []
        return super().get_internal_resume_lines(res_id, res_model)
