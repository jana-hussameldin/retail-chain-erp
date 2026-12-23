"""«بدل راحة»: a day off for a weekly rest day worked, instead of its overtime (HR and the owner).

A rest day worked is proposed as overtime and stays so (ar_attendance, retail_overtime.py)
unless HR chooses, for that one day, to give a day off instead. The choice is the overtime's own
state, 'compensated', so a day is owed as money or as a day off and can never be both: payroll and
every overtime figure read the other states.

The balance is counted from those days, like the official holiday balance beside it and over the
same calendar year: what is left at the end of the year lapses. It is spent by a «بدل راحة» leave
only, never paid in cash -- for the money, HR takes the choice back and the overtime waits for the
General Manager again.

An official holiday already gives a day of its own balance to whoever worked it or had it as the
rest day, so a rest day worked on one stays overtime and gives no second day off.
"""
from datetime import date, timedelta

from odoo import _, fields, models
from odoo.exceptions import UserError

from odoo.addons.ar_attendance.models.changed import write_changed

from .retail_public_holiday import REST_LEAVE_XMLID

MONEY_STATES = ('draft', 'proposed', 'approved')


class HrEmployeeRestBalance(models.Model):
    _inherit = 'hr.employee'

    retail_rest_earned = fields.Float(
        compute='_compute_retail_rest_balance', compute_sudo=True,
        string="Rest days given back this year", groups='hr.group_hr_user')
    retail_rest_used = fields.Float(
        compute='_compute_retail_rest_balance', compute_sudo=True,
        string="Compensatory days taken this year", groups='hr.group_hr_user')
    retail_rest_balance = fields.Float(
        compute='_compute_retail_rest_balance', compute_sudo=True,
        string="Compensatory rest balance", groups='hr.group_hr_user',
        help="Weekly rest days worked that HR gave back as days off instead of overtime, less the "
             "days taken or asked for. Lapses at the end of the year.")

    def _compute_retail_rest_balance(self):
        figures = self._origin._retail_rest_figures(fields.Date.context_today(self).year)
        for employee in self:
            earned, used = figures.get(employee._origin.id, (0.0, 0.0))
            employee.retail_rest_earned = earned
            employee.retail_rest_used = used
            employee.retail_rest_balance = earned - used

    def _retail_rest_figures(self, year, exclude_leave=None):
        """{employee id: (days given back in `year`, days taken)}, the same queries for one person
        or the whole company."""
        first, last = date(year, 1, 1), date(year, 12, 31)
        holidays = self.env['retail.public.holiday']._retail_days_in(first, last)
        earned = {employee.id: days for employee, days in self.env['hr.attendance'].sudo()
                  ._read_group([('employee_id', 'in', self.ids),
                                ('retail_overtime_state', '=', 'compensated'),
                                ('retail_shift_day', '>=', first),
                                ('retail_shift_day', '<=', last),
                                ('retail_shift_day', 'not in', sorted(holidays))],
                               ['employee_id'], ['retail_shift_day:count_distinct'])}
        used = self._retail_compensation_taken(REST_LEAVE_XMLID, year, exclude_leave)
        return {employee_id: (float(earned.get(employee_id, 0)), used.get(employee_id, 0.0))
                for employee_id in self.ids}

    def _retail_rest_available(self, year, exclude_leave=None):
        """Days of `year`'s compensatory rest balance left: the one figure a request and taking a
        choice back check against."""
        self.ensure_one()
        earned, used = self._retail_rest_figures(year, exclude_leave)[self.id]
        return earned - used


class HrAttendanceRestCompensation(models.Model):
    _inherit = 'hr.attendance'

    def _retail_rest_day_records(self):
        """Every record of this one's working day: a split day is one rest day."""
        self.ensure_one()
        return self.sudo().search([('employee_id', '=', self.employee_id.id),
                                   ('retail_shift_day', '=', self.retail_shift_day)])

    def _retail_check_rest_compensation(self):
        """HR's choice alone, never on one's own day, and only while the month is open."""
        self.ensure_one()
        if not self._retail_overtime_hr_adjusts():
            raise UserError(_(
                "Only HR chooses between overtime and a compensatory rest day."))
        if self.sudo().employee_id & self.env.user.employee_ids:
            raise UserError(_("Your own rest day is decided by another HR officer."))
        self._retail_overtime_check_open()

    def action_rest_compensation(self):
        """Give this rest day worked back as a day off, in place of its overtime."""
        self._retail_check_rest_compensation()
        record = self.sudo()
        day = record.retail_shift_day
        if not day or not record.retail_overtime_rest_day \
                or record.retail_overtime_state not in MONEY_STATES:
            raise UserError(_(
                "A compensatory rest day is given for a weekly rest day worked whose overtime is "
                "waiting or approved."))
        if self.env['retail.public.holiday']._retail_days_in(day, day):
            raise UserError(_(
                "%(day)s is an official holiday, which already gives a day of the official holiday "
                "balance. The rest day worked stays overtime.", day=day))
        records = record._retail_rest_day_records().filtered(
            lambda a: a.retail_overtime_state in MONEY_STATES)
        if records._retail_overtime_restamp_excluded():
            raise UserError(_(
                "%(day)s is on a confirmed payslip, so its overtime is settled and cannot become a "
                "day off.", day=day))
        records.write({
            'retail_overtime_state': 'compensated',
            'retail_overtime_amount': 0.0,
            'retail_overtime_rate_unknown': False,
            'retail_overtime_job_unset': False,
            'retail_overtime_decided_by': self.env.uid,
            'retail_overtime_decided_on': fields.Datetime.now(),
        })
        record.message_post(body=_(
            "%(who)s gave a compensatory rest day for %(day)s instead of its overtime.",
            who=self.env.user.name, day=day))
        return True

    def action_rest_compensation_undo(self):
        """Back to the default: the day's overtime, waiting for the General Manager."""
        self._retail_check_rest_compensation()
        record = self.sudo()
        if record.retail_overtime_state != 'compensated':
            raise UserError(_("No compensatory rest day was given for this day."))
        day = record.retail_shift_day
        if record._retail_rest_compensation_spent(
                self.env['retail.public.holiday']._retail_days_in(day, day)):
            raise UserError(_(
                "%(employee)s already took or asked for the compensatory rest day of %(day)s. "
                "Cancel that leave first.", employee=record.employee_id.name, day=day))
        records = record._retail_rest_day_records()
        records.filtered(lambda a: a.retail_overtime_state == 'compensated').write(
            {'retail_overtime_state': 'draft'})
        records._retail_calculate_overtime()
        record.message_post(body=_(
            "%(who)s took back the compensatory rest day of %(day)s: it is overtime again.",
            who=self.env.user.name, day=day))
        return True

    def _retail_rest_compensation_spent(self, holidays):
        """Whether the days taken need the one this record gives. One on an official holiday gives
        none (_retail_rest_figures)."""
        self.ensure_one()
        day = self.retail_shift_day
        return self.employee_id._retail_rest_available(day.year) < (day not in holidays)

    def action_overtime_reset_to_draft(self):
        if 'compensated' in self.mapped('retail_overtime_state'):
            raise UserError(_(
                "HR gave a compensatory rest day for this day. HR takes it back first."))
        return super().action_overtime_reset_to_draft()

    # ------------------------------------------------------------------ when it is worked out again

    def _retail_calculate_overtime(self, force=False):
        # A part of the day arriving after the choice is judged with it, or it would be paid.
        records = self.sudo()
        records |= records.search([
            ('employee_id', 'in', records.employee_id.ids),
            ('retail_shift_day', 'in',
             [day for day in records.mapped('retail_shift_day') if day]),
            ('retail_overtime_state', '=', 'compensated')])
        return super(HrAttendanceRestCompensation, records)._retail_calculate_overtime(
            force=force)

    def _retail_overtime_for_day(self, employee, day, attendances, settings, *args,
                                     rest_day=False, **kwargs):
        """HR's choice stands while the day is still a rest day worked and no official holiday. It
        also stands, whatever the day became, once the day off was taken: the money would come on
        top of it. Otherwise it is taken back and the day judged as any other."""
        chosen = attendances.filtered(lambda a: a.retail_overtime_state == 'compensated')
        if chosen:
            holidays = settings.setdefault('official_holidays', {})
            if day.year not in holidays:
                holidays[day.year] = self.env['retail.public.holiday']._retail_days_in(
                    date(day.year, 1, 1), date(day.year, 12, 31))
            holidays = holidays[day.year]
            still_rest = rest_day or any(
                attendances.mapped('retail_overtime_rest_day_reason'))
            if (still_rest and day not in holidays) \
                    or chosen[0]._retail_rest_compensation_spent(holidays):
                write_changed(attendances - chosen, dict(
                    self._retail_overtime_blank(), retail_overtime_state='none',
                    retail_overtime_explanation=_(
                        "HR gave a compensatory rest day for %(day)s, so none of it is paid.",
                        day=day)))
                return
            chosen.write({'retail_overtime_state': 'draft'})
            chosen[0].message_post(body=_(
                "%(day)s is no longer a weekly rest day worked, or is an official holiday: the "
                "compensatory rest day given for it was taken back.", day=day))
        super()._retail_overtime_for_day(employee, day, attendances, settings, *args,
                                             rest_day=rest_day, **kwargs)


class HrLeaveRestCompensation(models.Model):
    _inherit = 'hr.leave'

    def _get_durations(self, check_leave_type=True, resource_calendar=None):
        """A compensatory rest day costs every day of the request the person is not rostered off.
        The branches' working calendar has Friday off while their people work it, so a request over
        a Friday took a day off the balance never paid for."""
        result = super()._get_durations(check_leave_type=check_leave_type,
                                        resource_calendar=resource_calendar)
        rest = self.env.ref(REST_LEAVE_XMLID, raise_if_not_found=False)
        for leave in self:
            if not rest or leave.holiday_status_id != rest or leave.retail_day_decision_id \
                    or not (leave.employee_id and leave.request_date_from
                            and leave.request_date_to):
                continue
            employee = leave.employee_id.sudo()
            first, last = leave.request_date_from, leave.request_date_to
            rosters = employee._retail_rosters(employee, first, last)[employee.id]
            none = self.env['retail.shift.roster'].sudo()
            days = sum(employee._retail_expected_shift(day, roster=rosters.get(day, none))[1]
                       != 'rest'
                       for day in (first + timedelta(days=n)
                                   for n in range((last - first).days + 1)))
            result[leave.id] = (float(days), days * employee._retail_full_day_hours())
        return result
