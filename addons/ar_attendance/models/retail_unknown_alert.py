"""Tell HR when a terminal reports a number that belongs to nobody.

WHAT IS NOTIFIED, AND WHY IT IS NOT EVERY PUNCH
The thing somebody can act on is a NUMBER, not a scan. Number 47 at Maadi belongs to nobody;
linking it once resolves every punch it has ever produced and every one it ever will. Notifying
per punch would have sent 21,594 messages for Maadi alone and 909 for head office, all saying
the same thirteen things.

So one notification per (terminal, number) pair, the first time that pair is seen, and never
again for it.

THE BACKLOG IS BASELINED, NOT ANNOUNCED
There are already 125 such pairs, some first seen in June 2024. Firing 125 notifications on
install about months-old data would train everybody to ignore the notification, which is the only
thing it has going for it. On install the pairs that already exist are recorded as seen, silently.
From then on a notification means something genuinely new turned up.

The backlog itself is not lost: it is what the Unknown Punches screen has always been for.
"""
import logging

from odoo import _, api, fields, models

_logger = logging.getLogger(__name__)

RECIPIENT_GROUP = 'hr.group_hr_user'


class RetailUnknownPunchAlert(models.Model):
    _name = 'retail.unknown.punch.alert'
    _description = "Unknown Terminal Number Already Reported"
    _order = 'first_seen desc, id desc'
    _rec_name = 'device_user_id'

    device_id = fields.Many2one(
        'retail.biometric.device', string="Terminal",
        required=True, index=True, ondelete='cascade')
    device_user_id = fields.Char(string="Number on Device", required=True, index=True)
    first_seen = fields.Datetime(
        string="First Seen", required=True, default=fields.Datetime.now,
        help="When this number first turned up on a punch with nobody enrolled under it.")
    notified = fields.Boolean(
        string="Notified", default=False,
        help="False on the rows written when this feature was installed: they are the backlog "
             "that existed already, recorded so it is not announced as news.")
    resolved = fields.Boolean(
        string="Linked Since", compute='_compute_resolved',
        help="Somebody has since been enrolled under this number.")

    # The pair is the identity, exactly as it is for an enrolment: the same number on two
    # terminals is two different people, so it is two separate things to report.
    _pair_uniq = models.Constraint(
        'unique (device_id, device_user_id)',
        "This terminal number has already been reported.")

    def _compute_resolved(self):
        Enrolment = self.env['retail.device.enrolment'].sudo()
        for alert in self:
            alert.resolved = bool(Enrolment.search_count([
                ('device_id', '=', alert.device_id.id),
                ('device_user_id', '=', alert.device_user_id),
            ]))

    # ------------------------------------------------------------------ finding them

    @api.model
    def _unknown_pairs(self):
        """Every (terminal, number) currently sitting on punches with nobody enrolled under it.

        Grouped through the ORM rather than in raw SQL. The first version queried the table
        directly and could not see punches the ORM had not flushed yet, so it reported nothing at
        all for scans taken in the same transaction. The cron would probably never have noticed,
        which is worse: it would have been a query that works in production and is wrong whenever
        anything else looks at it.
        """
        groups = self.env['retail.attendance.punch'].sudo()._read_group(
            [('employee_id', '=', False),
             ('device_user_id', '!=', False),
             ('state', '=', 'unmatched')],
            groupby=['device_id', 'device_user_id'],
            aggregates=['punch_time:min'],
        )
        return [(device.id, number, first_seen)
                for device, number, first_seen in groups if device]

    @api.model
    def _record_baseline(self):
        """Write down what is already unknown, without telling anybody.

        Runs once, from the data file, on install and on upgrade alike. Guarded by there being no
        rows yet rather than by a marker: this table exists only for this purpose, so empty can
        only mean the baseline has not been taken.
        """
        if self.sudo().search_count([]):
            return 0
        rows = self._unknown_pairs()
        if not rows:
            return 0
        self.sudo().create([{
            'device_id': device_id,
            'device_user_id': number,
            'first_seen': first_seen,
            'notified': False,
        } for device_id, number, first_seen in rows])
        _logger.info(
            "retail: %d terminal number(s) already belonged to nobody and were recorded as "
            "the starting point. They are not announced; the Unknown Punches screen is where "
            "that backlog lives.", len(rows))
        return len(rows)

    # ------------------------------------------------------------------ the notification

    @api.model
    def _cron_notify_unknown_numbers(self):
        """Report numbers that turned up since the last run. Nothing new means nothing sent."""
        known = {(a.device_id.id, a.device_user_id) for a in self.sudo().search([])}
        fresh = [row for row in self._unknown_pairs() if (row[0], row[1]) not in known]
        if not fresh:
            return 0

        created = self.sudo().create([{
            'device_id': device_id,
            'device_user_id': number,
            'first_seen': first_seen,
            'notified': True,
        } for device_id, number, first_seen in fresh])

        self._send(created)
        _logger.info("retail: %d new unknown terminal number(s) reported to HR", len(created))
        return len(created)

    @api.model
    def _send(self, alerts):
        """One message for the batch, listing what turned up.

        Batched rather than one per number because a run that finds six new numbers is one event
        for the reader: six separate messages saying the same sentence is how a notification
        becomes noise.
        """
        group = self.env.ref(RECIPIENT_GROUP, raise_if_not_found=False)
        partners = group.all_user_ids.partner_id if group else self.env['res.partner']
        # admin and __system__ are members of almost everything by construction, so counting them
        # as recipients would make this look delivered when nobody real was told.
        partners = partners.filtered(lambda p: p.user_ids and all(
            u.id > 2 for u in p.user_ids))
        if not partners:
            _logger.warning(
                "retail: %d new unknown terminal number(s), and nobody is in %s to tell. "
                "The rows are recorded; assign somebody to that role and they will be listed on "
                "the Unknown Punches screen either way.", len(alerts), RECIPIENT_GROUP)
            return False

        lines = ''.join(
            '<li>%s &mdash; number <b>%s</b>, first seen %s</li>' % (
                alert.device_id.display_name, alert.device_user_id, alert.first_seen)
            for alert in alerts)
        body = _(
            "<p>%(count)s new number(s) scanned on a terminal, with nobody enrolled under them. "
            "Their punches are stored and waiting; linking the number brings in everything it "
            "has already produced.</p><ul>%(lines)s</ul>",
            count=len(alerts), lines=lines,
        )
        self.env['mail.thread'].sudo().message_notify(
            partner_ids=partners.ids,
            subject=_("New fingerprint with no employee"),
            body=body,
        )
        return True

    def action_open_unknown_punches(self):
        action = self.env['ir.actions.act_window']._for_xml_id(
            'ar_attendance.action_unknown_punches')
        action['domain'] = [('device_id', '=', self.device_id.id),
                            ('device_user_id', '=', self.device_user_id)]
        return action
