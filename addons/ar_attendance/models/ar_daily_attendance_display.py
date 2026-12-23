"""What the daily check in / out list shows beside the two scans: the times alone -- the day is its own column, and repeating it in three columns was
the list's noise -- how long the day was, and what the day is."""
from zoneinfo import ZoneInfo

from odoo import api, fields, models


class ArDailyAttendanceDisplay(models.Model):
    _inherit = 'ar.daily.attendance'

    retail_in_time = fields.Char(string="In", compute='_compute_retail_display')
    retail_out_time = fields.Char(string="Out", compute='_compute_retail_display')
    retail_hours = fields.Float(string="Duration", compute='_compute_retail_display')
    retail_day_state = fields.Selection(
        [('full', "In and out"), ('single', "No check-out yet"), ('manual', "Entered by hand")],
        string="Status", compute='_compute_retail_display')

    @api.depends_context('tz')
    @api.depends('check_in', 'check_out', 'has_manual_attendance')
    def _compute_retail_display(self):
        zone = ZoneInfo(self.env.context.get('tz') or self.env.user.tz or 'Africa/Cairo')

        def clock(moment):
            if not moment:
                return False
            local = moment.replace(tzinfo=ZoneInfo('UTC')).astimezone(zone)
            return "%d:%02d %s" % (local.hour % 12 or 12, local.minute, "ص" if local.hour < 12 else "م")

        for day in self:
            day.retail_in_time = clock(day.check_in)
            day.retail_out_time = clock(day.check_out)
            day.retail_hours = (day.check_out - day.check_in).total_seconds() / 3600 \
                if day.check_in and day.check_out else 0.0
            day.retail_day_state = 'manual' if day.has_manual_attendance \
                else 'full' if day.check_out else 'single'
