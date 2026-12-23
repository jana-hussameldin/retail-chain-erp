"""A leave decided by HR in general, not by one named manager.

Some head-office staff only ever ask, and the owner wants what they ask for decided by HR -- any HR
officer. hr.employee._retail_requests_go_to_hr (ar_hr) is that flag. The General Manager
and the CCO are decided the same way, because the one person above each of them only watches
(hr.employee._retail_leave_goes_to_hr covers both). For them
leave_manager_id is empty on purpose, and hr_holidays reads an empty one in two ways that are both
wrong here: only a Time Off officer may then decide (and HR officers are not Time Off officers
here), and the approval activity falls back to the person's parent_id -- exactly the one manager
the owner said it is not. Both are put right below; nothing changes for anybody else.

Since any HR officer may also approve or refuse anybody else's leave. Their own manager
stays the leave manager and keeps the approval activity: the first to act decides.
"""
from datetime import datetime, time
from zoneinfo import ZoneInfo

from odoo import _, api, fields, models
from odoo.exceptions import UserError

# Sick and maternity leave are HR's to decide, whoever the person is: the medical certificate behind
# them is not a branch's to read, and HR keeps the count of sick days the pay tiers run on.
MEDICAL_LEAVE_TYPES = ('ar_leave.leave_type_sick', 'ar_leave.leave_type_maternity')


class HrLeave(models.Model):
    _inherit = 'hr.leave'

    def _retail_annual_halves(self):
        annual = self.env.ref('ar_leave.leave_type_annual', raise_if_not_found=False)
        return self.filtered(lambda leave: annual and leave.holiday_status_id == annual
                             and leave.request_unit_half and leave.request_date_from
                             and leave.request_date_to)

    def _compute_date_from_to(self):
        """Where a half-day annual leave starts and ends, from the day's whole working hours.

        hr_holidays looks a morning or an afternoon up among the calendar's own periods, and the
        calendars here hold the day as one stretch marked morning: an afternoon had no hours, so
        a leave ending on an afternoon -- every whole-day request once annual leave became
        half-day -- ended at the wrong hour, and the final settlement, which shares
        a leave out over its hours, counted 17.67 days owed for 18. A morning is now the first
        half of the day's hours and an afternoon the second, whatever the calendar's periods."""
        super()._compute_date_from_to()
        for leave in self._retail_annual_halves():
            start, end = leave._get_hour_from_to(leave.request_date_from, leave.request_date_from)
            first_start, first_end = start, end
            if leave.request_date_to != leave.request_date_from:
                start, end = leave._get_hour_from_to(leave.request_date_to, leave.request_date_to)
            last_start, last_end = start, end
            hour_from = first_start if leave.request_date_from_period != 'pm'                 else (first_start + first_end) / 2.0
            hour_to = last_end if leave.request_date_to_period != 'am'                 else (last_start + last_end) / 2.0
            target = leave.employee_id or leave
            leave.date_from = self._to_utc(leave.request_date_from, hour_from, target)
            leave.date_to = self._to_utc(leave.request_date_to, hour_to, target)

    def _get_durations(self, check_leave_type=True, resource_calendar=None):
        """Half a day of annual leave is half a day, whatever the calendar looks like.

        Every working calendar here holds the day as one stretch (nine hours, marked morning),
        so hr_holidays, which splits a day at the calendar's own lunch break, read a morning as
        the whole day and an afternoon as nothing.
        The working days of the request are counted whole, as a day request counts them -- only
        the public holidays taken off, never the employee's own leaves, or an approved request
        would find its own day already taken -- and half a day comes off for an afternoon start
        and for a morning end."""
        result = super()._get_durations(check_leave_type=check_leave_type,
                                        resource_calendar=resource_calendar)
        annual = self.env.ref('ar_leave.leave_type_annual', raise_if_not_found=False)
        if not annual:
            return result
        for leave in self:
            if leave.holiday_status_id != annual or not leave.request_unit_half                     or not leave.employee_id or not leave.request_date_from                     or not leave.request_date_to or leave.id not in result:
                continue
            tz = ZoneInfo(leave.employee_id.tz or 'Africa/Cairo')
            start = datetime.combine(leave.request_date_from, time.min).replace(tzinfo=tz)
            end = datetime.combine(leave.request_date_to, time.max).replace(tzinfo=tz)
            data = leave.employee_id._get_work_days_data_batch(
                start, end, calendar=resource_calendar or leave.resource_calendar_id,
                domain=[('resource_id', '=', False), ('time_type', '=', 'leave')],
            )[leave.employee_id.id]
            whole, hours = data['days'], data['hours']
            days = whole - (0.5 if leave.request_date_from_period == 'pm' else 0.0)                 - (0.5 if leave.request_date_to_period == 'am' else 0.0)
            days = max(days, 0.0)
            result[leave.id] = (days, hours * days / whole if whole else 0.0)
        return result

    # Annual leave approved before the balance rule existed could exceed what the law had yet made
    # due; the owner forgives such a leave case by case rather than turning it into unpaid days. Set
    # by a data script, never by hand.
    retail_outside_balance = fields.Boolean(
        string="Not counted against the balance", readonly=True, copy=False,
        groups='hr.group_hr_user')

    def _retail_medical(self):
        self.ensure_one()
        medical = [self.env.ref(xmlid, raise_if_not_found=False) for xmlid in MEDICAL_LEAVE_TYPES]
        return self.holiday_status_id in [leave_type for leave_type in medical if leave_type]

    def _retail_goes_to_hr(self):
        """True when HR in general decides this leave: the person's requests go to HR, or it is
        sick or maternity leave."""
        self.ensure_one()
        return bool(self.employee_id) and (self.employee_id._retail_leave_goes_to_hr()
                                           or self._retail_medical())

    def _retail_hr_decides(self):
        """True when the current user decides this leave as HR: the user is an HR officer and it
        is not the user's own leave. Any leave, not only those that go to HR:
        HR approves the branches' requests too."""
        self.ensure_one()
        return bool(self.employee_id
                    and self.env.user.has_group('hr.group_hr_user')
                    and self.employee_id not in self.env.user.employee_ids)

    def _get_next_states_by_state(self):
        """The HR officer gets exactly the moves hr_holidays gives the person's leave manager."""
        result = super()._get_next_states_by_state()
        if self.employee_id in self.env.user.employee_ids:
            # hr_holidays lets a Time Off officer decide their own leave, and every HR account here
            # is one. Cancelling it stays theirs.
            for moves in result.values():
                moves -= {'validate', 'validate1', 'refuse'}
            return result
        if self.env.user.has_group('hr_holidays.group_hr_holidays_user'):
            return result
        if self._retail_medical() and not self._retail_hr_decides():
            # The person's leave manager does not decide it.
            for state in ('confirm', 'validate1', 'refuse'):
                result[state] -= {'validate', 'validate1', 'refuse'}
            result['validate'].discard('refuse')
            return result
        if not self._retail_hr_decides():
            return result
        validation_type = self.validation_type
        if validation_type != 'hr':
            result['confirm'].add('refuse')
            result['validate'].add('refuse')
        if validation_type == 'both':
            result['confirm'].add('validate1')
            result['validate1'].add('refuse')
        elif validation_type == 'manager':
            result['confirm'].add('validate')
            result['refuse'].add('validate')
        return result

    def _retail_check_decider(self):
        """Refuse a decision the current user may not take, however it is reached.

        _get_next_states_by_state only feeds the buttons and core's _check_approval_update, and
        action_approve(check_state=False) with leave_fast_create in the context skips both -- a
        public method and a context anybody can send over RPC."""
        if self.env.su:
            return
        trusted = self.env.user._is_system() \
            or self.env.user.has_group('hr_holidays.group_hr_holidays_user')
        for leave in self:
            if leave.employee_id in self.env.user.employee_ids:
                raise UserError(_("Your own leave is decided by somebody else."))
            if leave._retail_medical() and not (trusted or leave._retail_hr_decides()):
                raise UserError(_("%(leave)s for %(employee)s is decided by HR.",
                                  leave=leave.holiday_status_id.name,
                                  employee=leave.employee_id.name))

    def action_approve(self, check_state=True):
        self._retail_check_decider()
        return super().action_approve(check_state=check_state)

    def _action_validate(self, check_state=True):
        self._retail_check_decider()
        return super()._action_validate(check_state=check_state)

    def action_refuse(self):
        self._retail_check_decider()
        return super().action_refuse()

    def write(self, vals):
        if vals.get('state') in ('validate', 'validate1', 'refuse'):
            self._retail_check_decider()
        return super().write(vals)

    def _get_responsible_for_approval(self):
        responsible = super()._get_responsible_for_approval()
        if self.state == 'confirm' and self._retail_goes_to_hr():
            return self.env['retail.task.board']._retail_hr_officers() \
                - self.employee_id.user_id
        return responsible

    @api.model_create_multi
    def create(self, vals_list):
        leaves = super().create(vals_list)
        # Created already approved: core refuses that state only in _check_date_state, which
        # leave_skip_state_check -- a context anybody can send over RPC -- skips. So the same checks
        # as approving it afterwards: a sick or maternity leave stays HR's, and the document stays
        # required. sudo is the system's own (the demo seed).
        approved = leaves.filtered(lambda l: l.state in ('validate', 'validate1'))
        if approved and not self.env.su:
            approved._retail_check_decider()
            approved._retail_check_documents()
        Board = self.env['retail.task.board']
        # HR's decision on an attendance day makes its request and approves it at once: nobody
        # is asked anything.
        asking = self.browse() if self.env.context.get('retail_day_decision') else leaves
        for leave in asking.filtered(
                lambda l: l.state == 'confirm' and l._retail_goes_to_hr()):
            body = _("%(employee)s asks HR for leave: %(leave)s, %(start)s to %(end)s.",
                     employee=leave.employee_id.name, leave=leave.holiday_status_id.name,
                     start=leave.request_date_from, end=leave.request_date_to)
            Board._retail_tell_hr(_("Retail Chain · a request for HR"), body, 'leave_hr')
        return leaves
