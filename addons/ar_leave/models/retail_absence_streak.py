"""Somebody absent several working days in a row.

Turnover here is high and the person who walks out rarely says so: what HR sees is a run of
absences, a day and a half each, until somebody notices. A run as long as the threshold (a
setting, three days unless changed) becomes a task for HR, with the three
things it usually turns out to be:

  * left the job the Departures screen, filled in: the last day is the day before the first
                   absence, and the reason is still HR's to give
  * leave a Time Off request over those days, routed like any other request
  * errand the days recorded as an official errand, like a single absence

Nothing is archived or excused on its own: the task only asks. Once somebody answers it, it stays
answered -- the same run never asks twice, and a new run asks again -- unless the leave or errand
it was answered with is refused, or the run goes on past it.

Counted on the days the engine judged, in order, by absence_runs below -- the one definition of
"absent N days in a row", which the clause-26 warnings (ar_payroll) count on too. Over closed months too: a run does not end because its month
closed, unlike the absence reviews, which change the month and so stay in open ones.

The days absent here and there over the year were a task of their own beside the runs
 until the owner took it off: the run is the one absence task.
"""
from collections import namedtuple
from datetime import timedelta

from odoo import _, api, fields, models
from odoo.exceptions import UserError

from odoo.addons.ar_attendance.models.retail_attendance_day import NOVEMBER_RULES_FROM

from .retail_absence_review import EXCUSED_DECISIONS

THRESHOLD_PARAM = 'ar_leave.absence_streak_days'
THRESHOLD_DEFAULT = 3
# Nobody's working day, or a day not settled yet: neither breaks a run nor extends it.
RUN_NEUTRAL = ('rest', 'review', 'awaiting_device')
# An absence classified as a permission, annual leave or a casual day, and approved by HR.
EXCUSED_CLASSES = ('permission', 'annual', 'casual')
# How far before the oldest absence of an open month a run is followed back, into the months
# already closed: two financial months.
RUN_LOOKBACK_DAYS = 62
# Working days missed in a row that make them plain absences rather than ones without permission.
PLAIN_ABSENCE_RUN_DAYS = 2
# How far either side of the days asked about such a run is followed: far past any rest days
# between two absences.
RUN_MARGIN_DAYS = 14


# One judged day as the run finder reads it: the date and the outcome, nothing else.
JudgedDay = namedtuple('JudgedDay', 'date state')


def absence_runs(days, excused=()):
    """[(first, last, [dates])] of the runs of absences in `days` -- one person's judged days,
    in date order. A run is working days absent without an approved excuse, one after another;
    rest days and days still in review neither break it nor count in it, and anything else -- a
    scan, a leave, an errand, an excused absence -- ends it."""
    runs, current = [], []
    for day in days:
        if day.state == 'absent' and day.date not in excused:
            current.append(day.date)
        elif day.state in RUN_NEUTRAL:
            continue
        elif current:
            runs.append(current)
            current = []
    if current:
        runs.append(current)
    return [(run[0], run[-1], run) for run in runs]


class RetailAbsenceStreak(models.Model):
    _name = 'retail.absence.streak'
    _description = 'Consecutive Absences'
    _inherit = ['mail.thread', 'retail.dated.branch.mixin']
    _order = 'date_from desc, id desc'
    _rec_name = 'employee_id'
    _retail_branch_date = 'date_from'

    employee_id = fields.Many2one('hr.employee', required=True, readonly=True, index=True,
                                  ondelete='cascade')
    department_id = fields.Many2one(
        'hr.department', compute='_compute_retail_dated_branch', store=True, index=True,
        readonly=True, string='Branch',
        help="The branch the employee belonged to on this record's own date, not the one they"
             " are in today: a transfer leaves the past where it happened.")
    date_from = fields.Date(string="First absence", required=True, readonly=True, index=True)
    date_to = fields.Date(string="Last absence", required=True, readonly=True)
    day_count = fields.Integer(string="Working days absent", readonly=True)
    state = fields.Selection(
        [('open', 'To decide'),
         ('left', 'Left the job'),
         ('leave', 'Leave'),
         ('mission', 'Official errand')],
        default='open', required=True, readonly=True, index=True, tracking=True)
    handled_by = fields.Many2one('res.users', readonly=True, tracking=True)
    handled_on = fields.Datetime(readonly=True)
    leave_id = fields.Many2one('hr.leave', string="Leave request", readonly=True)

    _run_unique = models.Constraint(
        'unique (employee_id, date_from)', "This run of absences is already recorded.")

    # ------------------------------------------------------------------ finding the runs

    @api.model
    def _retail_threshold(self):
        raw = self.env['ir.config_parameter'].sudo().get_param(THRESHOLD_PARAM)
        try:
            return max(int(raw), 1) if raw else THRESHOLD_DEFAULT
        except ValueError:
            return THRESHOLD_DEFAULT

    @api.model
    def _retail_excused(self, employees):
        """{employee id: {date}} of the absences approved as a permission or a casual day."""
        excused = {}
        for review in self.env['retail.absence.review'].sudo().search_read([
                ('employee_id', 'in', employees.ids), ('state', '=', 'approved'),
                ('classification', 'in', EXCUSED_CLASSES)], ['employee_id', 'date']):
            excused.setdefault(review['employee_id'][0], set()).add(review['date'])
        return excused

    @api.model
    def _retail_runs(self, employee_ids=None):
        """{employee: [(first day, last day, working days)]} for every run of absences at least
        as long as the threshold.

        Found over all of a person's judged days, closed months included. Read from open months only, a run across the 20th/21st was cut the day its month
        closed: its task was deleted, or came back starting on the 21st and filled the departure
        date three days late, and a run wholly inside the closed month simply vanished from HR's
        board. A closed day is a fact like any other; it is only the reviews, which change the
        month, that stay in open months. Who is read is still only the people with an absence in
        an open month or a task still open, from a short look-back before it."""
        base = [('employee_id.active', '=', True)]
        if employee_ids is not None:
            base.append(('employee_id', 'in', list(employee_ids)))
        Day = self.env['retail.attendance.day'].sudo()
        # Only the people with an absence to run, and three columns of their days: every open day of
        # everybody was read as full records, every hour and on every approval -- about fifty
        # thousand rows a year in.
        absent_from = {employee.id: first for employee, first in Day._read_group(
            base + [('is_closed', '=', False), ('state', '=', 'absent')],
            ['employee_id'], ['date:min'])}
        open_tasks = [('state', '=', 'open')] + (
            [] if employee_ids is None else [('employee_id', 'in', list(employee_ids))])
        task_from = {employee.id: first for employee, first in self.sudo()._read_group(
            open_tasks, ['employee_id'], ['date_from:min'])}
        people = set(absent_from) | set(task_from)
        if not people:
            return {}
        lookback = timedelta(days=RUN_LOOKBACK_DAYS)
        fields_read = ['employee_id', 'date', 'state']
        rows = []
        since = min(absent_from.values()) - lookback if absent_from else None
        if since:
            rows = Day.search_read(base + [('employee_id', 'in', list(people)),
                                           ('date', '>=', since)], fields_read)
        # An open task older than that look-back -- rare -- reads its own person further back,
        # rather than taking everybody's read back with it.
        for employee_id, first in task_from.items():
            if since is None or first - lookback < since:
                rows += Day.search_read(
                    base + [('employee_id', '=', employee_id), ('date', '>=', first - lookback)]
                    + ([('date', '<', since)] if since else []), fields_read)
        rows.sort(key=lambda row: (row['employee_id'][0], row['date']))
        threshold = self._retail_threshold()
        by_employee = {}
        for row in rows:
            by_employee.setdefault(row['employee_id'][0], []).append(
                JudgedDay(row['date'], row['state']))
        Employee = self.env['hr.employee']
        excused = self._retail_excused(Employee.browse(list(by_employee)))
        by_employee = {Employee.browse(employee_id): rows
                       for employee_id, rows in by_employee.items()}
        result = {}
        for employee, rows in by_employee.items():
            for first, last, run in absence_runs(rows, excused.get(employee.id, ())):
                if len(run) >= threshold:
                    result.setdefault(employee, []).append((first, last, len(run)))
        return result

    @api.model
    def _retail_sync(self, employee_ids=None):
        """A task for every new run, the open ones kept to their run's length, and the open ones
        whose run is gone (a scan arrived after all, the roster was corrected) taken away."""
        Streak = self.sudo()
        runs = self._retail_runs(employee_ids)
        domain = [] if employee_ids is None else [('employee_id', 'in', list(employee_ids))]
        existing = {(s.employee_id.id, s.date_from): s for s in Streak.search(domain)}
        kept = set()
        for employee, spans in runs.items():
            for first, last, count in spans:
                streak = existing.get((employee.id, first))
                if not streak:
                    # The same run found from another first day -- a day before it judged again, say
                    # -- is the same task: it moves onto the run with its chatter, rather than being
                    # deleted and asked again from scratch.
                    streak = next((s for (employee_id, _first), s in existing.items()
                                   if employee_id == employee.id and s.state == 'open'
                                   and s.id not in kept and s.date_from <= last
                                   and s.date_to >= first), None)
                    if streak:
                        streak.write({'date_from': first, 'date_to': last, 'day_count': count})
                    else:
                        streak = Streak.create({'employee_id': employee.id, 'date_from': first,
                                                'date_to': last, 'day_count': count})
                elif streak.state == 'open' and (streak.date_to, streak.day_count) != (last, count):
                    streak.write({'date_to': last, 'day_count': count})
                elif streak.state in ('leave', 'mission') \
                        and streak._retail_answer_fell_through(last):
                    # Asked again: left answered, the run kept growing with no task and no departure
                    # prompt for HR.
                    streak.write({'state': 'open', 'date_to': last, 'day_count': count,
                                  'handled_by': False, 'handled_on': False})
                kept.add(streak.id)
        # Taken away only when its run is really gone: no run of the person's days, closed
        # months included, is it any more.
        stale = Streak.browse([s.id for s in existing.values()
                               if s.id not in kept and s.state == 'open'])
        stale.unlink()

    def _retail_answer_fell_through(self, last):
        """True when a run answered "Leave" or "Errand" is still absent and the answer no longer
        covers it: the run went on past its last day, or the leave or errand was refused. One
        still waiting for its decision is not asked twice; an approved one ends the run, so the
        days never come back here."""
        self.ensure_one()
        if last > self.date_to:
            return True
        if self.state == 'leave':
            return not self.leave_id or self.leave_id.state in ('refuse', 'cancel')
        domain = [('employee_id', '=', self.employee_id.id), ('date', '>=', self.date_from),
                  ('date', '<=', self.date_to), ('classification', '=', 'mission'),
                  ('state', '=', 'refused')]
        if self.handled_on:
            # Refused after the answer: a day refused before it was never part of the errand.
            domain.append(('decided_on', '>=', self.handled_on))
        return bool(self.env['retail.absence.review'].sudo().search_count(domain, limit=1))

    @api.model
    def _retail_open_streaks(self, departments=None):
        """The runs nobody has decided yet, for the dashboard card «غياب متصل»: everybody's, or
        those of the people under the given departments."""
        domain = [('state', '=', 'open')]
        if departments is not None:
            domain.append(('department_id', 'in', departments._retail_subtree().ids))
        return self.sudo().search(domain)

    # ------------------------------------------------------------------ the three answers

    def _check_may_handle(self):
        self.ensure_one()
        self.check_access('write')
        if self.state != 'open':
            raise UserError(_("This run of absences has already been decided."))

    def _retail_mark(self, state, **values):
        self.sudo().write(dict(values, state=state, handled_by=self.env.uid,
                               handled_on=fields.Datetime.now()))

    def action_left_the_job(self):
        """The Departures screen with this person on it: the last day is the day before the
        first absence, and the reason is abandonment, which is what a run of absences answered
        this way means. HR can still pick another before confirming; whichever it is lands on
        the employee's file, where the final settlement reads it."""
        self._check_may_handle()
        action = self.env['ir.actions.act_window']._for_xml_id(
            'ar_hr.action_retail_departure')
        abandonment = self.env.ref('ar_hr.departure_reason_absconded', raise_if_not_found=False)
        action['context'] = {
            'retail_absence_streak_id': self.id,
            'default_line_ids': [(0, 0, {
                'employee_id': self.employee_id.id,
                'reason_id': abandonment.id if abandonment else False,
                'departure_date': fields.Date.to_string(self.date_from - timedelta(days=1)),
                'note': _("Absent from %(first)s to %(last)s (%(days)s working days)",
                          first=self.date_from, last=self.date_to, days=self.day_count),
            })],
        }
        return action

    def action_leave(self):
        return self._open_wizard('leave')

    def action_errand(self):
        return self._open_wizard('mission')

    def _open_wizard(self, choice):
        self._check_may_handle()
        return {'type': 'ir.actions.act_window', 'res_model': 'retail.absence.streak.wizard',
                'view_mode': 'form', 'target': 'new',
                'name': _("Leave") if choice == 'leave' else _("Official errand"),
                'context': {'default_streak_id': self.id, 'default_choice': choice}}

    def _retail_reviews(self):
        """The absence reviews of the run's days that are still open to a decision."""
        self.ensure_one()
        Review = self.env['retail.absence.review']
        Review._retail_sync(employee_ids=self.employee_id.ids, date_from=self.date_from,
                                date_to=self.date_to)
        return Review.sudo().search([
            ('employee_id', '=', self.employee_id.id), ('date', '>=', self.date_from),
            ('date', '<=', self.date_to), ('state', '=', 'submitted')])


class RetailAbsenceStreakWizard(models.TransientModel):
    _name = 'retail.absence.streak.wizard'
    _description = 'Decide a Run of Absences'

    streak_id = fields.Many2one('retail.absence.streak', required=True, readonly=True)
    choice = fields.Selection([('leave', 'Leave'), ('mission', 'Official errand')],
                              required=True, readonly=True)
    leave_type_id = fields.Many2one('hr.leave.type', string="Leave type")
    reason = fields.Text()
    is_unpaid = fields.Boolean(compute='_compute_is_unpaid')
    unpaid_reason = fields.Selection(
        lambda self: self.env['hr.leave']._fields['retail_unpaid_reason'].selection,
        string="Reason for Unpaid Leave")

    @api.depends('leave_type_id')
    def _compute_is_unpaid(self):
        unpaid = self.env.ref('ar_leave.leave_type_unpaid', raise_if_not_found=False)
        for wizard in self:
            wizard.is_unpaid = bool(unpaid) and wizard.leave_type_id == unpaid

    def action_confirm(self):
        self.ensure_one()
        streak = self.streak_id
        streak._check_may_handle()
        if self.choice == 'leave':
            if not self.leave_type_id:
                raise UserError(_("Choose the leave type."))
            # sudo for the request itself: it is the employee's request, routed to their leave
            # manager like any other; who may ask for it was checked on the run.
            leave = self.env['hr.leave'].sudo().create({
                'employee_id': streak.employee_id.id,
                'holiday_status_id': self.leave_type_id.id,
                'request_date_from': streak.date_from,
                'request_date_to': streak.date_to,
                'name': self.reason or False,
                'retail_unpaid_reason': self.unpaid_reason if self.is_unpaid else False,
                'retail_unpaid_details': (self.reason or '').strip()[:200]
                if self.is_unpaid else False,
            })
            streak._retail_mark('leave', leave_id=leave.id)
            return {'type': 'ir.actions.act_window_close'}

        if not (self.reason or '').strip():
            raise UserError(_("Write the reason for the errand."))
        reviews = streak._retail_reviews()
        if not reviews:
            raise UserError(_("None of these absences is still open to a decision."))
        # Marked before the days move, as a departure is: an errand HR records judges them
        # again at once, the run is gone, and an open run with no days is taken away before it
        # could be marked as answered.
        streak._retail_mark('mission')
        # As the user, through the same paths and checks as one absence.
        reviews = reviews.with_env(self.env)
        reviews._check_not_own()
        reviews.write({'classification': 'mission', 'reason': self.reason})
        reviews.action_approve()
        return {'type': 'ir.actions.act_window_close'}


class RetailDepartureStreak(models.TransientModel):
    """A departure recorded from a run of absences answers that run."""
    _inherit = 'retail.departure'

    def action_confirm(self):
        # Marked before the departure runs, not after: recording it judges the days again, and
        # the days after the last one go -- with them the run, and an open run with no days
        # left is taken away before it could be marked as answered.
        streak_id = self.env.context.get('retail_absence_streak_id')
        if streak_id:
            streak = self.env['retail.absence.streak'].browse(streak_id).exists()
            if streak and streak.state == 'open' \
                    and streak.employee_id in self.line_ids.employee_id:
                streak._retail_mark('left')
        return super().action_confirm()


class RetailAttendanceDay(models.Model):
    """Absent two working days or more one after another is a plain absence, not one without
    permission, until HR decides.

    One day missed is an absence without permission. Two in a row say the person may have left, or
    be on leave or an errand nobody recorded, which is what the stopped-scanning rule already says
    about somebody with no shift: the whole run counts with the plain absence days, the first one
    included. The price is the same day and a half either way. HR's decision on a day, or on its review,
    stands over it. The run is absence_runs above; only its length differs from the task's."""
    _inherit = 'retail.attendance.day'

    # Read when shown: the days either side of it decide it, and they move on their own.
    absence_in_a_row = fields.Boolean(
        compute='_compute_absence_in_a_row', string="Absent Days in a Row",
        help="One of two working days or more missed one after another: an absence until HR "
             "decides, rather than an absence without permission.")

    @api.depends('state', 'date', 'employee_id')
    def _compute_absence_in_a_row(self):
        asked = self.filtered(
            lambda day: day.state == 'absent' and day.date and day.date >= NOVEMBER_RULES_FROM)
        in_a_row = asked._retail_days_in_a_row() if asked else set()
        for day in self:
            day.absence_in_a_row = (day.employee_id.id, day.date) in in_a_row

    def _retail_days_in_a_row(self):
        """{(employee id, date)} of the absences in a run long enough, around the days of self."""
        employees, dates = self.employee_id, self.mapped('date')
        margin = timedelta(days=RUN_MARGIN_DAYS)
        around = [
            ('employee_id', 'in', employees.ids),
            ('date', '>=', min(dates) - margin), ('date', '<=', max(dates) + margin)]
        rows = self.env['retail.attendance.day'].sudo().search_read(
            around, ['employee_id', 'date', 'state', 'hr_decision'], order='employee_id, date')
        excused = self.env['retail.absence.streak']._retail_excused(employees)
        by_employee = {}
        for row in rows:
            employee_id = row['employee_id'][0]
            by_employee.setdefault(employee_id, []).append(JudgedDay(row['date'], row['state']))
            if row['hr_decision'] in EXCUSED_DECISIONS:
                excused.setdefault(employee_id, set()).add(row['date'])
        in_a_row = set()
        for employee_id, days in by_employee.items():
            for _first, _last, run in absence_runs(days, excused.get(employee_id, ())):
                if len(run) >= PLAIN_ABSENCE_RUN_DAYS:
                    in_a_row.update((employee_id, date) for date in run)
        return in_a_row

    def _retail_absence_unexcused(self):
        """HR answering the review "without permission", or refusing it, decides the day. Until
        then a day in a run is a plain absence."""
        self.ensure_one()
        if self.state == 'absent' and self.deduction_days and not self.hr_decision:
            answered = self.sudo().absence_review_id.filtered(
                lambda review: review.state in ('approved', 'refused'))
            if 'unexcused' in answered.mapped('outcome'):
                return True
            if self.absence_in_a_row:
                return False
        return super()._retail_absence_unexcused()

    def _retail_undecided_run(self):
        """Whether the day's texts are the run's: a rostered day in one, charged, that HR has not
        answered. A stopped-scanning day says so in its own words."""
        self.ensure_one()
        return self.state == 'absent' and bool(self.deduction_days) and not self.hr_decision \
            and not self.stopped_scanning and self.absence_in_a_row \
            and not self._retail_absence_excused() and not self._retail_absence_unexcused()

    @api.depends('absence_in_a_row')
    def _compute_explanation(self):
        super()._compute_explanation()

    @api.depends('absence_in_a_row')
    def _compute_ladder_step(self):
        super()._compute_ladder_step()

    def _build_explanation(self):
        if self._retail_undecided_run():
            return _(
                "Rostered for this day with no approved leave and not one scan arrived, two "
                "working days or more in a row: it counts as an absence until HR decides. "
                "%(days)s days deducted: the day not worked and half a day's penalty.",
                days=self.deduction_days)
        return super()._build_explanation()

    def _retail_ladder_step(self):
        if self._retail_undecided_run():
            return _(
                "Absent several days in a row: %(days)s day(s) deducted", days=self.deduction_days)
        return super()._retail_ladder_step()
