"""The home screen, the expense tasks and the morning reminder.

Most people here had never used a system before. Their home is a handful of big
buttons -- today's attendance, overtime, absences, the roster, requests, candidates -- each with
the number waiting on them, and every morning a short message saying what is waiting.
"""
import json
import logging
from datetime import datetime, timedelta

from markupsafe import Markup, escape

import odoo.modules.module
from odoo import _, api, fields, models
from odoo.addons.ar_hr import org_chart

_logger = logging.getLogger(__name__)

# (key, label, icon, action xmlid, the task whose count the tile carries)
HOME_TILES = [
    ('today', "Today's attendance", 'fa-clock-o', 'ar_attendance.action_attendance_today', None),
    ('overtime', "Overtime", 'fa-hourglass-half', 'ar_attendance.action_overtime_approvals',
     'overtime'),
    ('absences', "Absences", 'fa-user-times', 'ar_leave.action_absence_review',
     'absence_approve'),
    ('roster', "Shifts", 'fa-calendar', 'ar_attendance.action_shift_entry', 'roster_late'),
    ('permissions', "Permissions", 'fa-sign-out', 'ar_attendance.action_attendance_permission',
     None),
    ('charges', "Deductions and advances", 'fa-money', 'ar_payroll.action_salary_charge', None),
    ('travel', "Travel", 'fa-bus', 'ar_travel.action_travel_request', None),
    ('candidates', "Candidates", 'fa-clipboard', 'ar_recruitment.action_applicant_evaluation',
     None),
    ('staffing', "Staffing requests", 'fa-user-plus', 'ar_recruitment.action_staffing_request',
     'staffing_requests'),
    ('probation', "End of probation", 'fa-hourglass-end', 'ar_recruitment.action_probation_review',
     'probation_reviews'),
]
TILE_CONTEXT = {}
BRANCH_HOME_ACTION = 'retail_dashboard.action_branch_home'


class RetailTaskBoardHome(models.AbstractModel):
    _inherit = 'retail.task.board'

    @api.model
    def fetch_tasks(self, force=False):
        # Nothing waits on the owner or the CCO, nor on somebody who only asks. Empty here, so the
        # board, the app badge and the reminders all say the same.
        if not _wants_my_tasks(self.env, self.env.user):
            return []
        return super().fetch_tasks(force=force)

    @api.model
    def _retail_task_count(self, key):
        # The same people fetch_tasks answers with nothing get nothing counted.
        if not _wants_my_tasks(self.env, self.env.user):
            return 0
        return super()._retail_task_count(key)

    @api.model
    def _retail_tasks(self):
        tasks = super()._retail_tasks()
        if 'retail.expense.approval' not in self.env:
            return tasks
        Expense = self.env['retail.expense.approval']
        user = self.env.user
        steps = [(field, key, sequence) for group, field, key, sequence in (
                (Expense.APPROVER_GROUP, 'approved_finance_by', 'expenses_finance', 50),
                (Expense.GM_GROUP, 'approved_gm_by', 'expenses_gm', 51)) if user.has_group(group)]
        # One card for whoever holds both roles: approving signs every role the user holds, so two
        # cards were the same expense twice.
        if steps:
            unsigned = [(field, '=', False) for field, _key, _sequence in steps]
            tasks.append(self._task(
                steps[0][1], _("Expenses to approve"), 'retail.expense.approval',
                [('state', '=', 'to_approve')] + ['|'] * (len(unsigned) - 1) + unsigned,
                'fa-credit-card', sequence=steps[0][2],
                action='ar_expense_approval.action_expense_approval'))
        return tasks

    @api.model
    def _retail_task_guides(self):
        guides = super()._retail_task_guides()
        guides['expenses_finance'] = guides['expenses_gm'] = self._guide(
            _("Expenses waiting for your signature before they are paid."),
            [_("Open each one and read what it is for: “Full Detail” shows all of it."),
             self._guide_decide()],
            _("It leaves this list once you approve or refuse it."))
        return guides

    # ------------------------------------------------------------------ the home screen

    @api.model
    def fetch_home(self):
        """The tiles this user may open, with the count waiting behind each, and the tasks."""
        tasks = self.fetch_tasks()
        counts = {task['key']: task['count'] for task in tasks}
        labels = {
            'today': _("Today's attendance"), 'overtime': _("Overtime"),
            'absences': _("Absences"), 'roster': _("Shifts"), 'permissions': _("Permissions"),
            'charges': _("Deductions and advances"), 'travel': _("Travel"),
            'candidates': _("Candidates"), 'staffing': _("Staffing requests"),
            'probation': _("End of probation"),
        }
        tiles = []
        for key, _label, icon, xmlid, task_key in HOME_TILES:
            tile = self._retail_home_tile(
                key, labels[key], icon, xmlid,
                count=counts.get(task_key, 0) if task_key else 0,
                context=TILE_CONTEXT.get(key, {}))
            if tile:
                tiles.append(tile)
        return {'user': self.env.user.name, 'title': _("My Tasks"),
                'tiles': tiles, 'tasks': tasks}

    @api.model
    def _retail_tile_how(self):
        """What each big button is, as Zaki says it when the pointer rests on it."""
        return {
            'today': _("Today's attendance, branch by branch: who scanned in, who came late, who has not "
                       "arrived yet and who is absent, from the terminals' scans."),
            'overtime': _("Overtime requests. The number is how many wait for your decision."),
            'absences': _("Absences the system found this financial month. The number is how many are "
                          "not classified yet."),
            'roster': _("The weekly shift schedule: enter it and review it. The number is what is still "
                        "missing or late."),
            'permissions': _("Permissions to leave and errands, asked for and decided."),
            'charges': _("Deductions, advances and penalties on the wages."),
            'travel': _("Travel allowance requests."),
            'candidates': _("Candidate evaluations after the interviews."),
            'staffing': _("The branches' requests for new staff. The number is how many wait for HR."),
            'probation': _("Employees whose probation is ending. The number is how many wait for your "
                           "review."),
            'employees': _("Every employee you may see: open a file, search, or add someone."),
            'interviews': _("The interview calendar: who comes, and when."),
            'month_close': _("Closing the financial month, once every absence and every overtime request "
                             "of it is decided."),
        }

    @api.model
    def _retail_home_tile(self, key, label, icon, xmlid, count=0, context=None):
        """One big button, or None when this user may not open what it opens."""
        # sudo for the action's own settings only: somebody may open these screens but
        # not read ir.actions.act_window itself. Whether they may open it is decided below, by
        # their access to the model and the action's groups.
        action = self.env.ref(xmlid, raise_if_not_found=False)
        action = action.sudo() if action else action
        # A server action when the screen has to be prepared first (today's rows rebuilt).
        # Or a client action that names the model it works on (ar_attendance's shift entry).
        if not action or action._name not in ('ir.actions.act_window', 'ir.actions.server',
                                               'ir.actions.client'):
            return None
        model = action.model_name if action._name == 'ir.actions.server' else action.res_model
        if model not in self.env or not self.env[model].has_access('read'):
            return None
        groups = action.group_ids if 'group_ids' in action._fields else action.env['res.groups']
        if groups and not (groups & self.env.user.all_group_ids):
            return None
        return {'key': key, 'label': label, 'icon': icon, 'xmlid': xmlid, 'count': count,
                'context': context or {}, 'how': self._retail_tile_how().get(key, '')}

    @api.model
    def _retail_brand_bot(self):
        """The reminders and alerts come from "Retail Chain" with the company's logo, not from
        "OdooBot": the name and the picture are what a phone notification
        shows as its title and icon."""
        bot = self.env.ref('base.partner_root', raise_if_not_found=False)
        # The parent company by its id: every branch is a company of its own, and the first one a
        # search returns may be a branch with no logo.
        company = self.env.ref('base.main_company', raise_if_not_found=False)
        if bot and company:
            values = {'name': "نخيل ماركت"}  # نخيل ماركت
            if company.logo:
                values['image_1920'] = company.logo
            bot.sudo().write(values)

    @api.model
    def _retail_set_reminder_interval(self):
        """The reminder's cron is a noupdate record, so its new rhythm is written here. Every ten
        minutes, so a new approval is heard within ten; each person's own
        cadence -- what was already told, hourly snapshots -- is kept in retail.reminder.state."""
        cron = self.env.ref('retail_dashboard.cron_task_reminder', raise_if_not_found=False)
        if cron and (cron.interval_number, cron.interval_type) != (10, 'minutes'):
            cron.sudo().write({'interval_number': 10, 'interval_type': 'minutes'})

    # ------------------------------------------------------------------ watch only

    # The owner and the CCO, by name as HR's sheets spell them. The GM is not here: approvals wait
    # for him on My Tasks.
    WATCH_ONLY_NAMES = org_chart.WATCH_ONLY
    WATCH_ONLY_DONE = 'retail_dashboard.watch_only_assigned.%s'
    # Of those, the ones who are not the General Manager. The owner keeps the CEO group and its full
    # read.
    NOT_GENERAL_MANAGER_NAMES = org_chart.NOT_GENERAL_MANAGER
    NOT_GENERAL_MANAGER_DONE = 'retail_dashboard.left_general_manager.%s'
    # Roles an approval can wait on: whoever holds one keeps My Tasks and its reminders even when
    # also watch-only. Not the expense approvers: the CEO group implies the GM's, so naming it here
    # would have kept the CCO out of the very group the owner put him in.
    OPERATIONAL_ROLES = (
        'hr.group_hr_user', 'ar_hr.group_operations_manager', 'ar_hr.group_finance_manager',
    )

    @api.model
    def _retail_assign_watch_only(self):
        """Put the owner and the CCO in the watch-only group and open them on the board.

        Once per person, behind a marker: taking somebody out of the group later is a decision
        an upgrade must not undo. A name that matches nobody, or more than one person, or a
        person with no login, is logged and skipped rather than guessed. Nobody is ever removed.
        """
        Param = self.env['ir.config_parameter'].sudo()
        group = self.env.ref('retail_dashboard.group_watch_only')
        dashboard = self.env.ref('retail_dashboard.action_retail_dashboard')
        home = self.env.ref(BRANCH_HOME_ACTION, raise_if_not_found=False)
        key = self.env['res.users']._retail_name_key
        employees = self.env['hr.employee'].sudo().search([('user_id', '!=', False)])
        for name in self.WATCH_ONLY_NAMES:
            marker = self.WATCH_ONLY_DONE % key(name)
            if Param.get_param(marker):
                continue
            found = employees.filtered(lambda e: key(e.name) == key(name))
            if len(found) != 1:
                _logger.warning("Watch only: %s matches %d employees with a login; skipped.",
                                name, len(found))
                continue
            user = found.user_id.sudo()
            user.write({'group_ids': [(4, group.id)]})
            # By id: action_id is an ir.actions.actions, never equal to the client action record.
            if not user.action_id or (home and user.action_id.id == home.id):
                user.action_id = dashboard.id
            Param.set_param(marker, '1')
        self._retail_leave_general_manager(employees)

    @api.model
    def _retail_leave_general_manager(self, employees):
        """Take the watchers who are not the GM out of the CEO group, once each.

        Behind its own marker, so HR putting somebody back later is not undone by an upgrade.
        Only the CEO group itself is removed: watch-only still reads every branch through the
        senior management viewer it implies, and the expense approver groups the CEO group
        implied go with it, which is the point -- they approved nothing from now on.
        """
        Param = self.env['ir.config_parameter'].sudo()
        ceo = self.env.ref('ar_hr.group_ceo')
        gm_approver = self.env.ref('ar_expense_approval.group_expense_approver_gm',
                                   raise_if_not_found=False)
        key = self.env['res.users']._retail_name_key
        for name in self.NOT_GENERAL_MANAGER_NAMES:
            marker = self.NOT_GENERAL_MANAGER_DONE % key(name)
            if Param.get_param(marker):
                continue
            found = employees.filtered(lambda e: key(e.name) == key(name))
            if len(found) != 1:
                _logger.warning("Leaving the GM group: %s matches %d employees with a login; "
                                "skipped.", name, len(found))
                continue
            user = found.user_id.sudo()
            removed = [(3, ceo.id)]
            if gm_approver:
                removed.append((3, gm_approver.id))
            user.write({'group_ids': removed})
            Param.set_param(marker, '1')

    # Senior management that handles nothing day to day. An HR role left on his account kept HR's
    # tasks and approvals on his screen, since any operational role outranks watch-only.
    NO_OPERATIONAL_ROLE_NAMES = org_chart.NO_OPERATIONAL_ROLE
    NO_OPERATIONAL_ROLE_DONE = 'retail_dashboard.no_operational_role.%s'

    @api.model
    def _retail_drop_operational_roles(self):
        """Take every role an approval waits on off the CCO's account, once.

        Behind a marker, like the two above: giving him a role again later is somebody's decision
        and an upgrade must not undo it. He keeps watch-only and what it reads."""
        Param = self.env['ir.config_parameter'].sudo()
        Data = self.env['ir.model.data']
        roles = [Data._xmlid_to_res_id(xmlid, raise_if_not_found=False)
                 for xmlid in self.OPERATIONAL_ROLES + ('hr.group_hr_manager',
                                                       'ar_payroll.group_payroll_officer')]
        roles = [role for role in roles if role]
        key = self.env['res.users']._retail_name_key
        employees = self.env['hr.employee'].sudo().search([('user_id', '!=', False)])
        for name in self.NO_OPERATIONAL_ROLE_NAMES:
            marker = self.NO_OPERATIONAL_ROLE_DONE % key(name)
            if Param.get_param(marker):
                continue
            found = employees.filtered(lambda e: key(e.name) == key(name))
            if len(found) != 1:
                _logger.warning("Dropping operational roles: %s matches %d employees with a "
                                "login; skipped.", name, len(found))
                continue
            found.user_id.sudo().write({'group_ids': [(3, role) for role in roles]})
            Param.set_param(marker, '1')

    WATCH_ONLY_ARABIC_DONE = 'retail_dashboard.watch_only_arabic'

    @api.model
    def _retail_watch_only_in_arabic(self):
        """The owner's and the CCO's accounts in Arabic: they read the board in
        English. Once, so a language either of them picks afterwards stays."""
        Param = self.env['ir.config_parameter'].sudo()
        arabic = self.env['res.lang'].search([('code', '=', 'ar_001')], limit=1)
        if Param.get_param(self.WATCH_ONLY_ARABIC_DONE) or not arabic:
            return
        key = self.env['res.users']._retail_name_key
        employees = self.env['hr.employee'].sudo().search([('user_id', '!=', False)])
        names = {key(name) for name in self.WATCH_ONLY_NAMES}
        employees.filtered(lambda e: key(e.name) in names).user_id.sudo().write(
            {'lang': arabic.code})
        Param.set_param(self.WATCH_ONLY_ARABIC_DONE, '1')

    @api.model
    def _retail_is_watch_only(self, user):
        """In the watch-only group, and holding no role an approval waits on."""
        if not user.has_group('retail_dashboard.group_watch_only'):
            return False
        Data = self.env['ir.model.data']
        return not any(Data._xmlid_to_res_id(xmlid, raise_if_not_found=False)
                       and user.has_group(xmlid) for xmlid in self.OPERATIONAL_ROLES)

    @api.model
    def _retail_set_branch_home(self):
        """Everybody opens on what waits on them, unless somebody already chose another screen
        for them."""
        action = self.env.ref(BRANCH_HOME_ACTION, raise_if_not_found=False)
        if not action:
            return
        Users = self.env['res.users'].sudo()
        for user in Users.search([('share', '=', False), ('action_id', 'in', (False, action.id))]):
            if _wants_my_tasks(self.env, user):
                if not user.action_id:
                    user.action_id = action.id
            elif user.action_id:
                # No My Tasks for them any more: the watch-only open on the board, somebody who only
                # asks on Odoo's own first screen.
                board = self.env.ref('retail_dashboard.action_retail_dashboard')
                watching = user.has_group('retail_dashboard.group_watch_only')
                user.action_id = board.id if watching else False

    # ------------------------------------------------------------------ the morning reminder

    # Through the working day, not through the night.
    REMINDER_HOURS = (8, 22)

    # Each person's own rhythm inside the ten-minute run: something new waiting is told at once and
    # never repeated, and the morning greeting once a day from 09:30 -- for the owner and the CCO
    # that greeting is all.
    GREETING_FROM = (9, 30)

    @api.model
    def _cron_retail_task_reminder(self, force=False):
        """One pass of the reminder, every ten minutes of the working day (08:00 to 22:00 Cairo).

        In the chat, from "Retail Chain", not by e-mail -- nobody at a branch reads e-mail, and a
        chat bubble is what they already know how to open. For each person with a login:

          * the first run from 09:30 sends the morning greeting, once a day: an encouraging word
            for the day and what waits for them -- for the watch-only the encouraging word alone;
          * a task that appears, or whose count rises, is told on the next run, and only then.

        `force` runs outside the working day, for a test or a hand-run from the shell.
        """
        tz = self.env['ar.daily.attendance']._local_timezone()
        now = datetime.now(tz)
        if not force and not (self.REMINDER_HOURS[0] <= now.hour < self.REMINDER_HOURS[1]):
            return 0
        if force:
            # A hand-run or a test greets whatever the hour, so it does not depend on the clock.
            self = self.with_context(retail_greet_any_hour=True)
        moment = fields.Datetime.now()
        States = self.env['retail.reminder.state'].sudo()
        sent = 0
        for user in self.env['res.users'].sudo().search([('share', '=', False)]):
            try:
                # Each user in a savepoint and committed on its own: one database error aborted
                # every user after it, and one transaction for all of them held each user's reminder
                # row until the last was done, so a request told to somebody meanwhile waited for
                # the whole run.
                with self.env.cr.savepoint():
                    state = States._for_user(user)
                    if self._retail_is_watch_only(user):
                        done = self._retail_remind_watcher(user, state, now, moment)
                    else:
                        done = self._retail_remind_worker(user, state, now, moment)
                sent += int(bool(done))
                self._retail_commit()
            except Exception:  # noqa: BLE001 -- one user's failure must not stop the others
                _logger.exception("retail: task reminder failed for user %s", user.id)
        _logger.info("retail: task reminder sent to %s user(s)", sent)
        return sent

    @api.model
    def _retail_commit(self):
        """Commit what a cron has done so far. Never in a test, which runs in one transaction it
        rolls back itself."""
        if not odoo.modules.module.current_test:
            self.env.cr.commit()

    @api.model
    def _retail_task_told(self, user, key):
        """Record the user's current count of `key` as already told, so the next run does not
        announce as new what they were just sent directly (a task given to them)."""
        super()._retail_task_told(user, key)
        count = self.with_user(user).sudo(False)._retail_task_count(key)
        state = self.env['retail.reminder.state'].sudo()._for_user(user)
        seen = state._signature()
        seen[key] = count
        state.task_signature = json.dumps(seen, sort_keys=True)

    @api.model
    def _retail_remind_worker(self, user, state, now, moment):
        """Everybody but the watch-only: the morning greeting, and a new task the moment it
        appears. Nothing is repeated."""
        board = self.with_user(user).with_context(lang=user.lang or 'ar_001')
        env = board.env
        tasks = board.fetch_tasks()
        signature = {task['key']: task['count'] for task in tasks}
        before = state._signature()
        new = [task for task in tasks if task['count'] > before.get(task['key'], 0)]
        greet = self._retail_greeting_due(state, now)
        state.task_signature = json.dumps(signature, sort_keys=True)
        if not (greet or new):
            return False

        total = sum(task['count'] for task in tasks)
        lines = "\n".join("• %s: %s" % (task['label'], task['count']) for task in tasks)
        parts = []
        if greet:
            parts.append(Markup('<p>%s</p><p>%s</p>') % (
                self._retail_greeting(user, env, now), self._retail_spark(user, env, now)))
            title = env._("Good morning ☀️ %(count)s waiting for you", count=total) if tasks \
                else env._("Good morning from Retail Chain ☀️")
            heading = env._("Waiting for you today:")
        else:
            title = env._("Retail Chain · new for your approval")
            heading = None
            lines = "\n".join("• %s (%s)" % (task['label'], task['count']) for task in new)
            parts.append(Markup('<p>%s</p><ul>%s</ul>') % (
                env._("Something new is waiting for your approval:"),
                Markup('').join(Markup('<li>%s (<b>%s</b>)</li>') % (task['label'], task['count'])
                                for task in new)))
        if heading and tasks:
            parts.append(Markup('<p>%s</p><ul>%s</ul>') % (heading, Markup('').join(
                Markup('<li>%s: <b>%s</b></li>') % (task['label'], task['count'])
                for task in tasks)))
        if tasks:
            parts.append(Markup('<p><a href="/odoo/action-%s">%s</a></p>') % (
                escape(self._retail_home_path(user)), env._("Open my tasks")))
        self._retail_chat(user, Markup('').join(parts), push={
            'title': title,
            'body': lines or self._retail_greeting(user, env, now),
            'action': self._retail_home_xmlid(user),
            'badge': total,
        })
        state.write({'last_sent': moment, 'greeted_on': now.date() if greet else state.greeted_on})
        return True

    @api.model
    def _retail_greeting_due(self, state, now):
        return state.greeted_on != now.date() and (
            (now.hour, now.minute) >= self.GREETING_FROM
            or self.env.context.get('retail_greet_any_hour'))

    @api.model
    def _retail_remind_watcher(self, user, state, now, moment):
        """The owner and senior management: the morning greeting and a light word to follow the
        day, with the board a click away, once a day from 09:30, and nothing else from Retail Chain
. They have no tasks, so nothing in it reads as one."""
        if not self._retail_greeting_due(state, now):
            return False
        env = self.with_context(lang=user.lang or 'ar_001').env
        greeting = self._retail_greeting(user, env, now)
        follow = self._retail_follow_line(user, env, now)
        board = self.env.ref('retail_dashboard.action_retail_dashboard')
        self._retail_chat(user, Markup('<p>%s</p><p>%s</p><p><a href="/odoo/action-%s">%s</a></p>') % (
            greeting, follow, board.id, env._("Open the board")), push={
            'title': env._("Good morning from Retail Chain ☀️"),
            'body': "\n".join([greeting, follow]),
            'action': 'retail_dashboard.action_retail_dashboard',
        })
        state.write({'last_sent': moment, 'greeted_on': now.date()})
        return True

    @api.model
    def _retail_greeting(self, user, env, now):
        """A warm line by the person's first name, a different one each day: the line moves on by
        one every day, from a starting point of the person's own."""
        employee = user._retail_own_employee()
        name = ((employee.name or user.name or '').split() or [''])[0]
        lines = [
            env._("Good morning, %(name)s ☀️ May your day be lovely and full of good things"),
            env._("Morning light to you, %(name)s 🌿 A new day and a fine start. Good luck"),
            env._("Good morning, %(name)s 😊 Start your day with a smile and the rest gets easier"),
            env._("A morning of roses, %(name)s 🌸 May today be happy for you and everyone around you"),
            env._("A happy morning, %(name)s ✨ Today is your day, enjoy it"),
            env._("A pleasant morning, %(name)s ☕ Your coffee is hot, and may your day be sweeter"),
            env._("An optimistic morning, %(name)s 🌞 Every day is a chance to do something good"),
            env._("Good morning, %(name)s 💚 Thank you for your effort. May your day be light and kind"),
            env._("A beautiful morning, %(name)s 🌼 May blessings reach you from where you least expect"),
            env._("A morning full of energy, %(name)s 💪 A new day and a new success, God willing"),
        ]
        return lines[(now.date().toordinal() + user.id) % len(lines)] % {'name': name}

    @api.model
    def _retail_follow_line(self, user, env, now):
        """For those who follow rather than work a queue: an invitation to look, never a job to do."""
        lines = [
            env._("Today's figures are on the board whenever you want to follow them 📊"),
            env._("Follow the branches today from the board 👀"),
            env._("The attendance and the sales of the day, on the board when you like 📈"),
            env._("Have a look at how the day is going, from the board ☕"),
            env._("Everything of the day in one place: the board 📋"),
        ]
        return lines[(now.date().toordinal() + user.id) % len(lines)]

    @api.model
    def _retail_spark(self, user, env, now):
        """An encouraging word to start the day on, turning on its own cycle
        so it does not pair with the same greeting every week."""
        lines = [
            env._("Every great day starts with one small step. Let's make today count 💪"),
            env._("The team is counting on you today, and you are up to it 🚀"),
            env._("Small things done well add up to a great market. Have a strong day ✨"),
            env._("Today is a fresh page. Write something you will be proud of 🌟"),
            env._("Your effort makes the difference others feel. Keep going 💚"),
            env._("Focus, energy and a smile: that is how we win today 🏆"),
            env._("Every customer served well is a success. Let's go 🛒"),
            env._("A positive start makes a productive day. You've got this ☀️"),
            env._("Together we grow every day. Thank you for being part of Retail Chain 🤝"),
            env._("Start strong, finish proud. Wishing you a great day 🔥"),
            env._("What you do today builds tomorrow. Make it a good one 🌱"),
        ]
        return lines[(now.date().toordinal() * 3 + user.id) % len(lines)]

    @api.model
    def _retail_home_xmlid(self, user):
        """The screen a notification opens: the user's own home, as the reminder's link does."""
        home = self.env.ref(BRANCH_HOME_ACTION, raise_if_not_found=False)
        return BRANCH_HOME_ACTION if (home and user.action_id == home)             else 'retail_dashboard.action_retail_dashboard'

    @api.model
    def _retail_home_path(self, user):
        home = self.env.ref(BRANCH_HOME_ACTION, raise_if_not_found=False)
        dashboard = self.env.ref('retail_dashboard.action_retail_dashboard',
                                 raise_if_not_found=False)
        target = home if (home and user.action_id == home) else dashboard
        return target.id if target else ''

    # ------------------------------------------------------------------ live alerts

    NO_SHOW_AFTER = timedelta(minutes=30)
    SILENT_AFTER = timedelta(hours=2)

    @api.model
    def _cron_retail_live_alerts(self):
        """Tell HR at once, in their chat:

          * who has not scanned in thirty minutes after their shift began -- once per person
            per day, so the same name is not repeated every quarter of an hour;
          * a terminal that has sent nothing for two hours -- once per terminal per day.

        Leave, official errands and people no terminal knows are not "late". Shifts that began
        more than six hours ago are left to the day's own verdict rather than announced hours
        after the fact."""
        now = fields.Datetime.now()
        # The cron runs as a user with no timezone, so "today" was the UTC date: it turned at
        # 03:00 Cairo, and every terminal was reported silent in the middle of the night.
        tz = self.env['ar.daily.attendance']._local_timezone()
        self = self.with_context(tz=str(tz))
        local_hour = self.env['ar.daily.attendance']._local(now, tz).hour
        Today = self.env['retail.attendance.today'].sudo()
        today, rebuilt = Today._retail_refresh(force=True, report=True)
        # Let go of today's rows before the chats go out: held to the end of this job, every
        # dashboard opened meanwhile waited on them.
        self._retail_commit()
        # Another worker held the refresh, so the rows are a refresh old and a scan delivered since
        # is not in them: nobody is called absent on them, the next run tells it. A no-show stays
        # one for six hours, so nobody is missed.
        rows = Today
        if rebuilt:
            rows = Today.search([
                ('date', '=', today), ('first_scan', '=', False), ('expected_start', '!=', False),
                ('expected_start', '<=', now - self.NO_SHOW_AFTER),
                ('expected_start', '>=', now - timedelta(hours=6)),
                # Not 'pending' either: their terminal has not delivered, so the scan may be on it.
                ('status', 'not in', ('leave', 'mission', 'unknown', 'pending'))])

        Device = self.env['retail.biometric.device'].sudo()
        # A terminal is quiet at night because the shop is: only its silence in shop hours is news.
        devices = Device.search([('active', '=', True), ('last_seen', '!=', False),
                                 ('last_seen', '<', now - self.SILENT_AFTER)])             if self.REMINDER_HOURS[0] <= local_hour < self.REMINDER_HOURS[1] else Device

        # The keys already sent read in one search: a query per person not arrived was some 300 at
        # 09:30 on the one cron thread.
        sent_before = set(self.env['retail.alert.log'].sudo().search([('key', 'in', [
            *('noshow:%s:%s' % (row.employee_id.id, today) for row in rows),
            *('silent:%s:%s' % (device.id, today) for device in devices)])]).mapped('key'))
        recipients = self._retail_hr_deciders()
        no_shows = [row for row in rows
                    if 'noshow:%s:%s' % (row.employee_id.id, today) not in sent_before]
        silent = [device for device in devices
                  if 'silent:%s:%s' % (device.id, today) not in sent_before]
        if not recipients or not (no_shows or silent):
            return 0
        sent = 0
        for user in recipients:
            try:
                # A savepoint, so a database error for one user does not abort the transaction the
                # others are sent in.
                with self.env.cr.savepoint():
                    self._retail_send_live_alert(user, no_shows, silent)
                sent += 1
            except Exception:  # noqa: BLE001 -- one person's failure must not stop the others
                _logger.exception("retail: live alert failed for user %s", user.id)
        # Marked sent once somebody has it: logged before sending, an alert that failed for
        # everybody was never tried again.
        if sent:
            self.env['retail.alert.log'].sudo().create(
                [{'key': key} for key in {
                    *('noshow:%s:%s' % (row.employee_id.id, today) for row in no_shows),
                    *('silent:%s:%s' % (device.id, today) for device in silent)}])
        return sent

    @api.model
    def _retail_send_live_alert(self, user, no_shows, silent):
        """One user's live alert: who has not arrived and which terminals are silent."""
        env = self.with_user(user).with_context(lang=user.lang or 'ar_001').env
        parts = []
        if no_shows:
            names = Markup('').join(
                Markup('<li>%s (%s)</li>') % (
                    row.employee_id.name, self._retail_clock(row.expected_start))
                for row in no_shows)
            parts.append(Markup('<p>%s</p><ul>%s</ul>') % (
                env._("Not arrived yet, thirty minutes after their shift began:"), names))
        if silent:
            names = Markup('').join(Markup('<li>%s</li>') % device.name
                                    for device in silent)
            parts.append(Markup('<p>%s</p><ul>%s</ul>') % (
                env._("This fingerprint terminal has sent nothing for two hours. Check "
                      "its power and its connection:"), names))
        lines, titles = [], []
        if no_shows:
            titles.append(env._("%(count)s not arrived yet", count=len(no_shows)))
            lines += ["• %s (%s)" % (row.employee_id.name,
                                     self._retail_clock(row.expected_start))
                      for row in no_shows]
        if silent:
            titles.append(env._("%(count)s terminal(s) silent", count=len(silent)))
            lines += ["⚠ %s" % device.name for device in silent]
        self._retail_chat(user, Markup('').join(parts), push={
            'title': env._("Retail Chain · %(what)s", what=" · ".join(titles)),
            'body': "\n".join(lines),
            'action': self._retail_home_xmlid(user),
            'badge': self._retail_badge_for(user),
        })

    @api.model
    def _retail_clock(self, moment):
        tz = self.env['ar.daily.attendance']._local_timezone()
        return self.env['ar.daily.attendance']._local(moment, tz).strftime('%H:%M')

    @api.model
    def _retail_alert_sent(self, key):
        """Whether `key` already went out: the log that stops an alert repeating."""
        return bool(self.env['retail.alert.log'].sudo().search_count([('key', '=', key)]))


class RetailAlertLog(models.Model):
    """Which alerts have gone out, so each is sent once. Kept a month."""
    _name = 'retail.alert.log'
    _description = "Alert already sent"

    key = fields.Char(required=True, index=True)

    _key_unique = models.Constraint('unique (key)', "This alert has already been sent.")

    @api.autovacuum
    def _gc_old_alerts(self):
        self.search([('create_date', '<', fields.Datetime.now() - timedelta(days=30))]).unlink()


class RetailReminderState(models.Model):
    """Where each person's reminders stand: the day they were greeted, the
    tasks they were last told about, the snapshot they last got and when anything was last sent.
    One row per user, written by the reminder only."""
    _name = 'retail.reminder.state'
    _description = "Reminder state per user"

    user_id = fields.Many2one('res.users', required=True, ondelete='cascade', index=True)
    greeted_on = fields.Date()
    task_signature = fields.Char(help="The tasks and their counts last seen, as JSON.")
    snapshot = fields.Char(help="The market snapshot last sent, as JSON.")
    last_sent = fields.Datetime()

    _user_unique = models.Constraint('unique (user_id)', "One reminder state per user.")

    @api.model
    def _for_user(self, user):
        return self.search([('user_id', '=', user.id)], limit=1) \
            or self.create({'user_id': user.id})

    def _signature(self):
        try:
            return json.loads(self.task_signature or '{}')
        except ValueError:
            return {}


# The roles something can wait on in My Tasks. Whoever holds none of them only asks -- a permission,
# a leave, an errand -- and has no My Tasks.
TASK_ROLES = (
    'hr.group_hr_user', 'ar_hr.group_ceo', 'ar_hr.group_operations_manager',
    'ar_hr.group_finance_manager', 'ar_hr.group_team_leader',
    'ar_payroll.group_branch_accountant', 'ar_expense_approval.group_expense_approver',
    'ar_expense_approval.group_expense_approver_gm', 'base.group_system',
)


def _wants_my_tasks(env, user):
    """My Tasks is for whoever something waits on. Never for the watch-only -- the owner and the
    CCO -- even when they also hold a role, and never for somebody who only asks."""
    if user.has_group('retail_dashboard.group_watch_only'):
        return False
    Data = env['ir.model.data']
    return any(Data._xmlid_to_res_id(xmlid, raise_if_not_found=False) and user.has_group(xmlid)
               for xmlid in TASK_ROLES)


class IrUiMenuWatchOnly(models.Model):
    """No My Tasks for the watch-only, nor for somebody who only asks
. The menu stays for everybody else."""
    _inherit = 'ir.ui.menu'

    @api.model
    def _visible_menu_ids(self, debug=False):
        visible = super()._visible_menu_ids(debug)
        if _wants_my_tasks(self.env, self.env.user):
            return visible
        hidden = self.env['ir.model.data']._xmlid_to_res_id(
            'retail_dashboard.menu_branch_home', raise_if_not_found=False)
        return type(visible)(menu_id for menu_id in visible if menu_id != hidden)


class ResUsersHome(models.Model):
    _inherit = 'res.users'

    @api.model_create_multi
    def create(self, vals_list):
        # A login made between two upgrades opens on its tasks too, not on Discuss.
        users = super().create(vals_list)
        action = self.env.ref(BRANCH_HOME_ACTION, raise_if_not_found=False)
        if action:
            users.filtered(lambda u: not u.share and not u.action_id
                           and _wants_my_tasks(self.env, u)).sudo().write(
                {'action_id': action.id})
        return users
