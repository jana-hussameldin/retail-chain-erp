"""An absence, classified and decided by HR.

Every day the attendance engine judges absent -- rostered, no leave, not one scan -- opens a review
here. HR says what it was:

  * without permission the rule's price stands: a day and a half from pay, the day not
                         worked and half a day's penalty
  * with permission the employee told the branch, the day before, with the reason
  * casual leave an emergency day, at most seven in the leave year (Labour Law 14/2025)

and approves or refuses it. A branch has no login and no step here: its manager tells HR. On approval an excused day
is taken from the employee's annual leave balance when there is one -- the day becomes leave and
nothing is deducted -- and when there is none, only the day not worked is deducted. Annual leave
is taken from the balance or not at all. Until somebody classifies
it the absence stays unexcused, exactly as before this screen existed.

The balance is the same one annual leave reads (retail_leave_policy): a day taken here is a day
fewer there, and the review shows the number before anybody decides.

Implemented on the attendance engine's two hooks, not by creating a Time Off request: a request is
counted in the employee's working days, and a rostered Saturday that the working schedule calls a
day off would cost the balance nothing.

An official errand records an errand for the day, which the engine then judges
like any other errand -- nothing deducted. It went to the general manager (head office) or the
operations manager (branches) for approval until the owner gave it to HR; an errand already waiting for one of them may still be approved by
them, or by HR.

HR's decision on the attendance day itself (ar_attendance, retail_attendance_day_decision.py)
settles the day's review too: it is approved as HR decided the day and marked by_day_decision, and
only taking the decision back on the day reopens it.
"""

from datetime import timedelta

from markupsafe import Markup

from odoo import _, api, fields, models
from odoo.exceptions import UserError
from odoo.tools import format_date

from odoo.addons.ar_attendance.models.day_memo import day_memo
from odoo.addons.ar_attendance.models.retail_attendance_day import ABSENCE_DEDUCTION_DAYS

from .retail_leave_policy import ACTIVE_STATES

CASUAL_DAYS_A_YEAR = 7
# Excused: from the balance when there is a day in it, else one day from pay without the penalty.
EXCUSED = ('permission', 'casual')
# What says HR accepted an absence: its decision on the day, or the outcome of the review it
# approved (an annual day that could not become leave yet is still one HR accepted).
EXCUSED_DECISIONS = ('excused', 'casual')
EXCUSED_OUTCOMES = ('salary_day', 'balance')
CLASSIFIED_FIELDS = {'classification', 'reason', 'notified_day_before', 'errand_destination'}
# The approvers of the errands HR sent on before HR approved errands itself: one still waiting for
# them may be approved by them, or by HR.
ERRAND_APPROVER_GROUPS = {'ceo': 'ar_hr.group_ceo',
                          'operations': 'ar_hr.group_operations_manager'}


class RetailAbsenceReview(models.Model):
    _name = 'retail.absence.review'
    # Its «الفروع» side panel lists every branch (ar_hr, retail_branch_panel).
    _retail_branch_panel_fields = ('department_id',)
    _description = 'Absence Review'
    _inherit = ['mail.thread', 'mail.activity.mixin', 'retail.guarded.state', 'retail.dated.branch.mixin']
    _order = 'date desc, id desc'
    _rec_name = 'employee_id'
    # HR's decision and the errand approver's, set by their buttons only: written directly,
    # state='approved', outcome='balance' skipped every check.
    _retail_guarded_fields = ('state', 'outcome', 'decided_by', 'decided_on',
                                  'errand_approver_role', 'errand_requested_by',
                                  'errand_requested_on', 'mission_id', 'by_day_decision',
                                  'before_day_decision')
    _retail_branch_date = 'date'

    day_id = fields.Many2one('retail.attendance.day', required=True, ondelete='cascade',
                             index=True, readonly=True)
    employee_id = fields.Many2one(related='day_id.employee_id', store=True, index=True)
    department_id = fields.Many2one(
        'hr.department', compute='_compute_retail_dated_branch', store=True, index=True,
        readonly=True, string='Branch',
        help="The branch the employee belonged to on this record's own date, not the one they"
             " are in today: a transfer leaves the past where it happened.")
    date = fields.Date(related='day_id.date', store=True, index=True)
    shift_type_id = fields.Many2one(related='day_id.shift_type_id', string="Shift")

    classification = fields.Selection(
        [('unexcused', 'Without permission'),
         ('permission', 'With permission'),
         ('annual', 'Annual leave'),
         ('casual', 'Casual leave'),
         ('mission', 'Official errand')],
        string="Absence type", tracking=True,
        help="Without permission: a day and a half from pay, the day not worked and half a day's "
             "penalty. "
             "With permission: one day from pay, without any penalty. Casual leave: the day comes "
             "from the leave balance, or one day from pay when there is none. Annual leave: "
             "the day comes from the leave balance, and is approved only while there is a day "
             "in it. Official errand: nothing is deducted once HR approves it.")
    reason = fields.Text(tracking=True, help="Why the employee was away.")
    notified_day_before = fields.Boolean(
        string="Told the branch the day before", tracking=True)

    state = fields.Selection(
        [('submitted', 'Waiting for HR'),
         ('errand', 'Waiting for the errand approval'),
         ('approved', 'Approved'),
         ('refused', 'Refused')],
        default='submitted', required=True, tracking=True, index=True)
    outcome = fields.Selection(
        [('unexcused', 'Deducted as absence without permission'),
         ('balance', 'Taken from the leave balance'),
         ('salary_day', 'One day deducted from pay'),
         ('mission', 'Official errand, nothing deducted')],
        readonly=True, tracking=True, copy=False,
        help="What HR's approval did to the day.")
    decided_by = fields.Many2one('res.users', readonly=True, tracking=True)
    decided_on = fields.Datetime(readonly=True)
    refusal_reason = fields.Text(tracking=True)

    errand_destination = fields.Char(
        string="Errand destination", tracking=True,
        help="Where the employee was sent. Optional; the reason is what the approver reads.")
    errand_approver_role = fields.Selection(
        [('ceo', 'General manager'), ('operations', 'Operations manager')],
        string="Errand approver", readonly=True, copy=False,
        help="Who an errand was sent to for approval before HR approved errands itself: the "
             "general manager for head office, the operations manager for the branches.")
    errand_requested_by = fields.Many2one('res.users', string="Asked by", readonly=True,
                                          copy=False, tracking=True)
    errand_requested_on = fields.Datetime(string="Asked on", readonly=True, copy=False)
    mission_id = fields.Many2one('retail.attendance.mission', string="Errand recorded",
                                 readonly=True, copy=False)

    leave_balance = fields.Float(
        compute='_compute_balances', compute_sudo=True, digits=(16, 2),
        string="Annual leave balance",
        help="Days of annual leave the employee has left in this leave year, before this day.")
    casual_used = fields.Integer(
        compute='_compute_balances', compute_sudo=True, string="Casual days used this year",
        help="Casual days already approved in this leave year, out of seven.")
    balance_note = fields.Char(compute='_compute_balances', compute_sudo=True,
                               string="What approval would do")
    by_day_decision = fields.Boolean(
        string="Decided on the attendance day", readonly=True, copy=False,
        help="HR decided the attendance day itself by hand, and this absence with it. It changes "
             "on the day, and opens again only when HR takes that decision back there.")
    # What the review was before HR's decision on the day settled it, when it was already
    # classified or decided the normal way: taking the decision back puts that back, rather than
    # sending an approval or a refusal made before it to be classified again.
    before_day_decision = fields.Json(readonly=True, copy=False)
    may_classify = fields.Boolean(
        compute='_compute_may_classify',
        help="What the absence was can still be chosen by the person looking: HR, until it is "
             "decided.")

    _day_unique = models.Constraint('unique (day_id)', "This absence already has a review.")

    @api.depends_context('uid')
    @api.depends('state')
    def _compute_may_classify(self):
        is_hr = self._is_hr()
        for review in self:
            review.may_classify = is_hr and review.state == 'submitted'

    def write(self, vals):
        # employee_id and date follow day_id, so moving it carries HR's decision onto a day HR
        # never saw. Only the sync sets it, through sudo. Not a guarded field: HR may still
        # create a review for a day.
        if 'day_id' in vals and not self.env.su:
            raise UserError(_("The day an absence review is for cannot change."))
        # What HR decided on: rewritten afterwards, an unexcused day counted as excused, broke the
        # run of absences and silenced clause 26's warnings, while the deduction stood.
        if not self.env.su and CLASSIFIED_FIELDS & set(vals):
            if not self._is_hr():
                raise UserError(_("An absence is classified by HR."))
            if any(review.state != 'submitted' for review in self):
                raise UserError(_("This absence has already been decided, so what it was "
                                  "classified as can no longer change."))
        return super().write(vals)

    # ------------------------------------------------------------------ the balance

    @api.model
    def _retail_casual_used(self, employee, on, exclude_review=None):
        """Casual days already taken from the balance in the leave year holding `on`."""
        start, end = employee._retail_leave_year_of(on)
        if not start:
            return 0
        # The same days the balance counts (_retail_balance_reviews): a casual day that became
        # worked, or annual leave, used none of the seven.
        reviews = employee._retail_balance_reviews(start, end, exclude_review)
        return len(reviews.filtered(lambda review: review.classification == 'casual'))

    def _casual_used_in_year(self):
        self.ensure_one()
        return self._retail_casual_used(self.employee_id, self.date, self._origin)

    @api.model
    def _retail_balance_covers(self, employee, on, classification, exclude_review=None,
                                   balance=None, casual_used=None):
        """Whether an absence classified `classification` on `on` takes its day from the annual
        leave balance. Also asked by HR's decision on the attendance day, before its review is
        written, so the two never disagree. `balance` and `casual_used` when the caller has read
        them already."""
        if not (employee and on):
            return False
        # An absence with permission is one day from pay, never the balance. HR, who chooses the
        # type, chooses annual leave for a day that should come from the balance.
        if classification == 'permission':
            return False
        # A leave year whose unused days were already carried or paid has nothing left to draw: a
        # day taken from it afterwards was paid twice.
        if self.env['retail.leave.carryover']._retail_year_decided(employee, on):
            return False
        if balance is None:
            balance = employee._retail_annual_balance_on(on, exclude_review=exclude_review)
        if not balance or balance < 1.0:
            return False
        if classification == 'casual':
            if casual_used is None:
                casual_used = self._retail_casual_used(employee, on, exclude_review)
            if casual_used >= CASUAL_DAYS_A_YEAR:
                return False
        return True

    def _would_use_balance(self, balance=None, casual_used=None):
        """`balance` and `casual_used` when the caller has read them already."""
        self.ensure_one()
        if casual_used is None and self.classification == 'casual':
            casual_used = self._casual_used_in_year()
        return self._retail_balance_covers(self.employee_id, self.date, self.classification,
                                               self, balance, casual_used)

    @api.model
    def _retail_no_annual_balance(self, employee, on):
        """Annual leave is the balance or nothing: refused when there is no day left in it."""
        return UserError(_(
            "%(employee)s has no day of annual leave left on %(date)s, so the absence cannot be "
            "annual leave. Choose with permission instead: one day from pay, without the "
            "penalty.", employee=employee.sudo().name, date=on))

    @api.depends_context('lang')
    @api.depends('employee_id', 'date', 'classification')
    def _compute_balances(self):
        # The parts of a balance that do not depend on the absence itself -- the entitlement on the
        # day, what was carried into and adjusted in its leave year -- read once per person and day
        # or year, not once per row: a list of 80 absences read them 80 times. The days taken leave
        # this absence out, so they stay per row. The same sum as
        # hr.employee._retail_annual_balance_on below.
        due_on, carried_into, adjusted_in = {}, {}, {}
        for review in self:
            if not (review.employee_id and review.date):
                review.update({'leave_balance': 0.0, 'casual_used': 0, 'balance_note': False})
                continue
            employee, on = review.employee_id, review.date
            if (employee.id, on) not in due_on:
                due_on[employee.id, on] = employee._retail_annual_entitlement_on(on)
            due = due_on[employee.id, on]
            if due is None:
                balance = None
            else:
                start, end = employee._retail_leave_year_of(on)
                if (employee.id, start) not in carried_into:
                    carried_into[employee.id, start] = employee._retail_annual_carried_into(start)
                if (employee.id, start, end) not in adjusted_in:
                    adjusted_in[employee.id, start, end] = employee._retail_annual_adjusted_in(start, end)
                balance = (due + carried_into[employee.id, start] + adjusted_in[employee.id, start, end]
                           - employee._retail_annual_taken_between(start, end, None, review))
            casual_used = review._casual_used_in_year()
            review.leave_balance = balance or 0.0
            review.casual_used = casual_used
            if review.classification == 'permission':
                review.balance_note = _("One day from pay, without the penalty. For a day that "
                                        "should come from the leave balance, choose annual "
                                        "leave.")
            elif review.classification in EXCUSED:
                review.balance_note = _("One day from the leave balance, nothing from pay.") \
                    if review._would_use_balance(balance, casual_used) else \
                    _("No balance left for it: one day from pay, without the penalty.")
            elif review.classification == 'annual':
                review.balance_note = _("One day from the leave balance, nothing from pay.") \
                    if review._would_use_balance(balance, casual_used) else \
                    _("No balance left: it cannot be approved as annual leave.")
            elif review.classification == 'unexcused':
                review.balance_note = _("%(days)s day(s) from pay, as an absence without "
                                        "permission.",
                                        days='%g' % ABSENCE_DEDUCTION_DAYS) \
                    if review.date else False
            else:
                review.balance_note = False

    # ------------------------------------------------------------------ the workflow

    def _is_hr(self):
        """HR deciding an absence -- approving or refusing it, an errand included, or correcting
        what it was: whoever decides HR's work (res.users._retail_decides_hr_work), as for
        HR's decision on the day itself. Somebody who holds HR's group only to watch decides no
        absence, the errands HR now approves included. HR's group still: the General Manager
        approves an errand only as the approver one was sent to (_check_errand_approver)."""
        user = self.env.user
        return user.has_group('hr.group_hr_user') and user._retail_decides_hr_work()

    def _check_not_own(self):
        """HR's own absences are among these."""
        if not self.env.su and self.employee_id & self.env.user.employee_ids:
            raise UserError(_("Your own absence is decided by somebody else."))

    def _check_not_decided_on_the_day(self):
        decided = self.filtered('by_day_decision')
        if decided:
            raise UserError(_(
                "%(employee)s's absence on %(date)s was decided by hand on the attendance day. "
                "Change it there, or take that decision back there.",
                employee=decided[0].employee_id.sudo().name, date=decided[0].date))

    def action_approve(self):
        """HR's approval of any absence. An errand is recorded at once: HR approves it too, with no operations or
        General Manager step after it."""
        if not self._is_hr():
            raise UserError(_("An absence is approved by HR."))
        self._check_not_own()
        self._check_not_decided_on_the_day()
        for review in self:
            if review.state not in ('submitted', 'errand'):
                raise UserError(_("This absence has already been decided."))
            if not review.classification:
                raise UserError(_("Choose the absence type first."))
            review._check_open_month()
            review._check_still_absent()
            if review.classification == 'mission':
                review._retail_record_errand()
                continue
            if review.classification == 'annual':
                if not review._would_use_balance():
                    raise review._retail_no_annual_balance(review.employee_id, review.date)
                outcome = 'balance'
            elif review.classification in EXCUSED:
                outcome = 'balance' if review._would_use_balance() else 'salary_day'
            else:
                outcome = 'unexcused'
            review.sudo().write({'state': 'approved', 'outcome': outcome,
                                 'decided_by': self.env.uid,
                                 'decided_on': fields.Datetime.now()})
            review._rejudge()
        return True

    def _check_still_absent(self):
        """The day may have stopped being an absence since it was classified -- leave was
        approved, a scan arrived. Deciding it then would take the balance a second time for a day
        that is already leave, deduct for a day that was worked, or record an errand over it."""
        self.ensure_one()
        if self.day_id.state != 'absent':
            raise UserError(_(
                "%(employee)s's day on %(date)s is no longer an absence, so there is nothing "
                "left to decide.", employee=self.employee_id.name, date=self.date))

    def _check_open_month(self):
        self.ensure_one()
        if self.day_id.is_closed:
            raise UserError(_(
                "The month of %(date)s is closed, so its days can no longer change.",
                date=self.date))

    # ------------------------------------------------------------------ the official errand

    def _retail_role_label(self, role):
        return dict(self._fields['errand_approver_role']._description_selection(self.env)) \
            .get(role, '')

    def _retail_record_errand(self):
        """Approve the absence as an official errand and record the errand on the day, which is
        judged again as one -- nothing deducted. Whoever calls this has checked who may."""
        Mission = self.env['retail.attendance.mission'].sudo()
        for review in self:
            reason = (review.reason or '').strip()
            if not reason:
                raise UserError(_("Write the reason for the errand."))
            # Decided before the mission exists: recording it re-judges the day as no longer
            # absent, and a review still waiting then is dropped as stale.
            review.sudo().write({'classification': 'mission', 'state': 'approved',
                                 'outcome': 'mission', 'decided_by': self.env.uid,
                                 'decided_on': fields.Datetime.now()})
            mission = Mission.create({
                'employee_id': review.employee_id.id,
                'date_from': review.date, 'date_to': review.date, 'mission_type': 'full',
                'destination': (review.errand_destination or '').strip()
                or reason.splitlines()[0][:100],
                'reason': reason,
            })
            review.sudo().mission_id = mission
        return True

    def _check_errand_approver(self):
        """Who may still answer an errand that is waiting for its approval: HR, which approves
        errands itself now, or the approver it was sent to -- the general
        manager for head office, the operations manager for the branches."""
        for review in self:
            if review.state != 'errand':
                raise UserError(_("This absence is not waiting for an errand approval."))
            # Never one's own: the General Manager approved his own absent day as an errand, and the
            # deduction was gone. The mission is recorded through sudo, which skipped the mission's
            # own "never one's own" rule as well.
            if not self.env.su and review.employee_id & self.env.user.employee_ids:
                raise UserError(_("Your own errand is approved by somebody else."))
            group = ERRAND_APPROVER_GROUPS.get(review.errand_approver_role)
            user = self.env.user
            # The watch-only owner holds the CEO group to read, never to approve.
            if not self._is_hr() and (not group or not user.has_group(group) or (
                    group == ERRAND_APPROVER_GROUPS['ceo']
                    and not user._retail_is_gm_approver())):
                raise UserError(_(
                    "%(employee)s's errand is approved by the %(approver)s.",
                    employee=review.employee_id.name,
                    approver=review._retail_role_label(review.errand_approver_role)))
            review._check_open_month()
            review._check_still_absent()

    def action_approve_errand(self):
        """The one button on an errand still waiting for its approval: record it on the day, and
        the day is judged again as an errand -- nothing deducted."""
        self._check_errand_approver()
        return self._retail_record_errand()

    def action_open_errand_refusal(self):
        self._check_errand_approver()
        return {'type': 'ir.actions.act_window', 'res_model': 'retail.absence.errand.refusal',
                'view_mode': 'form', 'target': 'new', 'name': _("Refuse the errand"),
                'context': {'default_review_ids': self.ids}}

    def _retail_refuse_errand(self, reason):
        self._check_errand_approver()
        if not (reason or '').strip():
            raise UserError(_("Write the reason for refusing before refusing."))
        self.sudo().write({'state': 'refused', 'outcome': 'unexcused', 'refusal_reason': reason,
                           'decided_by': self.env.uid, 'decided_on': fields.Datetime.now()})
        self._rejudge()
        return True

    def action_refuse(self):
        """HR's refusal, an errand still waiting for its approval included: HR decides errands
        itself now."""
        if not self._is_hr():
            raise UserError(_("An absence is refused by HR."))
        self._check_not_own()
        self._check_not_decided_on_the_day()
        for review in self:
            if not (review.refusal_reason or '').strip():
                raise UserError(_("Write the reason for refusing before refusing."))
            was_approved = review.state == 'approved'
            if was_approved:
                review._check_open_month()
            review.sudo().write({'state': 'refused', 'outcome': 'unexcused',
                                 'decided_by': self.env.uid,
                                 'decided_on': fields.Datetime.now()})
            # An approved errand left its mission behind, and the day kept judging as an errand
            # -- nothing deducted -- while the review said the absence was deducted.
            if was_approved and review.mission_id.state in ('requested', 'recorded'):
                review.mission_id.sudo().write({'state': 'cancelled'})
        self._rejudge()
        return True

    def action_reset(self):
        self._check_not_decided_on_the_day()
        refused = self.filtered(lambda r: r.state == 'refused')
        refused.check_access('write')
        refused.sudo().write({'state': 'submitted', 'outcome': False})
        refused._rejudge()
        return True

    def _rejudge(self):
        """Judge the day again, so the answer reaches the attendance and the payslip now -- and
        the rest of its month, whose ladder counts from it. Once per employee."""
        for employee, reviews in self.grouped('employee_id').items():
            dates = reviews.mapped('date')
            self.env['retail.attendance.day']._retail_rejudge_from(
                employee, min(dates), max(dates))

    # ------------------------------------------------------------------ two days before the close

    # The day of the financial month the reminder goes out: the month ends on the 20th, so the 18th
    # leaves two days.
    CLOSE_REMINDER_DAY = 18

    @api.model
    def _cron_retail_close_reminder(self, today=None):
        """Tell HR, on the 18th, how many of the month's absences still wait. HR only, and nothing
        after it -- no 48-hour escalation. Silent when nothing waits."""
        today = today or self.env['retail.attendance.day']._retail_local_today()
        if today.day != self.CLOSE_REMINDER_DAY:
            return 0
        start, end = self.env.company._retail_financial_month(today)
        waiting = self.sudo().search([('state', 'in', ('submitted', 'errand')),
                                      ('date', '>=', start), ('date', '<=', end)])
        if not waiting:
            return 0
        counts = {}
        for review in waiting:
            branch = (review.department_id._retail_branch() or review.department_id) \
                if review.department_id else review.department_id
            name = branch.with_context(hierarchical_naming=False).display_name if branch \
                else _("No branch")
            counts[name] = counts.get(name, 0) + 1
        title = _("Retail Chain · close the month")
        headline = _("Two days left before the close, and %(count)s absences still waiting.",
                     count=len(waiting))
        period = _("From %(start)s to %(end)s",
                   start=format_date(self.env, start, date_format='d MMMM yyyy'),
                   end=format_date(self.env, end, date_format='d MMMM yyyy'))
        lines = Markup('').join(Markup('<li>%s: <b>%s</b></li>') % (name, count)
                                for name, count in sorted(counts.items(), key=lambda i: -i[1]))
        body = Markup('<p><b>%s</b><br/>%s</p><ul>%s</ul><p><a href="%s">%s</a></p>') % (
            headline, period, lines, '/odoo/action-ar_leave.action_absence_review',
            _("Classify the absences"))
        Board = self.env['retail.task.board'].sudo()
        for user in Board._retail_hr_officers():
            # The phone shows the headline alone, not the list turned into text.
            Board._retail_chat(user, body, push={
                'title': title, 'body': headline, 'action': 'ar_leave.action_absence_review'})
        return len(waiting)

    # ------------------------------------------------------------------ one review per absence

    @api.model
    def _retail_sync(self, employee_ids=None, date_from=None, date_to=None):
        """Open a review for every absent day that has none, and drop the unclassified ones whose
        day is no longer an absence (a scan arrived late, the roster was corrected)."""
        Day = self.env['retail.attendance.day'].sudo()
        # Open months only: a closed month's figures are fixed and nothing here may move them.
        # Nor a day HR decided by hand: that decision is the day's, and settles its review itself.
        domain = [('state', '=', 'absent'), ('is_closed', '=', False), ('hr_decision', '=', False)]
        if employee_ids is not None:
            domain.append(('employee_id', 'in', list(employee_ids)))
        if date_from:
            domain.append(('date', '>=', date_from))
        if date_to:
            domain.append(('date', '<=', date_to))
        absent = Day.search(domain)
        reviewed = self.sudo().search([('day_id', 'in', absent.ids)]).day_id
        new = absent - reviewed
        if new:
            self.sudo().create([{'day_id': day.id} for day in new])
        # Waiting for HR or for the errand approver too: nobody has decided it yet, and deciding
        # it now would decide a day that is no longer an absence.
        stale = self.sudo().search([('state', 'in', ('submitted', 'errand')),
                                    ('day_id.state', '!=', 'absent')])
        stale.unlink()
        return len(new)


class RetailAttendanceDay(models.Model):
    _inherit = 'retail.attendance.day'

    absence_review_id = fields.One2many('retail.absence.review', 'day_id')

    def _retail_absence_excused(self):
        """HR's decision on the day when there is one; else the review of it HR approved. A review
        HR has not answered, or refused, excuses nothing."""
        self.ensure_one()
        if self.hr_decision:
            return self.hr_decision in EXCUSED_DECISIONS
        return any(review.state == 'approved' and review.outcome in EXCUSED_OUTCOMES
                   for review in self.sudo().absence_review_id)

    @api.depends('absence_review_id.state', 'absence_review_id.outcome')
    def _compute_explanation(self):
        super()._compute_explanation()

    @api.depends('absence_review_id.state', 'absence_review_id.outcome')
    def _compute_ladder_step(self):
        super()._compute_ladder_step()

    @api.ondelete(at_uninstall=False)
    def _unlink_except_decided_review(self):
        """A review cascades with its day, and HR managers may delete days: deleting one would
        delete HR's decision on the absence with it. Only the rebuild may take such a day away --
        when the day stops existing (the roster was withdrawn, the person had already left), the
        absence the decision was about has stopped existing too."""
        if self.env.context.get('retail_rebuild'):
            return
        decided = self.sudo().absence_review_id.filtered(
            lambda review: review.state in ('approved', 'refused'))
        if decided:
            raise UserError(_(
                "%(employee)s's absence on %(date)s was decided by HR. The day carries that "
                "decision and cannot be deleted.",
                employee=decided[0].employee_id.name, date=decided[0].date))

    def _retail_approved_review(self, employee, day):
        """The approved review the rules read for this day. Not one HR's decision on the day
        settled: that decision puts its outcome on the day itself, and the automatic judgment kept
        beside it must say what the day would be without it."""
        memo = day_memo(self.env)
        if memo is not None:
            key = ('reviews', employee.id)
            if key not in memo:
                self._retail_memo_reviews(employee, memo)
            return memo[key].get(day, self.env['retail.absence.review'].sudo())
        return self.env['retail.absence.review'].sudo().search([
            ('employee_id', '=', employee.id), ('date', '=', day),
            ('state', '=', 'approved'), ('by_day_decision', '=', False)], limit=1)

    @api.model
    def _retail_memo_reviews(self, employees, memo):
        """Every approved review of `employees` into the memo, in one query."""
        found = {employee.id: {} for employee in employees}
        for review in self.env['retail.absence.review'].sudo().search([
                ('employee_id', 'in', employees.ids), ('state', '=', 'approved'),
                ('by_day_decision', '=', False)]):
            found[review.employee_id.id].setdefault(review.date, review)
        memo.update({('reviews', employee_id): reviews for employee_id, reviews in found.items()})

    @api.model
    def _retail_on_leave(self, employee, day):
        if super()._retail_on_leave(employee, day):
            return True
        return self._retail_approved_review(employee, day).outcome == 'balance'

    @api.model
    def _retail_absence_deduction(self, employee, day):
        if self._retail_approved_review(employee, day).outcome == 'salary_day':
            return 1.0
        return super()._retail_absence_deduction(employee, day)

    @api.model
    def _cron_build_days(self, employee_ids=None, date_from=None, date_to=None):
        result = super()._cron_build_days(employee_ids=employee_ids, date_from=date_from,
                                          date_to=date_to)
        self.env['retail.absence.review']._retail_sync(
            employee_ids=employee_ids, date_from=date_from, date_to=date_to)
        self.env['retail.absence.streak']._retail_sync(employee_ids=employee_ids)
        return result


class HrEmployee(models.Model):
    _inherit = 'hr.employee'

    def _retail_balance_reviews(self, start, end, exclude_review=None,
                                    leave_states=ACTIVE_STATES):
        """The absences approved "from the balance" between `start` and `end` that still take a
        day from it.

        Only while the day is still the absence they excused -- judged leave by them, or absent
        until the approval reaches it -- and not under annual leave of its own. A scan delivered late or an attendance HR added makes the day worked,
        and annual leave filed over it afterwards counts the day itself: the review still took
        its day as well, so the balance -- and the final settlement, which pays it -- came out a
        day short each time. `leave_states`: the annual leave the caller counts as taken, so a
        day is never subtracted twice in its own sum."""
        self.ensure_one()
        # Nor one whose day HR has since decided by hand otherwise: the decision is the day's now,
        # and the review it settled itself, if any, is the one that counts (by_day_decision).
        reviews = self.env['retail.absence.review'].sudo().search([
            ('employee_id', '=', self.id), ('state', '=', 'approved'),
            ('outcome', '=', 'balance'), ('date', '>=', start), ('date', '<=', end),
            ('day_id.state', 'in', ('absent', 'leave')),
            '|', ('by_day_decision', '=', True), ('day_id.hr_decision', '=', False),
            ('id', 'not in', exclude_review.ids if exclude_review else [])])
        annual = self.env.ref('ar_leave.leave_type_annual', raise_if_not_found=False)
        if not reviews or not annual:
            return reviews
        covered = set()
        for leave in self.env['hr.leave'].sudo().search([
                ('employee_id', '=', self.id), ('holiday_status_id', '=', annual.id),
                ('state', 'in', list(leave_states)), ('retail_outside_balance', '=', False),
                ('request_date_from', '<=', max(reviews.mapped('date'))),
                ('request_date_to', '>=', min(reviews.mapped('date')))]):
            day = leave.request_date_from
            while day <= (leave.request_date_to or leave.request_date_from):
                covered.add(day)
                day += timedelta(days=1)
        return reviews.filtered(lambda review: review.date not in covered)

    def _retail_annual_taken_between(self, start, end, exclude=None, exclude_review=None):
        taken = super()._retail_annual_taken_between(start, end, exclude=exclude)
        return taken + len(self._retail_balance_reviews(start, end, exclude_review))

    def _retail_annual_balance_on(self, on, exclude=None, exclude_review=None):
        self.ensure_one()
        due = self._retail_annual_entitlement_on(on)
        if due is None:
            return None
        start, end = self._retail_leave_year_of(on)
        return (due + self._retail_annual_carried_into(start)
                + self._retail_annual_adjusted_in(start, end)
                - self._retail_annual_taken_between(start, end, exclude, exclude_review))

    def _retail_month_summary_extra(self, date_from, date_to):
        """The annual leave left, beside the month's attendance: the figure a manager is
        asked about most, and the one an absence classified "from the balance" draws on."""
        lines = super()._retail_month_summary_extra(date_from, date_to)
        balance = self._retail_annual_balance_on(
            min(date_to, fields.Date.context_today(self)))
        if balance is not None:
            lines.append({'key': 'leave_balance', 'label': _("Leave balance (days)"),
                          'value': "%g" % round(balance, 2),
                          'tone': 'danger' if balance <= 0 else 'neutral'})
        return lines


class RetailAttendanceMonthCloseLeave(models.Model):
    _inherit = 'retail.attendance.month.close'

    undecided_absence_count = fields.Integer(compute='_compute_pending_checks',
                                             string="Absences waiting for you")

    def _retail_undecided_absence_domain(self):
        self.ensure_one()
        return [('state', 'in', ('submitted', 'errand')),
                ('date', '>=', self.date_from), ('date', '<=', self.date_to)] \
            + self._retail_close_scope()

    def _retail_step_fields(self):
        return super()._retail_step_fields() + ['undecided_absence_count']

    def _retail_close_steps(self):
        steps = super()._retail_close_steps()
        absences = self.env['retail.absence.review'].sudo().search_count(
            self._retail_undecided_absence_domain())
        return steps + [('undecided_absence_count', _("Absences waiting for you"), absences)]

    def action_view_undecided_absences(self):
        return self._retail_step_action(
            _("Absences waiting for you"), 'retail.absence.review',
            self._retail_undecided_absence_domain(), 'ar_leave.view_absence_review_list')

    # ------------------------------------------------------------------ the absences close it Every
    # other step stays a warning HR may close over; an absence nobody has decided is a deduction
    # charged or not on a guess, so the month waits for it.

    def _retail_check_absences_decided(self):
        for record in self:
            waiting = self.env['retail.absence.review'].sudo().search_count(
                record._retail_undecided_absence_domain())
            if waiting:
                raise record._retail_held(_(
                    "%(count)s absences in %(name)s are still waiting. The month closes once "
                    "every absence in it is classified.", count=waiting, name=record.display_name))

    def action_close(self):
        # The system closing a month itself (env.su) is the General Manager's approval passing
        # through; it is checked on his button below.
        if not self.env.su:
            self._retail_check_absences_decided()
        return super().action_close()

    def action_retail_gm_approve(self):
        # An absence can open after HR asked: a scan corrected, a roster entered late.
        self.filtered(lambda r: r.state == 'to_approve')._retail_check_absences_decided()
        return super().action_retail_gm_approve()

    def _retail_check_after_rebuild(self):
        """The close rebuilds the month before fixing it, and the rebuild can open absences the
        checks above never saw -- a terminal delivering since the last hourly run, a roster
        entered late. Closed then, they went to payroll undecided, and their
        reviews could never be decided afterwards. Checked under
        sudo too: the General Manager's approval closes through it. The checks before the rebuild
        stay, so the common case is refused before any work is done."""
        super()._retail_check_after_rebuild()
        self._retail_check_absences_decided()

    def _retail_waiting_after_rebuild(self):
        """The absences HR's request opened, so HR classifies them before the General Manager
        is asked rather than meeting them as his refusal."""
        waiting = super()._retail_waiting_after_rebuild()
        if waiting:
            return waiting
        count = self.env['retail.absence.review'].sudo().search_count(
            self._retail_undecided_absence_domain())
        if not count:
            return False
        return _("The last recalculation of %(name)s found %(count)s absences nobody has "
                 "classified yet. Classify them, then ask the General Manager again.",
                 name=self.display_name, count=count)

    def retail_absence_gate(self):
        """What the close form's absence panel shows: how many wait, how many of the month's
        absences are settled, the branches they wait in, and each of them to open."""
        self.ensure_one()
        self.check_access('read')
        Review = self.env['retail.absence.review'].sudo()
        waiting = Review.search(self._retail_undecided_absence_domain(), order='date, id')
        total = Review.search_count([('date', '>=', self.date_from), ('date', '<=', self.date_to)]
                                    + self._retail_close_scope())
        branches, rows = {}, []
        for review in waiting:
            # Head office is no branch: its own department names it.
            branch = (review.department_id._retail_branch() or review.department_id) \
                if review.department_id else review.department_id
            entry = branches.setdefault(branch.id or 0, {
                'id': branch.id or 0, 'count': 0,
                'name': branch.with_context(hierarchical_naming=False).display_name
                if branch else _("No branch")})
            entry['count'] += 1
            rows.append({'id': review.id, 'employee': review.employee_id.name,
                         'date': format_date(self.env, review.date,
                                             date_format='EEEE d MMMM yyyy'),
                         'branch': entry['name'], 'branch_id': entry['id']})
        return {
            'count': len(waiting),
            'decided': max(total - len(waiting), 0),
            'total': total,
            'branches': sorted(branches.values(), key=lambda b: -b['count']),
            'rows': rows,
        }


class RetailResignationLeave(models.Model):
    """The leave balance on the last day, which the final settlement pays out or not. Information, not a step."""
    _inherit = 'retail.resignation'

    def _retail_exit_checks(self):
        checks = super()._retail_exit_checks()
        if self.employee_id and self.last_working_day:
            balance = self.employee_id.sudo()._retail_annual_balance_on(self.last_working_day)
            if balance is not None:
                checks.append((_("Leave balance on the last day"), None,
                               _("%(days)s day(s), for the final settlement",
                                 days="%g" % round(balance, 2))))
        return checks


class RetailAbsenceErrandRefusal(models.TransientModel):
    """The errand approver's refusal, with its reason: the approver reads the review and cannot
    write on it, and a refusal nobody can read back is not an answer HR can give the employee."""
    _name = 'retail.absence.errand.refusal'
    _description = 'Refuse an Official Errand'

    review_ids = fields.Many2many('retail.absence.review', required=True)
    reason = fields.Text(required=True)

    def action_refuse(self):
        self.ensure_one()
        self.review_ids._retail_refuse_errand(self.reason)
        return {'type': 'ir.actions.act_window_close'}
