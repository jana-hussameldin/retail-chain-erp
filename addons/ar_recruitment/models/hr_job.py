from odoo import _, api, fields, models
from odoo.exceptions import UserError


class HrJob(models.Model):
    _inherit = 'hr.job'

    # Read by the applicant's form through its job: the General Manager and senior management opened
    # an applicant and were refused on this one field. The same groups as hr_recruitment's, plus the
    # two.
    expected_degree = fields.Many2one(groups="hr_recruitment.group_hr_recruitment_interviewer,"
                                             "ar_hr.group_ceo,ar_hr.group_executive_viewer")

    @api.model
    def _action_load_recruitment_scenario(self):
        """Refused outright. The button is also taken off the screen (static/src), but this is the
        guard that holds: hr_recruitment writes its invented applicants with convert_file under
        sudo, into the live database, and nothing afterwards tells them apart from real ones."""
        raise UserError(_(
            "Sample data cannot be loaded on this system: it would put invented job positions and "
            "applicants among the real ones. Create a job position instead."))
