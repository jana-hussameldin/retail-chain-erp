"""Every day in «أيام الحضور», in order.

A day is made when something names it: a scan, an attendance, a working day on the roster or the
fixed shift, an errand. A rest day nobody scanned on, a leave day nobody rostered, a day nobody
planned and nobody came -- none of them had a row, and the list jumped from the 17th to the 19th.

Those days get a row too, but an archived one: it is there to keep the list whole, and nothing
else ever reads it. Every count, total, deduction, close and report searches the active days
only, as it always did; the days list asks for both. The moment anything names the day -- a scan,
a roster, a leave -- the build judges it as it always would, and the row becomes an ordinary one.
"""
import logging
from datetime import date, timedelta

from odoo import _, api, fields, models
from odoo.exceptions import UserError

from .retail_attendance_day import ABSENCE_DEDUCTION_DAYS

_logger = logging.getLogger(__name__)

# What a day nobody judged was: the roster's or the calendar's rest, approved leave, or nothing.
GAP_STATES = ('rest', 'leave', 'none')

# Somebody who stops scanning is absent until HR decides what they are doing -- moved to another
# branch, on an errand, seconded. Only a run of days with no shift, no scan and no leave: every
# branch gives one day off a week, so a lone day the branch never put on the roster is that day off,
# and two in a row are not. From the month open when the rule was given; closed months never move.
STOPPED_SCANNING_DAYS = 2
# One day's pay a day, counted with the plain absence days and not as one without permission until
# HR decides. Answered "without permission", the day costs what every such absence does.
STOPPED_SCANNING_DEDUCTION = 1.0
STOPPED_SCANNING_FROM = date(2026, 11, 21)


class RetailAttendanceDayGaps(models.Model):
    _inherit = 'retail.attendance.day'

    active = fields.Boolean(
        default=True, readonly=True, string="Judged",
        help="Unticked on a day shown only to keep the days in order: nothing was recorded on "
             "it, nothing is deducted for it and nothing else counts it.")
    stopped_scanning = fields.Boolean(
        string="Stopped Scanning", readonly=True, index=True, copy=False,
        help="Absent because this day falls in a run of two or more days with no shift, no "
             "scan and no leave. It stays an absence until a scan, a roster, a leave, an errand "
             "or HR's decision names the day.")

    # ------------------------------------------------------------------ the row it stands for

    @api.model_create_multi
    def create(self, vals_list):
        # A real day takes the place of the row that only kept the order: one day a date.
        keys = {(values.get('employee_id'), fields.Date.to_date(values.get('date')))
                for values in vals_list if values.get('active', True)
                and values.get('employee_id') and values.get('date')}
        if keys:
            placeholders = self.sudo().with_context(active_test=False).search([
                '|', ('active', '=', False),
                '&', ('stopped_scanning', '=', True), ('hr_decision', '=', False),
                ('employee_id', 'in', list({employee for employee, _day in keys})),
                ('date', 'in', list({day for _employee, day in keys})),
            ]).filtered(lambda day: (day.employee_id.id, day.date) in keys)
            placeholders.unlink()
        return super().create(vals_list)

    def write(self, values):
        # Anything but the gap fill judging the day again (the build, once a scan or a roster
        # named it) judges it by its own source: the stopped-scanning mark goes.
        if ('state' in values or 'shift_source' in values) and 'stopped_scanning' not in values \
                and not self.env.context.get('retail_gap_fill'):
            values = dict(values, stopped_scanning=False)
        return super().write(values)

    # ------------------------------------------------------------------ never by hand

    def action_archive(self):
        raise UserError(_("Attendance days are not archived by hand: the rules make them."))

    def action_unarchive(self):
        raise UserError(_("Attendance days are not archived by hand: the rules make them."))

    def _retail_check_judged(self):
        """A day shown only to keep the order has nothing on it to confirm or decide."""
        if self.filtered(lambda day: not day.active):
            raise UserError(_(
                "Nothing was recorded on this day: it is shown only to keep the days in order. "
                "Recalculate it once a scan, a roster or a leave names it."))

    def action_confirm_by_hand(self):
        self._retail_check_judged()
        return super().action_confirm_by_hand()

    def action_confirm_full_day(self):
        self._retail_check_judged()
        return super().action_confirm_full_day()

    # HR decides such a day like any other. The decision makes it an ordinary day: it counts from
    # then on, and the build keeps it.
    def _retail_set_hr_decision(self, choice, reason, days=0.0):
        if not self.active:
            self._retail_check_hr_decision()
            self.sudo().write({'active': True})
        return super()._retail_set_hr_decision(choice, reason, days)

    # ------------------------------------------------------------------ the build

    def _cron_build_days(self, employee_ids=None, date_from=None, date_to=None):
        summary = super()._cron_build_days(employee_ids=employee_ids, date_from=date_from,
                                           date_to=date_to)
        Employee = self.env['hr.employee'].sudo()
        # The people the run was for, or everybody still employed when it was for all.
        employees = Employee.with_context(active_test=False).browse(list(employee_ids)) \
            if employee_ids is not None else Employee.search([])
        try:
            with self.env.cr.savepoint():
                summary['gaps'] = self._retail_fill_gaps(
                    employees.exists(), fields.Date.to_date(date_from) if date_from else None,
                    fields.Date.to_date(date_to) if date_to else None)
        except Exception:                                               # noqa: BLE001
            # The days themselves are judged; the rows that only keep the order wait for the
            # next run rather than undoing them.
            self.env.invalidate_all()
            _logger.exception("retail attendance days: the days in between were not filled")
        return summary

    @api.model
    def _retail_gap_floor(self):
        """The first day the system judged: nothing before it is filled in."""
        self.env.cr.execute("SELECT min(date) FROM retail_attendance_day WHERE active")
        return self.env.cr.fetchone()[0]

    @api.model
    def _retail_gap_state(self, employee, day, policy, rosters):
        """What a day with no row was, or None when it is the build's to judge."""
        shift, reason = employee._retail_expected_shift(
            day, policy, roster=rosters.get(day, self.env['retail.shift.roster']))
        if reason == 'rest':
            return 'rest', reason
        if reason in ('roster', 'fixed') and shift:
            # A working day: judged by the build (an absence, or a shift not over yet).
            return None, reason
        if self._retail_on_leave(employee, day):
            return 'leave', reason
        return 'none', reason

    @api.model
    def _retail_stopped_scanning(self, employee, states, today, dark):
        """The days of `states` ({day: gap state or None}) in a run of STOPPED_SCANNING_DAYS or
        more consecutive days with no shift, no scan and no leave, before today.

        Not for whoever HR marked as having no fingerprint, paid in full, nor
        the senior management. `dark` is {employee id: the day their terminals were last heard}
        for whoever is enrolled only on terminals that are silent now: from that day on a terminal
        down is no absence, and the silent-terminal task says so instead. The days before it stay:
        the terminal was delivering, and a close pressed during an outage erased the whole month's
        absences. Somebody on no terminal at all is absent too: until HR enrols them or marks them
        as having no fingerprint."""
        employee = employee.sudo()
        if employee.no_fingerprint_expected or employee.retail_is_executive:
            return set()
        until = min(today, dark.get(employee.id, today))

        def counts(day):
            return states[day] == 'none' and STOPPED_SCANNING_FROM <= day < until

        absent, run = set(), []
        for day in sorted(states):
            if counts(day) and (not run or run[-1] + timedelta(days=1) == day):
                run.append(day)
                continue
            if len(run) >= STOPPED_SCANNING_DAYS:
                absent.update(run)
            run = [day] if counts(day) else []
        if len(run) >= STOPPED_SCANNING_DAYS:
            absent.update(run)
        return absent

    @api.model
    def _retail_fill_gaps(self, employees, date_from=None, date_to=None):
        """Give every day of the employment up to today a row, from the first day judged."""
        floor = self._retail_gap_floor()
        if not floor or not employees:
            return 0
        today = self.env['res.company']._retail_today()
        last_day = min(date_to, today) if date_to else today
        first_day = max(date_from, floor) if date_from else floor
        if first_day > last_day:
            return 0
        # A run of days nobody named reaches past the window asked for: a run's length either
        # side of it is read too, so a rebuild of one day still sees the run the day is part of.
        margin = timedelta(days=STOPPED_SCANNING_DAYS - 1)
        Day = self.sudo().with_context(active_test=False, retail_gap_fill=True)
        rows = Day.search([('employee_id', 'in', employees.ids)]
                          + [('date', '>=', first_day - margin), ('date', '<=', last_day + margin)])
        by_employee = {}
        for row in rows:
            by_employee.setdefault(row.employee_id.id, {})[row.date] = row
        # Read once for all of them, before any row is written.
        unexcused = {row.id for row in rows
                     if row.stopped_scanning and row._retail_absence_unexcused()}
        Close = self.env['retail.attendance.month.close']
        Device = self.env['retail.biometric.device'].sudo()
        silent = set(Device.search(Device._silent_domain()).ids)
        enrolments = self.env['retail.device.enrolment'].sudo().search([
            ('employee_id', 'in', employees.ids), ('device_id.active', '=', True)])
        enrolled = {}
        for enrolment in enrolments:
            enrolled.setdefault(enrolment.employee_id.id, set()).add(enrolment.device_id.id)
        # Dark: every terminal that matters for them (their own branch's, when they are enrolled
        # there too) is silent. What was delivered before the silence still counts.
        Daily = self.env['ar.daily.attendance']
        timezone = Daily._local_timezone()
        heard = {device.id: Daily._local(device.last_seen, timezone).date()
                 for device in enrolments.device_id if device.last_seen}
        dark = {employee_id: max(heard.get(terminal, date.min) for terminal in terminals)
                for employee_id, (terminals, _every) in
                self.env['hr.employee']._retail_terminals_that_matter(
                    employees, today, enrolled).items()
                if terminals and not terminals & (heard.keys() - silent)}
        away = self._retail_days_away(employees.ids)
        back = self._retail_days_before_return_recorded(employees.ids)
        made = 0
        for employee in employees:
            start, end = self._retail_employment_window(employee)
            first = max(day for day in (first_day, start) if day)
            last = min(day for day in (last_day, end) if day)
            have = by_employee.get(employee.id, {})
            # Archived days left outside the employment go: a departure recorded afterwards.
            outside = Day.browse([row.id for day, row in have.items()
                                  if not row.active and first_day <= day <= last_day
                                  and (day < first or day > last)])
            outside.unlink()
            if first > last:
                continue

            def open_to_fill(day, have=have, employee=employee):
                # The days away of an approved return are left as they are: no row, no run.
                if self._retail_is_away(away, employee, day):
                    return False
                row = have.get(day)
                return not row or not row.active or (row.stopped_scanning and not row.hr_decision)

            low = max(day for day in (first - margin, start) if day)
            high = min(day for day in (last + margin, end, today) if day)
            window = [low + timedelta(days=n) for n in range((high - low).days + 1)]
            missing = [day for day in window if first <= day <= last and open_to_fill(day)]
            if not missing:
                continue
            rosters = employee._retail_rosters(
                employee, low - timedelta(days=1), high + timedelta(days=1))[employee.id]
            policies = {}
            states = {}
            for day in window:
                states[day] = self._retail_gap_state(
                    employee, day, employee._retail_policy_on(day, policies), rosters) \
                    if open_to_fill(day) else (None, None)
            absent = self._retail_stopped_scanning(
                employee, {day: state for day, (state, _reason) in states.items()
                           if not self._retail_is_away(back, employee, day)}, today,
                dark)
            # A closed month keeps the absences it was closed with, and gains none.
            locked = Close._retail_locked_days(
                employee, [day for day in missing if day in absent
                           or (have.get(day) and have[day].active)])
            creates = []
            for day in missing:
                if day in locked:
                    continue
                state, reason = states[day]
                row = have.get(day)
                if state is None:
                    if row:
                        row.unlink()
                    continue
                if day in absent:
                    values = {'state': 'absent', 'shift_source': reason, 'active': True,
                              'deduction_days': ABSENCE_DEDUCTION_DAYS if row and row.id in unexcused
                              else STOPPED_SCANNING_DEDUCTION, 'stopped_scanning': True}
                else:
                    values = {'state': state, 'shift_source': reason, 'active': False,
                              'deduction_days': 0.0, 'stopped_scanning': False}
                if row:
                    if any(row[name] != value for name, value in values.items()):
                        row.write(values)
                    continue
                creates.append(dict(values, employee_id=employee.id, date=day))
            if creates:
                Day.create(creates)
                made += len(creates)
        return made
