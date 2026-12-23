"""Everything the usage screens show, worked out in one place and handed to the client as plain
data. Only the owner's group may call it (the client actions are behind the same group), and it
reads with sudo because it reports on everyone.

Per account, not per branch: every branch works through one shared login, so the account already is the branch.

The period is the main board's own (retail.dashboard._period_bounds): today, the Saturday
week, the financial month (21st to 20th) and the one before, or a range of the reader's -- so
"this month" here and on the board never name two different spans of days.
"""
import math
from datetime import datetime, time, timedelta

import pytz

from odoo import api, fields, models
from odoo.exceptions import AccessError

ACTIVE_SHARE = 4 / 7   # used on this share of the period's days -> a real user of the system
LIVE_MINUTES = 15
# The owner's screen reads in Arabic; the model's own selection labels stay English for the logs.
VERBS = {'create': "أضاف", 'write': "عدّل", 'unlink': 'حذف', 'view': "فتح", 'action': "ضغط",
         'upload': "رفع ملف على"}
# A button's method, as the person saw it: «وافق على» rather than action_approve.
BUTTONS = [('approve', "وافق على"), ('validate', "اعتمد"), ('refuse', "رفض"), ('reject', "رفض"),
           ('confirm', "أكّد"), ('submit', "قدّم"), ('send', 'أرسل'), ('cancel', 'ألغى'),
           ('done', 'أغلق'), ('close', 'أغلق'), ('draft', 'أعاده مسودة'), ('reset', 'أعاد'),
           ('print', "طبع"), ('compute', "حسب"), ('archive', "أرشف"), ('generate', "عمل")]


class RetailActivityDashboard(models.AbstractModel):
    _name = 'retail.activity.dashboard'
    _description = "System usage overview"

    # ------------------------------------------------------------------ the period

    def _check_owner(self):
        if not self.env.user.has_group('retail_activity.group_activity_owner'):
            raise AccessError("This overview is for the owner only.")

    def _window(self, filters):
        """The period as the board reads it, as UTC bounds, plus the one before it."""
        Board = self.env['retail.dashboard'].sudo()
        start, end, prev_start, prev_end = Board._period_bounds(filters or {'period': 'today'})
        today = Board._retail_today()
        tz = pytz.timezone(self.env.user.tz or 'Africa/Cairo')

        def utc(day):
            return tz.localize(datetime.combine(day, time.min)).astimezone(pytz.utc) \
                .replace(tzinfo=None)

        last = min(end, today)
        return {
            'start': start, 'end': end,
            # Not capped at now: nothing is recorded in the future, and a cap to the second left
            # out a session opened in that very second.
            'since': utc(start), 'until': utc(end + timedelta(days=1)),
            'prev_since': utc(prev_start), 'prev_until': utc(prev_end + timedelta(days=1)),
            # The days of the period that have happened; a month half gone counts its half.
            'days': [start + timedelta(days=n) for n in range(max((last - start).days + 1, 1))],
        }

    def _sessions(self, since, until):
        return self.env['retail.activity.session'].sudo().search(
            [('date_start', '>=', since), ('date_start', '<', until)])

    def _events(self, since, until, domain=()):
        return self.env['retail.activity.event'].sudo().search(
            [('create_date', '>=', since), ('create_date', '<', until)] + list(domain))

    def _users(self):
        """The people followed: every internal account but the owner's own."""
        owners = self.env.ref('retail_activity.group_activity_owner').sudo().user_ids
        return self.env['res.users'].sudo().search(
            [('share', '=', False), ('active', '=', True), ('id', 'not in', owners.ids)])

    def _live(self):
        since = fields.Datetime.now() - timedelta(minutes=LIVE_MINUTES)
        return self.env['retail.activity.session'].sudo().search(
            [('date_end', '=', False), ('last_seen', '>=', since)])

    def _days_used(self, sessions):
        days = {}
        for session in sessions:
            days.setdefault(session.user_id, set()).add(
                fields.Datetime.context_timestamp(session, session.date_start).date())
        return days

    def _status(self, user, used, live, span):
        if live.filtered(lambda s: s.user_id == user):
            return 'online'
        count = len(used.get(user, ()))
        if count >= max(1, math.ceil(span * ACTIVE_SHARE)):
            return 'active'
        return 'rare' if count else 'never'

    @staticmethod
    def _delta(now, before):
        """The move against the period before, in percent, as the board's cards show it."""
        if not before:
            return None
        return round((now - before) * 100.0 / before)

    # ------------------------------------------------------------------ the overview

    @api.model
    def get_overview(self, filters=None):
        self._check_owner()
        window = self._window(filters)
        users = self._users()
        sessions = self._sessions(window['since'], window['until'])
        before = self._sessions(window['prev_since'], window['prev_until'])
        changes = self._events(window['since'], window['until'], [('is_change', '=', True)])
        changes_before = self._events(window['prev_since'], window['prev_until'],
                                      [('is_change', '=', True)])
        live = self._live()
        used = self._days_used(sessions)
        span = len(window['days'])
        statuses = [self._status(user, used, live, span) for user in users]
        count = {key: statuses.count(key) for key in ('online', 'active', 'rare', 'never')}
        offhours = self._offhours(changes)

        # Until the period has been recorded in full, "never used it" only means "not since we
        # began": the screen says when the record starts rather than letting day one read as
        # nobody working.
        first = self.env['retail.activity.session'].sudo().search(
            [], order='date_start asc', limit=1).date_start
        since = fields.Datetime.to_string(first) if first and first > window['since'] else False

        hours_now = round(sum(sessions.mapped('duration_hours')), 1)
        hours_before = round(sum(before.mapped('duration_hours')), 1)
        cards = [
            {'id': 'used', 'label': "حسابات استخدمت النظام", 'icon': 'fa-users', 'tone': 'positive',
             'value': len(sessions.user_id), 'unit_label': "من %d" % len(users),
             'delta': self._delta(len(sessions.user_id), len(before.user_id))},
            {'id': 'hours', 'label': 'ساعات العمل على النظام', 'icon': 'fa-clock-o', 'tone': 'positive',
             'value': hours_now, 'unit': 'days', 'unit_label': "ساعة",
             'delta': self._delta(hours_now, hours_before)},
            {'id': 'changes', 'label': "التعديلات", 'icon': 'fa-pencil', 'tone': 'neutral',
             'value': len(changes), 'delta': self._delta(len(changes), len(changes_before))},
            {'id': 'offhours', 'label': 'تعديلات خارج المواعيد', 'icon': 'fa-moon-o',
             'tone': 'warning' if offhours else 'neutral', 'value': offhours,
             'sub': 'قبل 7 صباحًا أو بعد 9 مساءً',
             'delta': self._delta(offhours, self._offhours(changes_before))},
        ]
        return {
            'now': fields.Datetime.to_string(fields.Datetime.now()),
            'since': since,
            'period': {'start': fields.Date.to_string(window['start']),
                       'end': fields.Date.to_string(window['end']), 'days': span},
            'hero': {
                'total': len(users), 'online': len(live.user_id),
                'active': count['active'] + count['online'], 'rare': count['rare'],
                'never': count['never'],
                'rate': round((count['active'] + count['online']) * 100.0 / len(users)) if users else 0,
            },
            'cards': cards,
            'management': self._management(),
            'live': self._feed(window),
        }

    def _offhours(self, changes):
        # A change stamped before 7am or after 9pm, local time, is worth a second look.
        return len(changes.filtered(lambda e: not 7 <= fields.Datetime.context_timestamp(
            e, e.create_date).hour < 21))

    def _management(self):
        group = self.env.ref('retail_dashboard.group_watch_only', raise_if_not_found=False)
        if not group:
            return []
        Session = self.env['retail.activity.session'].sudo()
        now = fields.Datetime.now()
        live_since = now - timedelta(minutes=LIVE_MINUTES)
        rows = []
        for user in group.sudo().user_ids.filtered(lambda u: u.active):
            last = Session.search([('user_id', '=', user.id)], limit=1, order='last_seen desc')
            if last and not last.date_end and last.last_seen >= live_since:
                status = 'online'
            elif last and last.last_seen >= now - timedelta(days=2):
                status = 'recent'
            elif last and last.last_seen >= now - timedelta(days=7):
                status = 'fading'
            else:
                status = 'absent'
            rows.append({
                'id': user.id,
                'name': user.name,
                'last_seen': fields.Datetime.to_string(last.last_seen) if last else None,
                'status': status,
            })
        return rows

    def _screen(self, model_name):
        """The screen's name in the reader's language: the stored label is the English model
        description, written whoever made the change."""
        if not model_name:
            return ''
        return self.env['ir.model'].sudo().with_context(lang=self.env.user.lang) \
            ._get(model_name).name or model_name

    def _button(self, method):
        method = (method or '').lower()
        for word, verb in BUTTONS:
            if word in method:
                return verb
        return "نفّذ"

    def _sentence(self, event):
        """«عدّل «أحمد محمد» في الموظف: القسم: المعادي» -- who did what to which record."""
        screen = self._screen(event.model_name)
        record = "«%s»" % event.res_name if event.res_name else ""
        n = event.res_count
        count = "" if n < 2 else ' (سجلان)' if n == 2 else             " (%d سجلات)" % n if n <= 10 else " (%d سجل)" % n
        if event.kind == 'login':
            return "دخل النظام"
        if event.kind == 'logout':
            return "خرج من النظام"
        if event.kind == 'open':
            return "فتح شاشة «%s»" % (event.detail or screen)
        if event.kind == 'action':
            line = "%s %s في %s%s" % (self._button(event.detail), record or "سجل", screen, count)
        elif event.kind == 'upload':
            line = "رفع ملف «%s» على %s في %s" % (event.detail or '', record or "سجل", screen)
            return line
        else:
            verb = VERBS.get(event.kind, event.kind)
            where = "من" if event.kind == 'unlink' else "في"
            line = "%s %s %s %s%s" % (verb, record or "", where, screen, count)
        if event.kind == 'write' and event.detail:
            line += ": %s" % event.detail
        return " ".join(line.split())

    def _feed(self, window):
        rows = []
        for event in self._events(window['since'], window['until']).sorted(
                'create_date', reverse=True)[:10]:
            rows.append({
                'user_id': event.user_id.id,
                'user': event.user_id.name,
                'branch': event.session_id.branch_id.name or '',
                'summary': self._sentence(event),
                'kind': event.kind,
                'time': fields.Datetime.to_string(event.create_date),
            })
        return rows

    # ------------------------------------------------------------------ the accounts screen

    @api.model
    def get_accounts(self, filters=None):
        """Every account in the period: the most used first, each with the last time it opened the
        system, however long ago."""
        self._check_owner()
        window = self._window(filters)
        users = self._users()
        sessions = self._sessions(window['since'], window['until'])
        changes = self._events(window['since'], window['until'], [('is_change', '=', True)])
        live = self._live()
        used = self._days_used(sessions)
        span = len(window['days'])
        did_by_user = changes.grouped('user_id')
        Session = self.env['retail.activity.session'].sudo()
        last_seen = dict(Session._read_group([('user_id', 'in', users.ids)], ['user_id'],
                                             ['last_seen:max']))
        today = self.env['retail.dashboard'].sudo()._retail_today()
        rows = []
        for user in users:
            mine = sessions.filtered(lambda s: s.user_id == user)
            done = changes.filtered(lambda e: e.user_id == user)
            last = done.sorted('create_date', reverse=True)[:1]
            days = used.get(user, set())
            seen = last_seen.get(user)
            closed = Session.search([('user_id', '=', user.id)], limit=1, order='last_seen desc')
            rows.append({
                'id': user.id,
                'name': user.name,
                'where': (mine[:1].branch_id or user.employee_id.department_id).name or '',
                'status': self._status(user, used, live, span),
                # Online now, or when it closed: signed out, or went quiet past the idle window.
                'online': bool(live.filtered(lambda s: s.user_id == user)),
                'closed_at': fields.Datetime.to_string(closed.date_end or closed.last_seen)
                if closed and not live.filtered(lambda s: s.user_id == user) else False,
                'today': any(d == today for d in days),
                'last_seen': fields.Datetime.to_string(seen) if seen else False,
                # A dot per day of the period, oldest first, while the days are few enough to read.
                'dots': [day in days for day in window['days']] if span <= 14 else [],
                'days': len(days),
                'hours': round(sum(mine.mapped('duration_hours')), 2),
                'changes': len(done),
                'last_action': self._screen(last.model_name),
                'did': self._did_line(self._did(did_by_user.get(user, changes.browse()))),
            })
        # Online, then active, rare, never; within each, more days used first, then the most recent.
        order = {'online': 0, 'active': 1, 'rare': 2, 'never': 3}
        rows.sort(key=lambda r: (order[r['status']], -r['days'],
                                 -(fields.Datetime.to_datetime(r['last_seen']).timestamp()
                                   if r['last_seen'] else 0)))
        counts = {key: sum(1 for r in rows if r['status'] == key) for key in order}
        counts['all'] = len(rows)
        return {
            'now': fields.Datetime.to_string(fields.Datetime.now()),
            'period': {'start': fields.Date.to_string(window['start']),
                       'end': fields.Date.to_string(window['end']), 'days': span},
            'rows': rows,
            'counts': counts,
        }

    def _did(self, events):
        """What an account did, screen by screen, the busiest first: added, edited, deleted, buttons pressed, files attached, and
        records opened."""
        kinds = ('create', 'write', 'unlink', 'action', 'upload', 'view')
        by_model = {}
        for event in events.filtered(lambda e: e.kind in kinds and e.model_name):
            row = by_model.setdefault(event.model_name, dict.fromkeys(kinds, 0))
            row[event.kind] += event.res_count if event.kind != 'view' else 1
        rows = [dict(row, model=model, screen=self._screen(model),
                     total=sum(row[k] for k in kinds if k != 'view'))
                for model, row in by_model.items()]
        return sorted(rows, key=lambda r: (-r['total'], -r['view']))

    @staticmethod
    def _did_line(did):
        """The accounts table's one line: the two busiest screens."""
        parts = []
        for row in [r for r in did if r['total']][:2]:
            parts.append("%s · %d" % (row['screen'], row['total']))
        return "، ".join(parts)

    @api.model
    def get_account(self, user_id, filters=None):
        """One account in the period: what it did on each screen, everything it did in order,
        and its sessions."""
        self._check_owner()
        user = self.env['res.users'].sudo().browse(user_id).exists()
        if not user:
            return False
        window = self._window(filters)
        sessions = self._sessions(window['since'], window['until']).filtered(
            lambda s: s.user_id == user).sorted('date_start', reverse=True)
        events = self._events(window['since'], window['until'], [('user_id', '=', user.id)]) \
            .sorted('create_date', reverse=True)
        used = self._days_used(sessions).get(user, set())
        span = len(window['days'])
        last = self.env['retail.activity.session'].sudo().search(
            [('user_id', '=', user.id)], limit=1, order='last_seen desc')
        status = self._status(user, {user: used}, self._live(), span)

        # Everything it did, a day at a time, the latest first.
        days = []
        for event in events[:300]:
            local = fields.Datetime.context_timestamp(event, event.create_date)
            if not days or days[-1]['date'] != local.date().isoformat():
                days.append({'date': local.date().isoformat(), 'items': []})
            days[-1]['items'].append({
                'time': fields.Datetime.to_string(event.create_date),
                'kind': event.kind,
                'summary': self._sentence(event),
            })
        return {
            'now': fields.Datetime.to_string(fields.Datetime.now()),
            'period': {'start': fields.Date.to_string(window['start']),
                       'end': fields.Date.to_string(window['end']), 'days': span},
            'user': {'id': user.id, 'name': user.name, 'status': status,
                     'where': (sessions[:1].branch_id or user.employee_id.department_id).name or '',
                     'last_seen': fields.Datetime.to_string(last.last_seen) if last else False},
            'figures': {
                'days': len(used),
                'logins': len(events.filtered(lambda e: e.kind == 'login')),
                'hours': round(sum(sessions.mapped('duration_hours')), 2),
                'changes': sum(events.filtered(lambda e: e.kind in ('create', 'write')).mapped('res_count')),
                'deletions': sum(events.filtered(lambda e: e.kind == 'unlink').mapped('res_count')),
                'actions': len(events.filtered(lambda e: e.kind == 'action')),
                'uploads': len(events.filtered(lambda e: e.kind == 'upload')),
                'views': len(events.filtered(lambda e: e.kind in ('view', 'open'))),
            },
            'did': self._did(events),
            'days': days,
            'truncated': len(events) > 300,
            'sessions': [{
                'id': s.id,
                'start': fields.Datetime.to_string(s.date_start),
                'end': fields.Datetime.to_string(s.date_end or s.last_seen),
                'live': s.is_live,
                'hours': round(s.duration_hours, 2),
                'changes': s.change_count,
                'device': s.device or '',
            } for s in sessions[:50]],
        }

    @api.model
    def get_window(self, filters=None):
        """The period's UTC bounds, for the lists a figure opens."""
        self._check_owner()
        window = self._window(filters)
        return {'since': fields.Datetime.to_string(window['since']),
                'until': fields.Datetime.to_string(window['until'])}
