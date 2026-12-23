"""Branches late with their weekly roster, and the button that asks for it.

The general management, operations, HR and the executives see every branch that missed its
roster deadline -- 24 hours before the Saturday the week starts -- with somebody's week not
wholly entered (hr.department._retail_late_roster_weeks, the one definition). They see it on
the dashboard and, in My Tasks.

HR enters the rosters: a branch has no login. So the button puts a message in
HR's chat, from the person who pressed it, with a phone notification, and HR itself has none --
it enters the roster from the same line. Every notice is written down -- who asked for which
branch's week, and when -- and the same week is not asked for again within the hour.
"""
from datetime import timedelta

from markupsafe import Markup

from odoo import _, api, fields, models
from odoo.exceptions import AccessError, UserError
from odoo.tools import format_date

# Who sees the late branches, senior management too.
NOTIFY_GROUPS = ('ar_hr.group_ceo', 'ar_hr.group_operations_manager', 'hr.group_hr_user',
                 'ar_hr.group_executive_viewer')
REPEAT_AFTER = timedelta(hours=1)


class RetailRosterNotice(models.Model):
    """One press of the button: who asked for which branch's week, when, and who got it."""
    _name = 'retail.roster.notice'
    _description = "Roster reminder"
    _order = 'sent_at desc, id desc'
    _rec_name = 'department_id'

    department_id = fields.Many2one('hr.department', string="Branch", required=True,
                                    readonly=True, index=True, ondelete='cascade')
    week_start = fields.Date(string="Week Starting", required=True, readonly=True)
    user_id = fields.Many2one('res.users', string="Sent By", required=True, readonly=True,
                              ondelete='restrict', default=lambda self: self.env.user)
    # Its own field rather than create_date: create_date is the transaction's clock, and the
    # one-hour guard has to be read against the same clock the press is.
    sent_at = fields.Datetime(string="Sent At", required=True, readonly=True,
                              default=fields.Datetime.now)
    recipient_ids = fields.Many2many('res.users', string="Sent To", readonly=True)


class RetailDashboardRoster(models.AbstractModel):
    _inherit = 'retail.dashboard'

    @api.model
    def _retail_overview(self, filters=None):
        result = super()._retail_overview(filters)
        result['late_rosters'] = self._late_rosters()
        return result

    @api.model
    def _can_notify_rosters(self):
        return any(self.env.user.has_group(group) for group in NOTIFY_GROUPS)

    @api.model
    def _late_roster_weeks(self):
        """{branch: (week, hours left, started)} for each late branch, in the board's order.
        A late branch has missed its deadline, so its week is locked and hours left is None."""
        current = self.env['retail.task.board']._retail_roster_weeks()[0]
        missed = self.env['hr.department']._retail_late_roster_weeks()
        return {branch: (missed[branch], None, missed[branch] == current)
                for branch in self._ordered_branches().sudo() if branch in missed}

    @api.model
    def _late_rosters(self):
        """The panel's rows, or None for anybody who does not chase the branches."""
        if not self._can_notify_rosters():
            return None
        asks = not self.env.user.has_group('hr.group_hr_user')
        Notice = self.env['retail.roster.notice'].sudo()
        Board = self.env['retail.task.board']
        now = fields.Datetime.now()
        rows = []
        for branch, (week, left, started) in self._late_roster_weeks().items():
            when = format_date(self.env, week)
            last = Notice.search([('department_id', '=', branch.id), ('week_start', '=', week)],
                                 limit=1)
            row = {
                'id': branch.id,
                'name': self._branch_label(branch),
                'week': fields.Date.to_string(week),
                'week_line': _("This week, started %(date)s with no roster", date=when)
                if started else _("Next week, starting %(date)s", date=when),
                'locked': left is None,
                'status': _("Locked: HR or operations enters it") if left is None
                else _("%(hours)s hours left", hours=int(left)),
                'last': None,
                'asks': asks,
                'can_notify': asks,
            }
            if last:
                ago = self._time_ago(last.sent_at)
                row['last'] = {
                    'line': _("Last notice: %(name)s, %(ago)s ago", name=last.user_id.name,
                              ago=ago) if ago
                    else _("Last notice: %(name)s, just now", name=last.user_id.name),
                    'label': _("Roster notices: %(branch)s", branch=row['name']),
                    'domain': [('department_id', '=', branch.id), ('week_start', '=', week)],
                }
                if now - last.sent_at < REPEAT_AFTER:
                    row['can_notify'] = False
                    row['blocked_line'] = _("Already sent. It can be sent again at %(time)s.",
                                            time=Board._retail_clock(
                                                last.sent_at + REPEAT_AFTER))
            rows.append(row)
        return rows

    @api.model
    def action_retail_notify_roster(self, department_id):
        """Ask HR for the branch's roster. Refused to anybody outside NOTIFY_GROUPS, and to HR,
        who enters it -- the button is only drawn for the others, but a button is not a permission
        -- and refused for the same branch and week within the hour. Returns the panel as it now
        stands."""
        if not self._can_notify_rosters() or self.env.user.has_group('hr.group_hr_user'):
            raise AccessError(_("Only the general management, operations and senior management "
                                "can ask HR for a branch's roster."))
        branch = self.env['hr.department'].sudo().browse(int(department_id)).exists()
        # Two people pressing in the same second both passed the hour check below. Writing the
        # branch row makes the second wait for the first, and under repeatable read fail and be
        # retried once it commits -- reading the first's notice then. A bare SELECT ... FOR UPDATE
        # would not: the second waits, then reads its old snapshot.
        if branch:
            self.env.cr.execute(
                "UPDATE hr_department SET write_date = write_date WHERE id = %s", [branch.id])
        late = self._late_roster_weeks()
        if branch not in late:
            raise UserError(_("%(branch)s is not late with its roster any more: there is "
                              "nothing to ask for.", branch=branch.name or ''))
        week, left, _started = late[branch]
        Notice = self.env['retail.roster.notice'].sudo()
        now = fields.Datetime.now()
        last = Notice.search([('department_id', '=', branch.id), ('week_start', '=', week)],
                             limit=1)
        if last and now - last.sent_at < REPEAT_AFTER:
            raise UserError(_(
                "%(name)s already asked HR for %(branch)s's roster at %(time)s. It can be sent "
                "again an hour after that.", name=last.user_id.name, branch=branch.name,
                time=self.env['retail.task.board']._retail_clock(last.sent_at)))
        recipients = self.env['retail.task.board']._retail_hr_deciders()
        if not recipients:
            raise UserError(_("No HR officer has an active login, so there is nobody to send this "
                              "to."))
        for user in recipients:
            self._tell_branch_roster(user, branch, week, left)
        Notice.create({'department_id': branch.id, 'week_start': week,
                       'user_id': self.env.uid, 'sent_at': now,
                       'recipient_ids': [(6, 0, recipients.ids)]})
        type(self)._retail_overview_cache.clear()
        return self._late_rosters()

    @api.model
    def _tell_branch_roster(self, user, branch, week, left):
        """One recipient: a chat message from the person pressing, in the recipient's own
        language, and the phone notification that comes with it."""
        Board = self.env['retail.task.board']
        env = self.with_context(lang=user.lang or 'ar_001').env
        sender = self.env.user.name
        when = format_date(env, week)
        if left is None:
            state = env._("Its deadline has passed.")
        else:
            state = env._("%(hours)s hours are left before it locks.", hours=int(left))
        body = Markup('<p>%s</p><p>%s</p>') % (
            env._("%(sender)s asks for the roster of %(branch)s for the week starting "
                  "%(week)s.", sender=sender, branch=branch.name, week=when),
            state)
        push = {
            'title': env._("Retail Chain · %(branch)s: enter the roster", branch=branch.name),
            'body': "\n".join([env._("Week starting %(week)s", week=when), state,
                               env._("From %(sender)s", sender=sender)]),
            'action': Board._retail_home_xmlid(user),
            'badge': Board._retail_badge_for(user),
        }
        # sudo for the chat itself, after the check above: the recipient's partner may sit in a
        # branch company the person pressing has not ticked, and a chat that cannot see its
        # other member silently becomes a chat with oneself.
        Channel = self.env['discuss.channel'].sudo().with_context(retail_push=push)
        chat = Channel._get_or_create_chat([user.partner_id.id], pin=False)
        chat.message_post(body=body, author_id=self.env.user.partner_id.id,
                          message_type='comment', subtype_xmlid='mail.mt_comment')


class HrDepartmentRosterReminder(models.Model):
    _inherit = 'hr.department'

    retail_roster_missing_count = fields.Integer(
        string="People Without a Full Week", compute='_compute_retail_roster_late')
    retail_roster_last_notice = fields.Char(
        string="Last Reminder", compute='_compute_retail_roster_late')

    def _retail_may_see_roster_missing(self):
        """Who is missing from a branch's roster is for those who chase the branches
        (NOTIFY_GROUPS), not for every internal user."""
        return self.env.su or self.env['retail.dashboard']._can_notify_rosters()

    @api.depends_context('uid')
    def _compute_retail_roster_late(self):
        late = self.env['hr.department']._retail_late_roster_weeks()
        Notice = self.env['retail.roster.notice'].sudo()
        Board = self.env['retail.task.board']
        for branch in self:
            week = late.get(branch._origin)
            last = week and Notice.search([('department_id', '=', branch._origin.id),
                                           ('week_start', '=', week)], limit=1)
            seen = week and branch._retail_may_see_roster_missing()
            branch.retail_roster_missing_count = \
                len(branch._origin.sudo()._retail_roster_missing(week)) if seen else 0
            branch.retail_roster_last_notice = "%s · %s" % (
                last.user_id.name, Board._retail_clock(last.sent_at)) if last else False

    def action_retail_roster_missing_people(self):
        """The people behind the count: clicking a branch on this list shows
        who still has no full week, not the branch's own form."""
        self.ensure_one()
        if not self._retail_may_see_roster_missing():
            raise AccessError(_("Only the general management, operations and HR can see who is "
                                "missing from a branch's roster."))
        week = self.env['hr.department']._retail_late_roster_weeks().get(self)
        people = self.sudo()._retail_roster_missing(week) if week else self.env['hr.employee']
        return {
            'type': 'ir.actions.act_window',
            'name': _("%(branch)s: without a full week", branch=self.name),
            'res_model': 'hr.employee', 'view_mode': 'list,form',
            'views': [(self.env.ref('retail_dashboard.view_roster_missing_people_list').id,
                       'list'), (False, 'form')],
            'domain': [('id', 'in', people.ids)],
            'context': {'create': False},
        }

    def action_retail_remind_roster(self):
        """The same button from the My Tasks list: the dashboard's own button, so who may press it,
        the one-hour guard and the message are the same wherever it is pressed."""
        self.ensure_one()
        self.env['retail.dashboard'].action_retail_notify_roster(self.id)
        return {'type': 'ir.actions.client', 'tag': 'display_notification', 'params': {
            'type': 'success', 'sticky': False,
            'message': _("HR was asked for the roster of %(branch)s.", branch=self.name),
            'next': {'type': 'ir.actions.client', 'tag': 'soft_reload'}}}


class RetailTaskBoardRoster(models.AbstractModel):
    _inherit = 'retail.task.board'

    @api.model
    def _retail_tasks(self):
        """One "missed the roster deadline" task for the general manager, operations and HR
, in place of the two the attendance module gives HR and operations:
        the general manager had none, and neither could remind a branch from it."""
        tasks = super()._retail_tasks()
        # Senior management reminds from the board; My Tasks stays empty for them.
        if not self.env['retail.dashboard']._can_notify_rosters() \
                or self._retail_is_watch_only(self.env.user):
            return tasks
        tasks = [task for task in tasks
                 if not task or task['key'] not in ('roster_late', 'roster_followup')]
        late = self.env['hr.department']._retail_late_roster_branches()
        if late:
            tasks.append({
                'key': 'roster_late', 'label': _("Branches that missed the roster deadline"),
                'sub': _("Open the list, branch by branch"),
                'model': 'hr.department', 'domain': [('id', 'in', late.ids)],
                'icon': 'fa-bullhorn', 'sequence': 4, 'tone': 'danger',
                'action': 'retail_dashboard.action_late_roster_branches',
                'context': {}, 'count': len(late)})
        return tasks

    @api.model
    def _retail_task_guides(self):
        """The card above replaces the attendance module's two, so it is explained as what it
        opens: the late branches, each with its reminder."""
        guides = super()._retail_task_guides()
        user = self.env.user
        steps = [_("Open the list: each branch, how many of its people have no full week, and "
                   "its last reminder."),
                 _("Press “Enter Roster” and enter the week.")
                 if user.has_group('hr.group_hr_user')
                 else _("Press “Ask HR”: HR gets it in the chat and on the phone.")]
        if user.has_group('ar_hr.group_operations_manager'):
            steps.append(_("Or press “Enter Roster” and enter the week yourself."))
        guides['roster_late'] = self._guide(
            _("Branches that missed the roster deadline: somebody's week is not wholly entered."),
            steps, _("A branch leaves this list once its weeks are wholly entered."))
        return guides
