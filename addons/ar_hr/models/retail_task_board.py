"""What waits on the person looking.

One list per user of the things only they can move -- overtime to approve, absences to classify,
advances to sign -- each with its count and the screen that shows exactly those rows. The
dashboard's "My tasks" bar, the home screen and the morning reminder all read it,
so the three can never disagree about what somebody has to do.

Each module adds its own tasks by extending _retail_tasks; this module knows none of them.
Every count runs as the user, through their record rules: what each one is counted
is what they may read, without a filter here deciding it.
"""
import time
from datetime import timedelta

import odoo
from odoo import SUPERUSER_ID, _, api, models


# The key of a task's card for the financial month before this one, while that month is open.
LAST_MONTH = '_last_month'


class RetailTaskBoard(models.AbstractModel):
    _name = 'retail.task.board'
    _description = "What waits on the current user"

    # The list as it was read in the last minute, per person. Per worker process, never shared
    # between people; the server's own callers, which push a badge the moment something changes,
    # read it afresh through _retail_task_list.
    TASKS_TTL_SECONDS = 60
    _retail_tasks_cache = {}

    @api.model
    def fetch_tasks(self, force=False):
        """[{key, label, count, icon, tone}] with something in them, most urgent first."""
        key = (self.env.cr.dbname, self.env.uid, self.env.lang, tuple(self.env.companies.ids))
        cached = self._retail_tasks_cache.get(key)
        testing = bool(odoo.modules.module.current_test)
        if cached and not force and not testing                 and time.monotonic() - cached[0] < self.TASKS_TTL_SECONDS:
            return cached[1]
        result = self._retail_task_list()
        if len(self._retail_tasks_cache) > 500:
            self._retail_tasks_cache.clear()
        type(self)._retail_tasks_cache[key] = (time.monotonic(), result)
        return result

    @api.model
    def _retail_task_list(self):
        """fetch_tasks counted now, for the server's own callers."""
        tasks = [task for task in self._retail_by_month(self._retail_tasks())
                 if task and task['count']]
        # `guide`: which of Zaki's explanations the card reads -- its key, unless the task says
        # another (a roster the branch can no longer enter is explained as locked).
        return [dict({key: task[key] for key in ('key', 'label', 'count', 'icon', 'tone',
                                                 'sequence')}, sub=task.get('sub') or '',
                     guide=task.get('guide') or task['key'])
                for task in sorted(tasks, key=lambda task: task['sequence'])]

    @api.model
    def _retail_badge_for(self, user):
        """The number on `user`'s app icon, counted as `user` in their own companies.

        Whoever pressed the button that sends it has their own companies ticked, and every branch
        is a company of its own: counted in the presser's, anybody else's count was refused
        whole with, and the press with it."""
        board = self.with_user(user).with_context(allowed_company_ids=user.company_ids.ids)
        # fetch_tasks, not the bare list: what may answer nothing for somebody (the owner, the
        # CCO) does so there, and the icon has to say what the board says.
        return sum(task['count'] for task in board.fetch_tasks(force=True))

    @api.model
    def fetch_count(self):
        return sum(task['count'] for task in self._retail_task_list())

    @api.model
    def action_open_task(self, key):
        """The window showing that task's rows, built again on the server from the same domain it
        was counted with, so the list opened is the number that was clicked."""
        # Only this task counted: the others are listed uncounted, as _retail_task_count does.
        board = self.with_context(retail_task_only=key.removesuffix(LAST_MONTH))
        task = next((task for task in board._retail_by_month(board._retail_tasks())
                     if task and task['key'] == key), None)
        if not task:
            return False
        if task.get('action'):
            # ir.actions.actions: a task may open a client action (ar_attendance's shift entry).
            action = self.env['ir.actions.actions']._for_xml_id(task['action'])
            if task.get('open_as_is'):
                # A wizard, not a list: the task is the reason to open it, not its rows.
                return action
        else:
            action = {'type': 'ir.actions.act_window',
                      'views': [(False, 'list'), (False, 'form')]}
        context = dict(task.get('context') or {})
        if task.get('sub') and 'search_default_this_month' in context:
            # A month's card opens on that month's button, not on a month the card leaves out.
            last = key.endswith(LAST_MONTH)
            context.update(search_default_this_month=int(not last),
                           search_default_this_month_previous=int(last))
        action.update({
            'name': task['label'],
            'res_model': task['model'],
            # A screen whose status cards hold more than this task opens on all of it, with the
            # task's own card switched on through its context (ar_recruitment's applicants).
            'domain': task.get('open_domain') or task['domain'],
            'context': context,
            'target': 'current',
        })
        return action

    @api.model
    def fetch_task_guides(self, keys):
        """{guide key: {'what', 'steps', 'done'}}: Zaki's word on each card of the board -- what
        it is, how it is cleared, step by step, and when it leaves. Read as the user, so a step names their own button. A
        card no module explains gets the general word, never nothing."""
        guides = self._retail_task_guides()
        prefixes = [(key[:-1], guide) for key, guide in guides.items() if key.endswith('*')]
        found = {}
        for key in keys or []:
            guide = guides.get(key) or next(
                (guide for prefix, guide in prefixes if key.startswith(prefix)), None)
            found[key] = guide or self._guide('', [
                _("Open the list: each line is one waiting on you."),
                _("Open each one and decide it with the buttons at its top.")],
                _("It leaves this list once each one is decided."))
        return found

    # ------------------------------------------------------------------ for the modules

    @api.model
    def _retail_tasks(self):
        """Every task the modules know of, for the current user. Extend and append."""
        return []

    @api.model
    def _retail_task_guides(self):
        """{task key: self._guide(...)} for the tasks a module adds. Extend and update; a key
        ending in * explains every task key it begins (one card per directive)."""
        return {}

    @api.model
    def _guide(self, what, steps, done=None):
        """One explanation: what the card is, its steps in order, and when it leaves the board --
        by default once each is approved or refused, as most of them do."""
        return {'what': what, 'steps': list(steps),
                'done': done or _("It leaves this list once each one is approved or refused.")}

    @api.model
    def _guide_decide(self):
        """The last step of most approvals: their buttons are Approve and Refuse."""
        return _("Press “Approve” or “Refuse”.")

    @api.model
    def _task(self, key, label, model, domain, icon, sequence=50, tone='warning', action=None,
              context=None, date_field=None):
        """One task, or None when the user cannot read the model at all -- a closed model takes
        its own task off the list, not the whole list down with it."""
        if model not in self.env or not self.env[model].has_access('read'):
            return None
        # Asked for one task only (_retail_task_count): the others are listed uncounted.
        only = self.env.context.get('retail_task_only')
        return {
            'key': key, 'label': label, 'model': model, 'domain': domain, 'icon': icon,
            'sequence': sequence, 'tone': tone, 'action': action, 'context': context,
            'count': 0 if only and only != key else self.env[model].search_count(domain),
            'date_field': date_field,
        }

    @api.model
    def _retail_open_last_month(self):
        """(start, end) of the financial month before this one while it is not closed yet, else
        False. The module that closes months answers it."""
        return False

    @api.model
    def _retail_by_month(self, tasks):
        """A dated task as one card per financial month while last month is still open: last month's card first, with its dates, and this month's
        after it. What is clicked opens that month's rows only."""
        last = self._retail_open_last_month()
        if not last:
            return tasks
        start, end = last
        after = end + timedelta(days=1)
        only = self.env.context.get('retail_task_only')
        result = []
        for task in tasks:
            field = task and task.get('date_field')
            if not field:
                result.append(task)
                continue
            for key, part, label, sub, tone, sequence in (
                    (task['key'] + LAST_MONTH, [(field, '>=', start), (field, '<', after)],
                     _("%(task)s: last month", task=task['label']),
                     _("%(start)s to %(end)s, not closed yet: the month closes once these are done",
                       start=start.strftime('%d/%m'), end=end.strftime('%d/%m')),
                     'danger', task['sequence'] - 0.5),
                    (task['key'], [(field, '>=', after)],
                     task['label'], _("From %(start)s", start=after.strftime('%d/%m')),
                     task['tone'], task['sequence'])):
                domain = list(task['domain']) + part
                result.append(dict(
                    task, key=key, label=label, tone=tone, sequence=sequence, domain=domain,
                    sub=sub, guide=task.get('guide') or task['key'],
                    count=0 if only and only != task['key'] else
                    self.env[task['model']].search_count(domain)))
        return result

    @api.model
    def _retail_task_count(self, key):
        """How many of the task `key` wait on the current user, without counting every other
        task: a request told to three approvers counted the whole board three times inside the
        click that sent it."""
        board = self.with_context(retail_task_only=key)
        return sum(task['count'] for task in board._retail_tasks()
                   if task and task['key'] == key)

    @api.model
    def _retail_chat(self, user, body, push=None):
        """Post `body` in the user's chat with OdooBot. The superuser's partner is OdooBot, so the
        chat opened as the superuser is exactly that one.

        `push` -- {'title', 'body', 'action', 'badge'} -- is what the phone shows instead of the HTML turned
        into text: see discuss_channel.py."""
        Channel = self.env['discuss.channel'].with_user(SUPERUSER_ID)
        if push:
            Channel = Channel.with_context(retail_push=push)
        chat = Channel._get_or_create_chat([user.partner_id.id], pin=False)
        chat.message_post(body=body, author_id=self.env.ref('base.partner_root').id,
                          message_type='comment', subtype_xmlid='mail.mt_comment')

    @api.model
    def _retail_task_told(self, user, key):
        """A task the user was just told about directly. The reminder module records it so its own
        run does not tell them again; nothing to do here."""

    @api.model
    def _retail_hr_officers(self):
        """Every HR officer who can act -- not the administrator, not a portal account."""
        return self.env.ref('hr.group_hr_user').sudo().all_user_ids.filtered(
            lambda u: u.active and not u.share and not u._is_system())

    @api.model
    def _retail_hr_deciders(self, about=None):
        """The HR officers who decide HR's work (res.users._retail_decides_hr_work): not one
        who holds the group only to watch, and none of the people `about` (employees) -- nobody
        is asked to decide their own pay or their own request."""
        users = self._retail_hr_officers().filtered(lambda u: u._retail_decides_hr_work())
        if about:
            users -= about.sudo().user_id
        return users

    @api.model
    def _retail_tell_hr(self, title, body, key, action=None, about=None):
        """A request that HR in general decides (hr.employee._retail_requests_go_to_hr): every
        HR officer who decides it is told at once, and `key` is the My Tasks entry it waits in, so
        the reminder run does not announce it to them a second time. The person asking is never
        told about their own request, even when they happen to be HR themselves, nor anybody in
        `about` (employees) about their own."""
        Board = self.sudo()
        for user in self._retail_hr_deciders(about) - self.env.user:
            Board._retail_chat(user, body, push={'title': title, 'body': body,
                                                     'action': action})
            Board._retail_task_told(user, key)
