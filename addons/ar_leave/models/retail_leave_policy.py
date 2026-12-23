"""The leave clauses of the work regulation, clauses 10-17.

Each leave type carries the conditions the regulation sets for it, and a request that breaks one is
refused with the clause it breaks -- at the moment it is made, not when somebody notices later.

ANNUAL LEAVE (clause 10), with the owner's decisions of
------------------------------------------------------------------
  * the leave year is the calendar year, the same for everybody: each 1 January opens a new balance. Until
    31 December 2026 it ran from each employee's hire anniversary, and the year under way that day
    ends with it (CALENDAR_YEAR_FROM)
  * nothing is due before six full months of service
  * the year somebody is hired in is proportional to the time served (21 x months / 12), from the
    sixth month; every later year is whole
  * 21 days a year, 30 once ten continuous years are completed or at fifty years of age
  * at the end of a leave year the days left are neither lost nor moved silently: HR decides for
    each person whether they are carried into the new year or paid in cash
    (retail.leave.carryover)

WHY THE RULES LIVE HERE AND NOT ON THE LEAVE TYPE RECORD
--------------------------------------------------------
They are the regulation, not settings: a number HR could edit on the leave type would let one
branch grant what the regulation does not. The eight types are the ones seeded by this module and
are found by their external ids.
"""
from datetime import date, timedelta

from dateutil.relativedelta import relativedelta

from odoo import _, api, fields, models
from odoo.exceptions import UserError, ValidationError

# xmlid -> the regulation's conditions. max_days is counted in calendar days of the request.
POLICY = {
    'ar_leave.leave_type_annual': {'clause': 10, 'min_service_months': 6, 'annual': True},
    'ar_leave.leave_type_sick': {'clause': 12, 'document': True},
    'ar_leave.leave_type_maternity': {'clause': 11, 'max_days': 120, 'sex': 'female',
                                      'max_times': 3},
    'ar_leave.leave_type_marriage': {'clause': 14, 'max_days': 7, 'min_service_months': 12},
    'ar_leave.leave_type_bereavement': {'clause': 15, 'max_days': 3},
    'ar_leave.leave_type_paternity': {'clause': 16, 'max_days': 1, 'sex': 'male',
                                      'document': True},
    'ar_leave.leave_type_hajj': {'clause': 17, 'max_days': 30, 'min_service_months': 60,
                                 'max_times': 1},
}

# The leave that moves money or the balance: payroll reads unpaid and sick leave live, and annual
# leave is the balance. On a closed month's days any of them would change figures already settled,
# and the closed day itself is never judged again, so it would be charged twice.
CLOSED_MONTH_TYPES = ('ar_leave.leave_type_annual', 'ar_leave.leave_type_sick',
                      'ar_leave.leave_type_unpaid')
# Of those, the two a closed month refuses outright when approved late: annual leave would spend a
# balance the closed day never shows, unpaid leave would be charged on top of the absence. Every
# other type -- sick leave and the fully paid ones -- is approved, and HR settles the closed days
# (_retail_tell_hr_closed_month).
REFUSED_LATE_TYPES = ('ar_leave.leave_type_annual', 'ar_leave.leave_type_unpaid')

ANNUAL_DAYS = 21.0
ANNUAL_DAYS_SENIOR = 30.0
ACTIVE_STATES = ('confirm', 'validate1', 'validate')

# The first day the leave year is the calendar year. Days before it keep the anniversary year they
# were requested, judged and paid in.
CALENDAR_YEAR_FROM = date(2027, 1, 1)


class HrLeaveType(models.Model):
    _inherit = 'hr.leave.type'

    def _retail_policy(self):
        self.ensure_one()
        xmlid = self.get_external_id().get(self.id)
        return POLICY.get(xmlid, {})

    @api.model
    def _retail_annual_half_days(self):
        """Annual leave can be taken a half day at a time: the request offers a morning or an
        afternoon, and half a day comes off the balance, which already counts number_of_days.

        Only while the type still asks for whole days, the value it was seeded with: a unit HR
        chose from the interface since is theirs (house rule: noupdate seeds are corrected only
        from the value they were given)."""
        annual = self.env.ref('ar_leave.leave_type_annual', raise_if_not_found=False)
        if annual and annual.request_unit == 'day':
            annual.sudo().request_unit = 'half_day'


class HrEmployee(models.Model):
    _inherit = 'hr.employee'

    retail_annual_entitlement = fields.Float(
        compute='_compute_retail_annual_balance', compute_sudo=True, digits=(16, 2),
        string="Annual leave due this leave year", groups='hr.group_hr_user')
    retail_annual_carried = fields.Float(
        compute='_compute_retail_annual_balance', compute_sudo=True, digits=(16, 2),
        string="Carried from last year", groups='hr.group_hr_user')
    retail_annual_adjusted = fields.Float(
        compute='_compute_retail_annual_balance', compute_sudo=True, digits=(16, 2),
        string="Adjusted by HR", groups='hr.group_hr_user',
        help="The opening balance and the corrections HR entered for this leave year "
             "(retail.leave.adjustment).")
    retail_annual_taken = fields.Float(
        compute='_compute_retail_annual_balance', compute_sudo=True, digits=(16, 2),
        string="Annual leave taken or requested", groups='hr.group_hr_user')
    retail_annual_balance = fields.Float(
        compute='_compute_retail_annual_balance', compute_sudo=True, digits=(16, 2),
        string="Annual leave balance", groups='hr.group_hr_user')
    retail_leave_year = fields.Char(
        compute='_compute_retail_annual_balance', compute_sudo=True,
        string="Leave year", groups='hr.group_hr_user')

    # ------------------------------------------------------------------ the leave year

    def _retail_leave_year_of(self, on):
        """(start, end) of the leave year containing `on`: the calendar year, from the hire date in
        the year somebody joins. Before CALENDAR_YEAR_FROM it is the year of service, cut short on
        31 December 2026."""
        self.ensure_one()
        if on < CALENDAR_YEAR_FROM:
            start, end = self._retail_service_year_of(on)
            return start, end and min(end, CALENDAR_YEAR_FROM - timedelta(days=1))
        hired = self.sudo().hire_date
        if not hired or on < hired:
            return None, None
        return max(hired, date(on.year, 1, 1)), date(on.year, 12, 31)

    def _retail_service_year_of(self, on):
        """(start, end) of the year of service containing `on`, from the hire anniversary: what the
        sick-pay tiers are counted over (ar_payroll)."""
        self.ensure_one()
        hired = self.sudo().hire_date
        if not hired or on < hired:
            return None, None
        years = relativedelta(on, hired).years
        # Both ends from the hire date itself: one year on from a start clipped to 28 February ends
        # a day short, and hired left in no leave year at all.
        return (hired + relativedelta(years=years),
                hired + relativedelta(years=years + 1) - timedelta(days=1))

    def _retail_annual_entitlement_on(self, on):
        """Days of annual leave due for the leave year containing `on`, or None if the hire date
        is not on file and nothing can be said."""
        self.ensure_one()
        employee = self.sudo()
        hired = employee.hire_date
        if not hired:
            return None
        served = relativedelta(on, hired)
        months = served.years * 12 + served.months
        if months < 6:
            return 0.0
        start, _end = self._retail_leave_year_of(on)
        # In a calendar year the 30 days come on the day the ten years or the fifty are reached:
        # read on 1 January, somebody completing ten years in February waited eleven months more
        # than the anniversary year made them.
        reached = on if on >= CALENDAR_YEAR_FROM else start
        age = relativedelta(reached, employee.birthday).years if employee.birthday else 0
        full = ANNUAL_DAYS_SENIOR if (relativedelta(reached, hired).years >= 10 or age >= 50) \
            else ANNUAL_DAYS
        if start == hired:
            # Accrued to the END of `on`: the first year's last day completes twelve months worked.
            # relativedelta(on, hired) counts to its start, so that day read eleven months and the
            # first year topped out at 19.25 days, opening the carry-over 1.75 short. The six-month
            # threshold above keeps its count, so who is eligible from when is unchanged.
            worked = relativedelta(on + timedelta(days=1), hired)
            return round(full * min(worked.years * 12 + worked.months, 12) / 12.0, 2)
        return full

    def _retail_annual_taken_between(self, start, end, exclude=None):
        annual = self.env.ref('ar_leave.leave_type_annual', raise_if_not_found=False)
        if not annual:
            return 0.0
        leaves = self.env['hr.leave'].sudo().search([
            ('employee_id', '=', self.id), ('holiday_status_id', '=', annual.id),
            ('state', 'in', ACTIVE_STATES),
            ('request_date_from', '>=', start), ('request_date_from', '<=', end),
            ('id', 'not in', exclude.ids if exclude else []),
            ('retail_outside_balance', '=', False),
        ])
        return sum(leaves.mapped('number_of_days'))

    def _retail_annual_carried_into(self, start):
        """Days carried into the leave year starting `start` -- less any a "set the balance"
        adjustment already holds. A set entered while a row was still pending fixed the whole
        balance from paper against a figure without that row; the row decided 'carry' afterwards
        would count its days a second time."""
        rows = self.env['retail.leave.carryover'].sudo().search([
            ('employee_id', '=', self.id), ('decision', '=', 'carry'),
            ('state', '=', 'decided'), ('next_year_start', '=', start),
        ])
        if not rows:
            return 0.0
        _start, end = self._retail_leave_year_of(start)
        sets = self.env['retail.leave.adjustment'].sudo().search([
            ('employee_id', '=', self.id), ('balance_type', '=', 'annual'),
            ('method', '=', 'set'), ('date', '>=', start), ('date', '<=', end or start)])
        first_set = min(sets.mapped('create_date')) if sets else None
        return sum(row.days for row in rows
                   if not (first_set and row.decided_on and row.decided_on > first_set))

    def _retail_annual_balance_on(self, on, exclude=None):
        self.ensure_one()
        due = self._retail_annual_entitlement_on(on)
        if due is None:
            return None
        start, end = self._retail_leave_year_of(on)
        return (due + self._retail_annual_carried_into(start)
                + self._retail_annual_adjusted_in(start, end)
                - self._retail_annual_taken_between(start, end, exclude))

    def _compute_retail_annual_balance(self):
        today = fields.Date.context_today(self)
        for employee in self:
            start, end = employee._retail_leave_year_of(today)
            due = employee._retail_annual_entitlement_on(today)
            if due is None:
                employee.update({
                    'retail_annual_entitlement': 0.0, 'retail_annual_carried': 0.0,
                    'retail_annual_adjusted': 0.0, 'retail_annual_taken': 0.0,
                    'retail_annual_balance': 0.0,
                    'retail_leave_year': _("No hire date on file")})
                continue
            carried = employee._retail_annual_carried_into(start)
            adjusted = employee._retail_annual_adjusted_in(start, end)
            taken = employee._retail_annual_taken_between(start, end)
            employee.update({
                'retail_annual_entitlement': due, 'retail_annual_carried': carried,
                'retail_annual_adjusted': adjusted, 'retail_annual_taken': taken,
                'retail_annual_balance': due + carried + adjusted - taken,
                'retail_leave_year': "%s - %s" % (start, end)})


class HrLeave(models.Model):
    _inherit = 'hr.leave'

    retail_policy_note = fields.Char(
        compute='_compute_retail_policy_note',
        help="What the work regulation says about this kind of leave.")

    @api.depends_context('lang')
    @api.depends('holiday_status_id', 'employee_id', 'request_date_from')
    def _compute_retail_policy_note(self):
        for leave in self:
            note = False
            policy = leave.holiday_status_id._retail_policy() if leave.holiday_status_id \
                else {}
            if policy.get('annual') and leave.employee_id and leave.request_date_from:
                balance = leave.employee_id._retail_annual_balance_on(
                    leave.request_date_from, exclude=leave._origin)
                note = _("Annual leave balance before this request: %(days)s day(s).",
                         days=("%g" % round(balance, 2))) if balance is not None else _(
                    "No hire date on file, so the annual leave balance cannot be worked out.")
            leave.retail_policy_note = note

    @api.constrains('holiday_status_id', 'employee_id', 'request_date_from', 'request_date_to',
                    'number_of_days', 'state')
    def _check_retail_policy(self):
        for leave in self:
            if leave.state not in ACTIVE_STATES or not leave.employee_id \
                    or not leave.holiday_status_id or not leave.request_date_from:
                continue
            policy = leave.holiday_status_id._retail_policy()
            if not policy:
                continue
            employee = leave.employee_id.sudo()
            clause = policy['clause']
            kind = leave.holiday_status_id.name
            start, end = leave.request_date_from, leave.request_date_to or leave.request_date_from

            months = policy.get('min_service_months')
            if months:
                if not employee.hire_date:
                    raise ValidationError(_(
                        "%(kind)s depends on length of service (clause %(clause)s), and "
                        "%(employee)s has no hire date on file. HR records it first.",
                        kind=kind, clause=clause, employee=employee.name))
                if start < employee.hire_date + relativedelta(months=months):
                    raise ValidationError(_(
                        "%(kind)s is due after %(months)s months of service (clause %(clause)s). "
                        "%(employee)s joined on %(hired)s.", kind=kind, months=months,
                        clause=clause, employee=employee.name, hired=employee.hire_date))

            sex = policy.get('sex')
            if sex and employee.sex and employee.sex != sex:
                raise ValidationError(_("%(kind)s does not apply to %(employee)s (clause "
                                        "%(clause)s).", kind=kind, employee=employee.name,
                                        clause=clause))

            max_days = policy.get('max_days')
            times = policy.get('max_times')
            others = self.sudo().search([
                ('id', '!=', leave.id), ('employee_id', '=', employee.id),
                ('holiday_status_id', '=', leave.holiday_status_id.id),
                ('state', 'in', ACTIVE_STATES)]) if max_days or times else self.browse()
            # Requests that touch or overlap are one leave (_retail_occurrences), so the cap
            # is on all of it: 30 + 30 days of hajj back to back are 60 days of one hajj.
            block_start, block_end = leave._retail_block(others)
            block = (block_end - block_start).days + 1
            if max_days and block > max_days:
                extra = _(" The days beyond it are requested as annual leave.") \
                    if clause == 14 else ""
                if (block_start, block_end) == (start, end):
                    raise ValidationError(_(
                        "%(kind)s is up to %(max)s day(s) (clause %(clause)s); this request "
                        "covers %(span)s.%(extra)s", kind=kind, max=max_days, clause=clause,
                        span=block, extra=extra))
                raise ValidationError(_(
                    "%(kind)s is up to %(max)s day(s) (clause %(clause)s); with the requests "
                    "next to it, from %(first)s to %(last)s, this leave covers %(span)s."
                    "%(extra)s", kind=kind, max=max_days, clause=clause, first=block_start,
                    last=block_end, span=block, extra=extra))

            if times:
                earlier = leave._retail_occurrences(others)
                if earlier >= times:
                    raise ValidationError(_(
                        "%(kind)s is granted at most %(times)s time(s) during service "
                        "(clause %(clause)s), and %(employee)s has had it already.",
                        kind=kind, times=times, clause=clause, employee=employee.name))

            if policy.get('annual') and end and not leave.retail_outside_balance:
                last = employee._retail_leave_year_of(start)[1]
                if last and end > last:
                    # Charged whole to the year it starts in, it took next year's days from this
                    # year's balance.
                    raise ValidationError(_(
                        "This annual leave runs past %(last)s, the end of %(employee)s's leave "
                        "year. Enter it as two requests, one in each year.",
                        last=last, employee=employee.name))
            if policy.get('annual') and not leave.retail_outside_balance \
                    and self.env['retail.leave.carryover']._retail_year_decided(
                        employee, start):
                # Its unused days were carried or paid already.
                raise ValidationError(_(
                    "%(employee)s's leave year holding %(date)s is closed and its unused days "
                    "were already carried or paid, so no more annual leave is taken from it.",
                    employee=employee.name, date=start))
            if policy.get('annual'):
                balance = leave.employee_id._retail_annual_balance_on(start, exclude=leave)
                if balance is not None and leave.number_of_days > balance + 0.001:
                    raise ValidationError(_(
                        "%(employee)s has %(balance)s day(s) of annual leave left in this leave "
                        "year and asked for %(days)s (clause 10).", employee=employee.name,
                        balance=("%g" % round(max(balance, 0.0), 2)),
                        days=("%g" % leave.number_of_days)))


    def _retail_blocks(self, others):
        """[(first, last, mine)]: `others` and this request merged where they touch or overlap,
        `mine` for the block this request is part of."""
        self.ensure_one()
        spans = sorted([(leave.request_date_from, leave.request_date_to or leave.request_date_from,
                         False) for leave in others if leave.request_date_from]
                       + [(self.request_date_from, self.request_date_to or self.request_date_from,
                           True)])
        blocks = []
        for start, end, mine in spans:
            if blocks and start <= blocks[-1][1] + timedelta(days=1):
                first, last, was_mine = blocks[-1]
                blocks[-1] = (first, max(last, end), was_mine or mine)
                continue
            blocks.append((start, end, mine))
        return blocks

    def _retail_block(self, others):
        """(first, last) of the one leave this request is part of, with `others`."""
        return next((first, last) for first, last, mine in self._retail_blocks(others)
                    if mine)

    def _retail_occurrences(self, others):
        """How many separate times `others` took this kind of leave, not counting the one this
        request belongs to.

        The regulation counts times a leave is granted, and one maternity leave entered as two
        requests back to back -- before and after the birth, say -- is one time. Counting requests
        used up two of the three. Requests that touch or overlap, this one included, are one."""
        return sum(1 for _first, _last, mine in self._retail_blocks(others) if not mine)

    def _retail_check_documents(self):
        """Sick leave (clause 12) and paternity leave (clause 16) are approved against a document.
        Checked when the approver acts, not as a constraint: the attachment is linked after the
        record is written, so a constraint would refuse the very request that carries it."""
        for leave in self:
            policy = leave.holiday_status_id._retail_policy() if leave.holiday_status_id \
                else {}
            if policy.get('document') and not leave.supported_attachment_ids:
                raise ValidationError(_(
                    "%(kind)s is approved against a document (clause %(clause)s): attach it "
                    "before approving.", kind=leave.holiday_status_id.name,
                    clause=policy['clause']))

    def _action_validate(self, check_state=True):
        self._retail_check_documents()
        return super()._action_validate(check_state=check_state)

    # ------------------------------------------------------------------ the days it covers

    # date_from/date_to too: hr_holidays derives request_date_* from them inside its own write,
    # after the early return below would already have let the change through unchecked.
    _RETAIL_JUDGED = {'state', 'employee_id', 'holiday_status_id', 'request_date_from',
                          'request_date_to', 'date_from', 'date_to'}

    def _retail_rejudge_days(self, spans=None):
        """Judge the attendance days a decision on these leaves changes, now.

        Approved leave is what turns a rostered day with no scan into 'leave' rather than an
        absence, so a leave approved after its days were judged left them absent until the
        nightly run -- and the payslip charged the same days twice, as an absence and as unpaid
        leave. A refusal or a cancellation after approval left them reading 'leave'. From the
        first day of the leave to the end of its financial month: a day that moves changes the
        permission balance and the ladder of every day after it.
        """
        # HR's decision on an attendance day makes or cancels its request and judges the month
        # itself once it is done.
        if self.env.context.get('retail_rejudge_later'):
            return
        spans = spans if spans is not None else self._retail_spans()
        Day = self.env['retail.attendance.day']
        for employee_id, first, last in spans:
            Day._retail_rejudge_from(self.env['hr.employee'].browse(employee_id), first, last)

    def _retail_spans(self):
        return [(leave.employee_id.id, leave.request_date_from,
                 leave.request_date_to or leave.request_date_from)
                for leave in self.sudo() if leave.employee_id and leave.request_date_from]

    def _retail_month_spans(self):
        """{leave id: (employee, first, last, type)} for the approved leaves. The type is part of
        it: annual turned unpaid covers the same days and still changes what was settled for
        them.

        Every type, not only CLOSED_MONTH_TYPES: a maternity, paternity,
        marriage, bereavement or Hajj leave approved after the close never reached the check
        below, so the closed days stayed absent at a day and a half each and nobody was told."""
        return {leave.id: (leave.employee_id, leave.request_date_from,
                           leave.request_date_to or leave.request_date_from,
                           leave.holiday_status_id)
                for leave in self.sudo()
                if leave.state == 'validate' and leave.employee_id and leave.request_date_from}

    def _retail_types(self, xmlids):
        types = self.env['hr.leave.type']
        for xmlid in xmlids:
            types |= self.env.ref(xmlid, raise_if_not_found=False) or types
        return types

    def _retail_check_open_months(self, before, after):
        """Refuse when an approval, a change to an approved leave or its withdrawal touches a
        closed month's days -- the rule the absence review keeps too (_check_open_month).

        Except leave approved after the month closed that is neither annual nor unpaid: somebody in
        hospital, or on maternity leave filed once the certificate came, stayed charged as absent
        for good. The approval goes through and HR is told to put the difference right on the
        next payslip, as a settlement for that month. Changing or withdrawing a fully paid leave
        stays free, as before: on a closed day it moves nothing that was settled."""
        Close = self.env['retail.attendance.month.close']
        held = self._retail_types(CLOSED_MONTH_TYPES)
        refused_late = self._retail_types(REFUSED_LATE_TYPES)
        sick = self.env.ref('ar_leave.leave_type_sick', raise_if_not_found=False)
        for leave_id in set(before) | set(after):
            if before.get(leave_id) == after.get(leave_id):
                continue
            leave = self.browse(leave_id)
            late = bool(after.get(leave_id)) and leave_id not in before \
                and after[leave_id][3] not in refused_late
            for employee, first, last, kind in filter(None, (before.get(leave_id),
                                                             after.get(leave_id))):
                days = [first + timedelta(days=n) for n in range((last - first).days + 1)]
                locked = Close._retail_locked_days(employee, days)
                if not locked:
                    continue
                if late:
                    leave._retail_tell_hr_closed_month(
                        sorted(locked), sick_leave=bool(sick) and kind == sick)
                    continue
                if kind in held:
                    raise UserError(_(
                        "%(employee)s's leave covers %(date)s, in a month that is closed, so it "
                        "can no longer be approved, changed or withdrawn there. Its days and pay "
                        "are already settled.", employee=employee.name, date=min(locked)))

    def _retail_tell_hr_closed_month(self, locked, sick_leave=False):
        """A task on the leave for every HR officer: which closed days it covers and what was
        taken for them, so the settlement on the next payslip can be entered.

        Sick leave always tells: what it pays is part of the settlement. A fully paid leave tells
        only when the closed days were charged -- over days that were rest or leave already there
        is nothing to settle, and a task saying so would be noise."""
        self.ensure_one()
        Day = self.env['retail.attendance.day'].sudo()
        days = Day.search([('employee_id', '=', self.employee_id.id), ('date', 'in', locked)])
        taken = sum(days.mapped('deduction_days'))
        if not sick_leave and not taken:
            return
        if sick_leave:
            note = _("Sick leave approved for %(employee)s over %(count)s day(s) of a closed "
                     "month (%(first)s to %(last)s). %(taken)s day(s) of pay were deducted for "
                     "them. Add a settlement for that month on the next payslip: the deduction "
                     "back, less what sick leave pays.", employee=self.employee_id.name,
                     count=len(locked), first=locked[0], last=locked[-1], taken='%g' % taken)
            summary = _("Sick leave on a closed month: settle it")
        else:
            kind = self.sudo().holiday_status_id.name
            note = _("%(kind)s approved for %(employee)s over %(count)s day(s) of a closed month "
                     "(%(first)s to %(last)s). %(taken)s day(s) of pay were deducted for them. "
                     "The leave is paid in full: add the whole deduction back for that month on "
                     "the next payslip.", kind=kind, employee=self.employee_id.name,
                     count=len(locked), first=locked[0], last=locked[-1], taken='%g' % taken)
            summary = _("%(kind)s on a closed month: settle it", kind=kind)
        leave = self.sudo()
        leave.message_post(body=note)
        for user in self.env['retail.task.board']._retail_hr_officers():
            leave.activity_schedule('mail.mail_activity_data_todo', user_id=user.id,
                                    summary=summary, note=note)

    @api.model_create_multi
    def create(self, vals_list):
        leaves = super().create(vals_list)
        leaves._retail_check_open_months({}, leaves._retail_month_spans())
        leaves.filtered(lambda leave: leave.state == 'validate')._retail_rejudge_days()
        return leaves

    def write(self, vals):
        if not self._RETAIL_JUDGED & set(vals):
            return super().write(vals)
        approved_before = self.filtered(lambda leave: leave.state == 'validate')
        spans = approved_before._retail_spans()
        month_before = self._retail_month_spans()
        result = super().write(vals)
        self._retail_check_open_months(month_before, self._retail_month_spans())
        approved_after = self.filtered(lambda leave: leave.state == 'validate')
        if approved_before or approved_after:
            self._retail_rejudge_days(spans + approved_after._retail_spans())
        return result

    def unlink(self):
        self._retail_check_open_months(self._retail_month_spans(), {})
        spans = self.filtered(lambda leave: leave.state == 'validate')._retail_spans()
        result = super().unlink()
        self._retail_rejudge_days(spans)
        return result


class RetailLeaveCarryover(models.Model):
    """What happens to the annual leave left at the end of a leave year: HR decides, person by
    person, whether it is carried into the next year or paid in cash."""
    _name = 'retail.leave.carryover'
    _description = 'Unused Annual Leave Decision'
    _inherit = ['mail.thread', 'mail.activity.mixin', 'retail.guarded.state']
    _order = 'year_end desc, id desc'
    # Payroll pays every decided 'cash' row that is not yet paid, so these move through
    # action_decide (and the GM's approval of it) and payroll only.
    _retail_guarded_fields = ('state', 'decided_by', 'decided_on', 'paid')

    employee_id = fields.Many2one('hr.employee', required=True, index=True, readonly=True,
                                  ondelete='cascade')
    department_id = fields.Many2one(related='employee_id.department_id', store=True)
    year_start = fields.Date(required=True, readonly=True)
    year_end = fields.Date(required=True, readonly=True)
    next_year_start = fields.Date(required=True, readonly=True, index=True)
    days = fields.Float(required=True, digits=(16, 2), tracking=True,
                        help="Annual leave days left unused at the end of the leave year.")
    decision = fields.Selection(
        [('carry', 'Carry into the next year'), ('cash', 'Pay in cash')], tracking=True)
    state = fields.Selection([('pending', 'Awaiting decision'), ('decided', 'Decided')],
                             default='pending', required=True, tracking=True, index=True)
    decided_by = fields.Many2one('res.users', readonly=True, tracking=True)
    decided_on = fields.Datetime(readonly=True)
    paid = fields.Boolean(
        readonly=True, tracking=True,
        help="Set by payroll once the cash amount has been carried by a confirmed payslip.")
    balance_at_close = fields.Float(
        digits=(16, 2), readonly=True, copy=False,
        help="The balance the leave year closed with when this row was made: what the days "
             "left are checked against when HR decides. Empty on rows made by hand.")

    _year_unique = models.Constraint(
        'unique (employee_id, year_start)',
        "There is already a decision for this employee's leave year.")

    def _retail_check_not_own(self):
        """Never one's own unused leave: an HR officer edited the days of
        their own row and decided it 'carry', which needs nobody else."""
        if not self.env.su and self.employee_id & self.env.user.employee_ids:
            raise UserError(_("Your own unused leave is decided by another member of HR."))

    def _retail_days_drift(self):
        """How far the old year's balance has moved since this row was made, in days.

        The row is made the day after the year ends, but the year still moves after that:
        absences approved "from the balance" before its month closes, a request counted while it
        waited and refused afterwards. Carried or paid as frozen, those
        days were paid twice, or lost. 0 for a row made by hand, which has nothing to compare."""
        self.ensure_one()
        if not self.balance_at_close:
            return 0.0
        left = self.employee_id.sudo()._retail_annual_balance_on(self.year_end) or 0.0
        return round(left - self.balance_at_close, 2)

    def _retail_refresh_days(self):
        """Bring the days of the pending rows to what the old year left today, before anybody
        decides on them -- the days HR set, moved by what changed since."""
        for record in self.filtered(lambda r: r.state == 'pending'):
            drift = record._retail_days_drift()
            if not drift:
                continue
            days = round(record.days + drift, 2)
            if days <= 0:
                raise UserError(_(
                    "%(employee)s has no unused annual leave left for the year ending %(end)s "
                    "anymore: it was taken after the year closed.",
                    employee=record.employee_id.sudo().name, end=record.year_end))
            record.sudo().write({'days': days, 'balance_at_close': round(
                record.balance_at_close + drift, 2)})
            record.sudo().message_post(body=_(
                "Unused days brought to %(days)s: the leave year's balance moved by %(drift)s "
                "day(s) after it closed.", days="%g" % days, drift="%+g" % drift))

    def action_decide(self):
        self._retail_check_not_own()
        self._retail_refresh_days()
        for record in self:
            if not record.decision:
                raise ValidationError(_("Choose whether the days are carried or paid in cash."))
            record.check_access('write')
            record.sudo().write({'state': 'decided', 'decided_by': self.env.uid,
                                 'decided_on': fields.Datetime.now()})
        return True

    @api.model
    def _retail_year_decided(self, employee, on):
        """Whether the leave year holding `on` has been closed and its unused days decided:
        carried or paid, its balance is spent, and nothing more may be drawn from it."""
        start, _end = employee._retail_leave_year_of(on)
        return bool(start) and bool(self.sudo().search_count([
            ('employee_id', '=', employee.id), ('year_start', '=', start),
            ('state', '=', 'decided')]))

    def _retail_decision_locked(self):
        """Whether what is being decided can no longer change: once decided, or while it waits
        for the General Manager, who approves the days and the decision he was shown."""
        self.ensure_one()
        return self.state != 'pending'

    def write(self, vals):
        if not self.env.su and {'days', 'decision', 'employee_id'} & set(vals):
            self._retail_check_not_own()
            locked = self.filtered(lambda r: r._retail_decision_locked())
            if locked:
                raise UserError(_(
                    "%(employee)s's unused leave has already been decided or sent for approval, "
                    "so its days and decision cannot change.",
                    employee=locked[0].employee_id.name))
        return super().write(vals)

    @api.model
    def _cron_close_leave_years(self):
        """Every day: whoever's leave year ended yesterday or before, and has no decision yet for
        it, gets one to take -- with the days they left unused."""
        today = fields.Date.context_today(self)
        employees = self.env['hr.employee'].sudo().search([('hire_date', '!=', False)])
        # Everybody's year ends on the same night, so the rows there already are read once.
        closed = {(row.employee_id.id, row.year_start) for row in self.sudo().search(
            [('employee_id', 'in', employees.ids)])}
        hr_manager = self.env.ref('hr.group_hr_manager').sudo().user_ids.filtered(
            lambda u: u.active and not u._is_system())[:1]
        for employee in employees:
            start, _end = employee._retail_leave_year_of(today)
            if not start or start == employee.hire_date:
                continue
            last_day = start - timedelta(days=1)
            last_start, last_end = employee._retail_leave_year_of(last_day)
            if (employee.id, last_start) in closed:
                continue
            left = employee._retail_annual_balance_on(last_end)
            if not left or left <= 0:
                continue
            record = self.sudo().create({
                'employee_id': employee.id, 'year_start': last_start, 'year_end': last_end,
                'next_year_start': start, 'days': round(left, 2),
                'balance_at_close': round(left, 2)})
            if hr_manager:
                # On their list without an email each: the whole company's rows open together.
                record.with_context(mail_activity_quick_update=True).activity_schedule(
                    'mail.mail_activity_data_todo', user_id=hr_manager.id,
                    summary=_("Unused annual leave: carry or pay?"),
                    note=_("%(employee)s left %(days)s day(s) of annual leave unused in the year "
                           "ending %(end)s.", employee=employee.name, days=record.days,
                           end=last_end))
        return True
