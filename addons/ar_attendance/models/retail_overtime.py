import logging
from datetime import datetime, time, timedelta
from zoneinfo import ZoneInfo

from odoo import _, api, fields, models
from odoo.exceptions import UserError
from odoo.fields import Domain
from odoo.tools import format_date

from .changed import write_changed
from .clock import format_clock
from .retail_attendance_day import _whole_minutes

_logger = logging.getLogger(__name__)

# Only used when a department has no policy at all, which the seeding makes unlikely but not
# impossible -- a department created outside the branch tree and given a terminal by hand.
FALLBACK_INCREMENT_MINUTES = 60
FALLBACK_DAYS_PER_MONTH = 30


def _hours_minutes(minutes):
    """539 minutes as 8:59, the way the rest of the overtime screen writes a duration."""
    minutes = int(minutes or 0)
    return "%d:%02d" % (minutes // 60, minutes % 60)


class HrEmployeeOvertime(models.Model):
    """Who is entitled to overtime, and at what hourly rate.

    Three separate questions, deliberately kept apart because they fail in different ways and each
    one has to be able to say why on its own:

      * is this person's department in scope at all? -> the branch policy
      * is this person a branch manager? -> the department they manage
      * what is an hour of theirs worth? -> the overtime classification and the wage
    """
    _inherit = 'hr.employee'

    retail_manages_a_branch = fields.Boolean(
        compute='_compute_retail_manages_a_branch',
        string="Branch Manager",
        help="True when this employee is the manager of a branch department. Branch managers are "
             "not entitled to overtime except under an approved exception.",
    )
    retail_overtime_class_id = fields.Many2one(
        'retail.overtime.class',
        compute='_compute_retail_overtime_class',
        string="Overtime Class",
        help="Which classification decides the paid hours per day used to derive this employee's "
             "hourly rate. Resolved from the job position, falling back to the default class.",
    )

    def _compute_retail_manages_a_branch(self):
        # One query for the whole set. A per-employee search turns an employee list into one query
        # per row, and this field is shown in list views.
        managed = self.env['hr.department'].sudo().search([('manager_id', 'in', self.ids)])
        branch_managers = {
            department.manager_id.id
            for department in managed
            if department._retail_is_branch()
        }
        for employee in self:
            employee.retail_manages_a_branch = employee.id in branch_managers

    @api.depends('job_id')
    def _compute_retail_overtime_class(self):
        """Resolve the class, and record whether it was resolved or merely defaulted to.

        The two are not the same answer and must not look the same. An employee with no job
        position lands on the standard nine hour class, which is correct for most people and
        silently wrong for an accountant -- and no employee in this database has a job position
        yet. The flag is what keeps that visible until HR's staff list arrives.
        """
        Class = self.env['retail.overtime.class'].sudo()
        # Once per job, not once per employee: a list of eighty attendance days read it eighty
        # times over for a handful of jobs.
        by_job = {}
        for employee in self:
            if employee.job_id.id not in by_job:
                by_job[employee.job_id.id] = Class._for_job(employee.job_id)
            employee.retail_overtime_class_id = by_job[employee.job_id.id]
            employee.retail_overtime_job_unset = not employee.job_id

    retail_overtime_job_unset = fields.Boolean(
        compute='_compute_retail_overtime_class',
        search='_search_retail_overtime_job_unset',
        string="Job Position Missing",
        help="True when this employee has no job position, so their overtime class could not be "
             "resolved and the default was used. The rate is a placeholder until HR supplies the "
             "job title, and an accountant in this state is being paid at the wrong divisor.",
    )

    def _search_retail_overtime_job_unset(self, operator, value):
        """Make "who is still missing a job title" a filter rather than a reading exercise.

        Without it the field cannot be searched at all, and neither can anything related to it --
        which is how the attendance day report, one model away, refused to load. A computed field
        that reports a gap is only useful if the gap can be listed.
        """
        if operator not in ('=', '!=', 'in', 'not in'):
            raise ValueError(_("Job Position Missing can only be searched for equality."))

        # Odoo 19 rewrites ('field', '=', True) on a boolean into ('field', 'in', [True]) BEFORE a
        # search method is ever called, so accepting only '=' rejects the very filter that produced
        # it. The same trap is already recorded on _search_punch_activity_today in this module --
        # it was hit again here, and the fix is the same shape.
        # Anything iterable that is not a string is a collection of values. Odoo passes its own
        # OrderedSet, which is NOT hashable -- so testing against a list of concrete types, or
        # wrapping the value in {..} first, raises before it ever gets to compare anything. This is
        # the second half of the same note on _search_punch_activity_today.
        if isinstance(value, str) or not hasattr(value, '__iter__'):
            wanted = {value}
        else:
            wanted = set(value)
        truthy = {bool(v) for v in wanted}
        if len(truthy) != 1:
            # Asking for both True and False, or for neither, is not a filter.
            return [] if operator in ('=', 'in') else [('id', '=', False)]
        missing = truthy.pop()
        if operator in ('!=', 'not in'):
            missing = not missing
        return [('job_id', '=', False)] if missing else [('job_id', '!=', False)]

    def _retail_basic_salary(self):
        """The monthly basic salary the hourly rate is derived from.

        sudo because the calculation runs from a cron and from a manager's approval screen, and
        neither of those users may read a wage. The figure never leaves this model as a wage --
        only as an hourly rate stamped onto an attendance record, which is protected separately.
        """
        self.ensure_one()
        version = self.sudo()
        return version.contract_wage or version.wage or 0.0


# The rate and the amount give the wage back (rate x paid hours x days = wage), so they, and
# everything quoting them, are for the people who decide or pay overtime (house rule 10).
OVERTIME_MONEY_READERS = ('hr.group_hr_user,ar_hr.group_operations_manager,'
                          'ar_hr.group_finance_manager,ar_hr.group_ceo')


class HrAttendanceOvertime(models.Model):
    """Overtime, calculated from the same paired scans that produced the attendance record.

    WHY THIS LIVES ON hr.attendance AND NOT IN A MODEL OF ITS OWN
    -------------------------------------------------------------
    An overtime hour is not a separate fact from an attendance hour -- it is the same check-out,
    read against the shift the employee was rostered on. A parallel table would need its own copy
    of who worked when, and the moment a pair is rebuilt (which happens: pairing has been rewritten
    three times on real data) the two would disagree, with the payable one being the stale copy.
    Here there is one row, and rebuilding the attendance rebuilds the overtime with it.

    THE RULES, AS HR GAVE THEM
    --------------------------
      * Overtime begins when a full hour has passed after the end of the basic shift.
      * Nothing under a whole hour is counted at all -- 50 minutes is zero, 1h50 is one hour.
      * It is paid at an hourly rate derived from the basic salary, not as a flat amount:
            basic salary / days per month / paid hours per day
      * Paid hours per day is 9 for most people and 8 for accountants.
      * One rate. No premium for a rest day, a night shift or a public holiday.
      * An overtime hour is paid as one ordinary hour. The multiplier is a setting (ar_attendance.overtime_multiplier), stamped
        onto every record it was applied to, so changing it later is a change of value.
      * No ceiling on the number of hours.
      * Paid with the same month's salary.
      * Head office staff get no overtime at all.
      * Branch managers get none either, except under an approved exception.

    WHERE THE CLOCK STARTS, AND WHY
    -------------------------------
    At the END OF THE ROSTERED SHIFT, not at the employee's own check-in plus their shift length.
    Confirmed with the user before this was written, and it matters in one specific case: somebody
    who arrives an hour late and stays an hour late. Measuring from their actual arrival would hand
    them a full hour of overtime for time they owed anyway, and the lateness engine would then
    deduct for the same hour -- one event, paid once and charged once, which is not a wash but a
    muddle. Measuring from the schedule keeps the two independent: lateness is settled by
    retail.attendance.day, and overtime only ever measures time past the hour the branch
    actually closed for that person.

    A CONSEQUENCE WORTH STATING
    ---------------------------
    "Paid hours per day" (9 or 8) and the rostered shift length are separate numbers and can
    disagree -- an accountant rostered on a nine hour shift is still paid at an eight hour divisor.
    That is what HR said, so it is what happens, and the explanation on the record says so out loud
    rather than letting a reader assume the two are the same figure.

    RECALCULATION IS REFUSED ONCE SOMEBODY HAS DECIDED
    --------------------------------------------------
    An approved or refused record is never recomputed by the cron. These numbers go into pay, and
    a rule change six weeks later must not silently rewrite a figure a named person signed off. HR
    can send one back to draft deliberately, which is a decision with a name on it rather than a
    side effect.
    """
    _inherit = 'hr.attendance'

    # ------------------------------------------------------------------ the reason, in the reader's language

    retail_overtime_reason = fields.Text(
        compute='_compute_retail_overtime_reason', string="Why",
        groups=OVERTIME_MONEY_READERS,
        help="The explanation, written again from the stored figures each time it is read, in the "
             "reader's own language (owner, 2026-09-29): the stored one was written once, in the "
             "language of whoever -- usually the scheduled job -- calculated it.")

    # Every stored figure it reads, or a reason read once stays cached after a recalculation has
    # moved the figures under it. One line, two at most: what was worked and how many whole hours it
    # makes. The rate is on the form beside it, so the reason no longer recites the salary division,
    # and a change of the multiplier is never narrated as "was / became" -- the re-stamps stay
    # stored as facts and are not said at all (owner, the same day).
    @api.depends_context('lang')
    @api.depends('check_out', 'retail_day_id.shift_type_id', 'retail_day_id.expected_end',
                 'retail_overtime_hours', 'retail_overtime_minutes',
                 'retail_overtime_rate', 'retail_overtime_rate_unknown',
                 'retail_overtime_multiplier', 'retail_overtime_exception_id',
                 'retail_overtime_rest_day', 'retail_overtime_rest_day_reason',
                 'retail_overtime_proposed_by', 'retail_overtime_explanation')
    def _compute_retail_overtime_reason(self):
        settings = self.env['retail.attendance.punch']._pairing_settings()
        for attendance in self:
            record = attendance.sudo()
            day = record.retail_day_id
            shift = day.shift_type_id
            hours = "%g" % record.retail_overtime_hours
            if record.retail_overtime_rest_day and record.retail_overtime_hours:
                # The whole day was the rest, so there is no shift end to be past: the old
                # sentence measured from one anyway and said 539 minutes after 5 PM for a day
                # that ended at 8:30 PM.
                lines = [_("Worked %(worked)s hours on the weekly rest day, so %(hours)s whole "
                           "hour(s) count.",
                           worked=_hours_minutes(record.retail_overtime_minutes),
                           hours=hours)]
                if record.retail_overtime_rest_day_reason:
                    lines.append(_("%(who)s raised it: %(why)s",
                                   who=record.retail_overtime_proposed_by.name
                                   or _("HR"),
                                   why=record.retail_overtime_rest_day_reason))
            elif record.retail_overtime_hours and shift and day.expected_end:
                to_local = lambda moment: moment.replace(tzinfo=ZoneInfo('UTC')).astimezone(
                    settings['tz'])
                lines = [_("Left %(minutes)s minutes after the %(shift)s shift ended at "
                           "%(end)s, so %(hours)s whole hour(s) count.",
                           minutes=record.retail_overtime_minutes, shift=shift.name,
                           end=format_clock(self.env, to_local(day.expected_end)),
                           hours=hours)]
            elif record.retail_overtime_hours:
                # Not linked to its day yet (the rebuild has not reached it): the stored minutes
                # still say it.
                lines = [_("Left %(minutes)s minutes after the shift ended, so %(hours)s whole "
                           "hour(s) count.", minutes=record.retail_overtime_minutes,
                           hours=hours)]
            else:
                attendance.retail_overtime_reason = record.retail_overtime_explanation \
                    or False
                continue
            # The multiplier the record was stamped with, never today's. Said only when an
            # overtime hour is not an ordinary hour, which is the rule today.
            multiplier = record.retail_overtime_multiplier \
                or record._retail_infer_overtime_multiplier() or None
            if multiplier and abs(multiplier - 1.0) > 1e-9:
                lines.append(_("An overtime hour is paid as %(multiplier)s ordinary hours.",
                               multiplier="%g" % multiplier))
            if record.retail_overtime_rate_unknown:
                lines.append(_("No basic salary is on file, so the value is not known yet."))
            if record.retail_overtime_exception_id:
                lines.append(_("Granted to a branch manager under the exception approved by "
                               "%(who)s.", who=record.retail_overtime_exception_id.decided_by
                               .name or _("the Operations Manager")))
            attendance.retail_overtime_reason = "\n".join(lines)

    # ------------------------------------------------------------------ the form and the cards The
    # overtime screen as cards: one line under the hours, one line saying where the request stands,
    # and whether a closed month holds it. Plain words for everybody, team leaders included, so none
    # of them carries money.

    retail_overtime_month_closed = fields.Boolean(
        related='retail_day_id.is_closed', string="Month Closed",
        help="The financial month holding this day has been closed. A request still undecided "
             "then is not paid and no longer waits on anybody.")
    retail_overtime_hours_note = fields.Char(
        compute='_compute_retail_overtime_notes', string="Hours Note")
    retail_overtime_status_note = fields.Char(
        compute='_compute_retail_overtime_notes', string="Where It Stands")
    # The card's face. Through the employee in sudo (a related field reads as the superuser), so
    # a role sees the photo of somebody whose employee record they may not open.
    retail_overtime_avatar = fields.Binary(related='employee_id.avatar_128', string="Photo")
    # The two scans as a clock on the branch's time, without the date the form already names.
    retail_overtime_in_clock = fields.Char(
        compute='_compute_retail_overtime_notes', string="Arrived")
    retail_overtime_out_clock = fields.Char(
        compute='_compute_retail_overtime_notes', string="Left")

    @api.depends_context('lang')
    @api.depends('retail_overtime_state', 'retail_overtime_minutes',
                 'retail_overtime_rest_day', 'retail_overtime_month_closed',
                 'retail_overtime_proposed_by', 'retail_overtime_proposed_on',
                 'retail_overtime_decided_by', 'retail_overtime_decided_on',
                 'retail_overtime_adjusted', 'retail_overtime_adjusted_hours',
                 'retail_overtime_calculated_hours', 'retail_overtime_adjustment_reason',
                 'retail_day_id.close_id', 'check_in', 'check_out')
    def _compute_retail_overtime_notes(self):
        tz = self.env['retail.attendance.punch']._pairing_settings()['tz']
        clock = lambda moment: format_clock(self.env, moment.replace(
            tzinfo=ZoneInfo('UTC')).astimezone(tz)) if moment else False
        for attendance in self:
            record = attendance.sudo()
            attendance.retail_overtime_in_clock = clock(record.check_in)
            attendance.retail_overtime_out_clock = clock(record.check_out)
            minutes = record.retail_overtime_minutes
            if record.retail_overtime_rest_day:
                attendance.retail_overtime_hours_note = _(
                    "from %(worked)s worked", worked=_hours_minutes(minutes))
            elif minutes:
                attendance.retail_overtime_hours_note = _(
                    "%(minutes)s minutes after the shift", minutes=minutes)
            else:
                attendance.retail_overtime_hours_note = False
            attendance.retail_overtime_status_note = record._retail_overtime_status()

    def _retail_overtime_status(self):
        """Where the request stands, in one sentence."""
        self.ensure_one()
        state = self.retail_overtime_state
        when = lambda moment: format_date(
            self.env, fields.Datetime.context_timestamp(self, moment).date()) if moment else ''
        if state in ('draft', 'proposed') and self.retail_overtime_month_closed:
            close = self.retail_day_id.close_id
            line = _("The month %(start)s to %(end)s was closed before this was decided, so it "
                     "is not paid.", start=format_date(self.env, close.date_from),
                     end=format_date(self.env, close.date_to))
        elif state == 'draft':
            line = _("Waiting for the General Manager's approval.")
        elif state == 'proposed':
            line = _("%(who)s put it forward on %(day)s. Waiting for the General Manager.",
                     who=self.retail_overtime_proposed_by.name or _("The system"),
                     day=when(self.retail_overtime_proposed_on))
        elif state == 'approved':
            line = _("Approved by %(who)s on %(day)s.",
                     who=self.retail_overtime_decided_by.name or _("the General Manager"),
                     day=when(self.retail_overtime_decided_on))
        elif state == 'refused':
            line = _("Refused by %(who)s on %(day)s.",
                     who=self.retail_overtime_decided_by.name or _("the General Manager"),
                     day=when(self.retail_overtime_decided_on))
        elif state == 'compensated':
            return _("%(who)s gave a compensatory rest day instead of the money on %(day)s.",
                     who=self.retail_overtime_decided_by.name or _("HR"),
                     day=when(self.retail_overtime_decided_on))
        else:
            return False
        if self.retail_overtime_adjusted:
            line += " " + _("The hours were changed: %(why)s",
                            why=self.retail_overtime_adjustment_reason or '')
        return line

    def _read_group_employee_id(self, resources, domain):
        """hr_attendance widens an employee grouping by searching on attendance_manager_id, a field
        only attendance officers may read. HR officers group the overtime list
        by employee without being attendance officers, and got an access error instead of the
        list. For them the groups are the employees the rows already name."""
        if not self.env.user.has_group('hr_attendance.group_hr_attendance_officer'):
            return resources
        return super()._read_group_employee_id(resources, domain)

    retail_overtime_state = fields.Selection(
        [('not_eligible', 'Not entitled'),
         ('none', 'No overtime'),
         ('draft', 'Waiting for the General Manager'),
         ('proposed', 'Put forward, with the General Manager'),
         ('approved', 'Approved'),
         ('refused', 'Refused'),
         # A rest day worked that HR gives back as a day off instead of the money: chosen and taken
         # back in ar_leave, which keeps the balance.
         ('compensated', 'Compensatory rest day')],
        default='none', readonly=True, index=True, copy=False,
        # "Approval", not "Status": hr_attendance ships its own overtime_status field, and two
        # fields with the same label on one model make every list column and filter ambiguous.
        # Ours is about who signed it off; Odoo's is about its own rule engine, which this
        # database cannot use anyway (see expected_hours_unknown).
        string="Overtime Approval")

    retail_overtime_waiting_me = fields.Boolean(
        compute='_compute_retail_overtime_waiting_me',
        search='_search_retail_overtime_waiting_me', string="Waiting for Me")

    # The hours may be lowered before they are approved: the fingerprint says how long somebody
    # stayed, not how much of it was work that was asked for. Never above what the fingerprint
    # shows, and always with the reason.
    retail_overtime_calculated_hours = fields.Float(
        readonly=True, copy=False, string="Hours From the Fingerprint",
        help="What the scans give: the minutes past the shift end in whole overtime periods.")
    retail_overtime_adjusted = fields.Boolean(readonly=True, copy=False,
                                                  string="Adjusted by HR")
    retail_overtime_adjusted_hours = fields.Float(readonly=True, copy=False,
                                                      string="Hours Set by HR")
    retail_overtime_adjustment_reason = fields.Text(readonly=True, copy=False,
                                                        string="Why the Hours Were Changed")
    retail_overtime_adjusted_by = fields.Many2one('res.users', readonly=True, copy=False,
                                                      string="Adjusted By")
    retail_overtime_adjusted_on = fields.Datetime(readonly=True, copy=False,
                                                      string="Adjusted On")
    # Whether the person looking may change the hours now: the Edit button shows for them only.
    retail_overtime_may_adjust = fields.Boolean(
        compute='_compute_retail_overtime_may_adjust', string="May Change the Hours")

    retail_overtime_minutes = fields.Integer(
        readonly=True, copy=False, string="Minutes Past Shift End",
        help="Whole minutes worked after the rostered shift ended, before the whole-hour rule is "
             "applied. Shown so that an employee who fell just short can see by how much.")
    retail_overtime_hours = fields.Float(
        readonly=True, copy=False, string="Overtime Hours",
        help="The payable hours: the minutes past the shift end, rounded DOWN to whole hours. "
             "Anything under one full hour is zero.")

    retail_overtime_base_hours = fields.Float(
        readonly=True, copy=False, string="Paid Hours Per Day", groups=OVERTIME_MONEY_READERS,
        help="The divisor used for this employee's hourly rate, stamped at the time of "
             "calculation so that later changes to the classification do not rewrite this figure.")
    retail_overtime_class_id = fields.Many2one(
        'retail.overtime.class', readonly=True, copy=False, ondelete='set null',
        string="Overtime Class")
    # A Float and NOT a Monetary, though it is expressed in money. Monetary rounds to the
    # currency's two decimals, and this figure is then MULTIPLIED by the hours: at 9000 a month it
    # stores 33.33 instead of 33.3333, and two overtime hours come out 0.007 short of the amount
    # printed beside it. A pay line whose own rate does not reconcile with its own total is the
    # same failure as a deduction nobody can read back -- so the rate keeps four decimals and the
    # amount, which really is money, is the field that rounds.
    retail_overtime_rate = fields.Float(
        readonly=True, copy=False, string="Hourly Rate", digits=(16, 4),
        groups=OVERTIME_MONEY_READERS,
        help="Basic salary divided by the days per month and then by the paid hours per day. A "
             "plain stored figure, not a related one: it is what the rate WAS on this day, and it "
             "must not follow a later pay rise backwards.")
    # Stamped beside the rate it produced. The rate alone cannot say which rule made it, and when
    # the rule changed the only way to tell an old stamp from a new one was to re-derive the base
    # rate from today's salary and divide -- which stops working the moment anybody's salary moves.
    # From now on the record says it outright.
    retail_overtime_multiplier = fields.Float(
        readonly=True, copy=False, string="Overtime Multiplier", digits=(16, 4),
        groups=OVERTIME_MONEY_READERS,
        help="How many ordinary hours one overtime hour was paid as when this rate was worked "
             "out. Empty on records calculated before the multiplier was recorded.")
    # The facts of each re-stamp -- the day, the multiplier and rate before and after -- and not a
    # sentence. Kept for the record and never said on the screen.
    retail_overtime_restamps = fields.Json(
        readonly=True, copy=False, string="Rate Re-stamps", groups=OVERTIME_MONEY_READERS,
        help="Each time a change of the overtime multiplier moved this record's rate.")
    retail_overtime_amount = fields.Monetary(
        readonly=True, copy=False, string="Overtime Pay", groups=OVERTIME_MONEY_READERS,
        currency_field='retail_overtime_currency_id')
    # Through the employee, because hr.attendance carries no company_id of its own -- it reaches
    # its company through the employee like every other figure on it.
    retail_overtime_currency_id = fields.Many2one(
        'res.currency', related='employee_id.company_id.currency_id', readonly=True)

    retail_overtime_job_unset = fields.Boolean(
        readonly=True, copy=False, string="Job Position Missing",
        help="The employee had no job position when this was calculated, so the overtime class "
             "fell back to the default. The hours are right; the rate is provisional.")

    retail_overtime_rate_unknown = fields.Boolean(
        readonly=True, copy=False, string="Rate Unknown",
        help="True when the employee has no basic salary on file, so the hourly rate could not be "
             "derived. The pay figure is then zero because nothing is known, not because nothing "
             "is owed -- the hours themselves are still recorded and still approvable.")

    retail_overtime_exception_id = fields.Many2one(
        'retail.overtime.exception', readonly=True, copy=False, ondelete='set null',
        string="Manager Exception",
        help="The approved exception that entitled a branch manager to this overtime.")

    retail_overtime_explanation = fields.Text(
        readonly=True, copy=False, string="Overtime Explanation", groups=OVERTIME_MONEY_READERS,
        help="Why this record carries the overtime figure it does, in the words somebody can "
             "repeat back to the employee.")

    retail_overtime_proposed_by = fields.Many2one(
        'res.users', readonly=True, copy=False, string="Proposed By",
        help="Who put this day forward as the weekly rest worked. Not the person who decides it "
             "is paid.")
    retail_overtime_proposed_on = fields.Datetime(
        readonly=True, copy=False, string="Put Forward On")
    retail_overtime_decided_by = fields.Many2one(
        'res.users', readonly=True, copy=False, string="Decided By",
        help="The General Manager, who made the final decision. Never the person who "
             "proposed.")
    retail_overtime_decided_on = fields.Datetime(readonly=True, copy=False)
    retail_overtime_refusal_reason = fields.Text(readonly=True, copy=False)

    # The weekly rest not taken. Six days' work and one day's rest a week; a week of seven worked
    # days means the rest was worked, and that day's hours are overtime. Set by the run when it
    # counts seven, or by HR with the reason when it cannot (a scan missing on another day of the
    # week). Either way it waits on the General Manager.
    retail_overtime_rest_day = fields.Boolean(
        readonly=True, copy=False, string="Weekly Rest Worked")
    retail_overtime_rest_day_reason = fields.Text(
        readonly=True, copy=False, string="Why It Was Raised",
        help="Written by HR when they put the day forward themselves. Empty when the system found "
             "seven worked days in the week on its own.")

    # ------------------------------------------------------------------ the calculation

    @api.model
    def _cron_calculate_overtime(self, employee_ids=None, date_from=None, date_to=None):
        """Evaluate overtime on every attendance that nobody has decided on yet.

        Runs after pairing and after the attendance days, because both are inputs: pairing supplies
        the check-out, and the shift day it stamps is what the expected shift is looked up against.
        """
        domain = [
            ('check_out', '!=', False),
            ('retail_overtime_state', 'in', ('none', 'not_eligible', 'draft', 'compensated')),
        ]
        if employee_ids is not None:
            domain.append(('employee_id', 'in', list(employee_ids)))
        if date_from:
            domain.append(('check_in', '>=', fields.Datetime.to_datetime(date_from)))
        if date_to:
            domain.append(('check_in', '<=', fields.Datetime.to_datetime(date_to)))

        # A closed month is left alone by _retail_calculate_overtime itself, for every caller.
        return self.sudo().search(domain, order='employee_id, check_in') \
            ._retail_calculate_overtime()

    def _retail_calculate_overtime(self, force=False):
        """Recalculate overtime on these records.

        `force` reaches records somebody has already approved or refused. It is used only where a
        decision higher up the chain has genuinely changed the answer -- the Operations Manager
        approving a manager exception -- and never by the cron.
        """
        settings = self.env['retail.attendance.punch']._pairing_settings()
        Exception_ = self.env['retail.overtime.exception'].sudo()

        summary = {'considered': 0, 'eligible': 0, 'with_overtime': 0, 'hours': 0.0,
                   'not_entitled': 0, 'rate_unknown': 0}

        # Grouped by employee and shift day, because only the last check-out of a working day can
        # run past the end of that day's shift. A split shift produces two attendance records and
        # one shift end; measuring both against it would pay the morning half for the afternoon.
        by_day = {}
        for attendance in self.sudo():
            if not attendance.check_out:
                continue
            if not force and attendance.retail_overtime_state in ('approved', 'refused'):
                continue
            day = attendance.retail_shift_day
            if not day:
                day = attendance.check_in.replace(tzinfo=ZoneInfo('UTC')) \
                    .astimezone(settings['tz']).date()
            by_day.setdefault((attendance.employee_id, day), self.browse())
            by_day[(attendance.employee_id, day)] |= attendance

        # A closed month's overtime does not move: its figures have gone to payroll. Only the hourly
        # run used to say so, and the HR button and the operations manager's exception decision
        # (force) went on re-pricing approved hours, or approving fresh ones, in a month already
        # closed. Said here, it holds for every caller.
        Close = self.env['retail.attendance.month.close']
        days_of = {}
        for employee, day in by_day:
            days_of.setdefault(employee, []).append(day)
        for employee, days in days_of.items():
            for day in Close._retail_locked_days(employee, days):
                del by_day[(employee, day)]

        # Every policy and roster row the run needs, read once: resolved per record they were 10,953
        # policy tree walks and 8,634 roster lookups an hour. Each day's policy is its own branch's,
        # the one the person was in that day: after a transfer to head office the branch's overtime
        # worked before it read as 'not entitled'.
        employees = self.env['hr.employee'].sudo().union(*[e for e, _d in by_day])
        dated = self._retail_dated_departments(by_day)
        policies = self.env['retail.branch.policy']._retail_policies_by_department(
            self.env['hr.department'].union(*dated.values()))
        rosters = employees._retail_rosters(
            employees, min((d for _e, d in by_day), default=None),
            max((d for _e, d in by_day), default=None)) if by_day else {}
        Policy, Roster = self.env['retail.branch.policy'], self.env['retail.shift.roster']
        rest_not_taken = self._retail_rest_days_not_taken(by_day, settings)
        counted_until = self._retail_overtime_decided_until(by_day, settings)
        # A record put forward waits from the start when it is priced again; each says so in its
        # chatter.
        proposed = self.sudo().filtered(lambda a: a.retail_overtime_state == 'proposed')
        for (employee, day), attendances in by_day.items():
            self._retail_overtime_for_day(
                employee, day, attendances, settings, Exception_, summary,
                policy=policies.get(dated[(employee, day)].id, Policy),
                roster=rosters.get(employee.id, {}).get(day, Roster),
                rest_day=(employee.id, day) in rest_not_taken,
                counted_until=counted_until.get((employee.id, day)))
        for attendance in proposed.filtered(
                lambda a: a.retail_overtime_state != 'proposed'):
            attendance.message_post(body=_(
                "Recalculated by %(who)s: this overtime waits for the General Manager again.",
                who=self.env.user.name))

        _logger.info(
            "retail overtime: %(considered)s records, %(eligible)s entitled, "
            "%(with_overtime)s carrying %(hours).2f payable hours, %(not_entitled)s not entitled, "
            "%(rate_unknown)s with no salary on file", summary)
        return summary

    @api.model
    def _retail_dated_departments(self, pairs):
        """{(employee, day): the department the employee was in on that day} for every pair --
        ar_hr's _retail_department_on, which is the current department for anybody never
        transferred, so the usual run reads nothing more than before."""
        return {(employee, day): employee._retail_department_on(day)
                for employee, day in pairs}

    @api.model
    def _retail_rest_days_not_taken(self, by_day, settings):
        """{(employee id, day)}: the one day of each week its employee worked all seven days of.

        Counted from the days actually worked, never from the roster. The
        roster's rest day is the wrong test: a branch moving somebody's rest from Tuesday to
        Sunday would pay a rest day he took, and a branch that wrote no rest day at all would
        pay none he worked. Seven worked days are seven worked days whatever the roster says.

        The week runs Saturday to Friday, as the roster's does. The day that carries the
        overtime is the one the roster called the rest, when it called one; otherwise the
        Friday, so that each such week yields exactly one day and the same day every run.

        A worked day is a closed attendance. A day off on leave or on an errand has none, so
        such a week falls short of seven and carries nothing -- the cautious reading until HR
        rules on it, and the one that pays nobody for a question still open.
        """
        if not by_day:
            return set()
        weeks = {}
        for employee, day in by_day:
            # Back to the Saturday on or before the day: Monday is 0, Saturday 5.
            weeks.setdefault(employee, set()).add(day - timedelta(days=(day.weekday() - 5) % 7))
        employees = self.env['hr.employee'].sudo().union(*weeks)
        first = min(min(saturdays) for saturdays in weeks.values())
        last = max(max(saturdays) for saturdays in weeks.values()) + timedelta(days=6)

        worked = {}
        # A day either side: a night shift's check-in can fall on the calendar day before its
        # shift day, and the shift day is what is counted.
        for attendance in self.sudo().search([
                ('employee_id', 'in', employees.ids), ('check_out', '!=', False),
                ('check_in', '>=', datetime.combine(first - timedelta(days=1), time.min)),
                ('check_in', '<', datetime.combine(last + timedelta(days=2), time.min))]):
            day = attendance.retail_shift_day or attendance.check_in.replace(
                tzinfo=ZoneInfo('UTC')).astimezone(settings['tz']).date()
            worked.setdefault(attendance.employee_id.id, set()).add(day)

        Policy, Roster = self.env['retail.branch.policy'], self.env['retail.shift.roster']
        # Each day of the week asked of the branch the person was in on it.
        dated = self._retail_dated_departments(
            (employee, saturday + timedelta(days=offset))
            for employee, saturdays in weeks.items() for saturday in saturdays
            for offset in range(7))
        policies = Policy._retail_policies_by_department(
            self.env['hr.department'].union(*dated.values()))
        rosters = employees._retail_rosters(employees, first, last)
        found = set()
        for employee, saturdays in weeks.items():
            days_worked = worked.get(employee.id, set())
            mine = rosters.get(employee.id, {})
            for saturday in saturdays:
                week = [saturday + timedelta(days=offset) for offset in range(7)]
                if not days_worked.issuperset(week):
                    continue
                rest = [day for day in week if employee._retail_expected_shift(
                    day, policies.get(dated[(employee, day)].id, Policy),
                    roster=mine.get(day, Roster))[1] == 'rest']
                found.add((employee.id, rest[0] if rest else week[-1]))
        return found

    def _retail_overtime_decided_until(self, by_day, settings):
        """{(employee id, day): the latest check-out of the day's records already put forward,
        approved or refused}.

        Those are outside the run, and their hours were counted up to their own check-out. A part
        of the same day arriving afterwards -- spooled scans, a hand confirmation -- is measured
        from there, not from the shift end again, or the decided hours are paid twice
.
        """
        if not by_day:
            return {}
        days = [d for _e, d in by_day]
        employees = self.env['hr.employee'].sudo().union(*[e for e, _d in by_day])
        measured = [i for records in by_day.values() for i in records.ids]
        until = {}
        for attendance in self.sudo().search([
                ('id', 'not in', measured), ('employee_id', 'in', employees.ids),
                ('check_out', '!=', False),
                ('retail_overtime_state', 'in', ('proposed', 'approved', 'refused')),
                ('check_in', '>=', datetime.combine(min(days) - timedelta(days=1), time.min)),
                ('check_in', '<', datetime.combine(max(days) + timedelta(days=2), time.min))]):
            day = attendance.retail_shift_day or attendance.check_in.replace(
                tzinfo=ZoneInfo('UTC')).astimezone(settings['tz']).date()
            key = (attendance.employee_id.id, day)
            if (attendance.employee_id, day) in by_day:
                until[key] = max(until.get(key, attendance.check_out), attendance.check_out)
        return until

    def _retail_overtime_for_day(self, employee, day, attendances, settings,
                                     Exception_, summary, policy=None, roster=None,
                                     rest_day=False, counted_until=None):
        summary['considered'] += len(attendances)
        blank = self._retail_overtime_blank()
        policy = policy if policy is not None else employee._retail_policy()

        # ---------------------------------------------------------- entitlement
        entitled, reason, exception = self._retail_overtime_entitlement(
            employee, day, Exception_, policy=policy)
        if not entitled:
            summary['not_entitled'] += len(attendances)
            write_changed(attendances, dict(
                blank, retail_overtime_state='not_eligible',
                retail_overtime_explanation=reason))
            return

        # After entitlement on purpose: head office and branch managers carry no overtime for a
        # rest worked any more than for an evening stayed.
        if rest_day or attendances.filtered('retail_overtime_rest_day_reason'):
            self._retail_rest_day_overtime(employee, day, attendances, policy, summary,
                                               exception)
            return

        in_force = settings.setdefault('shift_in_force', {})
        shift, source = employee._retail_expected_shift(day, policy, roster=roster,
                                                            in_force=in_force)
        # Measured from the end of the shift the day was worked on (change 2): the same match the
        # day's lateness reads, so an allowed evening shift is not all overtime over a morning one,
        # and a second shift the same day is what lies past the first one's end.
        first = min(attendances.mapped('check_in'))
        shift, source = employee._retail_match_shift(
            day, first.replace(tzinfo=ZoneInfo('UTC')).astimezone(settings['tz']),
            policy, shift, source, in_force, roster=roster)
        # A branch day nobody rostered is measured against the full day (nine hours, eight for the
        # accountants), and what is over it is overtime waiting for approval. Branches only: head
        # office keeps its fixed 09:00-17:00 and is never 'unset', and is refused overtime above in
        # any case.
        if source == 'unset' and policy and policy.shift_policy == 'roster' \
                and all(attendance.check_out for attendance in attendances):
            self._retail_no_shift_overtime(employee, day, attendances, policy, summary,
                                               exception, counted_until)
            return
        if not shift or source in ('unset', 'nopolicy', 'rest'):
            # No schedule means no end of shift, and overtime is measured from the end of the
            # shift. Inventing one would put a number in somebody's pay.
            write_changed(attendances, dict(
                blank, retail_overtime_state='none',
                retail_overtime_explanation=_(
                    "Overtime is measured from the end of the rostered shift, and no shift is "
                    "assigned for %(day)s. Enter it in the roster and recalculate -- nothing has "
                    "been counted either way.", day=day)))
            return

        summary['eligible'] += len(attendances)
        start_local, end_local = employee._retail_shift_window(shift, day, settings['tz'])

        # The day's last check-out is the only one that can be past the shift end. Every other
        # record on the day is entitled but carries no overtime, and says so.
        last = max(attendances, key=lambda a: a.check_out)
        others = attendances - last
        if others:
            write_changed(others, dict(
                blank, retail_overtime_state='none',
                retail_overtime_explanation=_(
                    "Overtime for a working day is counted once, on the last check-out of the "
                    "day. This record is an earlier part of %(day)s.", day=day)))

        check_out_local = last.check_out.replace(tzinfo=ZoneInfo('UTC')).astimezone(settings['tz'])
        # Measured in UTC: two times in the same zone subtract as wall clocks, and on the night the
        # clocks change that is an hour off.
        end_utc = end_local.astimezone(ZoneInfo('UTC'))
        if counted_until:
            counted_utc = counted_until.replace(tzinfo=ZoneInfo('UTC'))
            if counted_utc > end_utc:
                end_utc = counted_utc
                end_local = counted_utc.astimezone(settings['tz'])
        past_end = last.check_out.replace(tzinfo=ZoneInfo('UTC')) - end_utc
        # Whole minutes, floored, before anything is compared -- the same rule the lateness engine
        # learned the hard way. Seconds must never decide whether an hour is payable.
        minutes = max(0, int(past_end.total_seconds() // 60))
        made_up = self._retail_overtime_beyond_made_up_lateness(
            employee, policy, attendances, start_local, end_local)
        if made_up is not None:
            minutes = min(minutes, made_up)

        increment = self._retail_overtime_increment(policy)
        calculated_hours = (minutes // increment) * increment / 60.0
        payable_hours = calculated_hours
        # A branch adjustment survives a recalculation while the hours still wait on the branch,
        # but never exceeds what the scans now show.
        if last.retail_overtime_adjusted and last.retail_overtime_state == 'draft':
            payable_hours = min(last.retail_overtime_adjusted_hours, calculated_hours)

        base_hours, classification = self._retail_overtime_paid_hours(employee)
        salary = employee._retail_basic_salary()
        days_per_month = self._retail_overtime_days_per_month(policy)
        # Rounded once, here, so that every consumer -- the stored field, the amount derived from it
        # and the sentence explaining both -- is working from the same number. The multiplier is
        # part of the rate itself, so every consumer of the rate -- the amount, the adjustment, the
        # payslip -- pays the same hour. An hour and a half; see _retail_overtime_multiplier.
        multiplier = self._retail_overtime_multiplier()
        rate = round(salary / days_per_month / base_hours * multiplier, 4) \
            if (salary and base_hours) else 0.0

        values = {
            'retail_overtime_minutes': minutes,
            'retail_overtime_calculated_hours': calculated_hours,
            'retail_overtime_hours': payable_hours,
            'retail_overtime_base_hours': base_hours,
            'retail_overtime_class_id': classification.id if classification else False,
            'retail_overtime_rate': rate,
            'retail_overtime_multiplier': multiplier,
            'retail_overtime_amount': payable_hours * rate,
            'retail_overtime_rate_unknown': not salary,
            'retail_overtime_job_unset': not employee.job_id,
            'retail_overtime_exception_id': exception.id if exception else False,
            'retail_overtime_refusal_reason': False,
            'retail_overtime_decided_by': False,
            'retail_overtime_decided_on': False,
            'retail_overtime_proposed_by': False,
            'retail_overtime_proposed_on': False,
        }

        made_up_note = _(
            "Arrived late and stayed the full %(hours)s-hour day: the time after the shift made "
            "up the lateness, so only the %(minutes)s minutes beyond the full day count.",
            hours='%g' % employee._retail_full_day_hours(), minutes=minutes) \
            if made_up is not None else ''
        if not calculated_hours:
            values['retail_overtime_state'] = 'none'
            values['retail_overtime_explanation'] = made_up_note or _(
                "%(minutes)s minutes past the end of the %(shift)s shift. Overtime is only counted "
                "in whole %(increment)s minute periods, so this day carries none.",
                minutes=minutes, shift=shift.name, increment=increment)
            write_changed(last, values)
            return

        if not salary:
            summary['rate_unknown'] += 1

        values['retail_overtime_state'] = (
            'draft' if self._retail_overtime_needs_approval(policy) else 'approved')
        if values['retail_overtime_state'] == 'approved':
            values['retail_overtime_decided_by'] = False
        values['retail_overtime_explanation'] = self._retail_overtime_explanation(
            shift, end_local, check_out_local, minutes, payable_hours, increment,
            base_hours, classification, salary, days_per_month, rate, exception,
            job_unset=not employee.job_id, multiplier=multiplier)
        if made_up_note:
            values['retail_overtime_explanation'] = "%s %s" % (
                made_up_note, values['retail_overtime_explanation'])

        write_changed(last, values)
        summary['with_overtime'] += 1
        summary['hours'] += payable_hours

    @api.model
    def _retail_overtime_beyond_made_up_lateness(self, employee, policy, attendances,
                                                    start_local, end_local):
        """On a day whose lateness the full day made up (the day engine's
        _retail_late_forgiven), the minutes of overtime: only the time worked beyond the full
        day, so the make-up is not paid as overtime as well. None on any other day, which keeps its rule.
        Asked of the scans, the way the day engine asks it, so neither run waits on the other."""
        grace = policy.grace_minutes if policy else 0
        first_in = min(attendances.mapped('check_in'))
        last_out = max(attendances.mapped('check_out'))
        utc = lambda moment: moment.astimezone(ZoneInfo('UTC')).replace(tzinfo=None)
        # As the day engine measures it: the difference, floored.
        late = int(max(timedelta(), first_in.replace(tzinfo=ZoneInfo('UTC')) - start_local)
                   .total_seconds() // 60)
        early = _whole_minutes(utc(end_local)) - _whole_minutes(last_out)
        present = sum(_whole_minutes(a.check_out) - _whole_minutes(a.check_in)
                      for a in attendances)
        Day = self.env['retail.attendance.day']
        if not Day._retail_late_forgiven(
                employee, late > grace, early > Day._retail_motammem_grace(policy), present):
            return None
        return max(0, present - round(employee._retail_full_day_hours() * 60))

    def _retail_no_shift_overtime(self, employee, day, attendances, policy, summary,
                                      exception, counted_until=None):
        """A branch day with no shift: the time present over the full day is overtime, put to the
        same approval as any other.

        The full day is the one the shortfall is measured against (_retail_full_day_hours):
        nine hours, eight for the accountants. Whole minutes per record, floored, then whole
        overtime periods, priced at the ordinary overtime hour -- the rules of every other day.
        """
        blank = self._retail_overtime_blank()
        last = max(attendances, key=lambda a: a.check_out)
        others = attendances - last
        if others:
            write_changed(others, dict(
                blank, retail_overtime_state='none',
                retail_overtime_explanation=_(
                    "Overtime for a working day is counted once, on the last check-out of the "
                    "day. This record is an earlier part of %(day)s.", day=day)))
        full_minutes = round(employee._retail_full_day_hours() * 60)
        full_text = '%g' % employee._retail_full_day_hours()
        if counted_until:
            # Part of the day was already put forward or decided: the full day may have been
            # counted there, and counting it again here would pay it twice.
            write_changed(last, dict(
                blank, retail_overtime_state='none',
                retail_overtime_explanation=_(
                    "Part of %(day)s was already put forward or decided for overtime, so this "
                    "later part is left to HR rather than counted against the full day again.",
                    day=day)))
            return

        present = sum(max(0, int((a.check_out - a.check_in).total_seconds() // 60))
                      for a in attendances)
        minutes = max(0, present - full_minutes)
        increment = self._retail_overtime_increment(policy)
        calculated_hours = (minutes // increment) * increment / 60.0
        payable_hours = calculated_hours
        if last.retail_overtime_adjusted and last.retail_overtime_state == 'draft':
            payable_hours = min(last.retail_overtime_adjusted_hours, calculated_hours)

        base_hours, classification = self._retail_overtime_paid_hours(employee)
        salary = employee._retail_basic_salary()
        days_per_month = self._retail_overtime_days_per_month(policy)
        multiplier = self._retail_overtime_multiplier()
        rate = round(salary / days_per_month / base_hours * multiplier, 4) \
            if (salary and base_hours) else 0.0
        values = {
            'retail_overtime_minutes': minutes,
            'retail_overtime_calculated_hours': calculated_hours,
            'retail_overtime_hours': payable_hours,
            'retail_overtime_base_hours': base_hours,
            'retail_overtime_class_id': classification.id if classification else False,
            'retail_overtime_rate': rate,
            'retail_overtime_multiplier': multiplier,
            'retail_overtime_amount': payable_hours * rate,
            'retail_overtime_rate_unknown': not salary,
            'retail_overtime_job_unset': not employee.job_id,
            'retail_overtime_exception_id': exception.id if exception else False,
            'retail_overtime_refusal_reason': False,
            'retail_overtime_decided_by': False,
            'retail_overtime_decided_on': False,
            'retail_overtime_proposed_by': False,
            'retail_overtime_proposed_on': False,
        }
        if not calculated_hours:
            values['retail_overtime_state'] = 'none'
            values['retail_overtime_explanation'] = _(
                "No shift was assigned for %(day)s, so the day is measured against a full "
                "%(full)s-hour day: %(present)s present, %(minutes)s minutes over it. Overtime is "
                "only counted in whole %(increment)s minute periods, so this day carries none.",
                day=day, full=full_text, present=_hours_minutes(present), minutes=minutes,
                increment=increment)
            write_changed(last, values)
            return

        if not salary:
            summary['rate_unknown'] += 1
        values['retail_overtime_state'] = (
            'draft' if self._retail_overtime_needs_approval(policy) else 'approved')
        values['retail_overtime_explanation'] = _(
            "No shift was assigned for %(day)s, so the day is measured against a full "
            "%(full)s-hour day: %(present)s present, %(minutes)s minutes over it. Counted in "
            "whole %(increment)s minute periods: %(hours)s hours at %(rate)s an hour.",
            day=day, full=full_text, present=_hours_minutes(present), minutes=minutes,
            increment=increment, hours='%g' % payable_hours, rate='%.2f' % rate)
        write_changed(last, values)
        summary['with_overtime'] += 1
        summary['hours'] += payable_hours

    def _retail_rest_day_overtime(self, employee, day, attendances, policy, summary,
                                      exception):
        """The weekly rest worked: every hour of the day is overtime, put straight to the
        operations manager.

        Every hour and not the minutes past a shift end, because there is no shift to be past:
        the whole day was the rest. Measured from the scans, never typed -- the request HR or the
        branch can raise only names the day. Rounded down to whole periods and priced at the
        ordinary overtime hour, the same rule as any other (owner, the same day: "the hour as an
        ordinary hour"). No branch-manager step: it goes to the operations manager as it stands.
        """
        blank = self._retail_overtime_blank()
        last = max(attendances, key=lambda a: a.check_out)
        others = attendances - last
        if others:
            write_changed(others, dict(
                blank, retail_overtime_state='none',
                retail_overtime_explanation=_(
                    "Overtime for a working day is counted once, on the last check-out of the "
                    "day. This record is an earlier part of %(day)s.", day=day)))

        # Whole minutes per record, floored before they are added, as everywhere else here.
        minutes = sum(max(0, int((a.check_out - a.check_in).total_seconds() // 60))
                      for a in attendances)
        increment = self._retail_overtime_increment(policy)
        hours = (minutes // increment) * increment / 60.0
        base_hours, classification = self._retail_overtime_paid_hours(employee)
        salary = employee._retail_basic_salary()
        days_per_month = self._retail_overtime_days_per_month(policy)
        multiplier = self._retail_overtime_multiplier()
        rate = round(salary / days_per_month / base_hours * multiplier, 4) \
            if (salary and base_hours) else 0.0

        reason = last.retail_overtime_rest_day_reason
        if reason:
            why = _("%(who)s put %(day)s forward as the weekly rest worked: %(why)s",
                    who=last.retail_overtime_proposed_by.name or _("HR"),
                    day=day, why=reason)
        else:
            why = _("Every day of the week of %(day)s was worked, so the weekly rest was not "
                    "taken.", day=day)
        explanation = _(
            "%(why)s All %(minutes)s minutes worked that day are overtime, counted in whole "
            "%(increment)s minute periods: %(hours)s hour(s) at the ordinary overtime rate. It "
            "waits on the General Manager.",
            why=why, minutes=minutes, increment=increment, hours="%g" % hours)

        write_changed(last, dict(
            blank,
            retail_overtime_rest_day=True,
            retail_overtime_minutes=minutes,
            retail_overtime_calculated_hours=hours,
            retail_overtime_hours=hours,
            retail_overtime_base_hours=base_hours,
            retail_overtime_class_id=classification.id if classification else False,
            retail_overtime_rate=rate,
            retail_overtime_multiplier=multiplier,
            retail_overtime_amount=hours * rate,
            retail_overtime_rate_unknown=not salary,
            retail_overtime_job_unset=not employee.job_id,
            retail_overtime_exception_id=exception.id if exception else False,
            retail_overtime_state='proposed' if hours else 'none',
            # Who raised it by hand stays on the record through every later run.
            retail_overtime_proposed_by=last.retail_overtime_proposed_by.id
            if reason else False,
            retail_overtime_proposed_on=(last.retail_overtime_proposed_on
                                             or fields.Datetime.now()) if hours else False,
            retail_overtime_explanation=explanation))
        if hours:
            if not salary:
                summary['rate_unknown'] += 1
            summary['with_overtime'] += 1
            summary['hours'] += hours

    # ------------------------------------------------------------------ the rest, by hand

    def action_overtime_rest_day(self):
        """HR: this day was the weekly rest, and it was worked.

        For the week the run cannot see as seven worked days -- a scan missing on another day.
        Names the day and nothing else: the hours still come from this day's scans."""
        self.ensure_one()
        self._retail_overtime_check_hr()
        self._retail_overtime_check_rest_day_open()
        return {
            'type': 'ir.actions.act_window',
            'name': _("Weekly Rest Worked"),
            'res_model': 'retail.overtime.rest.day.wizard',
            'view_mode': 'form',
            'target': 'new',
            'context': {'default_attendance_id': self.id},
        }

    def _retail_overtime_check_rest_day_open(self):
        if self.retail_overtime_state in ('proposed', 'approved', 'refused', 'compensated'):
            raise UserError(_(
                "This day's overtime is already put forward or decided. Ask the General Manager "
                "to reopen it first."))
        if not self.check_out:
            raise UserError(_(
                "This day has no check-out, so there are no hours to count yet. Complete the "
                "attendance first."))

    def _retail_overtime_rest_day_request(self, reason):
        self.ensure_one()
        self._retail_overtime_check_hr()
        self._retail_overtime_check_rest_day_open()
        if not (reason or '').strip():
            raise UserError(_("Write why this day was the weekly rest."))
        record = self.sudo()
        day = record.retail_shift_day or record.check_in.replace(
            tzinfo=ZoneInfo('UTC')).astimezone(
            self.env['retail.attendance.punch']._pairing_settings()['tz']).date()
        entitled, why_not, _exception = self._retail_overtime_entitlement(
            record.employee_id, day)
        if not entitled:
            raise UserError(why_not)
        # The run leaves a closed month alone; this goes around the run, so it says so itself.
        if self.env['retail.attendance.month.close']._retail_locked_days(
                record.employee_id, [day]):
            raise UserError(_(
                "%(day)s is in a closed month. Its figures have gone to payroll; reopening the "
                "month is the General Manager's.", day=day))
        # The whole day, not this one record: a split day's hours are all the rest worked.
        same_day = record.search([('employee_id', '=', record.employee_id.id),
                                  ('check_out', '!=', False),
                                  ('retail_shift_day', '=', day)]) or record
        last = max(same_day, key=lambda a: a.check_out)
        last.write({'retail_overtime_rest_day_reason': reason,
                    'retail_overtime_proposed_by': self.env.uid,
                    'retail_overtime_proposed_on': fields.Datetime.now()})
        same_day._retail_calculate_overtime()
        last.message_post(body=_(
            "%(who)s put this day forward as the weekly rest worked: %(why)s",
            who=self.env.user.name, why=reason))
        return True

    def _retail_overtime_blank(self):
        """Every overtime figure cleared. Used whenever the answer is 'none', so a record that
        used to carry hours and no longer should is emptied rather than left showing yesterday's
        number next to today's status."""
        return {
            'retail_overtime_minutes': 0,
            'retail_overtime_hours': 0.0,
            'retail_overtime_base_hours': 0.0,
            'retail_overtime_class_id': False,
            'retail_overtime_rate': 0.0,
            'retail_overtime_amount': 0.0,
            'retail_overtime_rate_unknown': False,
            'retail_overtime_job_unset': False,
            'retail_overtime_exception_id': False,
            'retail_overtime_refusal_reason': False,
            'retail_overtime_decided_by': False,
            'retail_overtime_decided_on': False,
            'retail_overtime_proposed_by': False,
            'retail_overtime_proposed_on': False,
            'retail_overtime_calculated_hours': 0.0,
            'retail_overtime_adjusted': False,
            'retail_overtime_adjusted_hours': 0.0,
            'retail_overtime_adjustment_reason': False,
            'retail_overtime_adjusted_by': False,
            # Not the reason: that is a person's statement, and it is what keeps a day HR or the
            # branch raised by hand counted as the rest worked through every later run.
            'retail_overtime_rest_day': False,
        }

    # ------------------------------------------------------------------ entitlement

    @api.model
    def _retail_overtime_entitlement(self, employee, day, Exception_=None, policy=None):
        """(entitled, reason, exception). The reason is filled in only when the answer is no."""
        Exception_ = Exception_ if Exception_ is not None \
            else self.env['retail.overtime.exception'].sudo()
        policy = policy if policy is not None else employee._retail_policy()

        if not policy:
            return False, _(
                "%(employee)s is in a department with no attendance policy, so there is nothing "
                "that says whether overtime applies. Give the department a branch policy first.",
                employee=employee.name), Exception_.browse()

        if not policy.overtime_eligible:
            return False, _(
                "%(department)s is not entitled to overtime. Head office staff are salaried for "
                "the month rather than for the hours.",
                department=policy.department_id.name), Exception_.browse()

        if employee.retail_manages_a_branch:
            exception = Exception_._covering(employee, day)
            if not exception:
                return False, _(
                    "Branch managers are not entitled to overtime. It can be granted for a "
                    "specific period -- a stocktake, for instance -- but only by the Operations "
                    "Manager, and no approved exception covers %(day)s.", day=day), \
                    Exception_.browse()
            return True, False, exception

        return True, False, Exception_.browse()

    # ------------------------------------------------------------------ settings

    @api.model
    def _retail_overtime_increment(self, policy):
        value = policy.overtime_increment_minutes if policy else 0
        return value or FALLBACK_INCREMENT_MINUTES

    @api.model
    def _retail_overtime_days_per_month(self, policy):
        value = policy.overtime_days_per_month if policy else 0
        return value or FALLBACK_DAYS_PER_MONTH

    OVERTIME_MULTIPLIER_PARAM = 'ar_attendance.overtime_multiplier'
    OVERTIME_MULTIPLIER_DEFAULT = 1.0

    @api.model
    def _retail_overtime_multiplier(self):
        """How many ordinary hours one overtime hour is paid as.

        One ordinary hour. It was an hour and a
        half, on Labour Law 14/2025 Art. 121's floor of +35% for daytime
        overtime; the owner chose the hour for hour knowing that. The system parameter overrides
        the default, so a future change of rule is a change of value; nothing seeds that
        parameter, so the default is what applies unless somebody sets it on purpose.
        """
        value = self.env['ir.config_parameter'].sudo().get_param(
            self.OVERTIME_MULTIPLIER_PARAM)
        try:
            return float(value) if value else self.OVERTIME_MULTIPLIER_DEFAULT
        except ValueError:
            return self.OVERTIME_MULTIPLIER_DEFAULT

    # ------------------------------------------------------------------ when the multiplier changes

    RESTAMP_STATES = ('draft', 'proposed', 'approved')

    def _retail_overtime_restamp_excluded(self):
        """The records among these whose pay is settled and must never be re-stamped.

        Attendance knows nothing about payslips (ar_payroll depends on this module, never the
        reverse), so here nothing is settled. ar_payroll overrides this with the attendances
        that fall inside a confirmed payslip.
        """
        return self.browse()

    @api.model
    def _retail_queue_overtime_restamp(self):
        """Run the re-stamp soon, from the hourly overtime job, rather than here and now.

        Called by this module's data on every upgrade. An upgrade loads one module at a time, so
        while this module's data runs, ar_payroll's exclusion of overtime a payslip already paid
        is not loaded yet -- re-stamping then would reach into money that has left. The job runs
        with every module loaded.
        """
        cron = self.env.ref('ar_attendance.ir_cron_calculate_overtime', raise_if_not_found=False)
        if cron:
            cron._trigger()

    @api.model
    def _retail_on_multiplier_change(self):
        """The multiplier setting was changed: unpaid overtime follows it at once. Inside an
        upgrade (the registry still loading) it is queued instead, for the reason above."""
        if self.env.registry.ready:
            self.sudo()._retail_restamp_overtime_multiplier()
        else:
            self._retail_queue_overtime_restamp()

    @api.model
    def _retail_restamp_overtime_multiplier(self):
        """Bring overtime that has not been paid yet onto the current multiplier.

        WHY NOT SIMPLY RECALCULATE
        Recalculating overtime is the engine's job, and the engine starts again from the scans:
        it resets who proposed and who decided, sends a 'proposed' record back to the branch,
        and skips 'approved' ones entirely. Changing the rule must change the money and nothing
        else -- an approval the operations manager already gave stays given. So this touches the
        rate, the amount, the stamp and the record of the re-stamp, and no other field.

        WHICH RECORDS
        Draft, proposed and approved overtime carrying a rate, inside the window the hourly jobs
        keep live (the previous financial month and the current one: older months were paid,
        before go-live outside this system), that is not settled (see
        _retail_overtime_restamp_excluded) and whose stamped multiplier differs from the
        current one. Records from before the multiplier was stamped are recognised by
        re-deriving the base rate: a rate equal to it is a 1x stamp, one equal to 1.5 times it
        is a 1.5x stamp. A rate matching neither -- the salary has changed since -- is left
        exactly as it is and logged by id, because guessing would be worse than not touching it.

        Run from the hourly overtime job, on an upgrade of this module (queued) or of
        ar_payroll, and when the setting changes. Idempotent: a second run finds nothing to do.
        """
        current = self._retail_overtime_multiplier()
        floor = self.env['retail.attendance.day']._retail_live_floor()
        candidates = self.sudo().search([
            ('retail_overtime_state', 'in', self.RESTAMP_STATES),
            ('retail_overtime_rate', '>', 0),
            '|', ('retail_shift_day', '>=', floor),
            '&', ('retail_shift_day', '=', False),
            ('check_in', '>=', fields.Datetime.to_datetime(floor)),
        ])
        excluded = candidates._retail_overtime_restamp_excluded()
        candidates -= excluded
        restamped, recognised, unknown = self.browse(), self.browse(), []
        today = fields.Date.to_string(fields.Date.context_today(self))
        for record in candidates:
            stamped = record.retail_overtime_multiplier
            if not stamped:
                stamped = record._retail_infer_overtime_multiplier()
                if not stamped:
                    unknown.append(record.id)
                    continue
            if abs(stamped - current) < 1e-9:
                if not record.retail_overtime_multiplier:
                    recognised |= record
                continue
            rate = record._retail_restamped_rate(stamped, current)
            record.write({
                'retail_overtime_rate': rate,
                'retail_overtime_multiplier': current,
                'retail_overtime_amount': record.retail_overtime_hours * rate,
                'retail_overtime_restamps': (record.retail_overtime_restamps or []) + [{
                    'date': today, 'old': stamped, 'new': current,
                    'before': record.retail_overtime_rate, 'after': rate}],
            })
            restamped |= record
        # Already right, just never stamped: record the multiplier so they are not re-inferred.
        if recognised:
            recognised.write({'retail_overtime_multiplier': current})
        if unknown:
            _logger.warning(
                "retail overtime: %s unpaid overtime record(s) left on their old rate because "
                "the multiplier they were stamped with could not be recognised (the salary has "
                "probably changed since): ids %s", len(unknown), unknown)
        _logger.info(
            "retail overtime: multiplier %g -- %s record(s) re-stamped, %s recognised as "
            "already right, %s left alone, %s settled and excluded",
            current, len(restamped), len(recognised), len(unknown), len(excluded))
        return restamped

    def _retail_base_overtime_rate(self):
        """Today's salary over the days and the paid hours this record was stamped with, or 0.0
        when there is no salary or no divisor to work from."""
        self.ensure_one()
        employee = self.employee_id.sudo()
        salary = employee._retail_basic_salary()
        base_hours = self.retail_overtime_base_hours
        if not salary or not base_hours:
            return 0.0
        days = self._retail_overtime_days_per_month(employee._retail_policy())
        return salary / days / base_hours

    def _retail_infer_overtime_multiplier(self):
        """1.0 or 1.5 for a record stamped before the multiplier was recorded, else 0.0."""
        self.ensure_one()
        base = self._retail_base_overtime_rate()
        for candidate in (1.0, 1.5) if base else ():
            if abs(round(base * candidate, 4) - self.retail_overtime_rate) < 0.0002:
                return candidate
        return 0.0

    def _retail_restamped_rate(self, stamped, current):
        """The rate at `current`, worked out from the salary again when today's salary still
        gives the stamped rate, the way the calculation itself rounds once. Scaling the rounded
        rate instead drifted: 1.5 to 1 and back left 49.9999 an hour where 50 had been. When the
        salary has moved since, the stamped rate is scaled, because it is what was earned."""
        self.ensure_one()
        base = self._retail_base_overtime_rate()
        if base and abs(round(base * stamped, 4) - self.retail_overtime_rate) < 0.0002:
            return round(base * current, 4)
        return round(self.retail_overtime_rate / stamped * current, 4)

    @api.model
    def _retail_overtime_needs_approval(self, policy):
        return policy.overtime_needs_manager_approval if policy else True

    @api.model
    def _retail_overtime_paid_hours(self, employee):
        """(hours, classification). Falls back loudly rather than silently."""
        classification = employee.sudo().retail_overtime_class_id
        if classification and classification.base_shift_hours:
            return classification.base_shift_hours, classification
        from .retail_overtime_class import FALLBACK_BASE_SHIFT_HOURS
        _logger.warning(
            "retail overtime: no classification resolved for employee %s, using %s hours",
            employee.id, FALLBACK_BASE_SHIFT_HOURS)
        return FALLBACK_BASE_SHIFT_HOURS, classification

    # ------------------------------------------------------------------ the words

    @api.model
    def _retail_overtime_explanation(self, shift, end_local, check_out_local, minutes,
                                         payable_hours, increment, base_hours, classification,
                                         salary, days_per_month, rate, exception,
                                         job_unset=False, multiplier=None):
        """The words for one overtime figure. `multiplier` is the one the rate was worked out
        with -- the calculation passes the current one it stamps, a reader the record's stamp --
        and None when nobody can tell any more, which leaves it out of the sentence."""
        lines = [_(
            "The %(shift)s shift ended at %(end)s and the last scan was at %(out)s, which is "
            "%(minutes)s minutes later. Counted in whole %(increment)s minute periods, that is "
            "%(hours).2f payable hours.",
            shift=shift.name,
            end='%s %s' % (end_local.strftime('%Y-%m-%d'), format_clock(self.env, end_local)),
            out='%s %s' % (check_out_local.strftime('%Y-%m-%d'),
                           format_clock(self.env, check_out_local)),
            minutes=minutes, increment=increment, hours=payable_hours)]

        if salary and not multiplier:
            lines.append(_(
                "Paid at %(rate).4f per hour, worked out from the basic salary, %(days)s days and "
                "%(base).1f paid hours a day (%(klass)s).",
                rate=rate, days=days_per_month, base=base_hours,
                klass=classification.name if classification else _("default classification")))
        elif salary:
            if abs(multiplier - 1.0) < 1e-9:
                lines.append(_(
                    "Paid at %(rate).4f per hour: basic salary divided by %(days)s days and then "
                    "by %(base).1f paid hours a day (%(klass)s). An overtime hour is paid as an "
                    "ordinary hour.",
                    rate=rate, days=days_per_month, base=base_hours,
                    klass=classification.name if classification else _("default classification")))
            else:
                lines.append(_(
                    "Paid at %(rate).4f per hour: basic salary divided by %(days)s days and then "
                    "by %(base).1f paid hours a day (%(klass)s), times %(multiplier)s for an "
                    "overtime hour.",
                    rate=rate, days=days_per_month, base=base_hours,
                    klass=classification.name if classification else _("default classification"),
                    multiplier="%g" % multiplier))
        else:
            lines.append(_(
                "No basic salary is on file for this employee, so the hourly rate could not be "
                "worked out. The hours stand and can be approved; the amount is unknown rather "
                "than nil."))

        if job_unset:
            lines.append(_(
                "WARNING: this employee has no job position on file, so the overtime class could "
                "not be looked up and the default of %(base).1f paid hours a day was used. If they "
                "are an accountant, this rate is too low. Set the job position and recalculate.",
                base=base_hours))

        if classification and abs(base_hours - shift.duration_hours) > 0.01:
            lines.append(_(
                "Note: this employee is paid on %(base).1f hours a day while the shift itself runs "
                "%(shift).1f hours. That is the classification HR set, and the two figures are "
                "meant to be independent -- one sets the rate, the other sets when overtime "
                "starts.", base=base_hours, shift=shift.duration_hours))

        if exception:
            lines.append(_(
                "Granted to a branch manager under the exception approved by %(who)s: %(why)s",
                who=exception.decided_by.name or _("the Operations Manager"), why=exception.reason))

        return "\n\n".join(lines)

    # ------------------------------------------------------------------ approval

    def _retail_overtime_check_hr(self):
        """Naming a day as the weekly rest worked is HR's."""
        if not (self.env.su or self.env.user.has_group('hr.group_hr_user')):
            raise UserError(_("The weekly rest worked is recorded by HR."))

    # The General Manager approves overtime; the operations manager, who did until then, has left.
    # The month goes to him straight from the calculation: no branch step first.
    DECIDER_GROUP = 'ar_hr.group_ceo'

    @api.model
    def _retail_overtime_decides(self):
        """Whether the current user approves overtime: the General Manager, never somebody who
        holds his group only to watch (res.users._retail_is_gm_approver)."""
        return self.env.user._retail_is_gm_approver()

    @api.model
    def _retail_overtime_waiting_me_domain(self):
        """What waits on the current user: every undecided day for the General Manager."""
        if not self._retail_overtime_decides():
            return [('id', '=', 0)]
        # A closed month's leftovers wait on nobody: the close fixed the figures, the buttons refuse
        # them, and they belong to that month, not to this one's work.
        return [('retail_overtime_state', 'in', ['draft', 'proposed']),
                ('retail_overtime_month_closed', '=', False)]

    def _compute_retail_overtime_waiting_me(self):
        waiting = self.filtered_domain(self._retail_overtime_waiting_me_domain())
        for record in self:
            record.retail_overtime_waiting_me = record in waiting

    def _search_retail_overtime_waiting_me(self, operator, value):
        # Odoo 19 hands ('f', '=', True) over as ('f', 'in', {True}) -- an OrderedSet, which is
        # truthy whatever it holds, so the old test read "in" as "not equal" and returned the
        # negation: the overtime NOT waiting on you. Same trap as _search_punch_activity_today.
        if operator not in ('=', '!=', 'in', 'not in'):
            raise ValueError(_("Waiting for Me can only be searched for equality."))
        values = {value} if isinstance(value, (str, bool, int)) or not hasattr(value, '__iter__') \
            else set(value)
        wanted = {bool(v) for v in values}
        if len(wanted) != 1:
            return [] if operator in ('=', 'in') else [('id', '=', False)]
        positive = wanted.pop() == (operator in ('=', 'in'))
        domain = Domain(self._retail_overtime_waiting_me_domain())
        return domain if positive else ~domain

    def _retail_overtime_check_decider(self):
        """The final decision belongs to the General Manager, and to nobody else.

        HR is deliberately not it: whether a branch genuinely needed those hours is a question
        about running the shop rather than about employment records.
        """
        if self._retail_overtime_decides():
            return
        # An unfilled role stops the work and says so, rather than failing as though the person
        # were unauthorised. They are different problems with different fixes, and "you are not
        # allowed" told to somebody waiting on an appointment nobody has made explains nothing
        # about why their request is stuck.
        if not self._retail_decider_role_is_filled():
            raise UserError(_(
                "Nobody has been appointed General Manager yet, so overtime cannot be "
                "approved by anybody at all.\n\n"
                "The hours stay exactly where they are, put forward and waiting. Once somebody "
                "holds the role they can approve them; nothing is lost in the meantime."))
        raise UserError(_(
            "The final decision on overtime belongs to the General Manager.\n\n"
            "He sees each person's hours for the month, may lower them, and decides whether "
            "they are paid."))

    @api.model
    def _retail_decider_role_is_filled(self):
        """Is there a real person in the deciding role?

        admin and __system__ belong to almost everything by construction, so counting them makes
        every role look staffed and hides the fact that nobody was ever appointed. Same exclusion
        as the role assignment screen.
        """
        return bool(self.env['res.users']._retail_general_managers())

    def _retail_overtime_hr_adjusts(self):
        """HR lowers or removes the hours of any day of the month, with the reason, at any step
        until the payslip paying them is confirmed. Somebody who decides HR's work, not one who only
        watches."""
        user = self.env.user
        return user.has_group('hr.group_hr_user') and user._retail_decides_hr_work()

    @api.depends_context('uid')
    @api.depends('retail_overtime_state')
    def _compute_retail_overtime_may_adjust(self):
        hr = self._retail_overtime_hr_adjusts()
        records = self.filtered('id')
        paid = records.sudo()._retail_overtime_restamp_excluded() if hr and records \
            else self.browse()
        decider = self._retail_overtime_decides()
        for record in self:
            state = record.retail_overtime_state
            may = False
            if record.id and not record.sudo().retail_overtime_month_closed:
                if hr and state in ('draft', 'proposed', 'approved'):
                    may = record not in paid \
                        and record.sudo().employee_id.user_id != self.env.user
                if not may and decider and state in ('draft', 'proposed'):
                    may = record.sudo().employee_id.user_id != self.env.user
            record.retail_overtime_may_adjust = may

    def _retail_overtime_check_adjuster(self):
        """Who may change the hours: the General Manager before he approves them. HR at
        any step until they are paid, never on its own hours."""
        self.ensure_one()
        state = self.retail_overtime_state
        if state in ('draft', 'proposed', 'approved') and self._retail_overtime_hr_adjusts():
            if not self.env.su and self.sudo().employee_id.user_id == self.env.user:
                raise UserError(_("Your own overtime is changed by another HR officer."))
            if self.sudo()._retail_overtime_restamp_excluded():
                raise UserError(_(
                    "These hours were paid on a confirmed payslip, so they can no longer be "
                    "changed. Record the correction on the next payslip instead."))
            return
        if state in ('draft', 'proposed') and self._retail_overtime_decides():
            # The General Manager lowers the hours before approving them, from the month or a day,
            # never his own.
            if not self.env.su and self.sudo().employee_id.user_id == self.env.user:
                raise UserError(_("These are your own hours, so somebody else has to change them."))
            return
        if state in ('draft', 'proposed'):
            self._retail_overtime_check_decider()
        else:
            raise UserError(_("The hours can be changed only before they are approved."))

    def action_overtime_adjust(self):
        """Change the hours before approving them, with the reason."""
        self.ensure_one()
        self._retail_overtime_check_adjuster()
        return {
            'type': 'ir.actions.act_window',
            'name': _('Adjust Overtime Hours'),
            'res_model': 'retail.overtime.adjust.wizard',
            'view_mode': 'form',
            'target': 'new',
            'context': {'default_attendance_id': self.id,
                        'default_hours': self.retail_overtime_hours},
        }

    def _retail_overtime_check_open(self):
        """Refuse a decision or a change on overtime a closed month holds. The close stops the
        cron; without this the buttons went on approving and changing hours after the month's
        figures had gone to payroll."""
        Close = self.env['retail.attendance.month.close']
        for employee in self.sudo().employee_id:
            mine = self.sudo().filtered(lambda a: a.employee_id == employee)
            Close._retail_assert_open(employee, [
                a.retail_shift_day for a in mine if a.retail_shift_day])

    def _retail_overtime_adjust(self, hours, reason):
        self.ensure_one()
        self._retail_overtime_check_adjuster()
        self._retail_overtime_check_open()
        record = self.sudo()
        calculated = record.retail_overtime_calculated_hours or record.retail_overtime_hours
        if hours < 0:
            raise UserError(_("The hours cannot be negative."))
        if hours > calculated + 0.001:
            raise UserError(_(
                "The fingerprint shows %(calc)s hour(s) past the shift end; the hours cannot be "
                "set above that.", calc=("%g" % calculated)))
        if not (reason or '').strip():
            raise UserError(_("Write why the hours were changed."))
        self.sudo().write({
            'retail_overtime_calculated_hours': calculated,
            'retail_overtime_hours': hours,
            'retail_overtime_amount': hours * record.retail_overtime_rate,
            'retail_overtime_adjusted': True,
            'retail_overtime_adjusted_hours': hours,
            'retail_overtime_adjustment_reason': reason,
            'retail_overtime_adjusted_by': self.env.uid,
            'retail_overtime_adjusted_on': fields.Datetime.now(),
        })
        self.sudo().message_post(body=_(
            "Overtime hours changed by %(who)s from %(old)s to %(new)s: %(why)s",
            who=self.env.user.name, old=("%g" % calculated), new=("%g" % hours), why=reason))
        return True

    def action_overtime_approve(self):
        """The General Manager: these hours are paid, straight from the calculation."""
        self._retail_overtime_check_decider()
        self._retail_overtime_check_open()
        wrong_state = self.filtered(
            lambda a: a.retail_overtime_state not in ('draft', 'proposed'))
        if wrong_state:
            raise UserError(_(
                "Only overtime still waiting for a decision can be approved. %(count)s of the "
                "selected records are already decided.", count=len(wrong_state)))

        # Separation of duties, enforced on the person and not merely on the group. Somebody may
        # legitimately hold both roles -- a small branch, or an account set up for testing -- and
        # the rule is about the two signatures coming from two people, not about which groups
        # exist. Checked here rather than in the view, because a view only hides a button.
        own = self.filtered(lambda a: a.retail_overtime_proposed_by.id == self.env.uid)
        if own:
            raise UserError(_(
                "You put these hours forward yourself, so you cannot also be the one who "
                "approves them.\n\n%(names)s. The decision has to come from somebody else.",
                names=", ".join(sorted(set(own.mapped('employee_id.name'))))))
        # And never one's own hours, whoever put them forward: HR can put the operations manager's
        # own day forward, and he approved it.
        mine = self.filtered(lambda a: a.employee_id.sudo().user_id == self.env.user)
        if mine and not self.env.su:
            raise UserError(_(
                "These are your own hours, so somebody else has to approve them."))

        self.sudo().write({
            'retail_overtime_state': 'approved',
            'retail_overtime_decided_by': self.env.uid,
            'retail_overtime_decided_on': fields.Datetime.now(),
            'retail_overtime_refusal_reason': False,
        })
        return True

    def action_overtime_refuse(self):
        """Open the refusal wizard. A refusal without a reason is a figure nobody can dispute."""
        self._retail_overtime_check_decider()
        return {
            'type': 'ir.actions.act_window',
            'name': _('Refuse Overtime'),
            'res_model': 'retail.overtime.refusal.wizard',
            'view_mode': 'form',
            'target': 'new',
            'context': {'default_attendance_ids': [(6, 0, self.ids)]},
        }

    def action_overtime_reset_to_draft(self):
        """Send a decided record back for another look. The decider only, and never automatic.

        Reopening belongs to whoever approves, because undoing a decision is making one. Leaving
        it with HR after the approval moved away would have let HR overturn a figure it was never
        allowed to set in the first place.
        """
        self._retail_overtime_check_decider()
        self._retail_overtime_check_open()
        paid = self.sudo()._retail_overtime_restamp_excluded()
        if paid:
            raise UserError(_(
                "%(names)s: this overtime was paid on a confirmed payslip. Sending it back would "
                "let the figure change after the money has left; correct it on the next payslip "
                "instead.", names=", ".join(sorted(set(paid.mapped('employee_id.name'))))))
        self.sudo().write({
            'retail_overtime_state': 'draft',
            'retail_overtime_decided_by': False,
            'retail_overtime_decided_on': False,
            # The proposal is cleared as well. A record sent back to the start that still named a
            # proposer would let the same person approve it next time round without ever having
            # put it forward again -- the separation of duties check compares against this field.
            'retail_overtime_proposed_by': False,
            'retail_overtime_proposed_on': False,
            'retail_overtime_refusal_reason': False,
        })
        return True

    def action_overtime_recalculate(self):
        """Recalculate from a button, for the selected records."""
        if not self.env.user.has_group('hr.group_hr_user'):
            raise UserError(_("Only HR can recalculate overtime."))
        # The form hides the button in a closed month; a call made around the form is told why
        # nothing moves rather than seeing it silently skipped.
        self._retail_overtime_check_open()
        return self.sudo()._retail_calculate_overtime()


class IrConfigParameterOvertime(models.Model):
    """A change of the overtime multiplier setting reaches the unpaid overtime at once.

    It used to reach it only when ar_payroll was next upgraded: whoever changed the setting saw
    every figure already worked out stay on the old rate, with nothing to say why."""
    _inherit = 'ir.config_parameter'

    def _retail_touches_overtime_multiplier(self):
        key = self.env['hr.attendance'].OVERTIME_MULTIPLIER_PARAM
        return any(param.key == key for param in self)

    @api.model_create_multi
    def create(self, vals_list):
        params = super().create(vals_list)
        if params._retail_touches_overtime_multiplier():
            self.env['hr.attendance']._retail_on_multiplier_change()
        return params

    def write(self, vals):
        touched = self._retail_touches_overtime_multiplier()
        result = super().write(vals)
        if touched or self._retail_touches_overtime_multiplier():
            self.env['hr.attendance']._retail_on_multiplier_change()
        return result

    def unlink(self):
        touched = self._retail_touches_overtime_multiplier()
        result = super().unlink()
        if touched:
            self.env['hr.attendance']._retail_on_multiplier_change()
        return result
