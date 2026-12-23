"""A day a confirmed payslip has settled is not judged again by a leave or an absence review.

With retail_require_closed_month off (the default), a payslip is confirmed while its month is
still open. The leave and absence-review guards asked only whether the month was closed, so on
24 October HR approved annual leave for 12 October, already deducted as a 1.5-day absence on the
payslip confirmed on the 21st: the day turned into leave, a day came off the balance, and the
confirmed payslip kept the deduction. A leave withdrawn after confirm left an absence no payslip
ever charged. The deduction waiver already refused a day a confirmed payslip covers; the routes
that re-judge a day now keep the same rule, leave approved late excepted
unless it is annual or unpaid, as it is for a closed month.
"""
import logging
from datetime import timedelta

from odoo import _, api, fields, models
from odoo.exceptions import UserError

from odoo.addons.ar_leave.models.retail_leave_policy import REFUSED_LATE_TYPES

_logger = logging.getLogger(__name__)


class RetailAttendanceDayConfirmed(models.Model):
    _inherit = 'retail.attendance.day'

    @api.model
    def _retail_done_payslip_days(self, employee, days):
        """The days among `days` a confirmed payslip of this employee covers. A credit note
        covers nothing: it is not the month's pay."""
        days = [day for day in days if day]
        if not days or not employee:
            return set()
        payslips = self.env['hr.payslip'].sudo().search([
            ('employee_id', '=', employee.id), ('state', '=', 'done'),
            ('credit_note', '!=', True),
            ('date_from', '<=', max(days)), ('date_to', '>=', min(days))])
        return {day for day in days
                if any(p.date_from <= day <= p.date_to for p in payslips)}

    @api.model
    def _retail_rebuild_open_month(self, anchor=None):
        """Judge the open financial month (21st to 20th, holding today) again under the rules in
        force, so one month does not mix two: early leave on the ladder and as
        time not worked after it. A closed day is left alone by the rebuild itself; so is anybody
        a confirmed payslip of this month already paid -- their month stays as it was paid. Two
        queries to choose the people, then the ordinary batched rebuild."""
        start, end = self.env.company._retail_financial_month(
            anchor or fields.Date.context_today(self))
        Day = self.sudo()
        employees = self.env['hr.employee'].browse(
            employee.id for [employee] in Day._read_group(
                [('date', '>=', start), ('date', '<=', end)], ['employee_id']))
        paid = self.env['hr.payslip'].sudo().search([
            ('employee_id', 'in', employees.ids), ('state', '=', 'done'),
            ('credit_note', '!=', True),
            ('date_from', '<=', end), ('date_to', '>=', start)]).employee_id
        employees -= paid
        # One person the rules trip over must not stop the upgrade for everybody else.
        summary = Day.with_context(retail_isolate_employees=True)._cron_build_days(
            employee_ids=employees.ids, date_from=start, date_to=end) if employees \
            else {'days': 0}
        _logger.info("retail attendance: the open month %s to %s judged again for %s "
                     "employees, %s days; %s employees left as their confirmed payslip paid them; "
                     "%s could not be judged",
                     start, end, len(employees), summary['days'], len(paid),
                     len(summary.get('failed', ())))
        return summary

    def _retail_check_hr_decision(self):
        # HR's decision by hand on a day re-judges it as much as a leave or a review does: not under
        # a payslip that has already paid it.
        super()._retail_check_hr_decision()
        for day in self:
            if self._retail_done_payslip_days(day.employee_id, [day.date]):
                raise UserError(_(
                    "The payslip covering %(date)s is already confirmed, so the day can no "
                    "longer be decided by hand. Record the correction on next month's payslip "
                    "instead.", date=day.date))


class HrLeaveConfirmedPayslip(models.Model):
    _inherit = 'hr.leave'

    def _retail_check_open_months(self, before, after):
        super()._retail_check_open_months(before, after)
        Day = self.env['retail.attendance.day']
        Close = self.env['retail.attendance.month.close']
        sick = self.env.ref('ar_leave.leave_type_sick', raise_if_not_found=False)
        # The closed month's rule: approved late, every type but annual and unpaid goes through and
        # HR settles it -- maternity filed once the certificate came stayed refused here while a
        # closed month took it.
        refused_late = self._retail_types(REFUSED_LATE_TYPES)
        for leave_id in set(before) | set(after):
            if before.get(leave_id) == after.get(leave_id):
                continue
            leave = self.browse(leave_id)
            late = bool(after.get(leave_id)) and leave_id not in before \
                and after[leave_id][3] not in refused_late
            for employee, first, last, kind in filter(None, (before.get(leave_id),
                                                              after.get(leave_id))):
                days = [first + timedelta(days=n) for n in range((last - first).days + 1)]
                # A closed month's days were answered above, by refusal or by HR's task.
                paid = Day._retail_done_payslip_days(employee, days) \
                    - Close._retail_locked_days(employee, days)
                if paid and late:
                    leave._retail_tell_hr_paid_sick(
                        sorted(paid), sick_leave=bool(sick) and kind == sick)
                    continue
                if paid:
                    raise UserError(_(
                        "%(employee)s's leave covers %(date)s, and the payslip for that day is "
                        "already confirmed, so it can no longer be approved, changed or "
                        "withdrawn there. Record the correction on next month's payslip "
                        "instead.", employee=employee.name, date=min(paid)))

    def _retail_tell_hr_paid_sick(self, paid, sick_leave=True):
        """A task on the leave for every HR officer, as for leave over a closed month: which
        settled days it covers and what was taken for them. A fully paid leave tells only when
        those days were charged, the closed month's rule too."""
        self.ensure_one()
        Day = self.env['retail.attendance.day'].sudo()
        days = Day.search([('employee_id', '=', self.employee_id.id), ('date', 'in', paid)])
        taken = sum(days.mapped('deduction_days'))
        if not sick_leave and not taken:
            return
        if sick_leave:
            note = _("Sick leave approved for %(employee)s over %(count)s day(s) a confirmed "
                     "payslip already paid (%(first)s to %(last)s). %(taken)s day(s) of pay were "
                     "deducted for them. Add a settlement for that month on the next payslip: "
                     "the deduction back, less what sick leave pays.",
                     employee=self.employee_id.name, count=len(paid), first=paid[0],
                     last=paid[-1], taken='%g' % taken)
            summary = _("Sick leave on a paid month: settle it")
        else:
            kind = self.sudo().holiday_status_id.name
            note = _("%(kind)s approved for %(employee)s over %(count)s day(s) a confirmed "
                     "payslip already paid (%(first)s to %(last)s). %(taken)s day(s) of pay were "
                     "deducted for them. The leave is paid in full: add the whole deduction back "
                     "for that month on the next payslip.", kind=kind,
                     employee=self.employee_id.name, count=len(paid), first=paid[0],
                     last=paid[-1], taken='%g' % taken)
            summary = _("%(kind)s on a paid month: settle it", kind=kind)
        leave = self.sudo()
        leave.message_post(body=note)
        for user in self.env['retail.task.board']._retail_hr_officers():
            leave.activity_schedule('mail.mail_activity_data_todo', user_id=user.id,
                                    summary=summary, note=note)


class RetailAbsenceReviewConfirmed(models.Model):
    _inherit = 'retail.absence.review'

    def _check_open_month(self):
        super()._check_open_month()
        if self.env['retail.attendance.day']._retail_done_payslip_days(
                self.employee_id, [self.date]):
            raise UserError(_(
                "The payslip covering %(date)s is already confirmed, so the absence can no "
                "longer be decided there. Record the correction on next month's payslip "
                "instead.", date=self.date))


class RetailDeviceEnrolmentPaidDays(models.Model):
    """Scans moved to the person they belong to (ar_attendance, retail_owner_correction.py)
    re-judge both people's days, as a leave or a review does: not a day a confirmed payslip has
    already paid. Refused in the plan, so the preview shows it before anybody presses."""
    _inherit = 'retail.device.enrolment'

    @api.model
    def _retail_owner_refusal(self, plan, tz):
        refusal = super()._retail_owner_refusal(plan, tz)
        if refusal:
            return refusal
        Day = self.env['retail.attendance.day']
        for person, touched in plan['days'].items():
            paid = Day._retail_done_payslip_days(person, list(touched))
            if paid:
                return _(
                    "%(employee)s's payslip covering %(day)s is already confirmed, and moving "
                    "these scans would change that day. Correct from a later day, and record "
                    "the correction for the paid days on next month's payslip.",
                    employee=person.name, day=min(paid))
        return False
