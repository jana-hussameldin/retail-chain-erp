"""The figures behind the Analytics pages of the Biometric Attendance app.

Every number is a count or an aggregate computed by the database. Nothing reads rows to add them
up in Python and nothing hands raw rows to the browser: the chain already has over twelve
thousand punches, and a page that downloads them to count them stops opening as it grows.

EVERY FIGURE CARRIES THE ROWS IT COUNTED
Each card, chart segment, ranking row and table cell is sent with the model and the domain it was
computed from, and clicking it opens exactly those rows. A figure nobody can open gets argued with
instead of acted on -- and it is also the check that the figure is right, because the list the
click opens counts the same rows a second way.

WHY THERE IS NO sudo ON THE BUSINESS DATA
The scoping already exists as record rules: a team leader sees their team and HR sees the
chain. Every query runs as the person looking at the page, so the totals are right for that
person. The one sudo reads the attendance timezone parameter, which is configuration rather than
anybody's data and which ir.config_parameter keeps from every non-administrator.

Not every role may read every model -- a team leader reads attendance days but not
terminals, shift types or rosters. A figure the viewer
may not read is left off the page rather than raising, because one closed model must not take the
whole page down with it. The first version of the main dashboard did raise, and it failed for
exactly the managers it was built for.

DAYS ARE CAIRO DAYS
Punch and overtime times are stored in UTC. A "day" on these pages is a day in the attendance
timezone (ar_attendance.timezone, Africa/Cairo by default) -- the same day the attendance engine
files a punch under. Filtering on UTC midnight instead moved every scan made before 03:00 local
time into the previous day's column.
"""
from datetime import datetime, time, timedelta, timezone as dt_timezone
from zoneinfo import ZoneInfo

from odoo import _, api, fields, models
from odoo.exceptions import AccessError

TIMEZONE_PARAM = 'ar_attendance.timezone'
DEFAULT_TIMEZONE = 'Africa/Cairo'

DAY = 'retail.attendance.day'
PUNCH = 'retail.attendance.punch'
ROSTER = 'retail.shift.roster'
SHIFT_TYPE = 'retail.shift.type'
DEVICE = 'retail.biometric.device'
CHARGE = 'retail.salary.charge'
ATTENDANCE = 'hr.attendance'
EMPLOYEE = 'hr.employee'
# Senior management is not staff to count.
NOT_EXECUTIVE = ('retail_is_executive', '=', False)
LEAVE = 'hr.leave'
APPLICANT = 'hr.applicant'
JOB = 'hr.job'

# The overtime states that are a claim on somebody's pay. 'none' and 'not_eligible' are the
# majority of rows and describe a day with nothing to approve; counting them would make every
# share on the page a share of nothing.
OVERTIME_CLAIMS = ('draft', 'proposed', 'approved', 'refused')
OVERTIME_PENDING = ('draft', 'proposed')

# A salary deduction that nobody has sent for approval, or that was refused, is not going to leave
# anybody's pay. Same rule as the main dashboard, so the two screens agree on the same figure.
CHARGE_NOT_COUNTED = ('draft', 'refused')

HIGHLIGHTED_COLUMNS = ('late', 'late_minutes', 'absent', 'deduction_days', 'review',
                       'awaiting_device', 'unknown')


class RetailAttendanceAnalytics(models.AbstractModel):
    _name = 'retail.attendance.analytics'
    _description = "Attendance analytics figures"

    # ------------------------------------------------------------------ entry points

    @api.model
    def get_filter_options(self):
        """The branch chips: departments under the Branches node that have a work location.

        Head office has a work location and a terminal of its own and is still not a branch; it
        is counted in the totals and in the "Other departments" row of the branch report.
        """
        branches = self.env['hr.department'].search(self._branch_domain(), order='name')
        # The name, not display_name: every branch sits under the same node, and nine chips
        # starting "Branches / " repeat the one word that tells them apart from nothing.
        return {
            'branches': [{'id': b.id, 'name': b.name} for b in branches],
            'pages': self._readable_pages(),
        }

    @api.model
    def _readable_pages(self):
        """The pages this viewer has figures on, so the tab strip never offers an empty one."""
        needs = {'punches': PUNCH, 'attendance': DAY, 'overtime': ATTENDANCE, 'shifts': ROSTER,
                 'leave': LEAVE, 'people': EMPLOYEE, 'commitment': DAY}
        pages = ['overview'] + [page for page, model in needs.items() if self._readable(model)]
        if 'people' in pages and not self._reads_departures():
            pages.remove('people')
        if self._readable(APPLICANT) and self._readable(JOB):
            pages.append('recruitment')
        return pages

    # Who left and when is HR's own data (departure_date, the reason): HR, the General Manager,
    # senior management and the Operations Manager read it. Everybody else holding employees --
    # finance -- opened the People page on an AccessError.
    DEPARTURE_READERS = ('hr.group_hr_user', 'ar_hr.group_ceo', 'ar_hr.group_executive_viewer',
                         'ar_hr.group_operations_manager')

    @api.model
    def _reads_departures(self):
        return any(self.env.user.has_group(group) for group in self.DEPARTURE_READERS)

    @api.model
    def get_page_data(self, page, filters=None):
        builders = {
            'overview': self._page_overview,
            'punches': self._page_punches,
            'attendance': self._page_attendance,
            'overtime': self._page_overtime,
            'shifts': self._page_shifts,
            'leave': self._page_leave,
            'people': self._page_people,
            'commitment': self._page_commitment,
            'recruitment': self._page_recruitment,
        }
        builder = builders.get(page) or self._page_overview
        window = self._window(filters)
        cards, blocks = builder(filters or {}, window)
        if builder in (self._page_overview, self._page_attendance):
            self._retail_drop_early_comparisons(cards, window['prev_start'])
        return {
            'period': {
                'from': window['start'], 'to': window['end'],
                'compared_from': window['prev_start'], 'compared_to': window['prev_end'],
            },
            'timezone': window['tz_name'],
            'currency_id': self.env.company.currency_id.id,
            # Every branch is a company of its own, and Odoo's company switcher narrows every
            # query here. A page opened with one branch ticked reads as a chain-wide zero unless
            # it says so.
            'companies': {
                'active': len(self.env.companies),
                'allowed': len(self.env.user.company_ids),
            },
            'cards': cards,
            'blocks': blocks,
        }

    # ------------------------------------------------------------------ the window

    @api.model
    def _period_bounds(self, filters):
        """The days being asked about, and the same number of days immediately before them.

        Every preset ends today. "This month" is the month so far, and it is compared with the
        same number of days before the 1st: comparing seventeen days of September with all of
        August would show every figure falling for no reason anybody could name.
        """
        filters = filters or {}
        today = self.env['retail.dashboard']._retail_today()
        period = filters.get('period') or 'month'

        if period == 'custom':
            start = fields.Date.to_date(filters.get('date_from')) or today
            end = fields.Date.to_date(filters.get('date_to')) or today
            if end < start:
                start, end = end, start
        elif period == 'today':
            start = end = today
        elif period == 'week':
            # The Retail Chain week, from Saturday, like the roster.
            start, end = self.env['retail.shift.roster']._snap_to_saturday(today), today
        elif period == 'previous_month':
            # The whole financial month before today's, 21st to 20th.
            this_start = self.env.company._retail_financial_month(today)[0]
            start, end = self.env.company._retail_financial_month(
                this_start - timedelta(days=1))
        elif period == 'quarter':
            start, end = today - timedelta(days=89), today
        else:
            # The financial month (21st to 20th), the same window payroll and the monthly
            # attendance close read -- "this month" here must never name a different range of
            # days than "this month" on a payslip.
            start, end = self.env.company._retail_financial_month(today)[0], today

        span = (end - start).days + 1
        return start, end, start - timedelta(days=span), start - timedelta(days=1)

    @api.model
    def _timezone(self):
        name = (self.env['ir.config_parameter'].sudo().get_param(TIMEZONE_PARAM)
                or DEFAULT_TIMEZONE).strip()
        try:
            return name, ZoneInfo(name)
        except Exception:  # noqa: BLE001 -- a typo in a parameter must not close the page
            return DEFAULT_TIMEZONE, ZoneInfo(DEFAULT_TIMEZONE)

    @api.model
    def _window(self, filters):
        start, end, prev_start, prev_end = self._period_bounds(filters)
        tz_name, tz = self._timezone()
        return {
            'start': start, 'end': end, 'prev_start': prev_start, 'prev_end': prev_end,
            'tz_name': tz_name, 'tz': tz,
        }

    @staticmethod
    def _utc(day, tz):
        """Local midnight at the start of `day`, as the naive UTC string a domain compares with."""
        moment = datetime.combine(day, time.min, tzinfo=tz).astimezone(dt_timezone.utc)
        return fields.Datetime.to_string(moment.replace(tzinfo=None))

    @api.model
    def _dates(self, field_name, start, end):
        return [(field_name, '>=', fields.Date.to_string(start)),
                (field_name, '<=', fields.Date.to_string(end))]

    @api.model
    def _moments(self, field_name, start, end, tz):
        """A datetime field inside whole local days. Half-open, so midnight belongs to one day."""
        return [(field_name, '>=', self._utc(start, tz)),
                (field_name, '<', self._utc(end + timedelta(days=1), tz))]

    @api.model
    def _overtime_window(self, first, last, tz):
        """Overtime inside whole days, by the shift's own day, as the payslip, the Overtime report
        and the attendance close count it: by the arrival's date, a night shift crossing midnight
        landed in another period. A record with no shift day still goes by its
        arrival. One helper for every overtime figure here, because the fix reached the
        overview card only and the Overtime page and the branch report kept the arrival's date
."""
        return ['|', '&'] + self._dates('retail_shift_day', first, last) \
            + ['&', '&', ('retail_shift_day', '=', False)] \
            + self._moments('check_in', first, last, tz)

    @api.model
    def _daily_overtime(self, base, days, window, aggregate):
        """_daily for overtime: each bar is the shift's own day, or the arrival's when there is
        none (see _overtime_window), so the bars add up to the cards above them."""
        start, end, tz = days[0], days[-1], window['tz']
        by_shift_day = self._group(
            ATTENDANCE, base + self._dates('retail_shift_day', start, end),
            ['retail_shift_day:day'], [aggregate])
        by_arrival = self._group(
            ATTENDANCE, base + [('retail_shift_day', '=', False)]
            + self._moments('check_in', start, end, tz),
            ['check_in:day'], [aggregate], tz_name=window['tz_name'])
        by_day = {}
        for bucket, value in list(by_shift_day) + list(by_arrival):
            if bucket:
                bucket = bucket.date() if isinstance(bucket, datetime) else bucket
                by_day[bucket] = by_day.get(bucket, 0) + (value or 0)
        return {
            'data': [by_day.get(day, 0) for day in days],
            'domains': [base + self._overtime_window(day, day, tz) for day in days],
        }

    # ------------------------------------------------------------------ branches and scope

    @api.model
    def _branch_domain(self):
        """The branches, plus Administration -- the owner's own call: shown exactly
        like a branch, first in the list. See retail_dashboard's copy of this method, which
        the two screens keep in step by hand rather than by a shared dependency between them."""
        root = self.env.ref('ar_hr.branches_department', raise_if_not_found=False)
        head_office = self.env.ref('hr.dep_administration', raise_if_not_found=False)
        if not root:
            return [('id', '=', head_office.id)] if head_office else [('work_location_id', '!=', False)]
        domain = ['&', ('parent_id', '=', root.id), ('work_location_id', '!=', False)]
        return ['|'] + domain + [('id', '=', head_office.id)] if head_office else domain

    @api.model
    def _selected_department_ids(self, filters):
        """The chosen branches and every department under them, or None when nothing is chosen.

        People sit in a branch's sub-departments -- the tills, the floor -- not on the branch row,
        so an equality on the branch would answer zero and read as a broken page.
        """
        branch_ids = [int(b) for b in (filters or {}).get('branch_ids') or []]
        if not branch_ids:
            return None
        return self.env['hr.department'].browse(branch_ids)._retail_subtree().ids

    @api.model
    def _scope(self, filters, field_name='department_id'):
        department_ids = self._selected_department_ids(filters)
        return [] if department_ids is None else [(field_name, 'in', department_ids)]

    @api.model
    def _day_scope(self, filters, field_name='department_id'):
        """The chips, for anything an employee did -- days, punches, overtime: senior
        management's own left out, as on the board and in the morning brief. A punch nobody is matched to yet stays counted."""
        return self._scope(filters, field_name) + self.env['retail.dashboard']._staff_days()

    @api.model
    def _branch_tree(self, filters):
        """[(branch, [its department ids])] for the branches in scope."""
        branches = self.env['hr.department'].search(self._branch_domain(), order='name')
        chosen = {int(b) for b in (filters or {}).get('branch_ids') or []}
        if chosen:
            branches = branches.filtered(lambda b: b.id in chosen)
        return [(branch, branch._retail_subtree().ids) for branch in branches]

    # ------------------------------------------------------------------ query helpers

    @api.model
    def _readable(self, model):
        return self.env[model].has_access('read')

    @api.model
    def _overtime_pay_readable(self):
        """Whether the viewer may read what overtime costs. The amount is kept to the roles that
        may read pay (house rule 10): a team leader sees the hours their
        people worked, not the money, which is the wage over again. Asked of the field itself, so
        the page follows whoever ar_attendance lets read it."""
        Attendance = self.env[ATTENDANCE]
        return Attendance._has_field_access(Attendance._fields['retail_overtime_amount'], 'read')

    @api.model
    def _group(self, model, domain, groupby, aggregates, tz_name=None):
        records = self.env[model]
        if tz_name:
            # Date granularities of a datetime field are cut in the context timezone.
            records = records.with_context(tz=tz_name)
        return records._read_group(domain, groupby, aggregates)

    @api.model
    def _count(self, model, domain):
        return self.env[model].search_count(domain)

    @api.model
    def _sum(self, model, domain, field_name):
        rows = self.env[model]._read_group(domain, [], ['%s:sum' % field_name])
        return (rows[0][0] or 0.0) if rows else 0.0

    @api.model
    def _selection(self, model, field_name):
        field = self.env[model]._fields[field_name]
        return dict(field._description_selection(self.env))

    # ------------------------------------------------------------------ payload builders

    @api.model
    def _card(self, key, label, value, model, domain, previous=None, unit='number',
              tone='neutral', hint=None, caption=None):
        """One KPI card.

        No percentage when the previous window was empty: going from nothing to something is a
        first reading, not a rise of a hundred percent. `tone` also says which way is good -- more
        late days is bad news, more approved overtime hours is not -- so the arrow is coloured by
        meaning rather than by direction.

        `caption` names what the figure belongs to when the label cannot: the branch or the person
        a share is of. A value of None is a card with nothing to measure yet, shown as a dash
        rather than as a zero that reads as a result.
        """
        delta = None
        if previous and value is not None:
            delta = round((value - previous) / float(previous) * 100.0, 1)
        return {
            'key': key, 'label': label, 'value': value, 'previous': previous, 'delta': delta,
            'unit': unit, 'tone': tone, 'hint': hint, 'model': model, 'domain': domain,
            'caption': caption,
        }

    @api.model
    def _retail_drop_early_comparisons(self, cards, prev_start):
        """A day figure set against a period from before its rule began:
        the card says there is no comparison yet instead of a percentage nobody can act on."""
        Day = self.env['retail.attendance.day']
        for card in cards:
            if not Day._retail_comparable(card['key'], prev_start):
                card.update(previous=None, delta=None, no_compare=True)

    @api.model
    def _chart(self, key, title, chart_type, model, labels, series, unit='number', width=6,
               subtitle=None, stacked=False):
        return {
            'kind': 'chart', 'key': key, 'title': title, 'subtitle': subtitle,
            'chart_type': chart_type, 'model': model, 'labels': labels, 'series': series,
            'unit': unit, 'width': width, 'stacked': stacked,
        }

    @api.model
    def _breakdown(self, key, title, chart_type, model, items, unit='number', width=6,
                   subtitle=None):
        """A single-series chart from [{'label', 'value', 'domain'}], largest first."""
        items = [item for item in items if item['value']]
        return self._chart(
            key, title, chart_type, model,
            [item['label'] for item in items],
            [{'name': title, 'data': [item['value'] for item in items],
              'domains': [item['domain'] for item in items],
              'keys': [item.get('key') for item in items]}],
            unit=unit, width=width, subtitle=subtitle)

    @api.model
    def _ranking(self, key, title, model, items, unit='number', width=6, subtitle=None,
                 limit=8, ordered=False, empty=None):
        """A top-N list, largest first. `ordered` keeps the order it is given, zeros included:
        a ranking with its own tie-breaks, where a branch at 0% is a finding, not an empty row.
        `empty` is what the list says when there is nobody in it."""
        if not ordered:
            items = sorted((item for item in items if item['value']),
                           key=lambda item: item['value'], reverse=True)
        return {
            'kind': 'ranking', 'key': key, 'title': title, 'subtitle': subtitle, 'model': model,
            'items': list(items)[:limit], 'unit': unit, 'width': width, 'empty': empty,
        }

    @api.model
    def _day_labels(self, start, end):
        days, current = [], start
        while current <= end:
            days.append(current)
            current += timedelta(days=1)
        return days

    @api.model
    def _daily(self, model, base, field_name, days, window, aggregate='__count',
               datetime_field=False):
        """One value per day in `days`, zero where nothing happened, with each day's domain.

        A day with nothing to report is still a point on the line, not a gap in it.
        """
        start, end, tz = days[0], days[-1], window['tz']
        if datetime_field:
            span = self._moments(field_name, start, end, tz)
            per_day = lambda day: self._moments(field_name, day, day, tz)
        else:
            span = self._dates(field_name, start, end)
            per_day = lambda day: self._dates(field_name, day, day)

        rows = self._group(model, base + span, ['%s:day' % field_name], [aggregate],
                           tz_name=window['tz_name'] if datetime_field else None)
        by_day = {}
        for bucket, value in rows:
            if bucket:
                bucket = bucket.date() if isinstance(bucket, datetime) else bucket
                by_day[bucket] = value or 0
        return {
            'data': [by_day.get(day, 0) for day in days],
            'domains': [base + per_day(day) for day in days],
        }

    @api.model
    def _by_many2one(self, model, domain, field_name, aggregate='__count', empty_label=None):
        items = []
        for record, value in self._group(model, domain, [field_name], [aggregate]):
            items.append({
                'id': record.id or False,
                'label': self._label(record) if record else (empty_label or _("Not set")),
                'value': value or 0,
                'domain': domain + [(field_name, '=', record.id or False)],
            })
        return items

    @api.model
    def _label(self, record):
        """A record's name for a chart axis, without the "Branches / " every branch starts with.

        The rest of the path stays: "Maryoutia / Operations" and "Zayed / Operations" are two
        departments, and the bare "Operations" would not say which.
        """
        name = record.display_name
        root = self.env.ref('ar_hr.branches_department', raise_if_not_found=False)
        if record._name == 'hr.department' and root:
            prefix = '%s / ' % root.display_name
            if name.startswith(prefix):
                return name[len(prefix):]
        return name

    @api.model
    def _by_selection(self, model, domain, field_name, aggregate='__count'):
        labels = self._selection(model, field_name)
        # `key` lets the browser give a state the same colour on every chart of every page.
        return [{
            'key': key,
            'label': labels.get(key, key or _("Not set")),
            'value': value or 0,
            'domain': domain + [(field_name, '=', key)],
        } for key, value in self._group(model, domain, [field_name], [aggregate])]

    # ================================================================== overview

    @api.model
    def _page_overview(self, filters, window):
        # Through the environment: a bare _ finds no language inside a comprehension.
        _ = self.env._
        start, end, prev_start, prev_end, tz = (
            window['start'], window['end'], window['prev_start'], window['prev_end'], window['tz'])
        scope = self._scope(filters)
        cards, blocks = [], []

        employee_domain = scope + [NOT_EXECUTIVE]
        cards.append(self._card('employees', _("Active employees"),
                                self._count(EMPLOYEE, employee_domain), EMPLOYEE, employee_domain))

        if self._readable(DAY):
            # The same six answers and the same rows as the HR dashboard: each card counts and
            # opens today's attendance rows (retail.attendance.today) with one domain.
            if self._readable('retail.attendance.today'):
                for card in self.env['retail.attendance.today']._retail_cards(scope):
                    cards.append(self._card(card['key'], card['label'], card['value'],
                                            card['model'], card['domain'],
                                            tone=card['tone'], hint=card['hint']))

            day_scope = self._day_scope(filters)
            days_now = day_scope + self._dates('date', start, end)
            days_before = day_scope + self._dates('date', prev_start, prev_end)
            late = [('late_arrival', '=', True)]
            cards.append(self._card('late', _("Late days"), self._count(DAY, days_now + late), DAY,
                                    days_now + late, self._count(DAY, days_before + late),
                                    tone='warning'))
            absent = [('state', '=', 'absent')]
            cards.append(self._card('absent', _("Absent days"),
                                    self._count(DAY, days_now + absent), DAY, days_now + absent,
                                    self._count(DAY, days_before + absent), tone='alert'))
            review = [('state', '=', 'review')]
            cards.append(self._card('review', _("Days needing review"),
                                    self._count(DAY, days_now + review), DAY, days_now + review,
                                    tone='warning',
                                    hint=_("Not judged yet, so not counted as late or absent.")))
            awaiting = [('state', '=', 'awaiting_device')]
            cards.append(self._card('awaiting_device', _("Waiting for the terminal"),
                                    self._count(DAY, days_now + awaiting), DAY,
                                    days_now + awaiting, tone='warning',
                                    hint=_("Rostered days whose branch terminal has not delivered "
                                           "yet: nobody is counted absent until it does.")))

        if self._readable(PUNCH):
            punch_scope = self._day_scope(filters)
            punches_now = punch_scope + self._moments('punch_time', start, end, tz)
            punches_before = punch_scope + self._moments('punch_time', prev_start, prev_end, tz)
            cards.append(self._card('punches', _("Punches"), self._count(PUNCH, punches_now),
                                    PUNCH, punches_now, self._count(PUNCH, punches_before)))

        if self._readable(CHARGE):
            # Without senior management and leavers, as the board's "Recorded deductions": theirs
            # are the final settlement's, not the month's.
            counted = self._day_scope(filters) + [('charge_type', '=', 'deduction'),
                                                  ('state', 'not in', CHARGE_NOT_COUNTED)]
            now = counted + self._dates('date', start, end)
            before = counted + self._dates('date', prev_start, prev_end)
            cards.append(self._card('deductions', _("Salary deductions"),
                                    self._sum(CHARGE, now, 'amount'), CHARGE, now,
                                    self._sum(CHARGE, before, 'amount'), unit='money',
                                    tone='alert'))

        if self._readable(ATTENDANCE) and self._overtime_pay_readable():
            approved = self._day_scope(filters, 'department_id') + [
                ('retail_overtime_state', '=', 'approved')]
            now = approved + self._overtime_window(start, end, tz)
            before = approved + self._overtime_window(prev_start, prev_end, tz)
            cards.append(self._card('overtime', _("Approved overtime"),
                                    self._sum(ATTENDANCE, now, 'retail_overtime_amount'),
                                    ATTENDANCE, now,
                                    self._sum(ATTENDANCE, before, 'retail_overtime_amount'),
                                    unit='money', tone='positive'))

        if self._readable(DAY):
            days = self._day_labels(start, end)
            labels = [fields.Date.to_string(day) for day in days]
            day_scope = self._day_scope(filters)
            checked_in = self._daily(DAY, day_scope + [('actual_check_in', '!=', False)], 'date',
                                     days, window)
            late = self._daily(DAY, day_scope + [('late_arrival', '=', True)], 'date', days,
                               window)
            absent = self._daily(DAY, day_scope + [('state', '=', 'absent')], 'date', days,
                                 window)
            blocks.append(self._chart(
                'trend', _("Checked in, late and absent, day by day"), 'line', DAY, labels, [
                    dict(checked_in, name=_("Checked in")),
                    dict(late, name=_("Late")),
                    dict(absent, name=_("Absent")),
                ], width=8))
            blocks.append(self._breakdown(
                'day_states', _("Attendance days by result"), 'doughnut', DAY,
                self._by_selection(DAY, day_scope + self._dates('date', start, end), 'state'),
                width=4))

        blocks.append(self._branch_report(filters, window))
        return cards, blocks

    @api.model
    def _branch_report(self, filters, window):
        """The branch comparison table: one row per branch, every cell opening its own rows.

        Administration gets its own row like any other branch (_branch_domain includes it). Any
        department that still falls outside every branch's tree -- there should be none left -- gets
        one "Other departments" row when no branch is chosen, so the Total row is the sum of the
        rows above it and never a figure the table does not account for.
        """
        start, end, tz = window['start'], window['end'], window['tz']
        tree = self._branch_tree(filters)
        all_branch_departments = [dep for _branch, deps in tree for dep in deps]
        filtered = bool((filters or {}).get('branch_ids'))

        # (key, label, model, base domain, department field, aggregate, unit)
        columns = [('employees', _("Employees"), EMPLOYEE, [NOT_EXECUTIVE], 'department_id',
                    '__count', 'number')]
        staff = self.env['retail.dashboard']._staff_days()
        if self._readable(DAY):
            days = self._dates('date', start, end) + staff
            columns += [
                ('days', _("Attendance days"), DAY, days, 'department_id', '__count', 'number'),
                ('late', _("Late days"), DAY, days + [('late_arrival', '=', True)], 'department_id',
                 '__count', 'number'),
                ('late_minutes', _("Late minutes"), DAY, days + [('late_arrival', '=', True)],
                 'department_id', 'late_minutes:sum', 'number'),
                ('absent', _("Absent"), DAY, days + [('state', '=', 'absent')], 'department_id',
                 '__count', 'number'),
                ('deduction_days', _("Deduction days"), DAY,
                 days + [('final_deduction_days', '>', 0)],
                 'department_id', 'final_deduction_days:sum', 'days'),
                ('review', _("Needs review"), DAY, days + [('state', '=', 'review')],
                 'department_id', '__count', 'number'),
                ('awaiting_device', _("Waiting for the terminal"), DAY,
                 days + [('state', '=', 'awaiting_device')], 'department_id', '__count', 'number'),
            ]
        if self._readable(PUNCH):
            moments = self._moments('punch_time', start, end, tz) + staff
            columns += [
                ('punches', _("Punches"), PUNCH, moments, 'department_id', '__count', 'number'),
                ('unknown', _("Unknown punches"), PUNCH, moments + [('state', '=', 'unmatched')],
                 'department_id', '__count', 'number'),
            ]
        if self._readable(ATTENDANCE) and self._overtime_pay_readable():
            columns.append(
                ('overtime', _("Approved overtime"), ATTENDANCE,
                 self._overtime_window(start, end, tz) + staff
                 + [('retail_overtime_state', '=', 'approved')],
                 'department_id', 'retail_overtime_amount:sum', 'money'))
        if self._readable(CHARGE):
            columns.append(
                ('charges', _("Salary deductions"), CHARGE,
                 self._dates('date', start, end) + staff
                 + [('charge_type', '=', 'deduction'), ('state', 'not in', CHARGE_NOT_COUNTED)],
                 'department_id', 'amount:sum', 'money'))

        segments = [(branch.name, branch.id, [('in', deps)]) for branch, deps in tree]
        if not filtered:
            segments.append((_("Other departments"), False, [('not in', all_branch_departments)]))

        scope = self._scope(filters)
        rows, totals = [], {}
        for key, _label, model, base, department_field, aggregate, _unit in columns:
            scoped = base + [(department_field, 'in', scope[0][2])] if scope else base
            totals[key] = {'value': self._aggregate(model, scoped, aggregate),
                           'domain': scoped}

        # One grouped read per column, shared out to the rows here: a query per cell grew with every
        # branch and every column, about ninety for one page. A viewer who may count a model's rows
        # but not group them by its department (a plain user on hr.employee) is answered cell by
        # cell, as before.
        by_department = {}
        for key, _label, model, base, department_field, aggregate, _unit in columns:
            try:
                by_department[key] = {
                    department.id or False: value or 0
                    for department, value in self.env[model]._read_group(
                        base, [department_field], [aggregate])}
            except AccessError:
                by_department[key] = None

        for name, branch_id, (condition,) in segments:
            cells = {}
            for key, _label, model, base, department_field, aggregate, _unit in columns:
                domain = base + [(department_field, condition[0], condition[1])]
                operator, departments = condition
                values = by_department[key]
                if values is None:
                    cells[key] = {'value': self._aggregate(model, domain, aggregate),
                                  'domain': domain}
                    continue
                value = sum(amount for department_id, amount in values.items()
                            if (department_id in departments) == (operator == 'in'))
                if aggregate != '__count':
                    value = float(value)
                cells[key] = {'value': value, 'domain': domain}
            if branch_id is False and not any(cell['value'] for cell in cells.values()):
                continue
            rows.append({'id': branch_id, 'name': name, 'cells': cells})

        return {
            'kind': 'table', 'key': 'branch_report', 'width': 12,
            'title': _("Branch report"),
            'subtitle': _("Every figure opens the records it was counted from."),
            # Only a column where more is worse marks its highest branch: the busiest branch
            # having the most punches is not news, the one with the most late minutes is.
            'columns': [{'key': key, 'label': label, 'model': model, 'unit': unit,
                         'highlight': key in HIGHLIGHTED_COLUMNS}
                        for key, label, model, _b, _f, _a, unit in columns],
            'rows': rows,
            'totals': totals,
        }

    @api.model
    def _aggregate(self, model, domain, aggregate):
        if aggregate == '__count':
            return self._count(model, domain)
        return self._sum(model, domain, aggregate.split(':')[0])

    # ================================================================== punches

    @api.model
    def _page_punches(self, filters, window):
        # Through the environment: a bare _ finds no language inside a comprehension.
        _ = self.env._
        cards, blocks = [], []
        if not self._readable(PUNCH):
            return cards, blocks

        start, end, prev_start, prev_end, tz = (
            window['start'], window['end'], window['prev_start'], window['prev_end'], window['tz'])
        scope = self._day_scope(filters)
        base = scope + self._moments('punch_time', start, end, tz)
        before = scope + self._moments('punch_time', prev_start, prev_end, tz)

        assigned = [('state', 'in', ('matched', 'processed'))]
        review = [('state', '=', 'review')]
        unknown = [('state', '=', 'unmatched')]
        error = [('state', '=', 'error')]
        cards += [
            self._card('total', _("Punches"), self._count(PUNCH, base), PUNCH, base,
                       self._count(PUNCH, before)),
            self._card('assigned', _("Assigned to an employee"),
                       self._count(PUNCH, base + assigned),
                       PUNCH, base + assigned, tone='positive'),
            self._card('review', _("Needs review"), self._count(PUNCH, base + review), PUNCH,
                       base + review, self._count(PUNCH, before + review), tone='warning'),
            self._card('unknown', _("Unknown employee"), self._count(PUNCH, base + unknown), PUNCH,
                       base + unknown, self._count(PUNCH, before + unknown), tone='alert',
                       hint=_("The terminal sent a code no employee is enrolled under.")),
            self._card('error', _("Errors"), self._count(PUNCH, base + error), PUNCH,
                       base + error, tone='alert'),
        ]

        days = self._day_labels(start, end)
        labels = [fields.Date.to_string(day) for day in days]
        state_labels = self._selection(PUNCH, 'state')
        series = []
        for key, name, condition in (('processed', _("Assigned to an employee"), assigned),
                                     ('review', state_labels['review'], review),
                                     ('unmatched', state_labels['unmatched'], unknown)):
            series.append(dict(self._daily(PUNCH, scope + condition, 'punch_time', days, window,
                                           datetime_field=True), name=name, key=key))
        blocks.append(self._chart('trend', _("Punches per day"), 'bar', PUNCH, labels, series,
                                  width=8, stacked=True))
        blocks.append(self._breakdown('states', _("Punches by status"), 'doughnut', PUNCH,
                                      self._by_selection(PUNCH, base, 'state_display'), width=4))

        hours = dict(self._group(PUNCH, base, ['punch_time:hour_number'], ['__count'],
                                 tz_name=window['tz_name']))
        blocks.append(self._chart(
            'hours', _("Punches by hour of day"), 'bar', PUNCH,
            ['%02d:00' % hour for hour in range(24)],
            [{'name': _("Punches"), 'data': [hours.get(hour, 0) for hour in range(24)]}],
            width=6, subtitle=window['tz_name']))

        # PostgreSQL numbers the week from Sunday, which is also where the week starts here.
        weekdays = [_("Sunday"), _("Monday"), _("Tuesday"), _("Wednesday"), _("Thursday"),
                    _("Friday"), _("Saturday")]
        by_weekday = dict(self._group(PUNCH, base, ['punch_time:day_of_week'], ['__count'],
                                      tz_name=window['tz_name']))
        blocks.append(self._chart(
            'weekdays', _("Punches by day of the week"), 'bar', PUNCH, weekdays,
            [{'name': _("Punches"), 'data': [by_weekday.get(day, 0) for day in range(7)]}],
            width=6))

        blocks.append(self._breakdown(
            'branches', _("Punches by branch"), 'hbar', PUNCH,
            sorted(self._by_many2one(PUNCH, base, 'department_id', empty_label=_("No branch")),
                   key=lambda item: item['value'], reverse=True), width=6))

        if self._readable(DEVICE):
            blocks.append(self._ranking(
                'devices', _("Terminals by punches"), PUNCH,
                [dict(item, name=item['label'])
                 for item in self._by_many2one(PUNCH, base, 'device_id')], width=6))
        return cards, blocks

    # ================================================================== attendance

    @api.model
    def _page_attendance(self, filters, window):
        # Through the environment: a bare _ finds no language inside a comprehension.
        _ = self.env._
        cards, blocks = [], []
        if not self._readable(DAY):
            return cards, blocks

        start, end, prev_start, prev_end = (
            window['start'], window['end'], window['prev_start'], window['prev_end'])
        day_scope = self._day_scope(filters)
        base = day_scope + self._dates('date', start, end)
        before = day_scope + self._dates('date', prev_start, prev_end)

        late = [('late_arrival', '=', True)]
        early = [('early_leave_minutes', '>', 0)]
        missing = [('missing_punch', '=', True)]
        absent = [('state', '=', 'absent')]
        review = [('state', '=', 'review')]
        awaiting = [('state', '=', 'awaiting_device')]
        # The final figure, a waived deduction off, as the close and the payslip take it.
        deducted = [('final_deduction_days', '>', 0)]
        warned = [('state', '=', 'warning')]
        Dashboard = self.env['retail.dashboard']
        short = Dashboard.MOTAMMEM_DAYS
        unexcused = Dashboard._unexcused_days(base + absent)

        cards += [
            self._card('days', _("Attendance days"), self._count(DAY, base), DAY, base,
                       self._count(DAY, before)),
            self._card('hours', _("Hours worked"), round(self._sum(DAY, base, 'worked_hours'), 1),
                       DAY, base, round(self._sum(DAY, before, 'worked_hours'), 1), unit='hours',
                       tone='positive'),
            self._card('late', _("Late days"), self._count(DAY, base + late), DAY, base + late,
                       self._count(DAY, before + late), tone='warning'),
            self._card('late_minutes', _("Late minutes"),
                       self._sum(DAY, base + late, 'late_minutes'), DAY, base + late,
                       self._sum(DAY, before + late, 'late_minutes'), unit='minutes',
                       tone='warning'),
            self._card('early', _("Early departures"), self._count(DAY, base + early), DAY,
                       base + early, self._count(DAY, before + early), tone='warning'),
            self._card('missing', _("Forgotten punches"), self._count(DAY, base + missing), DAY,
                       base + missing, self._count(DAY, before + missing), tone='warning'),
            self._card('absent', _("Absent days"), self._count(DAY, base + absent), DAY,
                       base + absent, self._count(DAY, before + absent), tone='alert'),
            self._card('absent_unexcused', _("Absent without permission"), len(unexcused), DAY,
                       [('id', 'in', unexcused.ids)],
                       len(Dashboard._unexcused_days(before + absent)), tone='alert',
                       hint=_("The rest of the absent days are plain absence, excused or waiting "
                              "for HR to decide.")),
            self._card('warnings', _("Warnings"), self._count(DAY, base + warned), DAY,
                       base + warned, self._count(DAY, before + warned), tone='warning'),
            self._card('deduction_days', _("Deduction days"),
                       round(self._sum(DAY, base + deducted, 'final_deduction_days'), 2), DAY,
                       base + deducted,
                       round(self._sum(DAY, before + deducted, 'final_deduction_days'), 2),
                       unit='days', tone='alert',
                       hint=_("Portions of a day's pay under the attendance policy.")),
            self._card('motammem', _("Time not worked"),
                       self._sum(DAY, base + short, 'motammem_minutes'), DAY, base + short,
                       self._sum(DAY, before + short, 'motammem_minutes'), unit='minutes',
                       tone='warning', hint=_("Deducted on the payslip by the minute, apart from "
                                              "the deduction days.")),
            self._card('review', _("Days needing review"), self._count(DAY, base + review), DAY,
                       base + review, tone='warning',
                       hint=_("Not judged yet, so not counted as late or absent.")),
            self._card('awaiting_device', _("Waiting for the terminal"),
                       self._count(DAY, base + awaiting), DAY, base + awaiting, tone='warning',
                       hint=_("Rostered days whose branch terminal has not delivered yet: nobody "
                              "is counted absent until it does.")),
        ]

        days = self._day_labels(start, end)
        labels = [fields.Date.to_string(day) for day in days]
        state_labels = self._selection(DAY, 'state')
        present = {key for key, _count in self._group(DAY, base, ['state'], ['__count'])}
        series = [dict(self._daily(DAY, day_scope + [('state', '=', key)], 'date', days, window),
                       name=label, key=key)
                  for key, label in state_labels.items() if key in present]
        blocks.append(self._chart('trend', _("Attendance days by result, day by day"), 'bar', DAY,
                                  labels, series, width=8, stacked=True))
        blocks.append(self._breakdown('states', _("Attendance days by result"), 'doughnut', DAY,
                                      self._by_selection(DAY, base, 'state'), width=4))

        blocks.append(self._breakdown(
            'late_by_department', _("Late minutes by department"), 'hbar', DAY,
            sorted(self._by_many2one(DAY, base + late, 'department_id', 'late_minutes:sum'),
                   key=lambda item: item['value'], reverse=True), unit='minutes', width=6))

        employees_late = self._group(DAY, base + late, ['employee_id'],
                                     ['late_minutes:sum', '__count'])
        blocks.append(self._ranking(
            'late_employees', _("Most late minutes"), DAY,
            [{'id': employee.id, 'name': employee.display_name, 'value': minutes or 0,
              'secondary': _("%(count)s late days", count=count),
              'domain': base + late + [('employee_id', '=', employee.id)]}
             for employee, minutes, count in employees_late],
            unit='minutes', width=6))

        employees_deducted = self._group(DAY, base + deducted, ['employee_id'],
                                         ['final_deduction_days:sum', '__count'])
        blocks.append(self._ranking(
            'deducted_employees', _("Most deduction days"), DAY,
            [{'id': employee.id, 'name': employee.display_name, 'value': round(total or 0, 2),
              'secondary': _("%(count)s days with a deduction", count=count),
              'domain': base + deducted + [('employee_id', '=', employee.id)]}
             for employee, total, count in employees_deducted],
            unit='days', width=6))

        if self._readable(CHARGE):
            charges = day_scope + self._dates('date', start, end) + [
                ('charge_type', '=', 'deduction'), ('state', 'not in', CHARGE_NOT_COUNTED)]
            blocks.append(self._breakdown(
                'charges_by_reason', _("Salary deductions by reason"), 'doughnut', CHARGE,
                self._by_selection(CHARGE, charges, 'reason_type', 'amount:sum'), unit='money',
                width=6, subtitle=_("Awaiting approval, approved or in a payslip")))
        return cards, blocks

    # ================================================================== overtime

    @api.model
    def _page_overtime(self, filters, window):
        # Through the environment: a bare _ finds no language inside a comprehension.
        _ = self.env._
        cards, blocks = [], []
        if not self._readable(ATTENDANCE):
            return cards, blocks

        start, end, prev_start, prev_end, tz = (
            window['start'], window['end'], window['prev_start'], window['prev_end'], window['tz'])
        # The branch the hours were worked in, which a transfer since does not move.
        scope = self._day_scope(filters, 'department_id')
        claims = scope + [('retail_overtime_state', 'in', OVERTIME_CLAIMS)]
        base = claims + self._overtime_window(start, end, tz)
        before = claims + self._overtime_window(prev_start, prev_end, tz)

        approved = [('retail_overtime_state', '=', 'approved')]
        pending = [('retail_overtime_state', 'in', OVERTIME_PENDING)]
        refused = [('retail_overtime_state', '=', 'refused')]
        rate_unknown = [('retail_overtime_state', '!=', 'refused'),
                        ('retail_overtime_rate_unknown', '=', True)]
        job_unset = [('retail_overtime_state', '!=', 'refused'),
                     ('retail_overtime_job_unset', '=', True)]
        amount, hours = 'retail_overtime_amount', 'retail_overtime_hours'
        if not self._overtime_pay_readable():
            return self._page_overtime_hours(scope, claims, base, before, window)

        cards += [
            self._card('approved_hours', _("Approved hours"),
                       round(self._sum(ATTENDANCE, base + approved, hours), 1), ATTENDANCE,
                       base + approved, round(self._sum(ATTENDANCE, before + approved, hours), 1),
                       unit='hours', tone='positive'),
            self._card('approved_amount', _("Approved overtime pay"),
                       self._sum(ATTENDANCE, base + approved, amount), ATTENDANCE, base + approved,
                       self._sum(ATTENDANCE, before + approved, amount), unit='money',
                       tone='positive'),
            self._card('pending', _("Awaiting approval"), self._count(ATTENDANCE, base + pending),
                       ATTENDANCE, base + pending, tone='warning'),
            self._card('pending_amount', _("Pay awaiting approval"),
                       self._sum(ATTENDANCE, base + pending, amount), ATTENDANCE, base + pending,
                       unit='money', tone='warning'),
            self._card('refused', _("Refused"), self._count(ATTENDANCE, base + refused),
                       ATTENDANCE, base + refused, tone='alert'),
            self._card('rate_unknown', _("Pay not calculable"),
                       self._count(ATTENDANCE, base + rate_unknown), ATTENDANCE,
                       base + rate_unknown, tone='alert',
                       hint=_("No basic salary on file, so these hours are priced at zero.")),
            self._card('job_unset', _("Provisional rate"),
                       self._count(ATTENDANCE, base + job_unset), ATTENDANCE, base + job_unset,
                       tone='warning',
                       hint=_("No job position, so the default overtime class was used.")),
        ]

        days = self._day_labels(start, end)
        labels = [fields.Date.to_string(day) for day in days]
        blocks.append(self._chart('trend', _("Overtime pay per day"), 'bar', ATTENDANCE, labels, [
            dict(self._daily_overtime(claims + approved, days, window, '%s:sum' % amount),
                 name=_("Approved"), key='approved'),
            dict(self._daily_overtime(claims + pending, days, window, '%s:sum' % amount),
                 name=_("Awaiting approval"), key='proposed'),
        ], unit='money', width=8, stacked=True))
        blocks.append(self._breakdown('states', _("Overtime by approval"), 'doughnut', ATTENDANCE,
                                      self._by_selection(ATTENDANCE, base,
                                                         'retail_overtime_state'), width=4))

        payable = base + [('retail_overtime_state', 'in', ('approved',) + OVERTIME_PENDING)]
        by_department = self._group(ATTENDANCE, payable, ['department_id'], ['%s:sum' % amount])
        departments = {}
        for department, total in by_department:
            entry = departments.setdefault(department.id, {
                'label': self._label(department) if department else _("Not set"), 'value': 0.0,
                'domain': payable + [('department_id', '=', department.id or False)]})
            entry['value'] += total or 0.0
        blocks.append(self._breakdown(
            'by_department', _("Overtime pay by department"), 'hbar', ATTENDANCE,
            sorted(departments.values(), key=lambda item: item['value'], reverse=True),
            unit='money', width=6, subtitle=_("Approved and awaiting approval")))

        by_employee = self._group(ATTENDANCE, payable, ['employee_id'], ['%s:sum' % amount,
                                                                        '%s:sum' % hours])
        blocks.append(self._ranking(
            'employees', _("Most overtime pay"), ATTENDANCE,
            [{'id': employee.id, 'name': employee.display_name, 'value': total or 0.0,
              'secondary': _("%(hours)s hours", hours=round(total_hours or 0.0, 1)),
              'domain': payable + [('employee_id', '=', employee.id)]}
             for employee, total, total_hours in by_employee],
            unit='money', width=6, subtitle=_("Approved and awaiting approval")))
        return cards, blocks

    @api.model
    def _page_overtime_hours(self, scope, claims, base, before, window):
        """The overtime page for a viewer who may not read its pay: the same requests in hours and
        counts, and no figure, series or ranking that is money or says why money is missing."""
        # Through the environment: a bare _ finds no language inside a comprehension.
        _ = self.env._
        approved = [('retail_overtime_state', '=', 'approved')]
        pending = [('retail_overtime_state', 'in', OVERTIME_PENDING)]
        refused = [('retail_overtime_state', '=', 'refused')]
        hours = 'retail_overtime_hours'
        cards = [
            self._card('approved_hours', _("Approved hours"),
                       round(self._sum(ATTENDANCE, base + approved, hours), 1), ATTENDANCE,
                       base + approved, round(self._sum(ATTENDANCE, before + approved, hours), 1),
                       unit='hours', tone='positive'),
            self._card('pending', _("Awaiting approval"), self._count(ATTENDANCE, base + pending),
                       ATTENDANCE, base + pending, tone='warning'),
            self._card('pending_hours', _("Hours awaiting approval"),
                       round(self._sum(ATTENDANCE, base + pending, hours), 1), ATTENDANCE,
                       base + pending, unit='hours', tone='warning'),
            self._card('refused', _("Refused"), self._count(ATTENDANCE, base + refused),
                       ATTENDANCE, base + refused, tone='alert'),
        ]
        days = self._day_labels(window['start'], window['end'])
        labels = [fields.Date.to_string(day) for day in days]
        blocks = [self._chart('trend', _("Overtime hours per day"), 'bar', ATTENDANCE, labels, [
            dict(self._daily_overtime(claims + approved, days, window, '%s:sum' % hours),
                 name=_("Approved"), key='approved'),
            dict(self._daily_overtime(claims + pending, days, window, '%s:sum' % hours),
                 name=_("Awaiting approval"), key='proposed'),
        ], unit='hours', width=8, stacked=True)]
        blocks.append(self._breakdown('states', _("Overtime by approval"), 'doughnut', ATTENDANCE,
                                      self._by_selection(ATTENDANCE, base,
                                                         'retail_overtime_state'), width=4))
        payable = base + [('retail_overtime_state', 'in', ('approved',) + OVERTIME_PENDING)]
        blocks.append(self._ranking(
            'employees', _("Most overtime hours"), ATTENDANCE,
            [{'id': employee.id, 'name': employee.display_name, 'value': round(total or 0.0, 1),
              'domain': payable + [('employee_id', '=', employee.id)]}
             for employee, total in self._group(ATTENDANCE, payable, ['employee_id'],
                                                ['%s:sum' % hours])],
            unit='hours', width=6, subtitle=_("Approved and awaiting approval")))
        return cards, blocks

    # ================================================================== shifts

    @api.model
    def _page_shifts(self, filters, window):
        # Through the environment: a bare _ finds no language inside a comprehension.
        _ = self.env._
        cards, blocks = [], []
        if not self._readable(ROSTER):
            return cards, blocks

        start, end = window['start'], window['end']
        scope = self._scope(filters)
        base = scope + self._dates('date', start, end)
        working = [('is_rest', '=', False)]
        rest = [('is_rest', '=', True)]

        employees = scope + [NOT_EXECUTIVE]
        # Counted among the same people as the headcount under it: rows of somebody who has since
        # left stay on the roster for the days before, and pushed coverage over the real share.
        rostered_ids = self.env[EMPLOYEE].search(employees + [('id', 'in', [
            employee.id for employee, in self._group(ROSTER, base, ['employee_id'], [])])]).ids
        headcount = self._count(EMPLOYEE, employees)
        unrostered = employees + [('id', 'not in', rostered_ids)]
        coverage = round(len(rostered_ids) * 100.0 / headcount, 1) if headcount else 0.0

        cards += [
            self._card('rostered', _("Employees on the roster"), len(rostered_ids), EMPLOYEE,
                       [('id', 'in', rostered_ids)], tone='positive'),
            self._card('coverage', _("Roster coverage"), coverage, EMPLOYEE,
                       [('id', 'in', rostered_ids)], unit='percent',
                       hint=_("Share of active employees with at least one rostered day.")),
            # Neutral, not a warning: a branch on a fixed shift has nobody on a roster by design,
            # and colouring that amber would flag every such branch as behind.
            self._card('unrostered', _("Employees with no roster"),
                       self._count(EMPLOYEE, unrostered), EMPLOYEE, unrostered,
                       hint=_("Branches on a fixed shift need no roster.")),
            self._card('working', _("Rostered shifts"), self._count(ROSTER, base + working),
                       ROSTER, base + working),
            self._card('rest', _("Rest days"), self._count(ROSTER, base + rest), ROSTER,
                       base + rest),
        ]
        if self._readable(DAY):
            not_rostered = self._day_scope(filters) + self._dates('date', start, end) + [
                ('shift_source', '=', 'unset'), ('actual_check_in', '!=', False)]
            cards.append(self._card(
                'worked_unrostered', _("Days worked without a roster"),
                self._count(DAY, not_rostered), DAY, not_rostered, tone='alert',
                hint=_("Nothing is judged on these days, so no lateness is counted.")))

        days = self._day_labels(start, end)
        labels = [fields.Date.to_string(day) for day in days]
        blocks.append(self._chart('trend', _("Shifts and rest days per day"), 'bar', ROSTER,
                                  labels, [
            dict(self._daily(ROSTER, scope + working, 'date', days, window), name=_("Shifts")),
            dict(self._daily(ROSTER, scope + rest, 'date', days, window), name=_("Rest days")),
        ], width=8, stacked=True))

        if self._readable(SHIFT_TYPE):
            blocks.append(self._breakdown(
                'types', _("Shifts by type"), 'doughnut', ROSTER,
                self._by_many2one(ROSTER, base + working, 'shift_type_id'), width=4))

        blocks.append(self._breakdown(
            'by_department', _("Rostered shifts by department"), 'hbar', ROSTER,
            sorted(self._by_many2one(ROSTER, base + working, 'department_id'),
                   key=lambda item: item['value'], reverse=True), width=12))

        if self._readable(DAY):
            # Where each attendance day took its expected shift from -- the roster, the branch's
            # fixed shift, or nowhere -- which is the question coverage alone cannot answer.
            blocks.append(self._breakdown(
                'shift_sources', _("Attendance days by shift source"), 'doughnut', DAY,
                self._by_selection(DAY, self._day_scope(filters) + self._dates('date', start, end),
                                   'shift_source'),
                width=6))
            by_employee = self._group(DAY, not_rostered, ['employee_id'], ['__count'])
            blocks.append(self._ranking(
                'unrostered_employees', _("Most days worked without a roster"), DAY,
                [{'id': employee.id, 'name': employee.display_name, 'value': count,
                  'domain': not_rostered + [('employee_id', '=', employee.id)]}
                 for employee, count in by_employee], width=6))
        return cards, blocks

    # ================================================================== turnover

    @api.model
    def _page_people(self, filters, window):
        """Who left and why: turnover is high.

        The ranking of the most regular branches and people that sat here moved to the commitment
        page, whose rules count an official errand as kept and leave out a
        day still in review: two rankings of the same thing by two rules would name two winners.
        """
        # Through the environment: a bare _ finds no language inside a comprehension.
        _ = self.env._
        cards, blocks = [], []
        if not self._reads_departures():
            return cards, blocks
        start, end = window['start'], window['end']
        # The board's own turnover rules (retail.dashboard), so "turnover last month" is one
        # figure on both screens: a leaver by the last working day whether archived yet or not,
        # out of the average headcount over the period, and early under three months.
        Dashboard = self.env['retail.dashboard']
        people = Dashboard._turnover_people(self._scope(filters))
        departures = Dashboard._turnover_leavers(people, start, end)
        early = Dashboard._turnover_early(departures)

        def rows(group):
            return [('id', 'in', [person['id'] for person in group]),
                    ('active', 'in', (True, False))]

        left = rows(departures)
        cards += [
            self._card('departures', _("Left"), len(departures), EMPLOYEE, left, tone='warning'),
            self._card('turnover', _("Turnover"),
                       Dashboard._turnover_rate(people, departures, start, end),
                       EMPLOYEE, left, unit='percent', tone='warning',
                       hint=_("Those who left, out of the average number employed in the "
                              "period.")),
            self._card('left_early', _("Left within 3 months"), len(early), EMPLOYEE,
                       rows(early), tone='warning'),
        ]
        # From the departures themselves: the file of somebody who came back names neither the
        # reason nor the day any more.
        no_reason, reasons = _("No reason recorded"), {}
        for person in departures:
            reason = person['departure_reason_id']
            reasons.setdefault(reason[1] if reason else no_reason, []).append(person)
        blocks.append(self._breakdown(
            'by_reason', _("Why they left"), 'doughnut', EMPLOYEE,
            [{'label': label, 'value': len(group), 'domain': rows(group)}
             for label, group in reasons.items()], width=6))
        by_branch = []
        for branch, department_ids in self._branch_tree(filters):
            inside = set(department_ids)
            group = [person for person in departures
                     if person['department_id'] and person['department_id'][0] in inside]
            by_branch.append({'label': branch.name, 'value': len(group), 'domain': rows(group)})
        blocks.append(self._breakdown('left_by_branch', _("Who left, by branch"), 'hbar',
                                      EMPLOYEE, by_branch, width=6))
        return cards, blocks

    # ================================================================== recruitment

    @api.model
    def _page_recruitment(self, filters, window):
        """Applications and the places still to fill, counted by the board's
        own rules (retail.dashboard._recruitment_domains), so the two screens agree. Read with
        the viewer's own rights: HR, the General Manager and senior management."""
        # Through the environment: a bare _ finds no language inside a comprehension.
        _ = self.env._
        if not (self._readable(APPLICANT) and self._readable(JOB)):
            return [], []
        start, end = window['start'], window['end']
        # Refused applications are archived by Odoo, and still counted.
        scope = self._scope(filters) + [('active', 'in', (True, False))]
        Dashboard = self.env['retail.dashboard']
        now = Dashboard._recruitment_domains(start, end, scope)
        before = Dashboard._recruitment_domains(window['prev_start'], window['prev_end'], scope)
        received = now['cv_received']

        cards = [
            self._card('received', _("CVs received"), self._count(APPLICANT, received),
                       APPLICANT, received, self._count(APPLICANT, before['cv_received'])),
            self._card('in_progress', _("In progress"),
                       self._count(APPLICANT, now['applicants_pending']), APPLICANT,
                       now['applicants_pending'], tone='warning'),
            self._card('hired', _("Hired"), self._count(APPLICANT, now['applicants_accepted']),
                       APPLICANT, now['applicants_accepted'],
                       self._count(APPLICANT, before['applicants_accepted']), tone='positive'),
            self._card('refused', _("Refused"),
                       self._count(APPLICANT, now['applicants_refused']), APPLICANT,
                       now['applicants_refused'],
                       self._count(APPLICANT, before['applicants_refused'])),
        ]
        places = self._scope(filters) + [('no_of_recruitment', '>', 0)]
        cards.append(self._card('places', _("Places to fill"),
                                int(self._sum(JOB, places, 'no_of_recruitment')), JOB, places,
                                hint=_("New hires the job positions are still recruiting for.")))

        days = self._day_labels(start, end)
        blocks = [self._chart(
            'trend', _("CVs received per day"), 'bar', APPLICANT,
            [fields.Date.to_string(day) for day in days],
            [dict(self._daily(APPLICANT, scope, 'create_date', days, window,
                              datetime_field=True), name=_("CVs received"))], width=8)]
        blocks.append(self._breakdown(
            'by_stage', _("In progress, by stage"), 'doughnut', APPLICANT,
            self._by_many2one(APPLICANT, now['applicants_pending'], 'stage_id'), width=4))
        by_branch = []
        for branch, department_ids in self._branch_tree(filters):
            domain = received + [('department_id', 'in', department_ids)]
            by_branch.append({'label': branch.name, 'value': self._count(APPLICANT, domain),
                              'domain': domain})
        blocks.append(self._breakdown('by_branch', _("CVs received, by branch"), 'hbar',
                                      APPLICANT, by_branch, width=6))
        blocks.append(self._ranking(
            'by_job', _("CVs received, by job"), APPLICANT,
            [dict(item, name=item['label'])
             for item in self._by_many2one(APPLICANT, received, 'job_id')], width=6))
        blocks.append(self._breakdown(
            'by_source', _("Where the CVs came from"), 'doughnut', APPLICANT,
            self._by_many2one(APPLICANT, received, 'source_id',
                              empty_label=_("Not recorded")), width=6))
        blocks.append(self._ranking(
            'places_by_job', _("Places to fill, by job"), JOB,
            [{'id': job.id, 'name': job.display_name, 'value': job.no_of_recruitment,
              'domain': [('id', '=', job.id)]}
             for job in self.env[JOB].search(places)], unit='employees', width=6))
        return cards, blocks

    # ================================================================== leave

    @api.model
    def _page_leave(self, filters, window):
        """Requests, not a balance: Time Off was activated with no allocation built
        yet, so nothing on this page counts a day taken against an entitlement -- only how many
        requests exist, in which state, for whom and on which day.
        """
        # Through the environment: a bare _ finds no language inside a comprehension.
        _ = self.env._
        cards, blocks = [], []
        if not self._readable(LEAVE):
            return cards, blocks

        start, end = window['start'], window['end']
        today = fields.Date.to_string(self.env['retail.dashboard']._retail_today())
        scope = self._scope(filters)
        # request_date_from/to are the requested calendar days in the employee's own day; date_from
        # and date_to are the working-hour range those expand into, and would need the same
        # timezone care the punch pages already take for no reason a leave page needs to.
        requested = scope + self._dates('request_date_from', start, end)

        pending = requested + [('state', 'in', ('confirm', 'validate1'))]
        approved = requested + [('state', '=', 'validate')]
        refused = requested + [('state', '=', 'refuse')]
        on_leave_today = scope + [('state', '=', 'validate'),
                                  ('request_date_from', '<=', today),
                                  ('request_date_to', '>=', today)]

        cards += [
            self._card('requested', _("Requests"), self._count(LEAVE, requested), LEAVE, requested),
            self._card('pending', _("Awaiting approval"), self._count(LEAVE, pending), LEAVE,
                       pending, tone='warning'),
            self._card('approved', _("Approved"), self._count(LEAVE, approved), LEAVE, approved,
                       tone='positive'),
            self._card('refused', _("Refused"), self._count(LEAVE, refused), LEAVE, refused),
            self._card('on_leave_today', _("On leave today"),
                       self._count(LEAVE, on_leave_today), LEAVE, on_leave_today),
        ]

        days = self._day_labels(start, end)
        labels = [fields.Date.to_string(day) for day in days]
        blocks.append(self._chart(
            'trend', _("Requests per day"), 'bar', LEAVE, labels,
            [dict(self._daily(LEAVE, scope + [('state', '=', 'validate')], 'request_date_from',
                              days, window), name=_("Approved"))], width=8))

        blocks.append(self._breakdown(
            'by_type', _("Requests by type"), 'doughnut', LEAVE,
            self._by_many2one(LEAVE, requested, 'holiday_status_id'), width=4))

        blocks.append(self._breakdown(
            'by_department', _("Requests by department"), 'hbar', LEAVE,
            sorted(self._by_many2one(LEAVE, requested, 'department_id'),
                   key=lambda item: item['value'], reverse=True), width=6))

        blocks.append(self._breakdown(
            'by_state', _("Requests by status"), 'doughnut', LEAVE,
            self._by_selection(LEAVE, requested, 'state'), width=6))
        return cards, blocks
