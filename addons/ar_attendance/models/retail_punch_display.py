"""What the punch screen shows at a glance: the time as it
was read on the terminal's wall, its day in words, and the person's other scans that day."""
from datetime import datetime, time, timedelta
from zoneinfo import ZoneInfo

from babel.dates import format_date

from odoo import api, fields, models
from odoo.tools.misc import babel_locale_parse

UTC = ZoneInfo('UTC')


class RetailPunchDisplay(models.Model):
    _inherit = 'retail.attendance.punch'

    retail_clock = fields.Char(string="Time", compute='_compute_retail_clock')
    retail_day_words = fields.Char(string="Day", compute='_compute_retail_clock')
    retail_day_punch_ids = fields.Many2many(
        'retail.attendance.punch', string="That day's scans", compute='_compute_retail_day_punches')

    def _retail_zone(self):
        return self.env['retail.attendance.punch']._pairing_settings()['tz']

    @api.depends_context('lang', 'tz')
    @api.depends('punch_time')
    def _compute_retail_clock(self):
        # The reader's clock, as every other time on screen is shown; the attendance timezone when
        # they have none.
        tz = self.env.context.get('tz') or self.env.user.tz
        zone = ZoneInfo(tz) if tz else self._retail_zone()
        locale = babel_locale_parse(self.env.lang or 'en_US')
        for punch in self:
            if not punch.punch_time:
                punch.retail_clock = punch.retail_day_words = False
                continue
            local = punch.punch_time.replace(tzinfo=UTC).astimezone(zone)
            punch.retail_clock = "%d:%02d %s" % (
                local.hour % 12 or 12, local.minute, "ص" if local.hour < 12 else "م")
            punch.retail_day_words = format_date(local.date(), 'EEEE d MMMM y', locale=locale)

    @api.depends('employee_id', 'punch_time')
    def _compute_retail_day_punches(self):
        """The person's scans on the same local day, this one among them, earliest first. Read as
        whoever is looking: each sees what their own rules let them see."""
        zone = self._retail_zone()
        for punch in self:
            if not (punch.employee_id and punch.punch_time):
                punch.retail_day_punch_ids = punch
                continue
            day = punch.punch_time.replace(tzinfo=UTC).astimezone(zone).date()
            start = datetime.combine(day, time.min, tzinfo=zone).astimezone(UTC).replace(tzinfo=None)
            punch.retail_day_punch_ids = self.search([
                ('employee_id', '=', punch.employee_id.id),
                ('punch_time', '>=', start), ('punch_time', '<', start + timedelta(days=1)),
            ], order='punch_time')
