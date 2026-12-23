"""The General Manager's morning brief: yesterday across the chain in a few
lines -- the attendance against the same day a week before, the branch that did best and worst,
and whatever looked unusual.

Written by the system itself, in fixed sentences, from figures it computes the same way every
time. No outside service and no key, so nothing about an employee leaves the server and the brief cannot stop arriving
because something outside it did.

Sent to the General Manager, the CEO and the CCO.
"""
import logging
import re
from datetime import datetime, timedelta

from markupsafe import Markup

from odoo import Command, api, fields, models
from odoo.tools.misc import format_date

_logger = logging.getLogger(__name__)

# Noon, not 08:30: at 08:30 the evening shift's last punches and the night's processing have not all
# landed, so yesterday's figures were still moving when the brief went out.
BRIEF_FROM = (12, 0)
BRIEF_UNTIL_HOUR = 22
MAX_ANOMALY_LINES = 8
# A branch's attendance this many points under the same day a week before is told even when no
# other check fired: "a branch whose numbers fell at once".
RATE_FALL_POINTS = 15
# Fewer people due than this, and a branch's rate is not ranked or compared.
MIN_DUE = 5
# Day results that were not measured against an expected shift, so neither came nor stayed away.
UNJUDGED_STATES = ('review', 'awaiting_device', 'rest', 'leave')
ANOMALY_ICONS = {
    'branch_punches': 'fa-hand-pointer-o',
    'branch_terminal': 'fa-plug',
    'branch_absence': 'fa-user-times',
    'branch_late': 'fa-clock-o',
    'checkin_shift': 'fa-exchange',
    'terminal_silent': 'fa-plug',
}


def plain_lines(body):
    """A <ul> of lines as bullet text, for the phone notification."""
    text = re.sub(r'</li>', '\n', str(body or ''))
    text = re.sub(r'<[^>]+>', '', text)
    return "\n".join("• " + line.strip() for line in Markup(text).unescape().splitlines()
                     if line.strip())


class RetailDailyBrief(models.Model):
    _name = 'retail.daily.brief'
    _description = "Morning brief"
    _order = 'date desc'
    _rec_name = 'date'

    date = fields.Date(required=True, readonly=True, index=True,
                       help="The day the brief is about: the day before it was sent.")
    body = fields.Html(readonly=True, sanitize=True)
    anomaly_ids = fields.One2many('retail.insight.anomaly', 'brief_id', readonly=True,
                                  string="Unusual patterns")
    anomaly_count = fields.Integer(compute='_compute_anomaly_count', string="Unusual")
    # The figures the brief was written from, kept so the page shows the day as it was told
    # rather than as a later re-judging of it reads.
    facts = fields.Json(readonly=True)
    page = fields.Html(compute='_compute_page', sanitize=False, string="Brief")
    # The day in one line for the list of days.
    retail_headline = fields.Char(compute='_compute_retail_headline', string="In a line")
    sent_at = fields.Datetime(readonly=True)
    recipient_ids = fields.Many2many('res.users', readonly=True, string="Sent To")

    _date_unique = models.Constraint('unique (date)', "There is one brief per day.")

    # The card on the list of briefs. Read from the facts the brief was written from; a brief from
    # before facts were kept shows its date and unusual count only.
    card_weekday = fields.Char(compute='_compute_card', string="Day")
    card_rate = fields.Integer(compute='_compute_card', string="Attendance")
    card_has_rate = fields.Boolean(compute='_compute_card')
    card_rate_change = fields.Integer(compute='_compute_card', string="Against Last Week")
    card_present = fields.Integer(compute='_compute_card', string="Present")
    card_absent = fields.Integer(compute='_compute_card', string="Absent")
    card_late = fields.Integer(compute='_compute_card', string="Late")

    @api.depends('date', 'facts')
    @api.depends_context('lang')
    def _compute_card(self):
        for brief in self:
            chain = (brief.facts or {}).get('chain') or {}
            rate, before = chain.get('rate'), chain.get('rate_week_before')
            brief.card_weekday = format_date(self.env, brief.date, date_format='EEEE') \
                if brief.date else False
            brief.card_has_rate = rate is not None
            brief.card_rate = rate or 0
            brief.card_rate_change = rate - before if rate is not None and before is not None \
                else 0
            brief.card_present = chain.get('present', 0)
            brief.card_absent = chain.get('absent', 0)
            brief.card_late = chain.get('late', 0)

    @api.depends('anomaly_ids')
    def _compute_anomaly_count(self):
        for brief in self:
            brief.anomaly_count = len(brief.anomaly_ids)

    def _compute_retail_headline(self):
        """From the figures kept with the brief only: a list of days must not work every one of
        them out again. A brief written before `facts` existed has no line."""
        for brief in self:
            chain = (brief.facts or {}).get('chain')
            if not chain:
                brief.retail_headline = False
                continue
            rate = chain.get('rate')
            brief.retail_headline = self.env._(
                "Attendance %(rate)s · %(absent)s absent · %(late)s late",
                rate=f"{rate}%" if rate is not None else "—", absent=chain.get('absent', 0),
                late=chain.get('late', 0))

    @api.model
    def action_retail_open_latest(self):
        """The menu opens the newest brief itself, the day the reader came for; every other day
        is one click away on it."""
        latest = self.search([], limit=1)
        if not latest:
            return self.env['ir.actions.act_window']._for_xml_id('retail_insights.action_daily_brief')
        return {
            'type': 'ir.actions.act_window', 'name': self.env._("Morning Brief"), 'res_model': self._name,
            'res_id': latest.id, 'view_mode': 'form', 'views': [(False, 'form')], 'target': 'current',
        }

    def _compute_page(self):
        """The brief as a page to read: the
        chain in four figures, the branches in one table, the unusual in cards. The chat keeps
        the short list in `body`. A brief written before `facts` existed is worked out again."""
        Anomaly = self.env['retail.insight.anomaly'].sudo()
        context = None
        for brief in self:
            facts = brief.facts
            if not facts and brief.date:
                context = context or Anomaly._retail_context()
                facts = brief._retail_facts(context)
            brief.page = brief._retail_page(facts) if facts else brief.body

    def _retail_page(self, facts):
        self.ensure_one()
        chain = facts['chain']
        rows = sorted(facts['branches'], key=lambda row: (
            row['rate'] is None, row['rate'] if row['rate'] is not None else 0))
        for row in rows:
            before = row.get('rate_week_before')
            row['tone'] = self._retail_tone(row['rate'])
            row['fell'] = before is not None and row['rate'] is not None \
                and before - row['rate'] >= RATE_FALL_POINTS
        before = chain.get('rate_week_before')
        change = chain['rate'] - before if chain['rate'] is not None and before is not None \
            else None
        anomalies = self.anomaly_ids.sorted(lambda r: (r.severity != 'high', r.id))
        return self.env['ir.qweb']._render('retail_insights.daily_brief_page', {
            'brief': self, 'chain': chain, 'change': change, 'rows': rows,
            'tone': self._retail_tone(chain['rate']),
            'anomalies': anomalies, 'icons': ANOMALY_ICONS,
        })

    @api.model
    def _retail_tone(self, rate):
        if rate is None:
            return 'secondary'
        return 'success' if rate >= 85 else 'warning' if rate >= 70 else 'danger'

    # ------------------------------------------------------------------ the morning run

    @api.model
    def _cron_retail_daily_brief(self, force=False):
        """Yesterday's brief, once, from noon Cairo. The cron runs every quarter of an hour so a
        run that failed is tried again within the day; `force` runs at any hour."""
        tz = self.env['ar.daily.attendance']._local_timezone()
        now = datetime.now(tz)
        if not force and not (BRIEF_FROM <= (now.hour, now.minute)
                              and now.hour < BRIEF_UNTIL_HOUR):
            return False
        day = now.date() - timedelta(days=1)
        brief = self.sudo().search([('date', '=', day)], limit=1)
        if brief.sent_at:
            return False
        brief = brief or self._retail_build(day)
        brief._retail_send()
        return brief

    @api.model
    def _retail_build(self, day):
        Anomaly = self.env['retail.insight.anomaly'].sudo()
        context = Anomaly._retail_context()
        brief = self.sudo().with_context(lang=self._retail_lang()).create({
            'date': day,
            'anomaly_ids': [Command.create(values)
                            for values in Anomaly._retail_detect(day, context)],
        })
        facts = brief._retail_facts(context)
        brief.facts = facts
        lines = brief._retail_lines(facts)
        brief.body = Markup('<ul>%s</ul>') % Markup('').join(
            Markup('<li>%s</li>') % line for line in lines)
        return brief

    @api.model
    def _retail_recipients(self):
        """The General Manager, the CEO and the CCO. The two who only watch are the
        watch-only group: they read every branch and are asked nothing, and this is reading.
        Shared by the monthly report."""
        users = self.env['res.users']._retail_general_managers()
        watch = self.env.ref('retail_dashboard.group_watch_only', raise_if_not_found=False)
        if watch:
            users |= watch.sudo().all_user_ids.filtered(
                lambda user: user.active and not user.share and not user._is_system())
        return users

    @api.model
    def _retail_lang(self):
        managers = self.env['res.users']._retail_general_managers()
        return managers[:1].lang or 'ar_001'

    # ------------------------------------------------------------------ the figures

    def _retail_facts(self, context):
        """Yesterday per branch: who came, who was absent or late, scans, and the rate a week
        before for comparison. Head office counts as a branch, as on the board."""
        self.ensure_one()
        Day = self.env['retail.attendance.day'].sudo()
        Anomaly = self.env['retail.insight.anomaly'].sudo()
        Dashboard = self.env['retail.dashboard']
        branch_of = context['branch_of']
        staff = Dashboard._staff_days()

        def by_branch(day):
            figures = {}
            for row in Day.search([('date', '=', day), ('department_id', 'in', list(branch_of))]
                                  + staff):
                branch = branch_of[row.department_id.id]
                counts = figures.setdefault(branch.id, {
                    'present': 0, 'judged': 0, 'absent': 0, 'late': 0, 'late_minutes': 0,
                    'on_leave': 0, 'missing_punch': 0, 'needs_review': 0})
                counts['present'] += bool(row.actual_check_in)
                # Only a day held against an expected shift could have ended absent: a scan on a
                # day nobody rostered, or a rest day, has no "due" to be measured against, and
                # counting it gave an unrostered branch 100% and named it the best.
                counts['judged'] += bool(row.actual_check_in) \
                    and row.state not in UNJUDGED_STATES
                counts['absent'] += row.state == 'absent'
                counts['late'] += bool(row.late_arrival)
                counts['late_minutes'] += row.late_minutes if row.late_arrival else 0
                counts['on_leave'] += row.state == 'leave'
                counts['missing_punch'] += bool(row.missing_punch)
                counts['needs_review'] += row.state in ('review', 'awaiting_device')
            return figures

        today = by_branch(self.date)
        week_before = by_branch(self.date - timedelta(days=7))
        punches = Anomaly._retail_branch_punches(self.date, context)
        branches = []
        for branch in context['branches']:
            counts = today.get(branch.id)
            if not counts and not punches.get(branch.id):
                continue
            counts = dict(counts or {})
            branches.append({
                'branch': Dashboard._branch_label(branch),
                **counts,
                'scans': punches.get(branch.id, 0),
                'rate': self._retail_rate(counts),
                'rate_week_before': self._retail_rate(week_before.get(branch.id, {})),
            })
        chain = {key: sum(row.get(key, 0) for row in branches)
                 for key in ('present', 'judged', 'absent', 'late', 'late_minutes', 'on_leave',
                             'scans')}
        chain['rate'] = self._retail_rate(chain)
        chain['rate_week_before'] = self._retail_rate({
            key: sum(counts.get(key, 0) for counts in week_before.values())
            for key in ('judged', 'absent')})
        return {'branches': branches, 'chain': chain}

    @api.model
    def _retail_rate(self, counts):
        """Who came out of who was due, in percent: the same rate as the board's ring. Only days
        judged against an expected shift count on either side. None when nobody was due -- a
        branch with no roster has no rate, not a rate of zero."""
        due = counts.get('judged', 0) + counts.get('absent', 0)
        return round(100.0 * counts.get('judged', 0) / due) if due else None

    # ------------------------------------------------------------------ the words

    def _retail_lines(self, facts):
        """The brief, line by line: the whole chain, the best and the weakest branch, the
        branches that fell against last week, then everything unusual, the serious first."""
        self.ensure_one()
        env = self.env
        chain = facts['chain']
        lines = []
        if chain['rate'] is None:
            lines.append(env._(
                "Yesterday: %(present)s present, %(absent)s absent and %(late)s late",
                present=chain['present'], absent=chain['absent'], late=chain['late']))
        elif chain['rate_week_before'] is None:
            lines.append(env._(
                "Attendance yesterday %(rate)s: %(present)s present, %(absent)s absent and "
                "%(late)s late, across %(branches)s branches",
                rate='%s%%' % chain['rate'], present=chain['present'], absent=chain['absent'],
                late=chain['late'], branches=len(facts['branches'])))
        else:
            lines.append(env._(
                "Attendance yesterday %(rate)s (%(before)s the same day last week): %(present)s "
                "present, %(absent)s absent and %(late)s late, across %(branches)s branches",
                rate='%s%%' % chain['rate'], before='%s%%' % chain['rate_week_before'],
                present=chain['present'], absent=chain['absent'], late=chain['late'],
                branches=len(facts['branches'])))
        # Only a branch with enough people due has a rate worth ranking: three on a roster made
        # "lowest" of a branch where one person was off.
        rated = sorted((row for row in facts['branches'] if row['rate'] is not None
                        and row.get('judged', 0) + row.get('absent', 0) >= MIN_DUE),
                       key=lambda row: row['rate'])
        if len(rated) >= 2 and rated[0]['rate'] != rated[-1]['rate']:
            lines.append(env._(
                "Best attendance %(best)s (%(best_rate)s), lowest %(worst)s (%(worst_rate)s)",
                best=rated[-1]['branch'], best_rate='%s%%' % rated[-1]['rate'],
                worst=rated[0]['branch'], worst_rate='%s%%' % rated[0]['rate']))
        for row in rated:
            before = row['rate_week_before']
            if before is not None and before - row['rate'] >= RATE_FALL_POINTS:
                lines.append(env._(
                    "%(branch)s: attendance %(rate)s, against %(before)s the same day last week",
                    branch=row['branch'], rate='%s%%' % row['rate'], before='%s%%' % before))
        anomalies = self.anomaly_ids.sorted(lambda r: (r.severity != 'high', r.id))
        lines += anomalies[:MAX_ANOMALY_LINES].mapped('note')
        if len(anomalies) > MAX_ANOMALY_LINES:
            lines.append(env._("And %(count)s more unusual patterns in the brief",
                               count=len(anomalies) - MAX_ANOMALY_LINES))
        if not anomalies:
            lines.append(env._("Nothing unusual: every branch was within its usual numbers"))
        if chain['rate'] is not None:
            # Every rate above is out of the people with a schedule, and most have none yet.
            lines.append(env._("Rates count the %(due)s people who had a shift to come to "
                               "yesterday; the others have no schedule yet",
                               due=chain['judged'] + chain['absent']))
        return lines

    # ------------------------------------------------------------------ delivery

    def _retail_send(self):
        """Into each recipient's chat, from Retail Chain, with a phone notification."""
        self.ensure_one()
        Board = self.env['retail.task.board'].sudo()
        users = self._retail_recipients()
        action = self.env.ref('retail_insights.action_daily_brief', raise_if_not_found=False)
        told = self.env['res.users']
        for user in users:
            try:
                # A savepoint, so a database error for one manager does not abort the
                # transaction the others and the "sent" mark are written in.
                with self.env.cr.savepoint():
                    env = self.with_context(lang=user.lang or 'ar_001').env
                    heading = env._("Yesterday at Retail Chain · %(date)s",
                                    date=fields.Date.to_string(self.date))
                    parts = [Markup('<p><b>%s</b></p>') % heading, self.body or '']
                    if action:
                        parts.append(Markup('<p><a href="/odoo/action-%s/%s">%s</a></p>') % (
                            action.id, self.id, env._("Open the brief")))
                    Board._retail_chat(user, Markup('').join(parts), push={
                        'title': env._("Your morning brief ☀️"),
                        'body': self._retail_plain(),
                        'action': 'retail_insights.action_daily_brief',
                    })
                told |= user
            except Exception:  # noqa: BLE001 -- one manager's failure must not stop the others
                _logger.exception("retail: the morning brief failed for user %s", user.id)
        # Marked sent only once somebody has it: the quarter-hour cron skips a sent brief, so a
        # failure for everybody must leave it open for the next run to try again.
        if told:
            self.sudo().write({'sent_at': fields.Datetime.now(),
                               'recipient_ids': [(6, 0, told.ids)]})
        return told

    def _retail_plain(self):
        return plain_lines(self.body)
