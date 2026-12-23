"""What a judged day turns into once the shift is known: the permission balance, the
lateness ladder, absence and the forgotten scan -- and the history each step counts back over.
Split from retail_attendance_day.py, which builds the day and reads its evidence."""
from datetime import date, datetime, timedelta
from zoneinfo import ZoneInfo

from odoo import api, fields, models

from .day_memo import day_memo
from .retail_attendance_day import (
    ABSENCE_DEDUCTION_DAYS, HALF_DAY, QUARTER_DAY, SEVERE_VIOLATION_MINUTES)


# How long after hiring a day with no scan may still be the wait for a first enrolment.
NEW_HIRE_ENROLMENT_DAYS = 60

# The first day of the financial month in which the monthly balance became two: one for lateness and
# one for the permissions asked for.
SPLIT_BALANCE_FROM = date(2026, 12, 21)


class RetailAttendanceDayEscalation(models.Model):
    _inherit = 'retail.attendance.day'

    def _apply_permission_or_violation(self, employee, policy, day, values,
                                       late_over, early_over):
        kinds = []
        if late_over:
            kinds.append('late')
        if early_over:
            kinds.append('early')
        excess_minutes = values['excess_minutes']

        balance = policy.permission_balance_minutes if policy else 0
        used = self._permission_minutes_used_in_month(employee, day)
        left = balance - used
        both = len(kinds) == 2
        two_in_a_day = both and policy and not policy.permission_two_in_one_day
        by_minute = bool(policy) and policy._retail_charges_actual_minutes(day)
        if by_minute:
            needed = excess_minutes
        else:
            charge = policy.permission_charge_minutes if policy else 0
            needed = charge * 2 if (both and policy and policy.permission_two_in_one_day) \
                else charge
        kind = 'both' if both else kinds[0]

        # No policy, or a policy that charges nothing, must not read as "covered for free": with a
        # zero charge the balance test below would pass for every lateness there is.
        if needed > 0 and not two_in_a_day and left >= needed:
            values.update(
                state='permission', permission_used=True, permission_kind=kind,
                permission_minutes_charged=needed,
                permission_requested=self._permission_was_requested(employee, day, kinds),
                permission_balance_left=left - needed)
            return values

        # By the minute, a balance that has some left gives all of it and only the rest is a
        # violation. The fixed charge never did this: an hour it could not give was a violation
        # whole.
        if by_minute and needed > 0 and not two_in_a_day and left > 0:
            uncovered = needed - left
            values.update(
                permission_used=True, permission_kind=kind, permission_minutes_charged=left,
                permission_requested=self._permission_was_requested(employee, day, kinds),
                permission_balance_left=0, permission_uncovered_minutes=uncovered,
                permission_refusal='no_balance')
            return self._apply_violation(employee, policy, day, values, uncovered)

        # The REASON, not the sentence. Storing the words here is what froze the language for
        # 1657 rows; storing which of the reasons applied lets it be said in any of them.
        values['permission_refusal'] = 'two_in_a_day' if two_in_a_day else 'no_balance'
        values['permission_balance_left'] = max(0, left)
        return self._apply_violation(employee, policy, day, values, excess_minutes)

    def _permission_was_requested(self, employee, day, kinds):
        """Whether an approved request covers what happened on the day. A permission for arriving
        late does not excuse leaving early. 'both' covers either, and a day with both kinds needs
        a permission that says so -- otherwise one request would quietly cover two separate
        departures from the shift."""
        granted = self.env['retail.attendance.permission']._approved_for(
            employee.ids, day, day).get((employee.id, day))
        return bool(granted) and (granted == 'both' or (len(kinds) == 1 and granted == kinds[0]))

    def _apply_violation(self, employee, policy, day, values, excess_minutes):
        sequence = self._violations_before(employee, policy, day) + 1
        values['violation_sequence'] = sequence

        if sequence == 1:
            values.update(state='warning', deduction_days=0.0)
            return values

        if policy and policy.deduction_mode == 'per_minute':
            # The alternative HR is still considering: charge the actual minutes lost as a fraction
            # of the working day rather than stepping to a quarter or a half.
            expected = values.get('expected_hours') or 0.0
            share = (excess_minutes / 60.0 / expected) if expected else 0.0
            values.update(state='deduction', deduction_days=round(min(share, 1.0), 4),
                          deduction_step='actual')
            return values

        # From the regulation's date there is no half day: a quarter, however long (rc_rules).
        severe = (excess_minutes >= SEVERE_VIOLATION_MINUTES
                  and not (policy and policy._retail_quarter_day_only(day)))
        values.update(
            state='deduction',
            deduction_days=HALF_DAY if severe else QUARTER_DAY,
            deduction_step='half' if severe else 'quarter')
        return values

    def _apply_full_day_mission(self, attendances):
        """A full-day errand: no scan is expected, and the day is a full paid working day
        regardless of whether one arrived anyway."""
        values = {
            'policy_id': False, 'shift_type_id': False, 'shift_source': False,
            'punch_count': len(attendances) * 2,
            'permission_used': False, 'permission_kind': False,
            'permission_minutes_charged': 0, 'permission_requested': False,
            'permission_uncovered_minutes': 0,
            'late_minutes': 0, 'early_leave_minutes': 0, 'excess_minutes': 0,
            'late_arrival': False, 'motammem_minutes': 0, 'late_forgiven': False,
            'missing_punch': False, 'violation_sequence': 0, 'deduction_days': 0.0,
            'expected_start': False, 'expected_end': False, 'expected_hours': 0.0,
            'permission_refusal': False, 'deduction_step': False,
            'grace_minutes_applied': 0, 'permission_balance_applied': 0,
            'permissions_allowed': 0, 'permission_limit_applied': 0,
            'state': 'mission',
        }
        if attendances:
            attendances._retail_restore_worked_hours()
            values['actual_check_in'] = min(attendances.mapped('check_in'))
            values['actual_check_out'] = max(attendances.mapped('check_out'))
            values['worked_hours'] = sum(attendances.mapped('worked_hours'))
        else:
            values['actual_check_in'] = values['actual_check_out'] = False
            values['worked_hours'] = 0.0
        return values

    def _apply_absence(self, employee, day, values):
        """A day HR actually rostered somebody onto, with no scan of any kind against it.

        Labour regulation item 6, at the owner's explicit request -- deferred until
        real rosters existed to check against, which is exactly the guard _evaluate_day applies
        before ever reaching here: a real roster row, not a branch's fixed shift nobody confirmed
        for this person, and a terminal number registered so a scan of theirs could have arrived
        at all. Priced at ABSENCE_DEDUCTION_DAYS, not the half-day ceiling a
        forgotten punch escalates to -- the two are different failures.
        """
        values.update(state='absent',
                      deduction_days=self._retail_absence_deduction(employee, day))
        return values

    @api.model
    def _retail_absence_deduction(self, employee, day):
        """Days of pay an absence costs: the rule's price on that day, unless the absence was
        classified and approved as excused with no leave balance to cover it -- then only the day
        not worked. ar_leave answers that; without it every absence is
        unexcused."""
        return ABSENCE_DEDUCTION_DAYS

    @api.model
    def _retail_public_holiday(self, employee, day, tz):
        """Whether an official holiday -- a time off on the working calendar for everybody, not
        for one person -- covers any of this local day."""
        employee = employee.sudo()
        start = datetime.combine(day, datetime.min.time()).replace(tzinfo=tz)
        end = start + timedelta(days=1)
        calendar = employee.resource_calendar_id or employee.company_id.resource_calendar_id
        memo = day_memo(self.env)
        key = ('holiday', calendar.id, employee.company_id.id, day, str(tz))
        if memo is not None and key in memo:
            return memo[key]
        found = bool(self.env['resource.calendar.leaves'].sudo().search_count([
            ('resource_id', '=', False),
            ('calendar_id', 'in', [calendar.id, False]),
            ('company_id', 'in', [employee.company_id.id, False]),
            ('date_from', '<', end.astimezone(ZoneInfo('UTC')).replace(tzinfo=None)),
            ('date_to', '>', start.astimezone(ZoneInfo('UTC')).replace(tzinfo=None)),
        ], limit=1))
        if memo is not None:
            memo[key] = found
        return found

    @api.model
    def _retail_on_leave(self, employee, day):
        """Whether an approved leave covers this day. ar_leave answers it; without Time Off
        installed nobody can be on leave."""
        return False

    def _retail_has_any_punch(self, employee, day, settings, policy=None, rosters=None,
                                  unpaired_only=False):
        """Whether the terminal recorded anything at all for this shift day.

        Distinguishes absence from a forgotten punch, which are different failures priced
        differently: nobody scanning at all against a day HR rostered them onto, against somebody
        who did scan but whose pair never completed. Widened well past the shift's own hours
        because the question is "did anything arrive", not "did it arrive on time" -- a scan an
        evening shift's margins would still accept as its own is exactly a scan that must not be
        missed here and read as nobody having come in.
        """
        Punch = self.env['retail.attendance.punch'].sudo()
        window_start = datetime.combine(day - timedelta(days=1), datetime.min.time())
        window_end = datetime.combine(day + timedelta(days=2), datetime.min.time())
        window_start = window_start.replace(tzinfo=settings['tz']).astimezone(ZoneInfo('UTC'))
        window_end = window_end.replace(tzinfo=settings['tz']).astimezone(ZoneInfo('UTC'))
        domain = [
            ('employee_id', '=', employee.id),
            ('punch_time', '>=', window_start.replace(tzinfo=None)),
            ('punch_time', '<=', window_end.replace(tzinfo=None)),
        ]
        if unpaired_only:
            domain.append(('attendance_id', '=', False))
        candidates = Punch.search(domain)
        for punch in candidates:
            local = punch.punch_time.replace(tzinfo=ZoneInfo('UTC')).astimezone(settings['tz'])
            shift_day, _shift, _reason = employee._retail_shift_day_for(
                local, policy, rosters)
            if shift_day == day:
                return True
        return False

    def _retail_not_yet_on_a_terminal(self, employee, end_local):
        """Whether no terminal knew this person yet when the shift ended: no enrolment made by
        then, and not one scan of theirs on or before that day.

        A day with no scan is no absence for somebody who could not have scanned: an employee hired on 23 September and enrolled on
        22 October had every day of the month in between turned into an absence the moment the
        enrolment was made, because only "enrolled at all" was asked. A scan of theirs on an
        earlier day (the bulk enrolment matched old scans back) says the terminal knew them.
        """
        end_utc = end_local.astimezone(ZoneInfo('UTC')).replace(tzinfo=None)
        employee = employee.sudo()
        enrolments = employee.with_context(active_test=False).enrolment_ids
        if not enrolments:
            return True
        # Asked of the newly hired only, their first two months: the wait for a first enrolment.
        # Everybody else was on a terminal long before the system recorded when.
        hired = employee.hire_date or employee.version_id.contract_date_start
        if not hired or (end_local.date() - hired).days > NEW_HIRE_ENROLMENT_DAYS:
            return False
        if min(enrolments.mapped('create_date')) <= end_utc:
            return False
        return not self.env['retail.attendance.punch'].sudo().with_context(
            active_test=False).search_count([('employee_id', '=', employee.id),
                                             ('punch_time', '<=', end_utc)], limit=1)

    def _retail_return_not_recorded_yet(self, employee, day):
        """Whether `day` lies between this person's return and the day HR recorded it."""
        memo = day_memo(self.env)
        key = ('return_recorded', employee.id)
        if memo is not None and key in memo:
            back = memo[key]
        else:
            back = self._retail_days_before_return_recorded(employee.ids)
            if memo is not None:
                memo[key] = back
        return self._retail_is_away(back, employee, day)

    def _retail_no_shift_lone_scan(self, employee, day, settings, policy, rosters=None):
        """What the scans left without a partner say about a branch day nobody rostered:
        'forgotten' (one scan, past any pairing, from a terminal that has delivered since),
        'wait' (it may still be paired, or the terminal has not delivered), 'several' (more than
        one scan left over -- for HR, not a forgotten punch), or False (none).

        A finger read twice within the pairing's duplicate window is one scan, as pairing reads it.
        """
        Punch = self.env['retail.attendance.punch'].sudo()
        tz = settings['tz']
        utc = ZoneInfo('UTC')
        window_start = datetime.combine(day - timedelta(days=1), datetime.min.time()).replace(
            tzinfo=tz).astimezone(utc).replace(tzinfo=None)
        window_end = datetime.combine(day + timedelta(days=2), datetime.min.time()).replace(
            tzinfo=tz).astimezone(utc).replace(tzinfo=None)
        scans = Punch.search([
            ('employee_id', '=', employee.id), ('attendance_id', '=', False),
            ('state', 'in', ('matched', 'review')),
            ('punch_time', '>=', window_start), ('punch_time', '<', window_end),
        ], order='punch_time')
        mine = Punch.browse()
        for scan in scans:
            local = scan.punch_time.replace(tzinfo=utc).astimezone(tz)
            if employee._retail_shift_day_for(local, policy, rosters)[0] == day:
                mine |= scan
        if not mine:
            return False
        if mine.filtered(lambda scan: scan.state == 'matched'):
            return 'wait'     # pairing has not seen it yet
        duplicate = Punch._settings_for_policy(Punch._pairing_settings(), policy)[
            'duplicate_window']
        if mine[-1].punch_time - mine[0].punch_time > duplicate:
            return 'several'
        alone_until = mine[-1].punch_time.replace(tzinfo=utc) + timedelta(
            hours=Punch.SCANS_ALONE_MAX_HOURS + 1)
        if alone_until > datetime.now(utc):
            return 'wait'     # a partner could still arrive and pair with it
        scan_local = mine[0].punch_time.replace(tzinfo=utc).astimezone(tz)
        if not self._retail_terminal_delivered(
                employee, day, scan_local, alone_until.astimezone(tz), tz, scans=mine):
            return 'wait'
        return 'forgotten'

    def _retail_terminal_delivered(self, employee, day, start_local, end_local, tz,
                                       scans=None):
        """Whether the terminals that matter for this person's day (hr.employee's
        _retail_terminals_that_matter) have spoken since the shift ended AND recorded
        somebody's scan during that day: every one of them, or for somebody enrolled on no
        terminal of their own branch, any one. `scans` are their scans of the day when the caller
        has them already; they are read here otherwise.

        Without both, the missing scan proves nothing: Maryoutia's terminal
        lost its connection and its ten rostered people became ten absences at a day and a half
        each, though they had come in and their scans were waiting on the terminal. A terminal
        silent past the shift end may still hold the scan; one that recorded nobody all day was
        off. Either way the day waits for the terminal and is judged once it delivers.
        """
        enrolled = employee.sudo().enrolment_ids.device_id.filtered('active')
        if not enrolled:
            return False
        midnight = datetime.combine(day, datetime.min.time()).replace(tzinfo=tz)
        utc = ZoneInfo('UTC')
        window_start = min(midnight, start_local).astimezone(utc).replace(tzinfo=None)
        window_end = max(midnight + timedelta(days=1), end_local).astimezone(utc).replace(
            tzinfo=None)
        shift_end = end_local.astimezone(utc).replace(tzinfo=None)
        Punch = self.env['retail.attendance.punch'].sudo().with_context(active_test=False)
        matter, every = self.env['hr.employee']._retail_terminals_that_matter(
            employee, day, {employee.id: enrolled.ids})[employee.id]
        if every:
            if scans is None:
                scans = Punch.search([
                    ('employee_id', '=', employee.id), ('device_id', '!=', False),
                    ('punch_time', '>=', window_start), ('punch_time', '<', window_end)])
            matter |= set(scans.device_id.ids)
        memo = day_memo(self.env)

        def delivered(device):
            if not device.last_seen or device.last_seen < shift_end:
                return False
            key = ('terminal_day', device.id, window_start, window_end)
            if memo is not None and key in memo:
                return memo[key]
            recorded = bool(Punch.search_count([
                ('device_id', '=', device.id), ('punch_time', '>=', window_start),
                ('punch_time', '<', window_end)], limit=1))
            if memo is not None:
                memo[key] = recorded
            return recorded

        devices = self.env['retail.biometric.device'].sudo().browse(sorted(matter))
        return (all if every else any)(delivered(device) for device in devices)

    def _apply_missing_punch(self, employee, policy, day, values):
        """A day with scans but no complete pair. Its own escalation, separate from lateness.

        Kept separate on purpose. A forgotten check-out is not the same failure as arriving late,
        the employee may well have worked the full shift, and HR gave it a different penalty.
        Folding it into the lateness count would charge somebody twice for one absence of evidence.
        """
        previous = self.search_count([
            ('employee_id', '=', employee.id),
            ('missing_punch', '=', True),
            # Only a forgotten punch that was judged climbs the ladder, as in _violations_before:
            # a day still with HR (review, waiting for its terminal) has been charged nothing, and
            # counted, it made the next real forgotten punch a quarter day instead of a warning.
            ('state', 'in', ('warning', 'deduction')),
            ('roster_unapproved', '=', False),
            ('date', '>=', self._reset_window_start(policy, day)),
            ('date', '<', day),
        ] + self._retail_ladder_skip_domain())
        # Set here, before the branch, the same way _apply_violation sets its own sequence before
        # checking whether it is 1 -- the warning is occurrence number one, not occurrence zero.
        # Left at the field's default of 0 until this was noticed, so every month's first
        # forgotten punch read as "0" beside the second one's "2", which does not count.
        values['violation_sequence'] = previous + 1
        if not previous:
            values.update(state='warning', deduction_days=0.0)
        else:
            # The second time in the window is a quarter day; the third and every one after it is
            # half a day -- until the regulation's date, from which every one is a quarter
            # (rc_rules).
            severe = previous >= 2 and not (policy and policy._retail_quarter_day_only(day))
            values.update(state='deduction',
                          deduction_days=HALF_DAY if severe else QUARTER_DAY,
                          deduction_step='half' if severe else 'quarter')
        return values

    def _retail_ladder_skip_domain(self):
        """The forgotten punches that do not climb the ladder, as a domain on the earlier days.
        ar_payroll leaves out the ones whose deduction HR waived."""
        return []

    # ------------------------------------------------------------------ history

    def _reset_window_start(self, policy, day):
        mode = policy.warning_reset if policy else 'monthly'
        if mode == 'yearly':
            return day.replace(month=1, day=1)
        if mode == 'never':
            return fields.Date.to_date('1900-01-01')
        # The financial month (21st to 20th), not the calendar month -- the same window payroll,
        # the monthly close and both dashboards read, so a lateness or forgotten-punch escalation
        # never resets on a date the pay period it is charged against has not reached yet.
        return self.env.company._retail_financial_month(day)[0]

    def _permission_minutes_used_in_month(self, employee, day, include_day=False):
        """Minutes of the monthly permission balance spent before `day` in its financial month,
        or up to and including it with `include_day` -- what the employee card shows for today.

        A day judged on a roster the branch never confirmed spends nothing: nothing is deducted
        against that plan, and its lateness must not use up the balance a confirmed day needs.
        """
        window_start, _window_end = self.env.company._retail_financial_month(day)
        earlier = self.search([
            ('employee_id', '=', employee.id),
            ('permission_used', '=', True),
            ('roster_unapproved', '=', False),
            ('date', '>=', window_start),
            ('date', '<=' if include_day else '<', day),
        ])
        return sum(earlier.mapped('permission_minutes_charged'))

    @api.model
    def _retail_split_balance(self, total, late, requested):
        """(minutes used of the lateness balance, minutes used of the permission balance), each
        half of the month's `total`. `late` was charged with no permission asked for, `requested` under
        one. What one half cannot hold is taken from the other before anything is deducted, so
        what a day costs still depends on the total alone."""
        half = total // 2
        used = min(late, half) + max(0, requested - half)
        other = min(requested, half) + max(0, late - half)
        return min(used, half), min(other, half)

    def _retail_split_used(self, total):
        """`_retail_split_balance` of what these days of one employee's month charged."""
        requested = sum(self.filtered('permission_requested').mapped('permission_minutes_charged'))
        return self._retail_split_balance(
            total, sum(self.mapped('permission_minutes_charged')) - requested, requested)

    def _violations_before(self, employee, policy, day):
        return self.search_count([
            ('employee_id', '=', employee.id),
            ('state', 'in', ('warning', 'deduction')),
            ('missing_punch', '=', False),
            # Nor does it climb the ladder: a warning on an unconfirmed day would turn the first
            # real lateness into a deduction.
            ('roster_unapproved', '=', False),
            # A deduction HR decided by hand is HR's, not a lateness: it moves no step of this
            # ladder.
            ('hr_decision', '=', False),
            # A short day with no shift no longer reaches it: it is «المتمم».
            ('date', '>=', self._reset_window_start(policy, day)),
            ('date', '<', day),
        ])
