import logging
from datetime import date, datetime, timedelta
from zoneinfo import ZoneInfo

from odoo import _, api, fields, models
from odoo.exceptions import UserError

from .changed import write_changed
from .day_memo import MEMO_KEY, close_memo

_logger = logging.getLogger(__name__)


def _whole_minutes(moment):
    """A naive UTC timestamp in whole minutes, floored: seconds never decide a minute charged."""
    return int((moment - datetime(1970, 1, 1)).total_seconds() // 60)

QUARTER_DAY = 0.25
HALF_DAY = 0.5
# The size that separates a quarter-day deduction from a half-day one, in minutes.
SEVERE_VIOLATION_MINUTES = 60
# Absence without permission: the day not worked and half a day's penalty, the labour regulation's
# item 6, on every day. HR took the half off from 21 November 2026 and put it back on every day, the
# past ones included. Two days or more in a row cost the same. The price says nothing about whether
# the absence was excused: _retail_absence_unexcused does.
ABSENCE_DEDUCTION_DAYS = 1.5
# The financial month the November rules began: somebody who stopped scanning is absent with no
# shift entered, two absences in a row are plain absences until HR decides, and time not worked
# is counted.
NOVEMBER_RULES_FROM = date(2026, 11, 21)


# The length of every branch shift: what a day nobody planned has to reach before HR may confirm it
# as a full day by hand.
FULL_DAY_HOURS = 9
# The days the lateness ladder ran on: covered by the balance, a warning, or a deduction, and not a
# forgotten punch, which climbs a ladder of its own. The "Lateness and deductions" tab, the cycle
# board's tab and the month's totals all read this one definition: the tab used to be "warning,
# deduction or review", which listed every forgotten punch a second time.
LATE_DAY_DOMAIN = [('missing_punch', '=', False),
                   ('state', 'in', ('permission', 'warning', 'deduction'))]
# Arrived after the grace period, as the day's own judgment decided it: whole minutes, strictly
# past the grace, a first-half errand excusing it. Every screen that COUNTS late arrivals reads
# this one flag. They used to decide it four ways -- any late minute, minutes past the grace,
# a ladder state, a live comparison to the second -- and one person scanning at 09:10 with fifteen
# minutes' grace was late on the analytics and on time on the monthly report.
LATE_ARRIVAL_DOMAIN = [('late_arrival', '=', True)]

# The first day each rule was applied (house rule 8): the lateness regulation, absence. A period
# before that has nothing to be compared with: set against it, a rule starting reads as a jump in
# behaviour. On 21 November 2026 the November rules began at once (NOVEMBER_RULES_FROM).
RULE_FROM = {'regulation': date(2026, 9, 21), 'november': NOVEMBER_RULES_FROM}
RULE_OF_MEASURE = {
    'late': 'regulation', 'late_minutes': 'regulation', 'early': 'regulation',
    'missing': 'regulation', 'warnings': 'regulation',
    'absent': 'november', 'absent_unexcused': 'november', 'motammem': 'november',
    'attendance_deduction_days': 'november', 'deduction_days': 'november',
}

# What a day can come out as. The automatic judgment kept beside HR's own decision
# (auto_state) reads from the same list.
DAY_STATES = [('ok', 'Within the rules'),
              ('permission', 'Covered by a permission'),
              ('warning', 'Warning'),
              ('deduction', 'Deduction'),
              ('rest', 'Rest day'),
              ('leave', 'On approved leave'),
              ('absent', 'Absent'),
              ('review', 'Needs review'),
              ('awaiting_device', 'Waiting for the terminal'),
              ('mission', 'On an official errand'),
              # Only on a row kept to show the days in order: nothing scanned, nothing planned
              # (retail_attendance_day_gaps.py).
              ('none', 'No shift or scan')]


class RetailAttendanceDay(models.Model):
    """One employee, one working day: what was expected, what happened, and what it costs.

    WHY THIS IS A STORED RECORD AND NOT A COMPUTED FIELD ON hr.attendance
    ---------------------------------------------------------------------
    Three reasons, and each of them would have forced the design here eventually:

    * A day is not an attendance record. A split shift produces two attendance records and one
      day, and a missing check-out produces a day with no attendance record at all -- which is
      exactly the case that carries a penalty. Hanging the calculation off hr.attendance would
      make the most important case invisible.

    * The answer depends on history. Whether today is a warning or a half-day deduction depends on
      how many violations came before it and how much permission balance is left, so the days must
      be evaluated in order and each one must remember what it decided. A recompute-on-read field
      cannot do that without re-deriving the whole year on every page load.

    * These numbers end up in somebody's pay. A stored row can be looked at, argued with, and
      corrected by a named person; a computed field silently changes when the rules change, and
      last month's payslip stops agreeing with the screen that justified it.

    THE RULES, AS HR GAVE THEM
    --------------------------
    Up to 15 minutes late costs nothing. Past that, every lateness or early leaving takes an hour
    out of a monthly balance of four -- automatically, or against a permission requested in
    advance. Once the balance cannot cover the next one: the first violation is a warning, after
    that under an hour costs a quarter day and an hour or more costs a half day. A day with only
    one scan is a forgotten punch: a warning the first time, a quarter day the second and half a
    day from the third, counted month by month.

    Every one of those numbers lives on retail.branch.policy, not here. This file knows the
    shape of the rule; the branch record knows the values, so one branch can be given a different
    grace period without touching Python and without changing anyone else's.
    """
    _name = 'retail.attendance.day'
    # Its «الفروع» side panel lists every branch (ar_hr, retail_branch_panel).
    _retail_branch_panel_fields = ('department_id',)
    _inherit = ['retail.dated.branch.mixin']
    _description = 'Attendance Day'
    _order = 'date desc, employee_id'
    _rec_name = 'display_name'
    _retail_branch_date = 'date'

    # restrict: these days are what payroll deducted; deleting the employee instead of archiving
    # them must not take the evidence of their pay with it.
    employee_id = fields.Many2one('hr.employee', required=True, ondelete='restrict', index=True)
    date = fields.Date('Shift Day', required=True, index=True)
    department_id = fields.Many2one(
        'hr.department', compute='_compute_retail_dated_branch', store=True, index=True,
        readonly=True, string='Branch',
        help="The branch the employee belonged to on this record's own date, not the one they"
             " are in today: a transfer leaves the past where it happened.")
    policy_id = fields.Many2one('retail.branch.policy', readonly=True)

    # ------------------------------------------------------------------ expected
    shift_type_id = fields.Many2one('retail.shift.type', readonly=True)
    expected_start = fields.Datetime(readonly=True)
    expected_end = fields.Datetime(readonly=True)
    expected_hours = fields.Float(readonly=True)
    shift_source = fields.Selection(
        [('roster', 'Roster'), ('fixed', 'Fixed branch shift'), ('rest', 'Rest day'),
         ('unset', 'Not rostered'), ('nopolicy', 'No branch policy'),
         ('matched', 'Allowed shift matched by the scans')],
        readonly=True,
        help="Where the expected shift came from. 'Not rostered' means nobody has said what this "
             "employee was supposed to work, so nothing is judged and nothing is deducted.")

    # ------------------------------------------------------------------ actual
    attendance_ids = fields.One2many(
        'hr.attendance', 'retail_day_id', readonly=True)
    actual_check_in = fields.Datetime(readonly=True)
    actual_check_out = fields.Datetime(readonly=True)
    worked_hours = fields.Float(readonly=True)
    punch_count = fields.Integer(readonly=True)

    # ------------------------------------------------------------------ verdict
    late_minutes = fields.Integer(readonly=True, help="Minutes after the shift start, before grace.")
    late_arrival = fields.Boolean(
        readonly=True, index=True, string="Late Past the Grace",
        help="Arrived after the grace period, as this day was judged. A first-half errand "
             "excuses it.")
    early_leave_minutes = fields.Integer(
        readonly=True, help="Minutes before the shift end, before grace.")
    late_forgiven = fields.Boolean(
        readonly=True, string="Lateness Made Up",
        help="Arrived late past the grace period but worked the full day (9 hours, 8 for "
             "accountants and administration) and did not leave before the shift's end, so the "
             "lateness is not charged. The minutes late stay recorded.")
    excess_minutes = fields.Integer(
        readonly=True, string="Counted Minutes",
        help="The lateness the rules act on: the whole time from the official start once it went "
             "past the grace period. Leaving early is not in it any more: that is the time not "
             "worked («المتمم»). Days judged before then hold the early leaving too.")
    # «المتمم»: the minutes at the end of the day owed that were not worked. On a shift day the
    # shift's end less the last check-out; on a day with no shift the full day less the time worked.
    # Nothing inside the grace, the whole time past it. Paid back as time, by the minute (ar_payroll
    # «وقت متمم»): never the permission balance, a warning or a share of a day. No index: it is only
    # summed over (employee, date) ranges, which the unique (employee_id, date) index already
    # serves.
    motammem_minutes = fields.Integer(
        readonly=True, string="Time Not Worked (min)",
        help="On a day with a shift, the minutes between the check-out and the shift's "
             "end; on a day with no shift, the minutes short of the full working day. Nothing "
             "inside the grace period; past it, the whole time. Deducted from pay by the minute.")

    missing_punch = fields.Boolean(
        readonly=True,
        help="The employee scanned on this day but no complete check-in and check-out could be "
             "formed. Treated as a forgotten punch, which carries its own escalation.")
    permission_used = fields.Boolean(readonly=True)
    permission_kind = fields.Selection(
        [('late', 'Late arrival'), ('early', 'Early departure'), ('both', 'Both')], readonly=True)
    permission_minutes_charged = fields.Integer(
        readonly=True, string="Balance Charged (minutes)",
        help="What this day took out of the month's permission balance. Zero when it took "
             "nothing. Days judged before the balance was counted in minutes were given one "
             "hour per permission when it changed.")
    permission_uncovered_minutes = fields.Integer(
        readonly=True, string="Not Covered (minutes)",
        help="The minutes the balance could not cover once it ran short: it gave what it had left "
             "and these are what the violation is measured on. Zero when the balance covered "
             "the whole day or gave nothing at all.")
    permission_requested = fields.Boolean(
        readonly=True, string="Requested In Advance",
        help="An approved request covered this day. The balance is charged the same either way; "
             "this only records how the permission was used.")
    permission_balance_left = fields.Integer(
        readonly=True,
        help="Minutes of permission left that month after this day was counted. Days judged "
             "before the balance was counted in minutes hold a count of permissions here.")

    state = fields.Selection(DAY_STATES, default='ok', readonly=True, index=True)
    # The colour of the day on the employee's attendance calendar: green in order, yellow a warning,
    # red a deduction or an absence, blue covered, grey rest.
    calendar_color = fields.Integer(compute='_compute_calendar_color')
    violation_sequence = fields.Integer(
        readonly=True,
        help="Which violation this was inside the reset window. The first is a warning; later ones "
             "carry a deduction.")
    deduction_days = fields.Float(
        readonly=True, help="Portion of a day's pay to deduct. Zero for a warning.")

    def _retail_disciplinary_days(self):
        """The portion of this day's deduction that is a penalty, not pay withheld for work not
        performed -- what Labour Law 14/2025's five-day monthly cap on disciplinary deductions
        actually counts.

        An absence charges the wage for a day nothing was worked, which is compensation rather
        than punishment and sits outside the cap. The half a day on top of it is the penalty. A forgotten-punch or lateness violation has no such
        split -- state='deduction' IS the penalty, all of it. Every other state deducts nothing.
        """
        self.ensure_one()
        if self.state == 'absent':
            return max(self.deduction_days - 1.0, 0.0)
        if self.state == 'deduction':
            return self.deduction_days
        return 0.0

    def _retail_absence_excused(self):
        """Whether HR accepted this absence: its decision on the day, or the absence review it
        approved. Both are leave's (ar_leave answers); without it nobody can excuse one."""
        self.ensure_one()
        return False

    def _retail_absence_unexcused(self):
        """Whether this day is an absence without permission: the one place that says so.

        Every absence nobody in HR accepted, whether the system judged it or HR by hand, read from
        the decision and never from the price. Somebody who stopped scanning stays a plain absence until HR decides. An absence held on a roster the branch never confirmed is neither yet, and
        nothing is deducted for it."""
        self.ensure_one()
        return self.state == 'absent' and bool(self.deduction_days) \
            and not self._retail_absence_excused() \
            and not (self.stopped_scanning and not self.hr_decision)

    # ------------------------------------------------------------------ the monthly close There is
    # deliberately NO approval state on this figure, and the absence is the design. It briefly had
    # one -- proposed, approved, waived -- on the reasoning that money leaving somebody's pay should
    # carry a signature. HR corrected that: HR owns the attendance policy (the grace period, the
    # monthly permission balance, the escalation from warning to a quarter day to a half day), so
    # computing lateness against it APPLIES AN APPROVED POLICY rather than taking a new decision.
    # Asking HR to approve the output of HR's own rule is a signature with no judgement in it, and it
    # produced a 948-day queue nobody had time to clear -- which is the very failure the approval was
    # meant to prevent. What was genuinely missing is here instead: a record of who closed the month
    # and when, and a point after which the figures stop moving. Overtime keeps its two signatures
    # because it is the opposite case -- a fresh judgement about whether a branch needed those hours,
    # which no policy decides in advance.
    close_id = fields.Many2one(
        'retail.attendance.month.close', readonly=True, copy=False, index=True,
        ondelete='set null', string="Closed In",
        help="The monthly close that fixed this day. Once set, the rules no longer recalculate "
             "it: the figure has gone to payroll and must not move underneath it.")
    is_closed = fields.Boolean(
        compute='_compute_is_closed', store=True, string="Month Closed",
        help="True once the month covering this day has been closed by HR.")

    # ------------------------------------------------------------------ the sentence Built when it
    # is read, not stored when it is calculated. It was a stored Text holding a rendered sentence,
    # which meant the language was fixed at calculation time: 1657 rows sat in English and no amount
    # of translating the catalogue could reach them, because the words had already been baked in.
    # Worse, a closed month is never recalculated, so those rows would have stayed English
    # permanently. What is stored instead is the evidence the sentence is made of -- the minutes,
    # the sequence number, why a permission was refused, which step was charged. Those are facts
    # about the day and do not change with who is reading. The sentence is assembled from them on
    # every read, in the reader's own language. The policy numbers the sentence quotes are stamped
    # onto the day rather than read live from the policy, and that is the point of the split rather
    # than an oversight: if HR widens the grace period next month, an old day must keep saying the
    # grace period it was actually judged against. Render-on-read fixes the language; it must not
    # make the history follow today's settings.
    grace_minutes_applied = fields.Integer(
        readonly=True, string="Grace Applied",
        help="The grace period in force when this day was judged.")
    permission_balance_applied = fields.Integer(
        readonly=True, string="Monthly Balance Applied (minutes)",
        help="The monthly permission balance in force when this day was judged.")
    permissions_allowed = fields.Integer(
        readonly=True, string="Monthly Permissions Allowed",
        help="Only on days judged when permissions were counted rather than measured in minutes.")
    permission_limit_applied = fields.Integer(
        readonly=True, string="Permission Limit Applied",
        help="Only on days judged when a single permission was capped in length.")
    permission_refusal = fields.Selection(
        [('no_balance', 'The allowance for the month was used up'),
         ('too_long', 'Longer than one permission can cover'),
         ('two_in_a_day', 'Late arrival and early departure on the same day'),
         ('needs_request', 'No permission was requested in advance')],
        readonly=True, string="Why No Permission",
        help="Why a permission did not cover this day. Stored as a reason rather than as a "
             "sentence, so it can be read back in any language.")
    deduction_step = fields.Selection(
        [('quarter', 'A quarter of a day'),
         ('half', 'Half a day'),
         ('actual', 'The actual time lost')],
        readonly=True, string="Deduction Step",
        help="Which rung of the escalation was charged. Kept because the wording depends on it "
             "and the policy behind it can change later.")

    explanation = fields.Text(
        compute='_compute_explanation', string="Why",
        help="Why this day ended up in this state, in the words a person can repeat back to the "
             "employee. Built from the stored evidence each time it is read.")

    # Carried here as well as on the overtime records because this is the screen HR reads a
    # month from, and an employee with no job position is being measured with a placeholder
    # classification behind them. Related and unstored: it is a fact about the employee right now,
    # and a stored copy would keep saying "missing" after HR filled it in.
    # Computed rather than stored so a mission recorded or corrected after the day was built is
    # never stale: it always reads today.retail.attendance.mission, not what was true when the
    # cron last ran. Shown even on a day whose state ended up 'ok' or a genuine deduction, since a
    # half-day errand only excuses the end of the day it covers and the other end can still carry
    # its own lateness -- the mission stays visible either way.
    mission_id = fields.Many2one(
        'retail.attendance.mission', compute='_compute_mission_id', string="Official Errand")

    # Owner's rule: a branch that missed its 24-hour roster deadline gets last week's pattern copied
    # forward rather than being left with no plan at all, but nothing is deducted against a schedule
    # the branch itself never confirmed -- see retail.shift.roster.is_temporary, which this reads
    # and mirrors onto the day it produced.
    roster_unapproved = fields.Boolean(
        readonly=True, string="Roster Not Yet Confirmed",
        help="This day was judged against a shift the system copied from last week because no "
             "roster was entered in time, not one HR entered. Any deduction it would otherwise "
             "carry is held back until HR confirm the week.")

    @api.depends('employee_id', 'date')
    def _compute_mission_id(self):
        # Every errand that could cover any of these days in one search, matched in memory -- the
        # same answer _for_day gives one day at a time (the first in the model's order), without a
        # query a row.
        dated = self.filtered(lambda d: d.employee_id and d.date)
        missions = self.env['retail.attendance.mission'].sudo().search([
            ('employee_id', 'in', dated.employee_id.ids), ('state', '=', 'recorded'),
            ('date_from', '<=', max(dated.mapped('date'))),
            ('date_to', '>=', min(dated.mapped('date'))),
        ]) if dated else self.env['retail.attendance.mission']
        by_employee = {}
        for mission in missions:
            by_employee.setdefault(mission.employee_id.id, []).append(mission)
        for day in self:
            day.mission_id = next(
                (m for m in by_employee.get(day.employee_id.id, ())
                 if m.date_from <= day.date <= m.date_to), False) if day in dated else False

    # Read through the employee in sudo, as a related field is: a role may read the day and
    # not the employee's version, which holds the job.
    job_id = fields.Many2one(related='employee_id.job_id', string="Job Position")
    job_position_missing = fields.Boolean(
        related='employee_id.retail_overtime_job_unset', readonly=True,
        string="Job Position Missing",
        help="This employee has no job position, so anything derived from their job title -- the "
             "overtime rate in particular -- is running on a default. Review once HR's staff list "
             "arrives.")

    # ------------------------------------------------------------------ the forgotten scan A day
    # that is here BECAUSE somebody scanned has no attendance record to show for it, so every
    # "actual" field above it is empty and the screen says nothing about what actually happened.
    # These two say it: when the reader saw them, and how many times. They are what turns "you were
    # deducted a quarter day" into a sentence HR can check. Computed, never stored. The scans belong
    # to the day only through the shift-day rule, which depends on the roster and on the branch
    # policy, and both of those get corrected -- a stored copy would keep pointing at yesterday's
    # answer. There are 46 of these days in the live database, and the compute is batched per
    # employee, so this costs one search per person on screen rather than one per row.
    unpaired_scan_time = fields.Datetime(
        compute='_compute_unpaired_scans', string="Scanned At",
        help="The first scan recorded on this day that never became an attendance record.")
    unpaired_scan_count = fields.Integer(
        compute='_compute_unpaired_scans', string="Scans",
        help="How many scans were recorded on this day without forming a pair. Usually one -- "
             "somebody scanned in and never scanned out.")

    _employee_day_unique = models.Constraint(
        'unique (employee_id, date)',
        "This employee already has an attendance day for that date.",
    )

    # depends_context('lang') is what makes this worth doing: the same row renders in Arabic for
    # one reader and English for another, which a stored string can never do.
    @api.depends_context('lang')
    def _retail_no_shift_explanation(self):
        """A day nobody rostered, short of a full day past the grace period: the time short goes
        the way a lateness does -- the permission balance, then a warning, then a quarter or half
        of a day."""
        self.ensure_one()
        hours = '%g' % self.employee_id._retail_full_day_hours()
        if self.state == 'permission':
            return _("No shift is assigned for this day, so it is measured against a full "
                     "%(hours)s-hour day: %(short)s minutes short, taken from the monthly "
                     "permission balance. %(left)s minutes of it are left and nothing is "
                     "deducted.", hours=hours, short=self.excess_minutes,
                     left=self.permission_balance_left)
        if self.state == 'warning':
            outcome = _("a warning, nothing deducted")
        else:
            outcome = _("%(amount)s of a day deducted", amount=self._retail_step_amount())
        if self.permission_minutes_charged:
            return _("No shift is assigned for this day, so it is measured against a full "
                     "%(hours)s-hour day: %(short)s minutes short. The %(charged)s minutes left "
                     "in the monthly permission balance were taken, and the other %(rest)s "
                     "minutes are violation no. %(n)s this month: %(outcome)s.",
                     hours=hours, short=self.excess_minutes,
                     charged=self.permission_minutes_charged,
                     rest=self.permission_uncovered_minutes, n=self.violation_sequence,
                     outcome=outcome)
        return _("No shift is assigned for this day, so it is measured against a full "
                 "%(hours)s-hour day: %(short)s minutes short with the monthly permission balance "
                 "used up, so this is violation no. %(n)s this month: %(outcome)s.",
                 hours=hours, short=self.excess_minutes, n=self.violation_sequence,
                 outcome=outcome)

    @api.depends('state', 'shift_source', 'missing_punch', 'excess_minutes', 'violation_sequence',
                 'permission_balance_left', 'permission_refusal', 'deduction_step',
                 'grace_minutes_applied', 'permissions_allowed', 'permission_limit_applied',
                 'permission_minutes_charged', 'permission_balance_applied',
                 'permission_requested', 'roster_unapproved', 'deduction_days',
                 'permission_uncovered_minutes', 'full_day_confirmed_by', 'hr_decision',
                 'hr_decision_reason', 'hr_decision_by', 'motammem_minutes',
                 'early_leave_minutes', 'late_forgiven', 'late_minutes', 'stopped_scanning')
    def _compute_explanation(self):
        for day in self:
            text = day._build_explanation()
            if day.late_forgiven and day.state == 'ok':
                text = _("Arrived %(late)s minutes late, past the %(grace)s minute grace period, "
                         "but worked the full %(hours)s-hour day and stayed to the end of the "
                         "shift, so the lateness is not charged.",
                         late=day.late_minutes, grace=day.grace_minutes_applied,
                         hours='%g' % day.employee_id._retail_full_day_hours())
            if day.motammem_minutes:
                # On a day otherwise in order the time not worked is the whole story; beside a
                # lateness it is said after it.
                motammem = day._retail_motammem_explanation()
                text = motammem if day.state == 'ok' or not text else "%s %s" % (text, motammem)
            day.explanation = text

    def _retail_motammem_explanation(self):
        self.ensure_one()
        if self.shift_source == 'unset':
            return _("No shift is assigned for this day, so it is measured against a full "
                     "%(hours)s-hour day: %(minutes)s minutes short, past the %(grace)s minute "
                     "grace period. They are deducted from pay as time not worked, by the "
                     "minute, not from the permission balance.",
                     hours='%g' % self.employee_id._retail_full_day_hours(),
                     minutes=self.motammem_minutes, grace=self.grace_minutes_applied)
        # What an approved permission to leave early took off is the rest of the early minutes.
        covered = self.early_leave_minutes - self.motammem_minutes
        if covered > 0:
            return _("Left %(early)s minutes before the end of the shift, past the %(grace)s "
                     "minute grace period. An approved permission covers %(covered)s of them; "
                     "the other %(minutes)s are deducted from pay as time not worked, by the "
                     "minute, not from the permission balance.",
                     early=self.early_leave_minutes, grace=self.grace_minutes_applied,
                     covered=covered, minutes=self.motammem_minutes)
        return _("Left %(minutes)s minutes before the end of the shift, past the %(grace)s "
                 "minute grace period. They are deducted from pay as time not worked, by the "
                 "minute, not from the permission balance.",
                 minutes=self.early_leave_minutes, grace=self.grace_minutes_applied)

    def _permission_refusal_text(self):
        self.ensure_one()
        if self.permission_refusal == 'too_long':
            return _("a single permission covers at most %(limit)s minutes",
                     limit=self.permission_limit_applied)
        if self.permission_refusal == 'two_in_a_day':
            return _("a late arrival and an early departure on the same day cannot both be "
                     "covered")
        if self.permission_refusal == 'needs_request':
            return _("permissions have to be requested in advance and none was recorded")
        return _("the permission balance for this month cannot cover it")

    def _build_explanation(self):
        """Assemble the sentence from what was stored. One branch per outcome, same as before."""
        self.ensure_one()
        if self.state == 'rest':
            return _("A rest day. Nothing is expected and nothing is counted.")
        if self.state == 'leave':
            return _("On approved leave. Nothing is expected and nothing is deducted.")
        if self.state == 'mission':
            return _("On an official errand. Nothing is deducted.")
        if self.state == 'absent' and self.roster_unapproved:
            return _("Rostered for this day and not one scan arrived, but on last week's roster, "
                     "which the system copied because no roster was entered in time: nothing is "
                     "deducted until HR confirm the week.")
        if self.state == 'absent' and self._retail_absence_excused():
            return _("Absent with permission, approved by HR, and no leave balance left to cover "
                     "it: only the day not worked is deducted (%(days)s day), with no penalty.",
                     days=self.deduction_days)
        if self.state == 'absent' and self.stopped_scanning and not self.hr_decision:
            # The one day is the stopped-scanning rule's: nobody approved anything, and it read
            # "absent with permission, approved by HR".
            return _("No shift was entered for this day and not one scan arrived, two days or "
                     "more in a row: it counts as an absence until HR decides what the person was "
                     "doing. Only the day not worked is deducted (%(days)s day), with no "
                     "penalty.", days=self.deduction_days)
        if self.state == 'absent' and not self._retail_disciplinary_days():
            return _("Rostered for this day with no approved leave, and not one scan arrived "
                     "before the shift ended: absence without permission. Only the day not worked "
                     "is deducted (%(days)s day), with no penalty.", days=self.deduction_days)
        if self.state == 'absent':
            return _("Rostered for this day with no approved leave, and not one scan arrived "
                     "before the shift ended: absence without permission, %(days)s days deducted "
                     "-- the day not worked and half a day's penalty.",
                     days=self.deduction_days)
        if self.state == 'awaiting_device':
            return _("Rostered for this day and their scans have not all arrived, but the branch "
                     "terminal has not delivered this day yet: it has not been heard from since "
                     "the shift ended, or it recorded nobody's scan all day. Nothing is judged "
                     "and nothing is deducted until the terminal delivers.")
        if self.state == 'review' and self.roster_unapproved:
            return _("No approved roster for this day: the shift shown is last week's, copied by "
                     "the system because no roster was entered in time. Check-in and check-out "
                     "are read from the scans themselves, and nothing is judged or deducted. If "
                     "the full %(hours)s hours were worked, HR confirms the day by hand.",
                     hours='%g' % self.employee_id._retail_full_day_hours())
        if self.state == 'ok' and self.employee_id.sudo().retail_check_in_only:
            return _("Check-in only: their scan on this day is the day, present in full. Nothing "
                     "is deducted.")
        if self.state == 'ok' and self.full_day_confirmed_by:
            return _("No approved roster for this day; %(name)s confirmed it by hand as a full "
                     "day worked. Nothing is deducted.", name=self.full_day_confirmed_by.name)
        if self.state == 'review' and self.shift_source in ('roster', 'fixed', 'matched'):
            return _("Rostered for this day, but no terminal had this employee's number then, so "
                     "no scan of theirs could have arrived. Nothing is judged and nothing is "
                     "deducted until HR decides the day.")
        if self.shift_source == 'unset' and self.state in ('permission', 'warning', 'deduction') \
                and not self.missing_punch:
            return self._retail_no_shift_explanation()
        if self.state == 'review':
            return _("No shift is assigned for this day, so lateness cannot be measured. Enter "
                     "the shift in the roster and rebuild -- nothing has been deducted. If the "
                     "full %(hours)s hours were worked, HR may confirm the day by hand instead.",
                     hours='%g' % self.employee_id._retail_full_day_hours())

        if self.missing_punch:
            if self.state == 'warning':
                return _("Only one scan was recorded on this day, so no attendance could be "
                         "formed. First occurrence, so this is a warning.")
            return _("Only one scan was recorded on this day. This has now happened %(n)s times, "
                     "so %(amount)s of a day is deducted.", n=self.violation_sequence,
                     amount=_("half") if self.deduction_step == 'half' else _("a quarter"))

        if self.state == 'ok' and self.mission_id.mission_type == 'half':
            return _("Half of the day on an official errand, and the other half within the "
                     "%(grace)s minute grace period.", grace=self.grace_minutes_applied)
        if self.state == 'ok':
            return _("Within the %(grace)s minute grace period.",
                     grace=self.grace_minutes_applied)

        if self.state == 'permission':
            # A day judged while permissions were still counted has no monthly balance stamped on
            # it, and its figures mean a count of permissions, not minutes.
            if not self.permission_balance_applied:
                return _("%(minutes)s minutes outside the shift, covered by a permission. "
                         "%(left)s of %(total)s left this month.",
                         minutes=self.excess_minutes, left=self.permission_balance_left,
                         total=self.permissions_allowed)
            if self.permission_requested:
                return _("%(minutes)s minutes outside the shift, covered by the permission "
                         "requested in advance. %(charged)s minutes taken from the balance, "
                         "%(left)s of %(total)s minutes left this month.",
                         minutes=self.excess_minutes, charged=self.permission_minutes_charged,
                         left=self.permission_balance_left, total=self.permission_balance_applied)
            return _("%(minutes)s minutes outside the shift, taken from the permission balance "
                     "automatically: %(charged)s minutes charged, %(left)s of %(total)s minutes "
                     "left this month.",
                     minutes=self.excess_minutes, charged=self.permission_minutes_charged,
                     left=self.permission_balance_left, total=self.permission_balance_applied)

        if self.permission_uncovered_minutes and self.state in ('warning', 'deduction'):
            return self._partial_permission_explanation()

        why = self._permission_refusal_text()
        if self.state == 'warning':
            return _("%(minutes)s minutes outside the shift and %(why)s. First occurrence, so "
                     "this is a warning and nothing is deducted.",
                     minutes=self.excess_minutes, why=why)

        if self.state == 'deduction':
            if self.deduction_step == 'actual':
                return _("%(minutes)s minutes outside the shift and %(why)s. Violation number "
                         "%(n)s, charged as the actual time lost.",
                         minutes=self.excess_minutes, why=why, n=self.violation_sequence)
            severe = self.deduction_step == 'half'
            return _("%(minutes)s minutes outside the shift and %(why)s. Violation number %(n)s, "
                     "%(size)s, so %(amount)s of a day is deducted.",
                     minutes=self.excess_minutes, why=why, n=self.violation_sequence,
                     size=self._retail_step_size(),
                     amount=_("half") if severe else _("a quarter"))
        return False

    def _partial_permission_explanation(self):
        """The balance ran short partway through the day: what it gave, and what the rest cost."""
        self.ensure_one()
        given = _("%(minutes)s minutes outside the shift: the last %(charged)s minutes of this "
                  "month's permission balance were taken, and the remaining %(uncovered)s minutes "
                  "are a violation.", minutes=self.excess_minutes,
                  charged=self.permission_minutes_charged,
                  uncovered=self.permission_uncovered_minutes)
        if self.state == 'warning':
            outcome = _("First occurrence, so this is a warning and nothing is deducted.")
        elif self.deduction_step == 'actual':
            outcome = _("Violation number %(n)s, charged as the actual time lost.",
                        n=self.violation_sequence)
        else:
            severe = self.deduction_step == 'half'
            outcome = _("Violation number %(n)s, %(size)s, so %(amount)s of a day is deducted.",
                        n=self.violation_sequence,
                        size=self._retail_step_size(),
                        amount=_("half") if severe else _("a quarter"))
        return "%s %s" % (given, outcome)

    @api.depends('close_id', 'close_id.state')
    def _compute_is_closed(self):
        for day in self:
            day.is_closed = bool(day.close_id) and day.close_id.state == 'closed'

    @api.depends('employee_id', 'date')
    def _compute_display_name(self):
        # The name through sudo: a day filed under a branch ticked in the switcher can belong to
        # somebody since moved to a branch that is not, whom Odoo's own rule hides.
        for day in self:
            day.display_name = "%s - %s" % (day.employee_id.sudo().name or '', day.date or '')

    # ------------------------------------------------------------------ building

    @api.model
    def _cron_build_days(self, employee_ids=None, date_from=None, date_to=None):
        """Recalculate attendance days from the attendance records and the roster.

        Deliberately rebuilds rather than patches. Every input -- the roster, the policy, the
        attendance records themselves -- can be corrected after the fact, and a rule that only ever
        appended would leave yesterday's answer standing after the reason for it was withdrawn.
        Rebuilding from the sources means a correction is always one re-run away.
        """
        Attendance = self.env['hr.attendance'].sudo()
        date_from = fields.Date.to_date(date_from) if date_from else None
        date_to = fields.Date.to_date(date_to) if date_to else None
        # The days are shift days, the timestamps UTC. Read a day either side and keep only the
        # days asked for: "check_in <= date_to" meant midnight UTC, so the last day of every range
        # was judged with none of its attendance -- a forgotten punch, frozen by the month close.
        domain = [('check_out', '!=', False)]
        if employee_ids is not None:
            domain.append(('employee_id', 'in', list(employee_ids)))
        if date_from:
            domain.append(('check_in', '>=', datetime.combine(
                date_from - timedelta(days=1), datetime.min.time())))
        if date_to:
            domain.append(('check_in', '<', datetime.combine(
                date_to + timedelta(days=2), datetime.min.time())))

        attendances = Attendance.search(domain, order='employee_id, check_in')
        punches = self._pending_scan_days(
            employee_ids, date_from and date_from - timedelta(days=1),
            date_to and date_to + timedelta(days=2))

        # employee -> shift day -> the attendance records belonging to it
        buckets = {}
        settings = self.env['retail.attendance.punch']._pairing_settings()
        for attendance in attendances:
            employee = attendance.employee_id
            day = attendance.retail_shift_day
            if not day:
                day = attendance.check_in.replace(tzinfo=ZoneInfo('UTC')) \
                    .astimezone(settings['tz']).date()
            buckets.setdefault(employee, {}).setdefault(day, Attendance.browse())
            buckets[employee][day] |= attendance
        for employee, days in punches.items():
            for day in days:
                buckets.setdefault(employee, {}).setdefault(day, Attendance.browse())
        for employee, days in self._retail_roster_scheduled_days(
                employee_ids, date_from, date_to).items():
            for day in days:
                buckets.setdefault(employee, {}).setdefault(day, Attendance.browse())
        for employee, days in self._retail_fixed_scheduled_days(
                employee_ids, date_from, date_to).items():
            for day in days:
                buckets.setdefault(employee, {}).setdefault(day, Attendance.browse())
        # An official errand can cover a day with no scan and no roster entry at all -- a full-day
        # errand needs neither -- so without this the day is never even considered and no verdict
        # is ever recorded for it.
        for employee, days in self.env['retail.attendance.mission']._retail_days_covered(
                employee_ids, date_from, date_to).items():
            for day in days:
                buckets.setdefault(employee, {}).setdefault(day, Attendance.browse())
        for days in buckets.values():
            for day in [d for d in days if (date_from and d < date_from)
                        or (date_to and d > date_to)]:
                del days[day]
        buckets = {employee: days for employee, days in buckets.items() if days}
        dropped = self._retail_drop_days_outside_employment(
            employee_ids, date_from, date_to, buckets)
        unsourced = self._retail_add_stored_days(
            employee_ids, date_from, date_to, buckets, dropped)
        unsourced = {(record.employee_id.id, record.date) for record in unsourced}

        summary = {'employees': len(buckets), 'days': 0, 'warnings': 0, 'deductions': 0,
                   'permissions': 0, 'ok': 0, 'review': 0, 'deducted_days': 0.0, 'closed': 0}
        isolate = self.env.context.get('retail_isolate_employees')
        memo = {}
        judging = self.with_context({MEMO_KEY: memo})
        try:
            for employee, days in buckets.items():
                if not isolate:
                    judging._build_for_employee(employee, days, settings, summary, unsourced)
                    continue
                try:
                    with self.env.cr.savepoint():
                        judging._build_for_employee(employee, days, settings, summary,
                                                    unsourced)
                except Exception:                                       # noqa: BLE001
                    # A rolled-back savepoint leaves the ORM cache holding what was undone.
                    self.env.invalidate_all()
                    summary.setdefault('failed', []).append(employee.id)
                    _logger.exception("retail attendance days: employee %s could not be "
                                      "judged", employee.id)
        finally:
            close_memo(memo)

        _logger.info(
            "retail attendance days: %(employees)s employees, %(days)s days -- %(ok)s within "
            "the rules, %(permissions)s on permission, %(warnings)s warnings, %(deductions)s "
            "deductions totalling %(deducted_days).2f days, %(review)s to review, "
            "%(closed)s left alone because their month is closed", summary)
        return summary

    @api.model
    def _retail_rejudge_from(self, employees, first, last=None):
        """Judge these employees' days again, from the day before `first` to the end of the
        financial month holding `last`.

        Not just the days that changed: whether a day spends the permission balance or becomes a
        violation depends on what the earlier days of the month already spent, so a day that moves
        changes every day after it up to the 20th. Judging the changed day alone left the next
        lateness a deduction where it had become a warning, until the hourly run.
        """
        if not employees or not first:
            return None
        _cycle_start, cycle_end = self.env.company._retail_financial_month(last or first)
        return self.sudo()._cron_build_days(
            employee_ids=employees.ids, date_from=first - timedelta(days=1),
            date_to=cycle_end + timedelta(days=1))

    def _pending_scan_days(self, employee_ids, date_from, date_to):
        """Days where the employee scanned but no attendance was produced -- forgotten punches.

        Read from the raw punches rather than from hr.attendance, because the whole point is that
        hr.attendance has nothing to show for these days. Without this the most common real fault
        in the data -- 18% of scan days hold a single scan -- would be invisible in the one report
        meant to surface it.
        """
        Punch = self.env['retail.attendance.punch'].sudo()
        settings = Punch._pairing_settings()
        domain = [('state', 'in', ('review', 'matched')), ('employee_id', '!=', False),
                  ('attendance_id', '=', False)]
        if employee_ids is not None:
            domain.append(('employee_id', 'in', list(employee_ids)))
        if date_from:
            domain.append(('punch_time', '>=', fields.Datetime.to_datetime(date_from)))
        if date_to:
            domain.append(('punch_time', '<=', fields.Datetime.to_datetime(date_to)))

        result = {}
        for punch in Punch.search(domain):
            local = punch.punch_time.replace(tzinfo=ZoneInfo('UTC')).astimezone(settings['tz'])
            shift_day, _shift, _reason = punch.employee_id._retail_shift_day_for(local)
            result.setdefault(punch.employee_id, set()).add(shift_day)
        return result

    def _retail_roster_scheduled_days(self, employee_ids, date_from, date_to):
        """{employee: {days}} for every working day HR actually rostered somebody onto.

        A rest day is not a working day, so it is excluded here -- the ordinary 'rest' outcome in
        _evaluate_day already covers it. Restricted to employees with a real roster row of their
        own, which is the whole reason absence is checked from the roster and not from the branch
        policy's fixed shift: a policy applies to everybody in a department whether or not their
        week has actually been entered, and marking somebody absent against a shift nobody
        confirmed they were expected on is exactly the false positive this guards against.

        Only inside the employment, like the fixed shift: a roster entered for the whole week
        does not make a day before the start or after the departure a working day of theirs.
        """
        Roster = self.env['retail.shift.roster'].sudo()
        domain = [('is_rest', '=', False)]
        if employee_ids is not None:
            domain.append(('employee_id', 'in', list(employee_ids)))
        if date_from:
            domain.append(('date', '>=', date_from))
        if date_to:
            domain.append(('date', '<=', date_to))
        result = {}
        windows = {}
        for row in Roster.search(domain):
            employee = row.employee_id
            if employee not in windows:
                windows[employee] = self._retail_employment_window(employee)
            if self._retail_employed_on(windows[employee], row.date):
                result.setdefault(employee, set()).add(row.date)
        return result

    @api.model
    def _retail_employment_window(self, employee):
        """(first day, last day) of this person's employment; either end None when not on file.

        The start is the hire date, or the contract's when there is none. The end is the departure
        date or the end of the current contract, whichever comes first -- the departure wizard
        writes both, and either one alone already says the person is gone.
        """
        employee = employee.sudo()
        version = employee.version_id
        ends = [day for day in (employee.departure_date, version.contract_date_end) if day]
        return (employee.hire_date or version.contract_date_start or None,
                min(ends) if ends else None)

    @api.model
    def _retail_days_away(self, employee_ids):
        """{employee id: [(first, last)]}: the days between leaving and coming back through an
        approved return (ar_hr), in one query. The person was nobody's employee then, though the
        employment window -- hire date to departure -- runs straight through them."""
        away = {}
        if not employee_ids:
            return away
        for request in self.env['retail.employee.return'].sudo().search_read(
                [('employee_id', 'in', list(employee_ids)), ('state', '=', 'approved')],
                ['employee_id', 'left_date', 'return_date']):
            if request['left_date'] and request['return_date']:
                away.setdefault(request['employee_id'][0], []).append(
                    (request['left_date'] + timedelta(days=1),
                     request['return_date'] - timedelta(days=1)))
        return away

    @api.model
    def _retail_days_before_return_recorded(self, employee_ids):
        """{employee id: [(first, last)]}: from the day somebody came back to the day HR recorded
        it. Until then the system held them as gone and their terminal numbers as given back, and
        HR's return date is the word that they were at work: a day of these with no scan is no
        absence. Scans, where there are any, are judged like anybody's."""
        back = {}
        if not employee_ids:
            return back
        tz = self.env['retail.attendance.punch']._pairing_settings()['tz']
        local = self.with_context(tz=str(tz))
        for request in self.env['retail.employee.return'].sudo().search_read(
                [('employee_id', 'in', list(employee_ids)), ('state', '=', 'approved')],
                ['employee_id', 'return_date', 'hr_approved_on']):
            if request['hr_approved_on']:
                back.setdefault(request['employee_id'][0], []).append(
                    (request['return_date'], fields.Datetime.context_timestamp(
                        local, request['hr_approved_on']).date()))
        return back

    @staticmethod
    def _retail_is_away(away, employee, day):
        return any(first <= day <= last for first, last in away.get(employee.id, ()))

    @staticmethod
    def _retail_employed_on(window, day):
        start, end = window
        return (not start or day >= start) and (not end or day <= end)

    def _retail_drop_days_outside_employment(self, employee_ids, date_from, date_to, buckets):
        """Remove the days left behind outside somebody's employment.

        A departure is usually recorded after the person has stopped coming, so the days between
        their last shift and the record were already judged absent -- a day and a half each, on a
        payslip that no longer covers them. Once they fall outside the employment and nothing
        but the roster ever put them there, they are not working days at all. A day with scans
        or attendance stays and is judged, and nothing in a closed month is touched.
        """
        domain = [('is_closed', '=', False)]
        if employee_ids is not None:
            domain.append(('employee_id', 'in', list(employee_ids)))
        if date_from:
            domain.append(('date', '>=', date_from))
        if date_to:
            domain.append(('date', '<=', date_to))
        Close = self.env['retail.attendance.month.close']
        windows = {}
        stale = self.browse()
        for record in self.sudo().search(domain):
            employee = record.employee_id
            if record.date in buckets.get(employee, ()):
                continue
            if employee not in windows:
                windows[employee] = self._retail_employment_window(employee)
            if not self._retail_employed_on(windows[employee], record.date) \
                    and not Close._retail_locked_days(employee, [record.date]):
                stale |= record
        # A day HR decided goes with what the decision recorded outside it -- the leave approved
        # for it, the errand -- or the leave stayed approved, taking a day of the balance, for a
        # day that is no longer the person's at all.
        stale.filtered('hr_decision')._retail_hr_decision_undo()
        stale.with_context(retail_rebuild=True).unlink()
        return stale

    def _retail_add_stored_days(self, employee_ids, date_from, date_to, buckets, dropped):
        """Put every open day already on file in the range back in front of the judge.

        The sources above name the days something still says were worked or expected. A day
        none of them names any more -- the roster row set to rest or deleted, the department off
        the fixed shift -- kept whatever it was last judged, so an absence of a day and a half
        stayed charged after its reason was withdrawn. Judged again with nothing behind it, it
        becomes a rest day, a day to review, or goes when its shift has not happened yet.

        Only days a schedule decided: a day judged from scans alone is named by those scans for
        as long as they exist, and nothing else gives a day a verdict worth taking back. And the
        days HR decided by hand, whatever named them: the decision is put back on every build.
        """
        domain = [('is_closed', '=', False), ('id', 'not in', dropped.ids),
                  '|', ('shift_source', 'in', ('roster', 'fixed', 'matched')),
                  ('hr_decision', '!=', False)]
        if employee_ids is not None:
            domain.append(('employee_id', 'in', list(employee_ids)))
        if date_from:
            domain.append(('date', '>=', date_from))
        if date_to:
            domain.append(('date', '<=', date_to))
        Attendance = self.env['hr.attendance'].sudo()
        unsourced = self.browse()
        for record in self.sudo().search(domain):
            days = buckets.setdefault(record.employee_id, {})
            if record.date not in days:
                days[record.date] = Attendance.browse()
                unsourced |= record
        return unsourced

    @api.model
    def _retail_comparable(self, measure, prev_start):
        """Whether a figure may be compared with the period starting `prev_start`: False while
        that period began before the rule behind the figure did. It comes back by itself once the
        earlier period lies wholly after the rule's first day."""
        rule = RULE_OF_MEASURE.get(measure)
        return not rule or not prev_start or prev_start >= RULE_FROM[rule]

    FIXED_ABSENCE_PARAM = 'ar_attendance.fixed_shift_absence_from'
    FIXED_ABSENCE_DEFAULT = '2026-09-29'

    @api.model
    def _retail_fixed_scheduled_days(self, employee_ids, date_from, date_to):
        """{employee: {days}} for the working days of a department on one fixed shift.

        Administration works one shift that never changes: its schedule is
        the fixed shift itself, with no roster to enter, so a day with no scan against it is an
        absence exactly like a rostered branch day. Counted only:

          * for people a terminal knows -- without a number a missing scan proves nothing;
          * inside their employment -- not before the hire date nor after they left;
          * from the day this rule took effect onward (a setting, 29 September 2026 by default),
            so switching it on does not turn the weeks before it into absences nobody was
            watching for;
          * up to today, never ahead;
          * on the days the person was in that department -- a transfer keeps the past in the
            branch it happened in, so somebody moved to Administration on the
            15th owes its fixed shift from the 15th, not on the branch's rest days before it, and
            somebody moved out of it still owes it for the days before the move.
        """
        Policy = self.env['retail.branch.policy'].sudo()
        fixed = Policy.search([('shift_policy', '=', 'fixed'), ('active', '=', True)])
        if not fixed:
            return {}
        raw = self.env['ir.config_parameter'].sudo().get_param(
            self.FIXED_ABSENCE_PARAM, self.FIXED_ABSENCE_DEFAULT)
        start = max(filter(None, [fields.Date.to_date(raw), fields.Date.to_date(date_from)]))
        end = min(filter(None, [fields.Date.context_today(self), fields.Date.to_date(date_to)]))
        if start > end:
            return {}
        result = {}
        for policy in fixed:
            departments = policy.department_id.sudo()._retail_subtree()
            # Everybody who was in the department on any day of the window: those in it now, and
            # those a transfer moved into or out of it.
            domain = [('enrolment_ids', '!=', False),
                      '|', ('department_id', 'in', departments.ids),
                      ('retail_transfer_ids', 'any', [
                          ('kind', '=', 'transfer'), ('applied', '=', True),
                          '|', ('from_department_id', 'in', departments.ids),
                          ('to_department_id', 'in', departments.ids)])]
            if employee_ids is not None:
                domain.append(('id', 'in', list(employee_ids)))
            rest = int(policy.rest_dayofweek or 4)
            employees = self.env['hr.employee'].sudo().search(domain)
            away = self._retail_days_away(employees.ids)
            for employee in employees:
                window = self._retail_employment_window(employee)
                day = start
                while day <= end:
                    if day.weekday() != rest and self._retail_employed_on(window, day)                             and not self._retail_is_away(away, employee, day) \
                            and employee._retail_department_on(day) in departments:
                        result.setdefault(employee, set()).add(day)
                    day += timedelta(days=1)
        return result

    def _retail_roster_row_is_temporary(self, employee, day, rosters=None):
        if rosters is not None:
            row = rosters.get(day)
        else:
            row = self.env['retail.shift.roster'].sudo().search(
                [('employee_id', '=', employee.id), ('date', '=', day)], limit=1)
        return bool(row and row.is_temporary)

    def _build_for_employee(self, employee, days, settings, summary, unsourced=None):
        """Evaluate one employee's days in order.

        Chronological order is not a convenience here, it is the rule: whether a day spends a
        permission or becomes a violation depends on what the earlier days already spent. Running
        them out of order would give a different and arbitrary answer for the same facts.

        Each day is judged by the policy of the branch the person was in on it, not the one they
        are in today (_retail_policy_on): the nightly run judges the open month again after a
        transfer, and judged by the new branch, the days worked under the old one changed.
        """
        policies = {}
        # The archived rows too: a day shown only to keep the list in order (gaps) becomes an
        # ordinary one the moment something names it.
        existing = {d.date: d for d in self.with_context(active_test=False).search(
            [('employee_id', '=', employee.id), ('date', 'in', list(days))])}
        # The person's roster read once for the whole run, a day either side for the night
        # shifts: looked up per day and per scan, it was most of the queries an hourly run made.
        rosters = employee._retail_rosters(
            employee, min(days) - timedelta(days=2), max(days) + timedelta(days=2))[employee.id]
        locked = self.env['retail.attendance.month.close']._retail_locked_days(
            employee, list(days))

        for day in sorted(days):
            record = existing.get(day)
            # A closed month is never recalculated. These figures have gone to payroll, and a
            # corrected roster or a widened grace period six weeks later must not silently move a
            # number somebody has already been paid against. Rebuilding is how every correction
            # reaches this model, so without this guard a close would hold for exactly as long as
            # nobody re-ran the cron -- and the cron runs hourly. Nor does a closed month grow days
            # it did not have when it closed: a roster row entered afterwards for a day inside it
            # used to add an absence nobody's close covered, charged on the next payslip as if the
            # month were still open.
            if record and not record.active and day in locked:
                continue
            if (record and record.is_closed) or day in locked:
                if record:
                    summary['days'] += 1
                    summary['deducted_days'] += record.deduction_days
                summary['closed'] += 1
                continue

            policy = employee._retail_policy_on(day, policies)
            values = self._evaluate_day(employee, policy, day, days[day], settings,
                                        rosters=rosters)
            decided = bool(record and record.hr_decision)
            if values is None:
                # A day HR decided by hand stays, whatever the rules now say of it: the decision
                # holds until HR takes it back.
                if decided:
                    values = self._retail_unjudged_values(days[day])
                else:
                    if record:
                        record.with_context(retail_rebuild=True).unlink()
                    continue
            # Only a source above schedules an absence. A day on file that none of them names is
            # one the rules no longer expect -- a fixed-shift day from before the absence rule's
            # start date, say -- so it goes to HR rather than costing a day's pay.
            if unsourced and (employee.id, day) in unsourced and values.get('state') == 'absent':
                values.update(state='review', deduction_days=0.0)
            # The branch missed its 24-hour deadline and the system copied last week's pattern
            # forward on its behalf: the day is still judged, so HR can see what it would cost, but
            # nothing is actually deducted for a plan the branch never confirmed. A copied rest row
            # is such a plan as well: a single scan on it went to HR as a forgotten punch, and
            # counted as one, it made the person's first real forgotten punch of the month a quarter
            # day instead of a warning.
            values['roster_unapproved'] = bool(
                values.get('shift_source') in ('roster', 'rest')
                and self._retail_roster_row_is_temporary(employee, day, rosters))
            if values['roster_unapproved'] and values.get('deduction_days'):
                values['deduction_days'] = 0.0
            # HR's word that a day nobody planned was a full one (action_confirm_full_day) holds
            # through every rebuild, for as long as nothing plans the day after all.
            if record and record.full_day_confirmed_by and values.get('state') == 'review':
                values['state'] = 'ok'
            # HR's own decision goes on last, over everything the rules worked out above, which
            # it keeps beside it (retail_attendance_day_decision.py). Applied here, in the
            # month's order, a forgotten punch HR decided takes its place on the ladder and the
            # days after it count it.
            if decided:
                values = self._retail_apply_hr_decision(record, employee, policy, day, values)
            else:
                values.update(auto_state=False, auto_deduction_days=0.0, auto_missing_punch=False)
            if record:
                if not record.active:
                    values['active'] = True
                write_changed(record, values)
            else:
                record = self.create(dict(values, employee_id=employee.id, date=day))
            # The link lives on the attendance (retail_day_id). Rewriting the whole one2many
            # every run touched every attendance of the live window each hour; only the links
            # that actually move are written.
            attendances = days[day]
            attendances.filtered(lambda a, r=record: a.retail_day_id != r).write(
                {'retail_day_id': record.id})
            (record.sudo().attendance_ids - attendances).write({'retail_day_id': False})
            summary['days'] += 1
            summary['deducted_days'] += record.deduction_days
            summary[{'warning': 'warnings', 'deduction': 'deductions',
                     'permission': 'permissions', 'review': 'review',
                     'awaiting_device': 'review'}.get(record.state, 'ok')] += 1

    # ------------------------------------------------------------------ one day

    def _evaluate_day(self, employee, policy, day, attendances, settings, rosters=None):
        # An official errand overrides everything else about the day, whatever the schedule says
        # -- a full one needs no scan at all, so nothing below it (rest, leave, the shift itself)
        # is even relevant. A half-day errand only changes which end of the day is excused, so it
        # is threaded through the ordinary evaluation instead of short-circuiting it here.
        mission = self.env['retail.attendance.mission']._for_day(employee, day)
        if mission and mission.mission_type == 'full':
            return self._apply_full_day_mission(attendances)

        in_force = settings.setdefault('shift_in_force', {})
        shift, reason = employee._retail_expected_shift(
            day, policy, roster=None if rosters is None
            else rosters.get(day, self.env['retail.shift.roster']), in_force=in_force)
        # What the day was planned as decides the safeguards below -- a copied roster nobody
        # approved, a fixed shift on a public holiday -- whichever shift the scans then matched.
        planned = reason
        unapproved = planned in ('roster', 'rest') \
            and self._retail_roster_row_is_temporary(employee, day, rosters)
        if attendances and not unapproved:
            # The shift the day was worked on, of the planned and the allowed ones: measured from
            # the first arrival, so working another allowed shift is never late. A second shift the
            # same day is time past this one's end, which the overtime engine already sends to the
            # General Manager.
            first = min(attendances.mapped('check_in'))
            shift, reason = employee._retail_match_shift(
                day, first.replace(tzinfo=ZoneInfo('UTC')).astimezone(settings['tz']),
                policy, shift, reason, in_force, roster=None if rosters is None
                else rosters.get(day, self.env['retail.shift.roster']))
        values = {
            'policy_id': policy.id if policy else False,
            'shift_type_id': shift.id if shift else False,
            'shift_source': reason,
            'punch_count': len(attendances) * 2,
            'permission_used': False, 'permission_kind': False,
            'permission_minutes_charged': 0, 'permission_requested': False,
            'permission_uncovered_minutes': 0,
            'late_minutes': 0, 'early_leave_minutes': 0, 'excess_minutes': 0,
            'late_arrival': False, 'motammem_minutes': 0, 'late_forgiven': False,
            'missing_punch': False, 'violation_sequence': 0, 'deduction_days': 0.0,
            'expected_start': False, 'expected_end': False, 'expected_hours': 0.0,
            'permission_refusal': False, 'deduction_step': False,
            'grace_minutes_applied': policy.grace_minutes if policy else 0,
            'permission_balance_applied': policy.permission_balance_minutes if policy else 0,
            'permissions_allowed': 0, 'permission_limit_applied': 0,
        }
        if attendances:
            attendances._retail_restore_worked_hours()
            values['actual_check_in'] = min(attendances.mapped('check_in'))
            values['actual_check_out'] = max(attendances.mapped('check_out'))
            values['worked_hours'] = sum(attendances.mapped('worked_hours'))
        else:
            values['actual_check_in'] = values['actual_check_out'] = False
            values['worked_hours'] = 0.0

        # Somebody HR set up with no fingerprint: the terminals are not where their attendance comes
        # from, so a day without a scan is no absence and a scan is no lateness. Their absences are
        # HR's to record, as leave or as a deduction. The trial October close counted 38 absences
        # for two such people, paid in full.
        if employee.sudo().no_fingerprint_expected:
            if not attendances:
                return None
            values.update(state='ok')
            return values

        # Nor against a plan the branch never made: a week the system copied forward for a branch
        # that missed its deadline. Copied from a copy, week after week, it judged people by a shift
        # nobody gave them -- an evening worker read as two forgotten punches a day. The day shows
        # what the scans say and goes to HR, who confirm a full day by hand; a day with no scan of
        # its own is not a day to look at -- the 02:00 check-out of the evening before is that
        # evening's, not a forgotten punch of this morning.
        if unapproved:
            if not attendances and not self._retail_has_any_punch(
                    employee, day, settings, policy, rosters, unpaired_only=True):
                return None
            values.update(state='review', missing_punch=not attendances)
            return values

        # Nothing is judged without an expected shift. Silence from HR is not evidence of anything.
        if reason == 'rest':
            values.update(state='rest')
            return values
        # A check-in-only employee (a sales rep, working outside): any scan of the day is the day,
        # present in full. No scan at all goes on to be judged below.
        if employee.sudo().retail_check_in_only and (
                attendances or self._retail_has_any_punch(
                    employee, day, settings, policy, rosters)):
            values.update(state='ok')
            return values
        # A forgotten punch HR completed by hand and kept one: the hours are the ones HR entered,
        # the day is still the forgotten punch it was, on the same ladder -- and that one penalty
        # only, not a lateness read from a time HR typed on top of it.
        if attendances.filtered('retail_counts_as_forgotten') and policy and not mission:
            if shift:
                start_local, end_local = employee._retail_shift_window(
                    shift, day, settings['tz'])
                values['expected_start'] = start_local.astimezone(
                    ZoneInfo('UTC')).replace(tzinfo=None)
                values['expected_end'] = end_local.astimezone(ZoneInfo('UTC')).replace(tzinfo=None)
                values['expected_hours'] = shift.duration_hours
            values['missing_punch'] = True
            return self._apply_missing_punch(employee, policy, day, values)
        # A day nobody rostered is measured against the full working day. Nine hours or more waits
        # for HR to confirm it a full day (action_confirm_full_day); less is «المتمم», the time
        # short of nine (form 1, «وردية مفتوحة»). Only a day of closed attendances is measured: a
        # missing scan is not a short day. A half-day errand or an approved permission excuses part
        # of that day, and how much is HR's to say: the day goes to them with nothing deducted.
        if reason == 'unset' and policy and attendances \
                and all(attendance.check_out for attendance in attendances) \
                and not mission and not self.env['retail.attendance.permission']._approved_for(
                    employee.ids, day, day):
            # Whole minutes, each scan floored to its minute, as the lateness is.
            present = sum(_whole_minutes(a.check_out) - _whole_minutes(a.check_in)
                          for a in attendances)
            short = round(employee._retail_full_day_hours() * 60) - present
            # The branch's grace period holds here too: 16:04 to 01:00 is 8:56, inside a quarter
            # hour of the nine, and it waits for HR like a full day. Past the grace the whole
            # shortfall is «المتمم», paid back by the minute and nothing else: no permission
            # balance, no warning, no quarter day.
            if short > self._retail_motammem_grace(policy):
                values.update(state='ok', motammem_minutes=short)
                return values
        # A scan with no partner on a branch day nobody rostered is a forgotten punch, on the same
        # ladder as any other: only one scan, only once nothing can pair it any more, and only from
        # a terminal that has delivered since. Anything else -- two scans that did not pair, a
        # terminal still silent -- stays with HR, charged nothing.
        if reason == 'unset' and policy and policy.shift_policy == 'roster' and not attendances \
                and not mission and self._retail_no_shift_lone_scan(
                    employee, day, settings, policy, rosters) == 'forgotten':
            values['missing_punch'] = True
            return self._apply_missing_punch(employee, policy, day, values)
        if reason in ('unset', 'nopolicy') or not shift:
            values.update(state='review')
            return values
        # The fixed shift is the calendar's, and the calendar has the official holidays off. A
        # branch that rosters somebody onto a holiday means it -- the shops open -- so only the
        # fixed shift gives way to one.
        if planned == 'fixed' and self._retail_public_holiday(employee, day, settings['tz']):
            values.update(state='rest')
            return values

        start_local, end_local = employee._retail_shift_window(shift, day, settings['tz'])
        values['expected_start'] = start_local.astimezone(ZoneInfo('UTC')).replace(tzinfo=None)
        values['expected_end'] = end_local.astimezone(ZoneInfo('UTC')).replace(tzinfo=None)
        values['expected_hours'] = shift.duration_hours

        if not attendances:
            # Nothing can be judged about a shift that has not finished yet. The roster is entered
            # a week ahead, so without this every rostered day still to come was recorded as an
            # absence the moment the roster was saved.
            if end_local > datetime.now(ZoneInfo('UTC')):
                return None
            # Approved leave is not absence, whatever the roster says: the roster is written a
            # week ahead and nobody reworks it when a leave request is approved later.
            if self._retail_on_leave(employee, day):
                values.update(state='leave')
                return values
            # A half-day errand's own required scan is the ONE that never arrived: the return from
            # a morning errand, or the check-in a second-half errand still expects normally. Either
            # way it is a missed errand-day scan, not an absence or a forgotten punch -- both of
            # which assume a full day was expected of them.
            if mission:
                values.update(state='mission', deduction_days=0.0)
                return values
            # An entered roster, or the department's own fixed shift: Administration works one shift
            # that never changes, so that shift IS its confirmed schedule, and a day with no scan
            # against it is an absence like any other. Only the department that chose 'fixed' has
            # one -- every branch works from its roster -- so nobody is judged against a shift that
            # was never theirs.
            if not self._retail_has_any_punch(employee, day, settings, policy, rosters):
                # Somebody no terminal knows cannot leave a scan, so their silence proves nothing.
                # It used to read as "they scanned" instead, and a rostered person nobody had
                # enrolled was a forgotten punch every working day -- twelve and a quarter days
                # off a month's pay for a missing enrolment.
                # The same for the days somebody was back before HR recorded the return.
                if self._retail_not_yet_on_a_terminal(employee, end_local) \
                        or self._retail_return_not_recorded_yet(employee, day):
                    values.update(state='review')
                    return values
                if not self._retail_terminal_delivered(
                        employee, day, start_local, end_local, settings['tz'],
                        scans=self.env['retail.attendance.punch']):
                    values.update(state='awaiting_device')
                    return values
                return self._apply_absence(employee, day, values)
            # They scanned -- that is why this day exists -- but no pair was formed. A terminal that
            # went quiet after their arrival may hold the other scan: that is a day waiting for it,
            # not a forgotten punch charged on a scan that was made.
            if not self._retail_terminal_delivered(
                    employee, day, start_local, end_local, settings['tz']):
                values.update(state='awaiting_device')
                return values
            values['missing_punch'] = True
            return self._apply_missing_punch(employee, policy, day, values)

        grace = timedelta(minutes=policy.grace_minutes if policy else 0)
        actual_in = values['actual_check_in'].replace(tzinfo=ZoneInfo('UTC'))
        actual_out = values['actual_check_out'].replace(tzinfo=ZoneInfo('UTC'))

        # Whole minutes, floored, before anything is compared. Seconds must not decide this:
        # arriving 16 minutes and 40 seconds late was crossing a 16 minute grace period by two
        # thirds of a minute, which rounded to "0 minutes outside the shift" in the explanation
        # and still took a quarter of a day off somebody's pay. A deduction nobody can read back
        # to the employee is worse than no deduction.
        late = timedelta(minutes=int(
            max(timedelta(), actual_in - start_local).total_seconds() // 60))
        # The early side floors each time to its minute before subtracting, as the day with no
        # shift does: 19:00 less 18:38:30 is 22 minutes, not 21.
        early = timedelta(minutes=max(0, _whole_minutes(values['expected_end'])
                                      - _whole_minutes(values['actual_check_out'])))
        values['late_minutes'] = int(late.total_seconds() // 60)
        values['early_leave_minutes'] = int(early.total_seconds() // 60)

        # Grace is allowed once against each end of the day, not once against their total. A person
        # eleven minutes late who also leaves eleven minutes early has kept both rules; charging
        # them for twenty-two minutes would be inventing a rule HR did not give. Once an end has
        # gone past it, though, the whole time counts, from the official hour and not from the end
        # of the grace period. The regulation sorts "under an hour" from "an hour or more" by how
        # late somebody was, and a person 50 minutes late was 50 minutes late. The same for leaving
        # early (form 2: 3 minutes early is nothing, 22 minutes is 22).
        late_over = late > grace
        early_over = early > timedelta(minutes=self._retail_motammem_grace(policy))
        # A half-day errand excuses exactly one end of the day: the check-in, when the employee was
        # out for the first half and only returned partway through it, or the check-out, when they
        # left partway through the second half and were not expected back. The minutes are kept on
        # the record either way -- they are still a fact about when the scan happened -- only their
        # weight in the escalation is removed.
        if mission and mission.half_period == 'first_half':
            late_over = False
        if mission and mission.half_period == 'second_half':
            early_over = False
        values['late_arrival'] = late_over
        # Only the lateness goes to the permission balance and the ladder. Leaving early is
        # «المتمم»: the shift's end less the last check-out, however long the day was.
        values['late_forgiven'] = self._retail_late_forgiven(
            employee, late_over, early_over,
            sum(_whole_minutes(a.check_out) - _whole_minutes(a.check_in)
                for a in attendances if a.check_out))
        values['excess_minutes'] = values['late_minutes'] \
            if late_over and not values['late_forgiven'] else 0
        if early_over:
            values['motammem_minutes'], _taken = self._retail_motammem_after_permission(
                employee, day, values['early_leave_minutes'])

        if not values['excess_minutes']:
            values.update(state='ok')
            return values

        return self._apply_permission_or_violation(
            employee, policy, day, values, late_over, False)

    # ------------------------------------------------------------------ «المتمم», HR's open answers
    # Each of these is the default in force until HR answers the question it names. The answer is a
    # change here and nowhere else.

    @api.model
    def _retail_late_forgiven(self, employee, late_over, early_over, present_minutes):
        """Late past the grace, but the full day worked (9 hours, 8 for the accountants) and the
        shift not left early: the lateness is not charged. Leaving before the
        end is still «المتمم», however long the day, so such a day is not covered. The overtime
        run asks the same question (retail_overtime.py), so the make-up is not paid twice."""
        return bool(late_over and not early_over and present_minutes
                    >= round(employee._retail_full_day_hours() * 60))

    @api.model
    def _retail_motammem_grace(self, policy):
        """Open question: is the grace on leaving early the lateness grace? Until HR says,
        it is the branch's lateness grace (15 by default), and past it the whole time counts."""
        return (policy.grace_minutes or 0) if policy else 0

    @api.model
    def _retail_motammem_after_permission(self, employee, day, minutes):
        """Open question: does a permission to leave early cancel «المتمم»? Until HR says, an
        approved one takes its minutes off (all of them when it names no length), and the
        monthly balance is never spent on it. Returns (minutes charged, minutes taken off)."""
        kind, allowed = self.env['retail.attendance.permission']._approved_with_minutes(
            employee.ids, day, day).get((employee.id, day), (False, 0))
        if kind not in ('early', 'both'):
            return minutes, 0
        taken = min(minutes, allowed) if allowed else minutes
        return minutes - taken, taken


    # ------------------------------------------------------------------ the forgotten scan

    def _unpaired_punches(self):
        """The scans of this day that never became an attendance, keyed by day.

        sudo for the same reason the rest of this file uses it: resolving which shift day a scan
        belongs to reads the employee's department and roster, which go through hr.version, and the
        person deciding may not read that. Deciding is their job; browsing the version table is not.

        The window is widened by a day either side of the dates asked for, because a night shift
        puts a scan on the calendar day before or after the shift day it belongs to. Narrowing it
        to the dates themselves would lose exactly the shifts that are hardest to read.
        """
        Punch = self.env['retail.attendance.punch'].sudo()
        settings = Punch._pairing_settings()
        result = {}
        # The employees in sudo as well, not only the punches: their shift day is read through
        # their department and policy, and the day list, the forgotten-punch form
        # and "Confirm by Hand" all raised an AccessError on hr.version without it.
        for employee in self.mapped('employee_id').sudo():
            days = self.filtered(lambda d, e=employee: d.employee_id == e)
            dates = days.mapped('date')
            punches = Punch.search([
                ('employee_id', '=', employee.id),
                ('attendance_id', '=', False),
                ('state', 'in', ('review', 'matched')),
                ('punch_time', '>=', datetime.combine(min(dates) - timedelta(days=1), datetime.min.time())),
                ('punch_time', '<=', datetime.combine(max(dates) + timedelta(days=1), datetime.max.time())),
            ], order='punch_time')
            wanted = set(dates)
            for punch in punches:
                local = punch.punch_time.replace(tzinfo=ZoneInfo('UTC')).astimezone(settings['tz'])
                shift_day, _shift, _reason = employee._retail_shift_day_for(local)
                if shift_day in wanted:
                    result.setdefault((employee.id, shift_day), Punch.browse())
                    result[(employee.id, shift_day)] |= punch
        return result

    @api.depends('employee_id', 'date', 'missing_punch')
    def _compute_unpaired_scans(self):
        # Only the days that are missing a punch are looked up. Every other day either has its
        # attendance records, or is a rest day, and searching the punch table for those would be
        # one query per employee for an answer that is always empty.
        forgotten = self.filtered('missing_punch')
        (self - forgotten).update({'unpaired_scan_time': False, 'unpaired_scan_count': 0})
        if not forgotten:
            return

        found = forgotten._unpaired_punches()
        for day in forgotten:
            punches = found.get((day.employee_id.id, day.date))
            day.unpaired_scan_time = punches[0].punch_time if punches else False
            day.unpaired_scan_count = len(punches) if punches else 0

    def action_confirm_by_hand(self):
        """Open the manual-confirmation dialog on this day's orphaned scans.

        The same dialog reached from the punch list, entered from the other end: HR works through
        forgotten punches by day, not by scan, and asking them to find the matching row in a table
        of twelve thousand scans is how a queue stops being worked.
        """
        self.ensure_one()
        if self.is_closed:
            raise UserError(_(
                "The month covering this day has been closed, so its figures no longer move. "
                "Confirming it now would change a number that has already gone to payroll."))

        punches = self._unpaired_punches().get((self.employee_id.id, self.date))
        if not punches:
            raise UserError(_(
                "There is no unpaired scan left on this day, so there is nothing to confirm. If "
                "the day still looks wrong, press Recalculate: it may already have been fixed."))

        # The authority check lives on the punches and is deliberately not repeated here: one
        # answer to "who may override attendance", in one place.
        return punches.sudo(False).action_open_manual_wizard()

    @api.ondelete(at_uninstall=False)
    def _unlink_except_closed_month(self):
        """A day in a closed month is not deleted by hand. HR's managers may delete days, and the
        rebuild never makes a closed month's day again, so deleting an absence there took its day
        and a half off the payslip for good, past the General Manager's reopen and the waiver
        HR signs. The engine, as the superuser or inside a rebuild, never
        reaches a closed day anyway."""
        if self.env.su or self.env.context.get('retail_rebuild'):
            return
        Close = self.env['retail.attendance.month.close']
        for day in self:
            if day.is_closed or Close._retail_locked_days(day.employee_id, [day.date]):
                raise UserError(_(
                    "%(employee)s's day of %(day)s is in a closed month and cannot be deleted. "
                    "Ask the General Manager to reopen the month first.",
                    employee=day.employee_id.sudo().name, day=day.date))

    def action_rebuild(self):
        # Reading the days is all the permission this needs: it applies the same rules the
        # hourly run applies, to the data already there, and decides nothing new. The days are
        # written by the system only -- nobody holds write on them -- so run as the user, the
        # button refused HR.
        self.check_access('read')
        employees = self.mapped('employee_id')
        dates = self.mapped('date')
        # A day either side of what was selected, and both halves of that matter. The range filters
        # hr.attendance on check_in, and _cron_build_days turns a date into MIDNIGHT -- so asking
        # for one day used to mean "attendances whose check-in is at exactly 00:00:00", which is
        # none of them. Recalculate on a single day found nothing, rebuilt nothing, and reported
        # success. The other half is night shifts: a shift belonging to Tuesday can be clocked at
        # 22:00 on Monday or 06:00 on Wednesday, so the calendar day alone never held all of its own
        # attendance.
        return self.sudo()._cron_build_days(
            employee_ids=employees.ids,
            date_from=min(dates) - timedelta(days=1),
            date_to=max(dates) + timedelta(days=1))
