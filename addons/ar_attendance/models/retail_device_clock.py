import logging

from markupsafe import Markup

from odoo import api, fields, models

_logger = logging.getLogger(__name__)

# The agent posts every fifteen minutes, so a scan normally reaches the server up to fifteen
# minutes after the time it carries. Behind is therefore only wrong past that, with room for a
# late run; ahead is wrong almost at once, since a scan cannot arrive before it was made.
CLOCK_BEHIND_MINUTES = 30
CLOCK_AHEAD_MINUTES = 10
# Fewer scans than this in a day says too little to accuse a terminal of anything.
CLOCK_MIN_SCANS = 5


class RetailDeviceClock(models.Model):
    """Whether a terminal's clock agrees with the server.

    The terminals keep Cairo time on their own clock and the agent converts it. Egypt leaves
    summer time at midnight: a terminal that does not change with it records every
    scan an hour off from then on, and an hour off is a lateness or an hour of overtime on every
    shift. It has happened already -- the Dar Es-Saada terminal was an hour behind.

    The scan's own time is compared with when the server received it. A low percentile of that
    gap, not the average: a terminal that was off for a night delivers its backlog in the
    morning, and those late arrivals say nothing about its clock.
    """
    _inherit = 'retail.biometric.device'

    clock_offset = fields.Integer(
        string="Clock Off By (min)", readonly=True,
        help="How far the terminal's clock seemed to be from the server's over the last day, in "
             "minutes: positive behind, negative ahead. Checked every hour from the scans it "
             "delivered.")
    clock_checked_at = fields.Datetime(string="Clock Checked", readonly=True)
    clock_wrong = fields.Boolean(string="Clock Wrong", readonly=True, copy=False)

    @api.model
    def _retail_clock_offsets(self, devices):
        """{device id: minutes} from the last day's deliveries, for terminals with enough scans."""
        if not devices:
            return {}
        self.env['retail.attendance.punch'].flush_model(['device_id', 'punch_time'])
        self.env.cr.execute("""
            SELECT device_id,
                   percentile_cont(0.1) WITHIN GROUP (
                       ORDER BY extract(epoch FROM create_date - punch_time) / 60.0),
                   count(*)
              FROM retail_attendance_punch
             WHERE device_id IN %s
               AND create_date >= (now() AT TIME ZONE 'UTC') - interval '1 day'
          GROUP BY device_id
        """, [tuple(devices.ids)])
        return {device_id: round(offset) for device_id, offset, scans in self.env.cr.fetchall()
                if scans >= CLOCK_MIN_SCANS}

    @api.model
    def _cron_check_clocks(self):
        """Record every terminal's offset, and tell the people who follow the terminals up once
        per wrong clock: the flag clears when the clock is right again."""
        devices = self.sudo().search([])
        offsets = self._retail_clock_offsets(devices)
        now = fields.Datetime.now()
        newly_wrong = self.browse()
        for device in devices:
            if device.id not in offsets:
                continue
            offset = offsets[device.id]
            wrong = offset > CLOCK_BEHIND_MINUTES or offset < -CLOCK_AHEAD_MINUTES
            if wrong and not device.clock_wrong:
                newly_wrong |= device
            device.write({'clock_offset': offset, 'clock_checked_at': now, 'clock_wrong': wrong})
        if newly_wrong:
            self._notify_wrong_clock(newly_wrong)
        return len(newly_wrong)

    @api.model
    def _notify_wrong_clock(self, devices):
        Board = self.env['retail.task.board']
        told = False
        for user in self._silence_overseers():
            try:
                env = self.with_context(lang=user.lang or 'ar_001').env
                lines = [
                    (env._("%(terminal)s (%(branch)s): about %(minutes)s minutes behind",
                           terminal=device.name, branch=device.department_id.name or '',
                           minutes=device.clock_offset)
                     if device.clock_offset > 0 else
                     env._("%(terminal)s (%(branch)s): about %(minutes)s minutes ahead",
                           terminal=device.name, branch=device.department_id.name or '',
                           minutes=-device.clock_offset))
                    for device in devices]
                body = Markup('<p>%s</p><ul>%s</ul><p>%s</p>') % (
                    env._("A fingerprint terminal's clock does not agree with the server:"),
                    Markup('').join(Markup('<li>%s</li>') % line for line in lines),
                    env._("Every scan on it is recorded at the wrong time, so lateness and "
                          "overtime come out wrong. Set the terminal's date and time to Cairo "
                          "time, then check the days since it went wrong."))
                Board._retail_chat(user, body, push={
                    'title': env._("A fingerprint terminal's clock is wrong"),
                    'body': "\n".join(lines),
                    'badge': Board._retail_badge_for(user),
                })
                told = True
            except Exception:  # noqa: BLE001 -- one person's failure must not silence the rest
                _logger.exception("retail: wrong-clock alert failed for user %s", user.id)
        if not told:
            _logger.warning("retail: %d terminal(s) with a wrong clock and nobody told",
                            len(devices))
        return told
