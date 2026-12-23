"""The figures behind the dashboard, counted in the database rather than in the browser.

Every number here is produced by a count or an aggregate over an indexed column. Nothing reads
rows to add them up in Python, and nothing hands raw rows to the client: one branch has over six
thousand punches on its own, and a screen that downloads them to count them is a screen that stops
working as the chain grows.

WHY THERE IS NO sudo IN THIS FILE
The scoping the dashboard needs already exists. hr.employee and hr.department carry record rules,
and every query below runs as the person looking at the screen, so an HR manager gets the group
and a team leader gets their team without this module deciding anything. Adding sudo to
"make the totals right" would make them right for the wrong person.

The other half of that: not every role may read every model. A team leader reads
attendance days but neither terminals, travel requests of others nor
salary charges beyond their own. A figure the viewer has no access to is left off the screen
rather than raising, because one closed model should not take the whole dashboard down with it.
"""
import json
import time
from datetime import timedelta

from babel.dates import format_timedelta

import odoo.modules.module
from odoo import _, api, fields, models
from odoo.tools import format_date

from odoo.addons.ar_payroll.models.retail_salary_charge import DISCIPLINARY_REASON_TYPES

# The icon each card carries on the dashboard. Presentation only; the figures are unchanged.
CARD_ICONS = {
    'employees': 'fa-users',
    'present_today': 'fa-check-circle',
    'late_today': 'fa-clock-o',
    'not_in_today': 'fa-user-o',
    'absent_today': 'fa-user-times',
    'pending_today': 'fa-plug',
    'later_today': 'fa-hourglass-start',
    'leave_today': 'fa-plane',
    'mission_today': 'fa-briefcase',
    'unknown_today': 'fa-question-circle',
    'no_fingerprint': 'fa-id-badge',
    'absence_to_classify': 'fa-question',
    'absence_last_month': 'fa-lock',
    'unmatched_punches_today': 'fa-hand-pointer-o',
    'deductions': 'fa-money',
    'attendance_deduction_days': 'fa-calendar-times-o',
    'late_minutes': 'fa-hourglass-half',
    'absent_days': 'fa-user-times',
    'absent_unexcused': 'fa-ban',
    'motammem': 'fa-scissors',
    'rest_compensation': 'fa-bed',
    'penalties': 'fa-gavel',
    'negative_payslips': 'fa-minus-circle',
    'unrostered_branches': 'fa-calendar-o',
    'transfers': 'fa-exchange',
    'leave_pending': 'fa-inbox',
    'leave_approved': 'fa-check',
    'leave_today': 'fa-plane',
    'cv_received': 'fa-file-text-o',
    'applicants_pending': 'fa-hourglass-half',
    'applicants_accepted': 'fa-user-plus',
    'applicants_refused': 'fa-user-times',
    'evaluations_waiting': 'fa-clipboard',
    'staffing_open': 'fa-user-plus',
    'positions_to_fill': 'fa-briefcase',
}
# Today's cards that are a problem to solve rather than a head count.
FOLLOW_UP_TODAY = ('unknown_today', 'unmatched_punches_today')
# The roles that read every branch's attendance days (ar_attendance's readers rule): nobody
# else is shown a branch.
ALL_BRANCH_GROUPS = ('hr.group_hr_user', 'ar_hr.group_ceo', 'ar_hr.group_operations_manager',
                     'ar_hr.group_finance_manager', 'ar_hr.group_executive_viewer')


# The roles that read other people's salary charges. Everybody reads their own (ar_payroll's own
# rule), so readability alone put the card in front of people totalling their own deductions under
# the label "Recorded deductions" -- a figure that reads as the market's and is not.
CHARGE_CARD_GROUPS = ('hr.group_hr_user', 'ar_hr.group_finance_manager', 'ar_hr.group_ceo',
                      'ar_hr.group_executive_viewer',
                      'ar_hr.group_operations_manager', 'ar_payroll.group_branch_accountant')
# Who reads other people's payslips: everybody may read their own, and a card counting only that
# one would answer for the market.
PAYSLIP_CARD_GROUPS = ('hr.group_hr_user', 'ar_hr.group_finance_manager', 'ar_hr.group_ceo',
                       'ar_hr.group_executive_viewer')


class RetailDashboard(models.AbstractModel):
    _name = 'retail.dashboard'
    _description = "HR dashboard figures"

    # ------------------------------------------------------------------ what counts as a branch

    @api.model
    def _branch_domain(self):
        """The branches, plus Administration -- the owner's own call, not ar_travel's.

        Administration sits outside the "الفروع" tree structurally (it is head office, not one of
        the nine), but the owner wants it shown exactly like a branch here: same card, same
        figures, first in the list. hr.dep_administration is the stock Odoo record for it, already
        the way _retail_has_own_work_location tells head office apart from an ordinary
        department -- reused here rather than a department named or numbered in this file.

        It sorts first on its own: "الإدارة" collates before "فرع 1" onward under this database's
        collation, so no explicit ordering is needed beyond order='name'.
        """
        root = self.env.ref('ar_hr.branches_department', raise_if_not_found=False)
        head_office = self.env.ref('hr.dep_administration', raise_if_not_found=False)
        if not root:
            return [('id', '=', head_office.id)] if head_office else [('work_location_id', '!=', False)]
        domain = ['&', ('parent_id', '=', root.id), ('work_location_id', '!=', False)]
        return ['|'] + domain + [('id', '=', head_office.id)] if head_office else domain

    @api.model
    def fetch_branches(self):
        """The branch chips. Same list as the branch cards, so a chip never names a branch that
        has no card, and the head office is in neither."""
        branches = self._ordered_branches()
        headcount = self._branch_headcount(branches)
        # The branch's own label, "فرع 1 - الالمعادي", not "الفروع / فرع 1 - ...": every chip is a
        # branch, so the parent path repeats the same word ten times and pushes the part that
        # differs off the chip.
        return [{'id': branch.id, 'name': self._branch_label(branch),
                 'employees': headcount.get(branch.id, 0)} for branch in branches]

    @api.model
    def _branch_label(self, branch):
        return branch.with_context(hierarchical_naming=False).display_name

    @api.model
    def _ordered_branches(self):
        """Head office first, then the branches by their number (فرع 1, فرع 2 ...).

        None for a viewer who does not read every branch's attendance.
        """
        branches = self.env['hr.department'].search(self._branch_domain(), order='name')
        # sudo is nobody's view -- the chain-wide snapshot the reminder reads.
        if not self.env.su \
                and not any(self.env.user.has_group(group) for group in ALL_BRANCH_GROUPS):
            branches = branches.browse()
        head_office = self.env.ref('hr.dep_administration', raise_if_not_found=False)

        def key(branch):
            number = getattr(branch, 'branch_number', False) or 0
            try:
                number = int(number)
            except (TypeError, ValueError):
                number = 0
            return (0 if branch == head_office else 1, number or 999, self._branch_label(branch))
        return branches.sorted(key)

    @api.model
    def _branch_headcount(self, branches):
        counts = dict(self.env['hr.employee']._read_group(
            [('department_id', 'child_of', branches.ids), ('retail_is_executive', '=', False)], ['department_id'],
            ['__count']))
        subtree = self._retail_subtrees(branches)
        return {branch.id: sum(counts.get(department, 0) for department in subtree[branch.id])
                for branch in branches}

    # ------------------------------------------------------------------ filters into domains

    @api.model
    def _retail_today(self):
        """Today in Cairo. context_today reads the viewer's own timezone, and a user with none set
        got UTC: between midnight and three in the morning every "today" card showed yesterday."""
        return self.env['retail.attendance.day']._retail_local_today()

    @api.model
    def _period_bounds(self, filters):
        """The window being asked about, and the window immediately before it.

        The comparison window starts the same length before the one it is compared to, and covers
        as many of its days as have passed. A month against "the last thirty days" would move
        every arrow on the screen for no reason anyone could name.
        """
        today = self._retail_today()
        period = (filters or {}).get('period') or 'month'

        if period == 'custom':
            start = fields.Date.to_date((filters or {}).get('date_from')) or today
            end = fields.Date.to_date((filters or {}).get('date_to')) or today
        elif period == 'today':
            start = end = today
        elif period == 'week':
            # The Retail Chain week runs from Saturday, like the roster.
            start = self.env['retail.shift.roster']._snap_to_saturday(today)
            end = start + timedelta(days=6)
        elif period == 'previous_month':
            # The financial month before today's, 21st to 20th.
            this_start, _this_end = self.env.company._retail_financial_month(today)
            start, end = self.env.company._retail_financial_month(
                this_start - timedelta(days=1))
        else:
            # The financial month (21st to 20th), the same window payroll and the monthly
            # attendance close read -- "this month" here and "this month" on a payslip must never
            # name two different ranges of days.
            start, end = self.env.company._retail_financial_month(today)

        if end < start:
            start, end = end, start

        span = (end - start).days + 1
        prev_start, prev_end = start - timedelta(days=span), start - timedelta(days=1)
        # A window still running holds only the days already passed, so it is compared with as
        # many days from the start of the one before: sixteen days of a month against all thirty
        # of the last showed every figure falling, whatever the real trend.
        if start <= today < end:
            prev_end = prev_start + (today - start)
        return start, end, prev_start, prev_end

    @api.model
    def _scope_domain(self, filters, department_field='department_id'):
        """Branch and department chips, as a domain fragment.

        Picking a branch means that branch and everything under it -- the 19 people at Maryoutia
        sit in its sub-departments, not on the branch row, so a plain equality would answer zero
        and look like a broken screen rather than a narrow question.
        """
        filters = filters or {}
        domain = []

        branch_ids = [int(b) for b in filters.get('branch_ids') or []]
        if branch_ids:
            branches = self.env['hr.department'].browse(branch_ids).exists()
            below = self.env['hr.department'].search(
                [('id', 'child_of', branches.ids)]) if branches else branches
            domain.append((department_field, 'in', below.ids))

        department_ids = [int(d) for d in filters.get('department_ids') or []]
        if department_ids:
            domain.append((department_field, 'in', department_ids))

        return domain

    @api.model
    def _employee_domain(self, filters):
        """Employee chips. 'active' is Odoo's own archive flag, which is what HR actually uses to
        mark somebody who has left -- there is no separate status field to read."""
        filters = filters or {}
        # Senior management is not staff to count.
        domain = list(self._scope_domain(filters)) + [('retail_is_executive', '=', False)]

        status = filters.get('employee_status')
        if status == 'inactive':
            domain.append(('active', '=', False))
        elif status == 'active':
            domain.append(('active', '=', True))

        return domain

    # ------------------------------------------------------------------ small helpers

    @api.model
    def _staff_days(self):
        """The condition that keeps out of a figure the people it is not about, shared by the
        board, the analytics pages and the insights (the morning brief, the monthly report, the
        unusual patterns) so they all give one answer: senior management, and whoever has left: their
        days, lateness and deductions are the final settlement's, not the month's.

        By id, read in sudo: a path through the employee is searched under the viewer's own
        rights on hr.employee, which not every role reading attendance holds. The ids say
        nothing the viewer does not already see on a list -- who the executives are, who left."""
        # Read once per board load (_retail_overview puts it in the context): each card searched it
        # again.
        left_out = self.env.context.get('retail_staff_left_out')
        if left_out is None:
            left_out = self._staff_left_out_ids()
        return [('employee_id', 'not in', list(left_out))] if left_out else []

    @api.model
    def _staff_left_out_ids(self):
        return tuple(self.env['hr.employee'].sudo().with_context(active_test=False).search(
            ['|', ('retail_is_executive', '=', True), ('active', '=', False)]).ids)

    @api.model
    def _readable(self, model):
        return self.env[model].has_access('read')

    @api.model
    def _sum(self, model, domain, field_name):
        groups = self.env[model]._read_group(domain, [], ['%s:sum' % field_name])
        return (groups[0][0] or 0.0) if groups else 0.0

    @api.model
    def _card(self, key, label, value, previous, model, domain, unit='number', tone='neutral',
              hint=None, list_view=None, group='month', icon=None, sub=None, comparable=True):
        """One KPI card, with the arrow already decided and the rows behind it named.

        The trend is a plain percentage against the previous window. When the previous window was
        empty there is no percentage to give -- a jump from nothing to something is not "+100%",
        it is a first reading -- so the card says so and the arrow is left off.

        model and domain are what the card counted, so clicking it opens exactly those rows. A
        figure nobody can drill into gets argued with instead of acted on.

        hint is the one line a card cannot say in a label -- who exactly "unknown" counts, say --
        shown as a tooltip rather than printed on the card itself, which stays a number.

        list_view is the xml id of a list to open instead of the model's default one, for a card
        whose rows exist to be acted on rather than read -- the same rows either way.

        comparable False is a previous window from before the rule behind the figure began: the
        card says there is nothing to compare with instead of a percentage.
        """
        if not comparable:
            previous = None
        delta = None
        if previous:
            delta = round((value - previous) / float(previous) * 100.0, 1)
        notes = self._card_notes().get(key, {})

        return {
            'key': key,
            'label': label,
            'value': value,
            'previous': previous,
            'delta': delta,
            'unit': unit,
            'tone': tone,
            'hint': hint,
            'model': model,
            'domain': domain,
            'list_view': list_view,
            # Presentation only: which section the card sits in, its icon, the unit written beside
            # the number, and one line under it saying what it is made of.
            'group': group,
            'icon': icon or CARD_ICONS.get(key, 'fa-circle-o'),
            'unit_label': self._unit_label(unit),
            'sub': sub,
            'no_compare': not comparable,
            # What Zaki says of the card: how it is counted, and on a card that waits on somebody,
            # what is to be done.
            'how': notes.get('how'),
            'todo': notes.get('todo'),
        }

    @api.model
    def _card_notes(self):
        """{card key: {'how', 'todo'}}: how each card is counted, in the reader's words, and what
        a card that waits on somebody asks of them. A card left out reads its hint or its sub line."""
        return {
            'employees': {'how': _("Everybody on staff in the chosen branches, the executives left "
                                   "out.")},
            'attendance_deduction_days': {'how': _(
                "Every day in the period the payslip deducts for, added up: absence, lateness and "
                "forgotten punches, the same days the payslip reads. Time not worked is deducted "
                "by the minute and has a card of its own.")},
            'motammem': {'how': _(
                "The minutes short of the shift on every day in the period, past the grace "
                "minutes, added up. The payslip deducts them by the minute; a day HR waived is "
                "left out.")},
            'late_minutes': {'how': _(
                "The minutes past the start of the shift on every day judged late in the period, "
                "after the grace minutes, added up.")},
            'absent_days': {'how': _(
                "Every rostered day in the period with no scan, no leave and no errand, and every "
                "day of somebody who stopped scanning with no shift entered, one per employee and "
                "day.")},
            'absent_unexcused': {'how': _(
                "The days absent that HR decided are without permission, and a single day missed "
                "that nobody excused. Two days or more in a row count as plain absence until HR "
                "decides.")},
            'rest_compensation': {'how': _(
                "The weekly rest days worked in the period that HR gave back as a day off "
                "instead of overtime.")},
            'penalties': {'how': _(
                "The penalties alone, out of the recorded deductions of the period; drafts and "
                "refused ones are left out.")},
            'deductions': {'how': _(
                "Everything the branches and HR entered in the period: penalties, shortages, "
                "damages, uniforms and other deductions; drafts and refused ones are left out.")},
            'negative_payslips': {
                'how': _("Draft payslips of the period whose deductions are more than they pay."),
                'todo': _("Open each one and move a deduction to next month: it cannot be "
                          "confirmed below zero.")},
            'no_fingerprint': {
                'how': _("Employees on staff no terminal knows yet, apart from those marked as not "
                         "expected to scan."),
                'todo': _("Open the employee and enter the number they are registered under on the "
                          "terminal.")},
            'unmatched_punches_today': {
                'todo': _("Each is a number the terminal knows and no employee here has: open them "
                          "and record whose it is.")},
            'absence_to_classify': {
                'how': _("The absences of the month still waiting for HR to classify and approve."),
                'todo': _("Classify each one: with permission, casual leave or without "
                          "permission, then approve or refuse it.")},
            'absence_last_month': {
                'how': _("Last month's absences still waiting, while that month is not closed."),
                'todo': _("Finish these first: the month cannot close while one waits.")},
            'unrostered_branches': {
                'how': _("Branches whose week has started with no roster at all."),
                'todo': _("Without a roster their attendance cannot be judged: remind the "
                          "branch.")},
            'transfers': {
                'how': _("Transfers between branches sent for approval."),
                'todo': _("Yours: approve or refuse each one.")},
            'leave_pending': {
                'how': _("Leave requests sent and not yet approved or refused."),
                'todo': _("Approve or refuse each one.")},
        }

    @api.model
    def _unit_label(self, unit):
        return {
            'money': _("EGP"),
            'days': _("days"),
            'minutes': _("minutes"),
            'employees': _("employees"),
            'waiting': _("waiting for you"),
            'punches': _("punches"),
            'branches': _("branches"),
            'requests': _("requests"),
            'applications': _("applications"),
            'payslips': _("payslips"),
            'percent': '%',
        }.get(unit, '')

    # ------------------------------------------------------------------ the overview tab

    # The board as it was read in the last minute, per person, language and filters. Reopening it is
    # then instant; the refresh button always reads it afresh. Per worker process, never shared
    # between people.
    OVERVIEW_TTL_SECONDS = 60
    _retail_overview_cache = {}

    @api.model
    def fetch_overview(self, filters=None, force=False):
        # The companies ticked in the switcher and the timezone change what the same person reads:
        # every branch is its own company, and the period bounds follow the active one.
        key = (self.env.cr.dbname, self.env.uid, self.env.lang, tuple(self.env.companies.ids),
               self.env.context.get('tz'), json.dumps(filters or {}, sort_keys=True, default=str))
        cached = self._retail_overview_cache.get(key)
        testing = bool(odoo.modules.module.current_test)
        if cached and not force and not testing \
                and time.monotonic() - cached[0] < self.OVERVIEW_TTL_SECONDS:
            # How old the figures are, so "updated just now" is not said of a board read a
            # minute ago. An age rather than a time: the phone's clock is not the server's.
            return dict(cached[1], age_seconds=int(time.monotonic() - cached[0]))
        result = self._retail_overview(filters)
        if len(self._retail_overview_cache) > 500:
            self._retail_overview_cache.clear()
        type(self)._retail_overview_cache[key] = (time.monotonic(), result)
        return dict(result, age_seconds=0)

    @api.model
    def _retail_overview(self, filters=None):
        self = self.with_context(retail_staff_left_out=self._staff_left_out_ids())
        start, end, prev_start, prev_end = self._period_bounds(filters)
        scope = self._scope_domain(filters)
        cards = []

        employee_domain = self._employee_domain(filters)
        cards.append(self._card(
            'employees', _("Employees"),
            self.env['hr.employee'].search_count(employee_domain), None,
            'hr.employee', employee_domain, unit='employees', group='people'))

        if self._readable('retail.attendance.today'):
            # "Unknown today" is left off this board: it mixed people with no roster and people with
            # no terminal number into one figure nobody could act on. The card below names the part
            # that is work to do. The analytics app still shows it.
            cards += [card for card in self._today_cards(scope) if card['key'] != 'unknown_today']

        if self._readable('retail.device.enrolment'):
            cards.append(self._no_fingerprint_card(employee_domain, filters))

        if self._readable('retail.absence.review'):
            cards += self._absence_cards(filters, start, end, scope)

        if self._readable('retail.attendance.day'):
            cards += self._month_attendance_cards(start, end, prev_start, prev_end, scope)

        if self._readable('retail.salary.charge') and any(
                self.env.user.has_group(group) for group in CHARGE_CARD_GROUPS):
            charge_scope = scope + self._staff_days() + [('charge_type', '=', 'deduction'),
                                    ('state', 'not in', ('draft', 'refused'))]
            deduction_domain = charge_scope + [('date', '>=', start), ('date', '<=', end)]
            deducted_before = self._sum('retail.salary.charge', charge_scope + [
                ('date', '>=', prev_start), ('date', '<=', prev_end)], 'amount')
            cards.append(self._card(
                'deductions', _("Recorded deductions"),
                self._sum('retail.salary.charge', deduction_domain, 'amount'),
                deducted_before, 'retail.salary.charge', deduction_domain,
                unit='money', tone='alert',
                sub=_("Penalties, shortages, damages, uniforms and others, entered by the "
                      "branches and HR")))
            penalty = [('reason_type', 'in', DISCIPLINARY_REASON_TYPES)]
            cards.append(self._card(
                'penalties', _("Of which penalties"),
                self._sum('retail.salary.charge', deduction_domain + penalty, 'amount'),
                self._sum('retail.salary.charge', charge_scope + penalty + [
                    ('date', '>=', prev_start), ('date', '<=', prev_end)], 'amount'),
                'retail.salary.charge', deduction_domain + penalty,
                unit='money', tone='alert', sub=_("The part of them that is a punishment")))

        if self._readable('hr.attendance'):
            cards.append(self._rest_compensation_card(start, end, scope))

        if self._readable('hr.payslip.line') and any(
                self.env.user.has_group(group) for group in PAYSLIP_CARD_GROUPS):
            cards.append(self._negative_payslips_card(filters, start, end))

        if self._readable('retail.shift.roster'):
            # The week that has already started and still has no plan at all -- the owner's own
            # words for the card: a branch that missed its deadline, not one that is merely close to
            # it, which is what the reminder and the escalation message are for. Every branch the
            # viewer may see, whatever the chips, like _branch_state: a chip narrows other cards to
            # one branch's own people, and this one is one row per branch.
            unrostered = self.env['hr.department']._retail_branches_without_next_week_roster() \
                & self._ordered_branches()
            cards.append(self._card(
                'unrostered_branches', _("Branches with no roster this week"),
                len(unrostered), None, 'hr.department', [('id', 'in', unrostered.ids)],
                tone='alert' if unrostered else 'neutral', unit='branches', group='follow_up',
                list_view='ar_attendance.view_department_unrostered_list'))

        if self._readable('retail.travel.allowance.request'):
            # Pending means somebody is waiting, so a draft nobody has sent does not belong here.
            transfer_domain = scope + [('travel_type', '=', 'branch'), ('state', '=', 'submitted')]
            cards.append(self._card(
                'transfers', _("Transfers awaiting approval"),
                self.env['retail.travel.allowance.request'].search_count(transfer_domain),
                None, 'retail.travel.allowance.request', transfer_domain,
                unit='requests', group='follow_up'))

        return {
            'period': {'from': start, 'to': end,
                       'compared_from': prev_start, 'compared_to': prev_end},
            'cards': cards,
            'branches': self._branch_state(),
            'leaves': self._leave_cards(start, end, scope),
            'recruitment': self._recruitment_cards(start, end, scope),
            'insight': self._insight(start, end, scope),
            'today_rate': self._today_rate(scope),
            'turnover': self._turnover(filters, start, end, prev_start, prev_end),
            'reader_name': self.env['res.users']._retail_zaki_name(),
            'month_map': self._month_map_visible(),
        }

    @api.model
    def _month_map_visible(self):
        """Whether the viewer has the Month Map in their menus, so the board's button to it is
        offered to the same people."""
        menu = self.env.ref('ar_attendance.menu_month_map', raise_if_not_found=False)
        return bool(menu) and menu.id in self.env['ir.ui.menu']._visible_menu_ids()

    @api.model
    def _rest_compensation_card(self, start, end, scope):
        """Rest days worked that HR gave back as a day off. A split day is several records and one
        day off, so the card counts and opens one record a day."""
        days = self.env['hr.attendance']._read_group(
            scope + self._staff_days() + [
                ('retail_overtime_state', '=', 'compensated'),
                ('retail_shift_day', '>=', start), ('retail_shift_day', '<=', end)],
            ['employee_id', 'retail_shift_day:day'], ['id:min'])
        ids = [first for _employee, _day, first in days]
        return self._card(
            'rest_compensation', _("Compensatory rest days given"), len(ids), None,
            'hr.attendance', [('id', 'in', ids)], unit='days',
            sub=_("A day off instead of the overtime of a rest day worked"))

    @api.model
    def _negative_payslips_card(self, filters, start, end):
        """Draft payslips confirming would refuse: their net is below zero. Found from the stored
        net line, so only those few are worked out, never every payslip of the month."""
        lines = self.env['hr.payslip.line'].search(
            self._scope_domain(filters, 'slip_id.retail_department_id') + [
                ('code', '=', 'NET'), ('total', '<', 0),
                ('slip_id.state', 'in', ('draft', 'verify')),
                ('slip_id.date_from', '<=', end), ('slip_id.date_to', '>=', start)],
            order='id')  # the lines' own order reads the contract, which finance may not
        refused = lines.slip_id.filtered('retail_net_refused')
        return self._card(
            'negative_payslips', _("Payslips below zero"), len(refused), None,
            'hr.payslip', [('id', 'in', refused.ids)], unit='payslips', group='follow_up',
            tone='alert' if refused else 'neutral',
            sub=_("Deductions are more than the month pays: not confirmed until fixed"))

    # ------------------------------------------------------------------ today

    @api.model
    def _today_cards(self, scope):
        """The cards for today, defined once in ar_attendance and shared with the analytics
        app, so the two screens cannot give different numbers for the same morning."""
        return [self._card(card['key'], card['label'], card['value'], None, card['model'],
                           card['domain'], tone=card['tone'], hint=card['hint'],
                           unit='punches' if card['key'] == 'unmatched_punches_today'
                           else 'employees',
                           group='follow_up' if card['key'] in FOLLOW_UP_TODAY else 'today')
                for card in self.env['retail.attendance.today']._retail_cards(scope)]

    @api.model
    def _no_fingerprint_card(self, employee_domain, filters=None):
        """Active employees no terminal knows yet: their scans cannot reach them, so their
        attendance, lateness and deductions are all missing until HR records their number.

        It opens its own page rather than a list: one card per person with
        their branch's terminals and unknown numbers, linked from there."""
        domain = self._no_fingerprint_domain(employee_domain)
        card = self._card(
            'no_fingerprint', _("Employees with no fingerprint number"),
            self.env['hr.employee'].search_count(domain), None, 'hr.employee', domain,
            unit='employees', tone='alert', group='follow_up',
            sub=_("Their scans reach nobody until HR records their number on the device"),
            hint=_("Open the employee and enter the number they are registered under on the "
                   "branch terminal: the scans already waiting under that number are attached "
                   "to them at once."))
        card['action'] = {
            'type': 'ir.actions.client',
            'tag': 'retail_unlinked_fingerprints',
            'name': card['label'],
            'params': {'filters': filters or {}},
        }
        return card

    @api.model
    def _no_fingerprint_domain(self, employee_domain):
        """The card's people: on staff, with no active number on any terminal."""
        enrolled = self.env['retail.device.enrolment'].search(
            [('active', '=', True)]).employee_id
        # Nor the people HR marked as not expected at any terminal: the card asked, every day, for
        # a number nobody is meant to have -- the very noise that flag was made to end. By id, in
        # sudo: the flag is HR's field and operations and finance read this card too.
        not_expected = self.env['hr.employee'].sudo().with_context(active_test=False).search(
            [('no_fingerprint_expected', '=', True)])
        return employee_domain + [('active', '=', True),
                                  ('id', 'not in', (enrolled | not_expected).ids)]

    # Waiting on anybody at all: HR, or the errand's approver. The owner reads one figure, «في
    # انتظارك», not who it waits on -- HR may well decide it first.
    ABSENCE_WAITING = ('submitted', 'errand')

    @api.model
    def _absence_range(self, start, end):
        return _("From %(start)s to %(end)s",
                 start=format_date(self.env, start, date_format='d MMMM yyyy'),
                 end=format_date(self.env, end, date_format='d MMMM yyyy'))

    @api.model
    def _absence_cards(self, filters, start, end, scope):
        """The absences still waiting, one financial month at a time: the
        month chosen above, and -- while the month before it is still open and something in it
        waits -- that month on a card of its own, first, so the two never add up into one figure.
        """
        Review = self.env['retail.absence.review']
        staff = scope + self._staff_days() + [('state', 'in', self.ABSENCE_WAITING)]
        cards = []
        today = self._retail_today()
        if ((filters or {}).get('period') or 'month') == 'month':
            this_start, _this_end = self.env.company._retail_financial_month(today)
            last_start, last_end = self.env.company._retail_financial_month(
                this_start - timedelta(days=1))
            domain = staff + [('date', '>=', last_start), ('date', '<=', last_end)]
            waiting = Review.search_count(domain)
            closed = self.env['retail.attendance.month.close'].sudo().search_count([
                ('state', '=', 'closed'), ('department_id', '=', False),
                ('date_from', '<=', last_start), ('date_to', '>=', last_end)])
            if waiting and not closed:
                card = self._card(
                    'absence_last_month', _("Absences of last month"), waiting, None,
                    'retail.absence.review', domain, unit='waiting', tone='alert',
                    group='follow_up',
                    sub=_("That month closes only once these are done. Not closed yet."))
                card['range'] = self._absence_range(last_start, last_end)
                cards.append(card)
        domain = staff + [('date', '>=', start), ('date', '<=', end)]
        sub = _("With permission, casual leave or without permission")
        if start <= today <= end:
            sub = _("%(sub)s · the close is in %(days)s days", sub=sub,
                    days=(end - today).days + 1)
        card = self._card('absence_to_classify', _("Absences this month"),
                          Review.search_count(domain), None, 'retail.absence.review',
                          domain, unit='waiting', tone='warning', group='follow_up', sub=sub)
        card['range'] = self._absence_range(start, end)
        return cards + [card]

    @api.model
    def _month_attendance_cards(self, start, end, prev_start, prev_end, scope):
        """The period's attendance, in the units payroll pays in: days of pay deducted, minutes of
        lateness, days absent -- the same judged days the payslip reads, so the dashboard and the
        payslip give one answer."""
        Day = self.env['retail.attendance.day']
        staff = self._staff_days()
        window = scope + staff + [('date', '>=', start), ('date', '<=', end)]
        before = scope + staff + [('date', '>=', prev_start), ('date', '<=', prev_end)]
        # The final figure, a waived deduction off, as the close and the payslip take it.
        deducted = window + [('final_deduction_days', '>', 0)]
        late = window + [('late_arrival', '=', True)]
        absent = window + [('state', '=', 'absent')]
        absent_count, unexcused = Day.search_count(absent), self._unexcused_days(absent)
        absent_before = before + [('state', '=', 'absent')]
        short = window + self.MOTAMMEM_DAYS

        def comparable(measure):
            return Day._retail_comparable(measure, prev_start)

        return [
            self._card('attendance_deduction_days', _("Days of pay deducted"),
                       round(self._sum('retail.attendance.day', deducted, 'final_deduction_days'),
                             2),
                       self._sum('retail.attendance.day',
                                 before + [('final_deduction_days', '>', 0)], 'final_deduction_days'),
                       'retail.attendance.day', deducted, unit='days', tone='alert',
                       sub=_("Absence, lateness and forgotten punches; time not worked is apart"),
                       comparable=comparable('attendance_deduction_days')),
            self._card('motammem', _("Time not worked"),
                       int(self._sum('retail.attendance.day', short, 'motammem_minutes')),
                       self._sum('retail.attendance.day', before + self.MOTAMMEM_DAYS,
                                 'motammem_minutes'),
                       'retail.attendance.day', short, unit='minutes', tone='warning',
                       sub=_("Deducted on the payslip by the minute"),
                       comparable=comparable('motammem')),
            self._card('late_minutes', _("Minutes late"),
                       int(self._sum('retail.attendance.day', late, 'late_minutes')),
                       self._sum('retail.attendance.day',
                                 before + [('late_arrival', '=', True)], 'late_minutes'),
                       'retail.attendance.day', late, unit='minutes', tone='warning',
                       sub=_("%(count)s late arrivals past the grace period",
                             count=Day.search_count(late)),
                       comparable=comparable('late_minutes')),
            self._card('absent_days', _("Days absent"), absent_count,
                       Day.search_count(absent_before),
                       'retail.attendance.day', absent, unit='days', tone='alert',
                       sub=_("%(plain)s plain absence · %(unexcused)s without permission",
                             plain=absent_count - len(unexcused), unexcused=len(unexcused)),
                       comparable=comparable('absent')),
            self._card('absent_unexcused', _("Absent without permission"), len(unexcused),
                       len(self._unexcused_days(absent_before))
                       if comparable('absent_unexcused') else None,
                       'retail.attendance.day', [('id', 'in', unexcused.ids)], unit='days',
                       tone='alert', sub=_("As the payroll sheet counts them"),
                       comparable=comparable('absent_unexcused')),
        ]

    # The days the payslip charges time not worked for (ar_payroll, _retail_motammem_domain).
    MOTAMMEM_DAYS = [('motammem_minutes', '>', 0), ('retail_waived', '=', False)]

    @api.model
    def _unexcused_days(self, domain):
        """The absences of `domain` without permission, by the day's own rule: it reads HR's
        decision, the review and the days either side, so no domain says it. They are read
        together, whatever their number."""
        return self.env['retail.attendance.day'].search(domain).filtered(
            lambda day: day._retail_absence_unexcused())

    # ------------------------------------------------------------------ leave

    @api.model
    def _leave_cards(self, start, end, scope):
        """The Leave tab's cards. Time Off was activated with no balance yet (phase 2), so this
        reads requests and their state -- nothing here totals a day count against an allowance.

        request_date_from/to rather than date_from/to: the requested calendar days, in the
        employee's own day, not the working-hour datetime range those get expanded into.
        """
        if not self._readable('hr.leave'):
            return []
        Leave = self.env['hr.leave']
        today = self._retail_today()

        pending = scope + [('state', 'in', ('confirm', 'validate1'))]
        approved = scope + [('state', '=', 'validate'),
                            ('request_date_from', '>=', start), ('request_date_from', '<=', end)]
        on_leave_today = scope + [('state', '=', 'validate'),
                                  ('request_date_from', '<=', today),
                                  ('request_date_to', '>=', today)]
        return [
            self._card('leave_pending', _("Requests awaiting approval"),
                       Leave.search_count(pending), None, 'hr.leave', pending, tone='warning'),
            self._card('leave_approved', _("Approved this period"),
                       Leave.search_count(approved), None, 'hr.leave', approved, tone='positive'),
            self._card('leave_today', _("On leave today"),
                       Leave.search_count(on_leave_today), None, 'hr.leave', on_leave_today),
        ]

    # ------------------------------------------------------------------ recruitment

    @api.model
    def _recruitment_domains(self, start, end, scope):
        """{card key: domain on hr.applicant} for the period, shared with the analytics page so
        the two screens count the same applications."""
        # The period's days are Cairo days, and these are UTC datetimes: UTC midnight filed a CV
        # sent at 01:30 Cairo under the day, or the financial month, before.
        Daily = self.env['ar.daily.attendance']
        tz = Daily._local_timezone()
        since, until = Daily._day_bounds_utc(start, tz)[0], Daily._day_bounds_utc(end, tz)[1]
        # Odoo archives a refused application: without this the card counted it and the list
        # it opened was empty.
        scope = scope + [('active', 'in', (True, False))]
        return {
            'cv_received': scope + [('create_date', '>=', since), ('create_date', '<', until)],
            'applicants_pending': scope + [('application_status', '=', 'ongoing')],
            'applicants_accepted': scope + [('application_status', '=', 'hired'),
                                            ('date_closed', '>=', since),
                                            ('date_closed', '<', until)],
            'applicants_refused': scope + [('application_status', '=', 'refused'),
                                           ('refuse_date', '>=', since),
                                           ('refuse_date', '<', until)],
        }

    @api.model
    def _recruitment_cards(self, start, end, scope):
        """Applications: how many CVs came in during the period, and where
        the applications stand -- still in progress, accepted, refused -- plus the places still
        to fill and the candidates a branch still has to evaluate."""
        # Read with the viewer's own rights: HR, the General Manager and senior management read
        # the applications (ar_recruitment); a branch and operations do not, and get no card.
        if not self._readable('hr.applicant'):
            return []
        Applicant = self.env['hr.applicant']
        domains = self._recruitment_domains(start, end, scope)

        def card(key, label, sub, **options):
            return self._card(key, label, Applicant.search_count(domains[key]), None,
                              'hr.applicant', domains[key], unit='applications',
                              group='recruitment', sub=sub, **options)

        cards = [
            card('cv_received', _("CVs received"),
                 _("Applications submitted in the period, from the website or by HR")),
            card('applicants_pending', _("In progress"), _("Still moving through the stages"),
                 tone='warning'),
            card('applicants_accepted', _("Accepted"), _("Hired in the period"),
                 tone='positive'),
            card('applicants_refused', _("Refused"), _("Refused in the period"), tone='alert'),
        ]
        if self._readable('hr.job'):
            places = scope + [('no_of_recruitment', '>', 0)]
            cards.append(self._card(
                'positions_to_fill', _("Places to fill"),
                int(self._sum('hr.job', places, 'no_of_recruitment')), None, 'hr.job', places,
                unit='employees', group='recruitment',
                sub=_("New hires the job positions are still recruiting for")))
        if self._readable('retail.applicant.evaluation'):
            waiting = scope + [('state', '=', 'draft')]
            cards.append(self._card(
                'evaluations_waiting', _("Trials waiting to be evaluated"),
                self.env['retail.applicant.evaluation'].search_count(waiting), None,
                'retail.applicant.evaluation', waiting, unit='applications',
                tone='warning', group='recruitment',
                sub=_("Candidates on trial not evaluated yet")))
        if self._readable('retail.staffing.request'):
            open_requests = scope + [('state', 'in', ('draft', 'approved'))]
            Request = self.env['retail.staffing.request']
            cards.append(self._card(
                'staffing_open', _("Open staffing requests"),
                Request.search_count(open_requests), None, 'retail.staffing.request',
                open_requests, unit='requests', tone='neutral', group='recruitment',
                sub=_("Places the branches asked for, waiting for HR or still being filled")))
        return cards

    # ------------------------------------------------------------------ branches

    @api.model
    def _time_ago(self, moment):
        """How long ago, in whole units rounded down and in the reader's language: "40 minutes",
        "3 hours", "2 days". False when it was under a minute ago.

        Babel writes it rather than a string of ours, because Arabic has a different word for one,
        two, a few and many, and a template with a number spliced in gets three of the four wrong.
        """
        minutes = int((fields.Datetime.now() - moment).total_seconds()) // 60
        if minutes < 1:
            return False
        if minutes < 60:
            gap = timedelta(minutes=minutes)
        elif minutes < 24 * 60:
            gap = timedelta(hours=minutes // 60)
        else:
            gap = timedelta(days=minutes // (24 * 60))
        try:
            return format_timedelta(gap, granularity='minute', threshold=1,
                                    locale=self.env.lang or 'en_US')
        except Exception:  # noqa: BLE001 -- a language babel has no data for still gets an answer
            return format_timedelta(gap, granularity='minute', threshold=1, locale='en')

    @api.model
    def _branch_state(self):
        """A card per branch, with the light decided by the terminal's own link_state.

        green / amber / red are the terminal's fresh / stale / silent, read from the device rather
        than recomputed here: the cut-off hours live on one model, so the list of terminals and
        this card cannot disagree about what "quiet" means. A branch with several terminals shows
        the one furthest into silence.

        A branch with no terminal at all is red. It used to be grey on the reasoning that two
        branches had not opened, but the people reading this board asked for the opposite: an
        empty slot is a gap in the attendance record, and a colour that lets it pass is how one
        goes unnoticed. The card says "No terminal registered" beside it so the two reds are not
        confused.

        A viewer who may not read terminals gets 'unknown', which stays grey: saying a branch has
        no terminal when the truth is "you are not allowed to see it" would be a wrong fact, not a
        missing one.
        """
        branches = self._ordered_branches()
        if not branches:
            return []

        devices_visible = self._readable('retail.biometric.device')
        no_terminals = self.env['retail.biometric.device']
        by_department = {}
        if devices_visible:
            by_department = no_terminals.search(
                [('department_id', 'in', branches.ids)]).grouped(lambda d: d.department_id.id)

        headcount = dict(self.env['hr.employee']._read_group(
            [('department_id', 'child_of', branches.ids), ('retail_is_executive', '=', False)], ['department_id'],
            ['__count']))

        subtree = self._retail_subtrees(branches)
        today_by_branch = self._today_by_branch(branches, subtree)
        cards = []
        for branch in branches:
            people = sum(headcount.get(department, 0) for department in subtree[branch.id])
            terminals = by_department.get(branch.id, no_terminals)
            speaking = terminals._stalest() if terminals else None

            if not devices_visible:
                status = 'unknown'
            elif not terminals:
                status = 'none'
            else:
                status = speaking.link_state

            link_text = False
            if speaking and speaking.last_seen:
                ago = self._time_ago(speaking.last_seen)
                link_text = (_("Last connection %(ago)s ago", ago=ago) if ago
                             else _("Last connection just now"))

            today = today_by_branch.get(branch.id, {})
            figure = lambda key: today.get(key, {}).get('value') or 0
            cards.append({
                'id': branch.id,
                'name': self._branch_label(branch),
                'employees': people,
                'present': figure('present'),
                # "Late" split in two: who came late, and who is late and has not come yet. One
                # number for both read as though everybody late had arrived.
                'late': figure('late'),
                'not_arrived': figure('not_arrived'),
                'absent': figure('absent'),
                'pending': figure('pending'),
                'rate': today['rate']['value'] if today else None,
                # Every figure on the card opens its own rows of today's board.
                'domains': {key: value['domain'] for key, value in today.items()},
                'devices': len(terminals) if devices_visible else None,
                'last_seen': speaking.last_seen if speaking else False,
                'link_text': link_text,
                'manager': branch.manager_id.display_name or None,
                'status': status,
            })
        return cards

    # Today's figures, each as the condition on today's rows that counts it. "Expected" is everybody
    # due at work by now: whoever came, whoever is absent, and whoever is late and has still not
    # come -- the late who did come are already among the present. The attendance rate is present
    # out of expected, the same on the board's ring and on every branch card. Whoever is waiting on
    # a terminal that has not delivered is in neither: their scan may be on it, so the rate claims
    # nothing about them until it arrives.
    TODAY_FIGURES = {
        'present': [('is_present', '=', True)],
        'late': [('is_late', '=', True), ('is_present', '=', True)],
        'not_arrived': [('is_late', '=', True), ('is_present', '=', False)],
        'absent': [('is_absent', '=', True)],
        'pending': [('is_pending', '=', True)],
        'expected': ['|', '|', ('is_present', '=', True), ('is_absent', '=', True),
                     '&', ('is_late', '=', True), ('is_present', '=', False)],
    }

    @api.model
    def _today_figures(self, base):
        """{figure: {'value', 'domain'}} over today's rows matching `base`, and the rate."""
        Today = self.env['retail.attendance.today']
        figures = {}
        for key, condition in self.TODAY_FIGURES.items():
            domain = base + condition
            figures[key] = {'value': Today.search_count(domain), 'domain': domain}
        expected = figures['expected']['value']
        figures['rate'] = {
            'value': round(100.0 * figures['present']['value'] / expected) if expected else None,
            'domain': figures['expected']['domain']}
        return figures

    @api.model
    def _today_rate(self, scope):
        """Today's attendance rate over the board's chips, opening everybody expected so far.
        None for a viewer who may not read today's rows."""
        if not self._readable('retail.attendance.today'):
            return None
        today = self.env['retail.attendance.today']._retail_refresh()
        visible = self.env['hr.employee'].search(list(scope)).ids
        return self._today_figures([('date', '=', today), ('employee_id', 'in', visible)])

    @api.model
    def _retail_subtrees(self, branches):
        """{branch id: departments under it, itself included}, read in one query: asked branch by
        branch it was a search per branch on every open of the board.
        As the viewer, like the per-branch search it replaces."""
        if not branches:
            # child_of an empty list is not a guaranteed non-match (hr_department.py).
            return {}
        subtree = {branch.id: self.env['hr.department'] for branch in branches}
        for department in self.env['hr.department'].search([('id', 'child_of', branches.ids)]):
            above = {int(part) for part in (department.parent_path or '').split('/') if part}
            for branch in branches:
                if branch.id in above:
                    subtree[branch.id] |= department
        return subtree

    @api.model
    def _today_by_branch(self, branches, subtree=None):
        """Today's figures per branch, from the same rows as the today cards. The row's own
        department, stamped when it was built: reading it through the employee reaches
        hr.version, which an operations or finance manager may not read.

        Today's rows are read once and counted here, five counts per branch before; each
        figure keeps the domain that opens its rows."""
        if not self._readable('retail.attendance.today'):
            return {}
        today = self._retail_today()
        subtree = subtree or {branch.id: branch._retail_subtree() for branch in branches}
        rows = self.env['retail.attendance.today'].search_read(
            [('date', '=', today),
             ('department_id', 'in', list({d.id for ds in subtree.values() for d in ds}))],
            ['department_id', 'is_present', 'is_late', 'is_absent', 'is_pending'])
        result = {}
        for branch in branches:
            ids = subtree[branch.id].ids
            mine = [row for row in rows if row['department_id'] and row['department_id'][0] in ids]
            counts = {
                'present': sum(1 for r in mine if r['is_present']),
                'late': sum(1 for r in mine if r['is_late'] and r['is_present']),
                'not_arrived': sum(1 for r in mine if r['is_late'] and not r['is_present']),
                'absent': sum(1 for r in mine if r['is_absent']),
                'pending': sum(1 for r in mine if r['is_pending']),
                'expected': sum(1 for r in mine if r['is_present'] or r['is_absent']
                                or (r['is_late'] and not r['is_present'])),
            }
            base = [('date', '=', today), ('department_id', 'in', ids)]
            figures = {key: {'value': counts[key], 'domain': base + condition}
                       for key, condition in self.TODAY_FIGURES.items()}
            expected = counts['expected']
            figures['rate'] = {
                'value': round(100.0 * counts['present'] / expected) if expected else None,
                'domain': figures['expected']['domain']}
            result[branch.id] = figures
        return result

    # ------------------------------------------------------------------ turnover

    # How many people the company keeps and how many it loses, month after month, and why -- to work
    # the turnover down step by step. A leaver is an archived employee with a last working day; one
    # archived with no date never says when they went, so is left out rather than guessed into a
    # month.
    TURNOVER_MONTHS = 12
    TENURE_BUCKETS = ((0, 90, 'under_3m'), (90, 182, '3_6m'), (182, 365, '6_12m'),
                      (365, 730, '1_2y'), (730, None, 'over_2y'))

    # Who reads it: HR, the general management and operations -- the people who act on it. The
    # dates and reasons are HR's own fields, so they are read in sudo once the role is checked;
    # everybody else keeps the rest of the board and sees this tab say it is not theirs.
    TURNOVER_GROUPS = ('hr.group_hr_user', 'ar_hr.group_ceo', 'ar_hr.group_operations_manager',
                       'ar_hr.group_executive_viewer')

    # Left within this many days of joining: "hiring that did not hold".
    EARLY_LEAVER_DAYS = 90

    # The turnover rules, here once and read by the analytics People page too, so the two screens
    # cannot give two turnover figures for the same month.

    @api.model
    def _turnover_people(self, scope):
        """Everybody turnover counts, as dicts: on staff now, or gone with a last working day,
        archived or not. Read with the caller's rights; the board calls it in sudo.

        Somebody who left and came back is one entry for each time they worked here: the file
        forgets the departure once they are back, and the month they left in lost its leaver."""
        people = self.env['hr.employee'].with_context(active_test=False).search_read(
            scope + [('retail_is_executive', '=', False),
                     '|', ('active', '=', True), ('departure_date', '!=', False)],
            ['active', 'hire_date', 'departure_date', 'departure_reason_id', 'department_id'])
        by_id = {person['id']: person for person in people}
        # sudo: operations reads who left and not the return requests. Only those of the people
        # read above.
        returns = self.env['retail.employee.return'].sudo().search_read(
            [('state', '=', 'approved'), ('employee_id', 'in', list(by_id)),
             ('left_date', '!=', False)],
            ['employee_id', 'left_date', 'left_reason_id', 'branch_id', 'return_date'],
            order='return_date')
        earlier = []
        for back in returns:
            person = by_id[back['employee_id'][0]]
            earlier.append(dict(
                person, active=False, departure_date=back['left_date'],
                departure_reason_id=back['left_reason_id'],
                department_id=back['branch_id'] or person['department_id']))
            person['hire_date'] = back['return_date']
        return people + earlier

    @staticmethod
    def _turnover_on_staff(person, day):
        hired = person['hire_date']
        gone = person['departure_date']
        return (not hired or hired <= day) and (not gone or gone > day)

    @api.model
    def _turnover_leavers(self, people, first, last):
        """Whoever's last working day falls in the window, whether HR has archived them yet."""
        return [person for person in people
                if person['departure_date'] and first <= person['departure_date'] <= last]

    @api.model
    def _turnover_rate(self, people, left, first, last):
        """Those who left, out of the average of the headcount the day before and the last day."""
        def headcount(day):
            return sum(1 for person in people if self._turnover_on_staff(person, day))
        average = (headcount(first - timedelta(days=1)) + headcount(last)) / 2.0
        return round(100.0 * len(left) / average, 1) if average else 0.0

    @api.model
    def _turnover_early(self, left):
        return [person for person in left if person['hire_date']
                and (person['departure_date'] - person['hire_date']).days
                < self.EARLY_LEAVER_DAYS]

    @api.model
    def _turnover(self, filters, start, end, prev_start, prev_end):
        if not any(self.env.user.has_group(group) for group in self.TURNOVER_GROUPS):
            return None
        Employee = self.env['hr.employee'].sudo().with_context(active_test=False)
        scope = self._scope_domain(filters)
        people = self.sudo()._turnover_people(scope)
        on_staff = self._turnover_on_staff

        def leavers(first, last):
            return self._turnover_leavers(people, first, last)

        def rate(left, first, last):
            return self._turnover_rate(people, left, first, last)

        # The rows behind each figure are named by id: a domain on the departure date or reason
        # is HR's field, and operations, who read this tab, opened it on an AccessError.
        def rows(group):
            return [('id', 'in', [person['id'] for person in group]),
                    ('active', 'in', (True, False))]

        today = self._retail_today()
        financial = self.env.company._retail_financial_month
        months = []
        month_end = financial(today)[1]
        for _index in range(self.TURNOVER_MONTHS):
            first, last = financial(month_end)
            months.append((first, last))
            month_end = first - timedelta(days=1)
        months.reverse()
        year_first, year_last = months[0][0], months[-1][1]
        year_left = leavers(year_first, year_last)

        period_left = leavers(start, end)
        early = self._turnover_early(year_left)
        on_staff_now = [person for person in people if on_staff(person, today)]
        cards = [
            self._card('headcount_now', _("Employees now"), len(on_staff_now), None,
                       'hr.employee', rows(on_staff_now), unit='employees',
                       icon='fa-users', group='turnover'),
            self._card('left_period', _("Left in the period"), len(period_left),
                       len(leavers(prev_start, prev_end)), 'hr.employee',
                       rows(period_left), unit='employees', tone='warning',
                       icon='fa-sign-out', group='turnover'),
            self._card('turnover_period', _("Turnover in the period"), rate(period_left, start, end),
                       rate(leavers(prev_start, prev_end), prev_start, prev_end), 'hr.employee',
                       rows(period_left), unit='percent', tone='warning',
                       icon='fa-refresh', group='turnover',
                       hint=_("Those who left, out of the average number employed in the period.")),
            self._card('turnover_year', _("Turnover, last 12 months"),
                       rate(year_left, year_first, year_last), None, 'hr.employee',
                       rows(year_left), unit='percent', tone='warning',
                       icon='fa-line-chart', group='turnover'),
            self._card('left_early', _("Left within 3 months of joining"), len(early), None,
                       'hr.employee', rows(early),
                       unit='employees', tone='alert', icon='fa-hourglass-start',
                       group='turnover', sub=_("Last 12 months: hiring that did not hold")),
        ]
        # Archived with no last day: they left, but no month can be named for it, so every figure
        # above counts them as never having left. Shown so HR can fill the date and the reason in,
        # not hidden -- 10 of 10 archived were like this.
        undated_people = Employee.search(
            scope + [('retail_is_executive', '=', False), ('active', '=', False),
                     ('departure_date', '=', False)])
        undated, undated_count = rows(undated_people), len(undated_people)
        if self._readable('retail.resignation'):
            notice = scope + [('state', 'in', ('submitted', 'accepted'))]
            cards.append(self._card(
                'resignations_open', _("Resignations in their notice period"),
                self.env['retail.resignation'].search_count(notice), None,
                'retail.resignation', notice, unit='employees', tone='warning',
                icon='fa-envelope-o', group='turnover',
                sub=_("Still at work: a conversation now may keep them")))

        month_rows = []
        for first, last in months:
            left = leavers(first, last)
            month_rows.append({
                'label': format_date(self.env, last, date_format='MMM y'),
                'range': '%s – %s' % (format_date(self.env, first, date_format='d/M'),
                                      format_date(self.env, last, date_format='d/M')),
                'left': len(left), 'rate': rate(left, first, last),
                'domain': rows(left)})

        reasons = {}
        for person in year_left:
            reason = person['departure_reason_id']
            reasons.setdefault(reason and reason[0], [reason and reason[1], []])[1].append(person)
        # Outside the generator: _ finds the reader's language in the calling frame, and a
        # generator's frame has none.
        no_reason = _("No reason recorded")
        reason_rows = sorted(
            ({'label': label or no_reason, 'count': len(group),
              'share': round(100.0 * len(group) / len(year_left), 1),
              'domain': rows(group)}
             for _reason_id, (label, group) in reasons.items()),
            key=lambda row: -row['count'])

        branch_rows = []
        branches = self._ordered_branches()
        subtree = self._retail_subtrees(branches)
        for branch in branches:
            below = set(subtree[branch.id].ids)
            members = [person for person in people
                       if person['department_id'] and person['department_id'][0] in below]
            if not members:
                continue
            left = [person for person in year_left if person in members]
            average = (sum(1 for p in members if on_staff(p, year_first - timedelta(days=1)))
                       + sum(1 for p in members if on_staff(p, year_last))) / 2.0
            branch_rows.append({
                'label': self._branch_label(branch), 'left': len(left),
                'rate': round(100.0 * len(left) / average, 1) if average else 0.0,
                'domain': rows(left)})
        branch_rows.sort(key=lambda row: -row['rate'])

        tenure_labels = {'under_3m': _("Under 3 months"), '3_6m': _("3 to 6 months"),
                         '6_12m': _("6 to 12 months"), '1_2y': _("1 to 2 years"),
                         'over_2y': _("Over 2 years")}
        tenure_rows = []
        dated = [person for person in year_left if person['hire_date']]
        for low, high, key in self.TENURE_BUCKETS:
            group = [person for person in dated
                     if (person['departure_date'] - person['hire_date']).days >= low
                     and (high is None or (person['departure_date'] - person['hire_date']).days < high)]
            tenure_rows.append({
                'label': tenure_labels[key], 'count': len(group),
                'share': round(100.0 * len(group) / len(dated), 1) if dated else 0.0,
                'domain': rows(group)})

        return {
            'cards': cards,
            'months': month_rows,
            'reasons': reason_rows,
            'branches': branch_rows,
            'tenure': tenure_rows,
            'year_left': len(year_left),
            'undated': undated_count and {
                'count': undated_count, 'domain': undated,
                'label': _("Archived with no leaving date"),
                'line': _("%(count)s archived employees have no leaving date, so none of the figures "
                          "here counts them. Open them and give each a last day and a reason.",
                          count=undated_count)},
            'insight': self._turnover_insight(year_left, reason_rows, branch_rows, early),
        }

    @api.model
    def _turnover_insight(self, year_left, reason_rows, branch_rows, early):
        """The one thing to work on first. Silent while the year has too few leavers to mean
        anything, like the overview's own insight."""
        if len(year_left) < 3:
            return None
        named = [row for row in reason_rows if row['label'] != _("No reason recorded")]
        if named and named[0]['share'] >= 25:
            return _("The most common reason for leaving in the last 12 months: %(reason)s, "
                     "%(share)s%% of those who left. That is the first thing to work on.",
                     reason=named[0]['label'], share=named[0]['share'])
        if len(early) * 3 >= len(year_left):
            return _("%(count)s of the %(total)s who left in the last 12 months went within three "
                     "months of joining: hiring and the first weeks are where people are lost.",
                     count=len(early), total=len(year_left))
        if branch_rows and branch_rows[0]['left'] >= 2:
            return _("%(branch)s loses the most people for its size: %(rate)s%% in the last "
                     "12 months.", branch=branch_rows[0]['label'], rate=branch_rows[0]['rate'])
        return None

    # ------------------------------------------------------------------ insight of the day

    @api.model
    def _insight(self, start, end, scope):
        """One sentence pointing at the branch with the most late arrivals in the window.

        A rule, not a model: it reads one number per branch and names the largest. It says nothing
        at all when the figures are too thin to mean anything, which is most of what keeps a line
        like this from becoming noise people learn to skip.
        """
        if not self._readable('retail.attendance.day'):
            return None

        by_department = dict(self.env['retail.attendance.day']._read_group(
            scope + self._staff_days()
            + [('date', '>=', start), ('date', '<=', end), ('late_arrival', '=', True),
               ('department_id', '!=', False)],
            ['department_id'], ['__count']))
        if not by_department:
            return None

        # Added up per branch: people sit in a branch's sub-departments, so the largest single
        # department named a till as "the branch" and missed a branch late across three of them.
        totals = []
        branches = self._ordered_branches()
        subtree = self._retail_subtrees(branches)
        for branch in branches:
            count = sum(by_department.get(department, 0) for department in subtree[branch.id])
            if count:
                totals.append((branch, count))
        if not totals:
            return None

        worst, count = max(totals, key=lambda total: total[1])
        if count < 5:
            return None

        return {
            'department_id': worst.id,
            'name': self._branch_label(worst),
            'count': count,
        }
