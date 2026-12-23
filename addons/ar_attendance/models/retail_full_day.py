"""How long a full day is for someone with no shift on the roster: nine hours, eight for the
accountants of the branches and of head office. Set on the job, so HR can change it for any other job."""
from odoo import fields, models

from .retail_attendance_day import FULL_DAY_HOURS


class HrJob(models.Model):
    _inherit = 'hr.job'

    retail_full_day_hours = fields.Float(
        string="Full Day Hours", default=FULL_DAY_HOURS,
        help="The hours a day with no shift on the roster is measured against for this job.")


class HrEmployee(models.Model):
    _inherit = 'hr.employee'

    def _retail_full_day_hours(self):
        self.ensure_one()
        return self.job_id.retail_full_day_hours or FULL_DAY_HOURS
