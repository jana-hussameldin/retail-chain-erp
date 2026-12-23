"""Official holidays, and the balance of days earned by working them.

HR enters each year's official holidays here. Each one is also written to the working calendar
as a holiday for everybody, which is what closes head office for it (ar_attendance already reads
the calendar that way).

The internal regulation: whoever works an official holiday has a day added to their official
holiday balance. So does whoever had it as their rest day, and whoever was on approved leave over
it. Head office, closed for it, earns nothing -- unless the holiday falls on its Friday. The
balance is taken as a day off ("بدل إجازة رسمية"), or paid in cash on a request the General Manager
approves, and whatever is left at the end of the calendar year lapses.

The balance is worked out from the attendance days rather than kept as a counter: a day judged
again (a roster corrected, a leave approved late) changes what was earned, and a counter would
have to be told.
"""
from datetime import datetime, time, timedelta, timezone

from odoo import _, api, fields, models
from odoo.exceptions import ValidationError

from .retail_leave_policy import ACTIVE_STATES

HOLIDAY_LEAVE_XMLID = 'ar_leave.leave_type_holiday_compensation'
REST_LEAVE_XMLID = 'ar_leave.leave_type_rest_compensation'
# The leave types taken from a balance of days earned by working, and the method that says what is
# left of it.
COMPENSATION_BALANCES = {HOLIDAY_LEAVE_XMLID: '_retail_holiday_available',
                         REST_LEAVE_XMLID: '_retail_rest_available'}


class RetailPublicHoliday(models.Model):
    _name = 'retail.public.holiday'
    _description = "Official Holiday"
    _order = 'date_from desc'

    name = fields.Char(required=True)
    date_from = fields.Date(string="From", required=True)
    date_to = fields.Date(string="To", required=True)
    active = fields.Boolean(default=True)
    calendar_leave_id = fields.Many2one('resource.calendar.leaves', readonly=True, copy=False,
                                        ondelete='set null')

    _dates_in_order = models.Constraint('CHECK (date_to >= date_from)',
                                        "A holiday ends on or after the day it starts.")

    @api.model
    def _retail_days_in(self, date_from, date_to):
        """Every official holiday date between the two, both included."""
        days = set()
        for holiday in self.sudo().search([('date_from', '<=', date_to),
                                           ('date_to', '>=', date_from)]):
            day = max(holiday.date_from, date_from)
            while day <= min(holiday.date_to, date_to):
                days.add(day)
                day += timedelta(days=1)
        return days

    def _retail_sync_calendar(self):
        """The holiday as a time off on the working calendar for everybody, in local days."""
        tz = self.env['ar.daily.attendance']._local_timezone()
        Leaves = self.env['resource.calendar.leaves'].sudo()
        for holiday in self.sudo():
            if not holiday.active:
                holiday.calendar_leave_id.unlink()
                continue
            start = datetime.combine(holiday.date_from, time.min).replace(tzinfo=tz)
            end = datetime.combine(holiday.date_to + timedelta(days=1), time.min).replace(tzinfo=tz)
            values = {
                'name': holiday.name, 'resource_id': False, 'calendar_id': False,
                'company_id': False, 'time_type': 'leave',
                'date_from': start.astimezone(timezone.utc).replace(tzinfo=None),
                'date_to': end.astimezone(timezone.utc).replace(tzinfo=None),
            }
            if holiday.calendar_leave_id:
                holiday.calendar_leave_id.write(values)
            else:
                holiday.calendar_leave_id = Leaves.create(values)

    @api.model_create_multi
    def create(self, vals_list):
        holidays = super().create(vals_list)
        holidays._retail_sync_calendar()
        holidays._retail_rejudge()
        return holidays

    def write(self, vals):
        before = [(h.date_from, h.date_to) for h in self]
        result = super().write(vals)
        if {'name', 'date_from', 'date_to', 'active'} & set(vals):
            self._retail_sync_calendar()
            self._retail_rejudge(extra=before)
        return result

    def unlink(self):
        spans = [(h.date_from, h.date_to) for h in self]
        self.sudo().calendar_leave_id.unlink()
        result = super().unlink()
        self._retail_rejudge(extra=spans)
        return result

    def _retail_rejudge(self, extra=()):
        """Head office's days on a holiday change from worked to closed, or back."""
        spans = [(h.date_from, h.date_to) for h in self.exists()] + list(extra)
        if not spans:
            return
        start = min(s for s, _e in spans)
        employees = self.env['hr.employee'].sudo().search([])
        self.env['retail.attendance.rejudge']._mark((e.id, start) for e in employees)


class HrEmployeeHolidayBalance(models.Model):
    _inherit = 'hr.employee'

    retail_holiday_earned = fields.Float(
        compute='_compute_retail_holiday_balance', compute_sudo=True,
        string="Official holidays earned this year", groups='hr.group_hr_user')
    retail_holiday_adjusted = fields.Float(
        compute='_compute_retail_holiday_balance', compute_sudo=True,
        string="Adjusted by HR", groups='hr.group_hr_user',
        help="The opening balance and the corrections HR entered for this year "
             "(retail.leave.adjustment).")
    retail_holiday_used = fields.Float(
        compute='_compute_retail_holiday_balance', compute_sudo=True,
        string="Taken or paid this year", groups='hr.group_hr_user')
    retail_holiday_balance = fields.Float(
        compute='_compute_retail_holiday_balance', compute_sudo=True,
        string="Official holiday balance", groups='hr.group_hr_user',
        help="Days earned by working an official holiday, having it as a rest day or being on "
             "leave over it, less the days taken off for them or paid. Lapses at the end of the "
             "year.")

    def _compute_retail_holiday_balance(self):
        year = fields.Date.context_today(self).year
        for employee in self:
            earned = employee._retail_holiday_earned(year)
            adjusted = employee._retail_holiday_adjusted(year)
            used = employee._retail_holiday_used(year)
            employee.retail_holiday_earned = earned
            employee.retail_holiday_adjusted = adjusted
            employee.retail_holiday_used = used
            employee.retail_holiday_balance = earned + adjusted - used

    def _retail_holiday_available(self, year, exclude_leave=None):
        """Days of `year`'s official holiday balance left: earned, adjusted by HR, less taken
        off or paid. The one figure a day off, a cash request and an adjustment check against."""
        self.ensure_one()
        return (self._retail_holiday_earned(year) + self._retail_holiday_adjusted(year)
                - self._retail_holiday_used(year, exclude_leave=exclude_leave))

    def _retail_holiday_earned(self, year):
        """Official holiday dates of `year`, up to today, this employee earned a day on."""
        self.ensure_one()
        first, last = self.sudo()._retail_employment_window()
        start = max(d for d in (fields.Date.to_date('%s-01-01' % year), first) if d)
        end = min(d for d in (fields.Date.to_date('%s-12-31' % year),
                              fields.Date.context_today(self), last) if d)
        if start > end:
            return 0.0
        holidays = self.env['retail.public.holiday']._retail_days_in(start, end)
        if not holidays:
            return 0.0
        days = {d.date: d for d in self.env['retail.attendance.day'].sudo().search([
            ('employee_id', '=', self.id), ('date', 'in', sorted(holidays))])}
        Policy = self.env['retail.branch.policy']
        earned = 0
        for holiday in holidays:
            day = days.get(holiday)
            if day and (day.actual_check_in or day.state == 'leave'):
                earned += 1
                continue
            # A rest day with nothing scanned has no attendance day at all, so the roster or the
            # branch's weekly day off answers it. Head office's closure for the holiday is not a
            # rest day: its fixed shift resolves to 'fixed' and only the calendar closes it.
            policy = Policy._for_department(self._retail_department_on(holiday))
            _shift, reason = self.sudo()._retail_expected_shift(holiday, policy)
            if reason == 'rest':
                earned += 1
        return float(earned)

    def _retail_holiday_used(self, year, exclude_leave=None):
        """Days of `year`'s balance taken off as compensation or paid in cash."""
        self.ensure_one()
        taken = self._retail_compensation_taken(HOLIDAY_LEAVE_XMLID, year, exclude_leave)
        return taken.get(self.id, 0.0) + self._retail_holiday_cashed(year)

    def _retail_compensation_taken(self, leave_xmlid, year, exclude_leave=None):
        """{employee id: days asked for or taken in `year` as leave of this type}, in one query."""
        leave_type = self.env.ref(leave_xmlid, raise_if_not_found=False)
        if not leave_type:
            return {}
        return {employee.id: days for employee, days in self.env['hr.leave'].sudo()._read_group([
            ('employee_id', 'in', self.ids), ('holiday_status_id', '=', leave_type.id),
            ('state', 'in', ACTIVE_STATES),
            ('request_date_from', '>=', '%s-01-01' % year),
            ('request_date_from', '<=', '%s-12-31' % year),
            ('id', 'not in', exclude_leave.ids if exclude_leave else []),
        ], ['employee_id'], ['number_of_days:sum'])}

    def _retail_holiday_cashed(self, year):
        """Days paid in cash; ar_payroll answers it."""
        return 0.0


class HrLeaveCompensation(models.Model):
    _inherit = 'hr.leave'

    @api.constrains('holiday_status_id', 'employee_id', 'request_date_from', 'number_of_days',
                    'state')
    def _check_retail_compensation_balance(self):
        available = {self.env.ref(xmlid, raise_if_not_found=False): method
                     for xmlid, method in COMPENSATION_BALANCES.items()}
        for leave in self:
            if leave.holiday_status_id not in available \
                    or leave.state not in ACTIVE_STATES or not leave.request_date_from:
                continue
            employee = leave.employee_id.sudo()
            year = leave.request_date_from.year
            left = getattr(employee, available[leave.holiday_status_id])(year, exclude_leave=leave)
            if leave.number_of_days > left + 0.001:
                raise ValidationError(_(
                    "%(employee)s has %(left)s day(s) left of «%(leave)s» in %(year)s and asked "
                    "for %(days)s.", employee=employee.name, leave=leave.holiday_status_id.name,
                    left="%g" % max(left, 0.0), year=year, days="%g" % leave.number_of_days))
