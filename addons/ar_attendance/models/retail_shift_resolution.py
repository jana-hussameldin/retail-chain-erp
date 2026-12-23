from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

from odoo import api, models

# How far outside its own hours a scan may fall and still belong to a shift. Company defaults; a
# branch overrides either of them on its own policy record.
DEFAULT_EARLY_ARRIVAL_MARGIN_HOURS = 3
DEFAULT_LATE_LEAVE_MARGIN_HOURS = 5


class HrEmployeeShift(models.Model):
    """Answering 'which shift was this person expected on' -- the question everything else needs.

    Lateness needs it to know what late means. Pairing needs it to know when a working day ends,
    which is not midnight for three of the four branch shift families. Both used to guess, one from
    a fixed 18:00 cutoff and the other from the calendar date, and both guesses broke on the same
    real shifts.

    THE SHIFT DAY
    -------------
    A shift that runs 16:00 to 01:00 spans two calendar dates and one working day. Everything here
    is expressed in terms of that working day -- the date the shift *started* -- so a scan at 01:12
    on the 25th belongs to the 24th, and asking "did this person work on the 24th" gets a whole
    answer rather than two halves.

    Resolution order, and it stops at the first hit:

      1. an explicit roster row for that day (including a rest day, which is an answer)
      2. the branch's fixed shift, if its policy says fixed and the day is not the weekly rest day
      3. nothing -- and nothing is reported as nothing, never filled in with a default

    Case 3 is why this returns a reason alongside the shift. A branch employee whose day HR has not
    rostered must not be measured against an invented shift; the scan goes to review and somebody
    is told which day is missing.
    """
    _inherit = 'hr.employee'

    def _retail_policy(self):
        """The branch policy that governs this employee, or an empty recordset."""
        self.ensure_one()
        return self.env['retail.branch.policy']._for_department(self.department_id)

    def _retail_policy_on(self, day, memo=None):
        """The branch policy that governed this employee on `day`: the policy of the branch they
        were in that day (ar_hr's _retail_department_on), not the one they are in today.

        A transfer keeps the past in the branch it happened in. The day
        engine judges every open day again each night, and asked for today's policy, a cashier
        on the branch's 17:00 roster moved to Administration on the 15th had every earlier day of
        the month judged against 09:00 -- eight hours late a day, and the branch's rest days
        counted as absences -- while the reverse move sent Administration's fixed days to review.

        With no transfer on file this is _retail_policy exactly. `memo`, when given, is a
        {department id: policy} dict kept by a caller resolving many days of one person, so a
        month asks for each branch's policy once.
        """
        self.ensure_one()
        department = self._retail_department_on(day) if day else self.department_id
        Policy = self.env['retail.branch.policy']
        if memo is None:
            return Policy._for_department(department)
        if department.id not in memo:
            memo[department.id] = Policy._for_department(department)
        return memo[department.id]

    def _retail_shift_timezone(self):
        return self._punch_activity_timezone()

    @api.model
    def _retail_roster_by_employee(self, employees, shift_day):
        """{employee id: roster row} for one day, in one query.

        The per-employee search below is right for one person and wrong for a screen that asks
        about all of them: the dashboard was running it 136 times per load. Pass the result into
        _retail_expected_shift as `roster` and it does no query of its own.
        """
        return {line.employee_id.id: line for line in self.env['retail.shift.roster'].sudo()
                .search([('employee_id', 'in', employees.ids), ('date', '=', shift_day)])}

    def _retail_expected_shift(self, shift_day, policy=None, roster=None, in_force=None):
        """The shift expected on `shift_day`.

        Returns (shift_type, reason) where reason is one of:
          'roster' -- HR said so explicitly
          'fixed' -- the branch works one shift and this is a working day
          'rest' -- explicitly not expected in
          'unset' -- nobody has said; shift_type is empty and callers must not assume one
          'nopolicy'-- the department has no attendance policy at all

        `policy` and `roster` may each be passed in already looked up -- a recordset, empty or
        not -- which is what lets a caller resolve a whole branch without a query per person.
        `in_force` is an optional dict used as a memo for the effective-date lookup, so a branch
        on a fixed shift resolves that shift once rather than once per employee. Without a
        `policy`, the day is asked of the branch the person was in on it (_retail_policy_on).
        """
        self.ensure_one()
        policy = policy if policy is not None else self._retail_policy_on(shift_day)
        Shift = self.env['retail.shift.type']

        # A fixed shift is the department's whole answer: Administration works 9 to 5 with Friday
        # off, and a roster row entered for one of its people -- the week grid offered it like a
        # branch -- used to win over that and judge the day on a night shift.
        if policy and policy.shift_policy == 'fixed':
            return self._retail_fixed_shift(policy, shift_day, in_force)

        if roster is not None:
            line = roster
        else:
            line = self.env['retail.shift.roster'].search(
                [('employee_id', '=', self.id), ('date', '=', shift_day)], limit=1)
        if line:
            if line.is_rest:
                return Shift.browse(), 'rest'
            return line.shift_type_id, 'roster'

        if not policy:
            return Shift.browse(), 'nopolicy'
        return Shift.browse(), 'unset'

    # ------------------------------------------------------------------ allowed shifts (change 2)
    # HR sets the shifts a person may work once (on the employee, or on the branch for everyone in
    # it); the scan then picks among them, and working another allowed shift is never late. The
    # planned shift (roster row or fixed shift) stays the default and wins a tie: the allowed shifts
    # only widen what a scan may match. A scan no shift reaches is not matched at all, and goes to
    # review as it did before.

    MATCHABLE_REASONS = ('roster', 'fixed', 'unset')

    def _retail_allowed_shifts(self, policy):
        """The shifts this person may work besides the planned one: their own list, else the
        branch's."""
        self.ensure_one()
        allowed = self.sudo().retail_allowed_shift_type_ids
        if not allowed and policy:
            allowed = policy.sudo().allowed_shift_type_ids
        return allowed

    def _retail_shift_version(self, shift, day, in_force=None):
        """The version of `shift` in force on `day` (a Ramadan revision of the same code)."""
        if not shift or not shift.code:
            return shift
        key = (shift.code, day)
        if in_force is not None and key in in_force:
            current = in_force[key]
        else:
            current = self.env['retail.shift.type']._in_force(shift.code, day)
            if in_force is not None:
                in_force[key] = current
        return current or shift

    def _retail_shift_candidates(self, day, policy, shift, reason, in_force=None,
                                     roster=None):
        """The planned shift first, then the day's other shifts on the roster, then the allowed
        ones, each in its version for `day`. Nothing on a rest day or without a policy: those are
        answers, not a shift to pick among. `roster` is the day's row when the caller has it."""
        if reason not in self.MATCHABLE_REASONS:
            return [shift] if shift else []
        candidates = [shift] if shift else []
        if reason == 'roster':
            # Other shifts a day on the roster, as many as HR gives: the person works one of them.
            line = roster
            if line is None:
                line = self.env['retail.shift.roster'].sudo().search(
                    [('employee_id', '=', self.id), ('date', '=', day)], limit=1)
            for other in line.other_shift_type_ids:
                version = self._retail_shift_version(other, day, in_force)
                if version and version not in candidates:
                    candidates.append(version)
        for allowed in self._retail_allowed_shifts(policy):
            version = self._retail_shift_version(allowed, day, in_force)
            if version and version not in candidates:
                candidates.append(version)
        return candidates

    def _retail_match_shift(self, day, local_dt, policy, shift, reason, in_force=None,
                                roster=None):
        """The shift a scan at `local_dt` on `day` was worked on: of the planned and the allowed
        shifts whose window (with its margins) reaches the scan, the one that starts nearest it.

        Returns (shift, reason): the planned shift and its own reason when it is the nearest or
        nothing else reaches the scan, (allowed shift, 'matched') otherwise. With no allowed
        shifts this is exactly the planned shift, as before.
        """
        if not local_dt:
            return shift, reason
        candidates = self._retail_shift_candidates(day, policy, shift, reason, in_force,
                                                       roster)
        if len(candidates) < 2 and (shift or not candidates):
            return shift, reason
        tz = local_dt.tzinfo
        best = None
        for order, candidate in enumerate(candidates):
            if not self._retail_claims(candidate, day, policy, local_dt, tz):
                continue
            start, _end = self._retail_shift_window(candidate, day, tz)
            key = (abs(start - local_dt), order)
            if best is None or key < best[0]:
                best = (key, candidate)
        if not best or best[1] == shift:
            return shift, reason
        return best[1], 'matched'

    def _retail_fixed_shift(self, policy, shift_day, in_force=None):
        """(shift, 'fixed') on a working day of a fixed-shift department, (empty, 'rest') on its
        rest day."""
        Shift = self.env['retail.shift.type']
        if policy.rest_dayofweek is not None and policy.rest_dayofweek != False \
                and str(shift_day.weekday()) == policy.rest_dayofweek:
            return Shift.browse(), 'rest'
        shift = policy.fixed_shift_type_id
        # Honour effective_date: a Ramadan revision of the same shift supersedes it from its
        # own start date without the policy record having to be edited.
        if shift and shift.code:
            key = (shift.code, shift_day)
            if in_force is not None and key in in_force:
                current = in_force[key]
            else:
                current = Shift._in_force(shift.code, shift_day)
                if in_force is not None:
                    in_force[key] = current
            if current:
                shift = current
        return shift, 'fixed'

    @api.model
    def _retail_shift_window(self, shift, shift_day, tz):
        """The (start, end) of `shift` on `shift_day`, as timezone-aware local datetimes.

        End is start plus the shift's duration, so a shift that crosses midnight simply lands on
        the following date. There is no branch on 'is this a night shift' -- the duration already
        knows.
        """
        start = datetime.combine(shift_day, datetime.min.time()).replace(tzinfo=tz) \
            + timedelta(hours=shift.hour_from)
        return start, start + timedelta(hours=shift.duration_hours)

    def _retail_shift_day_for(self, local_dt, policy=None, rosters=None, in_force=None,
                                  policy_memo=None):
        """Which working day a scan at `local_dt` belongs to.

        Tries the calendar date first, then the day before. The day before wins only when that
        day's shift genuinely reaches forward past midnight to cover this moment -- which is how a
        01:12 scan is recognised as the tail of yesterday's evening shift rather than the start of
        today.

        `rosters`, when given, is {date: roster row} for this employee, read once by a caller
        resolving many scans; a date missing from it has no row.

        Without a `policy`, each of the two days is asked of the branch the person was in on that
        day (_retail_policy_on): a scan from before a transfer is placed by the old branch's
        shifts, and the night of the move by whichever of the two branches that night was in.
        `policy_memo` is the {department id: policy} dict a caller resolving many scans keeps.

        Returns (shift_day, shift, reason).
        """
        self.ensure_one()
        Roster = self.env['retail.shift.roster']
        tz = local_dt.tzinfo
        today = local_dt.date()
        if rosters is None:
            # The three days this can read, in one query: asked day by day, each scan read the
            # roster up to six times (the shift, then its other shifts, for each day).
            rosters = self._retail_rosters(
                self, today - timedelta(days=1), today + timedelta(days=1))[self.id]

        def row(day):
            return None if rosters is None else rosters.get(day, Roster)

        def policy_of(day):
            return policy if policy is not None else self._retail_policy_on(day, policy_memo)

        previous = today - timedelta(days=1)
        previous_policy = policy_of(previous)
        shift, reason = self._retail_expected_shift(previous, previous_policy,
                                                        roster=row(previous), in_force=in_force)
        # Last night's planned shift, or an allowed one (change 2), reaching past midnight to
        # this scan: a 01:40 check-out belongs to the 17:00-02:00 shift that started yesterday.
        margin = timedelta(hours=self._retail_margin(previous_policy, 'late'))
        if shift and shift.crosses_midnight:
            _start, end = self._retail_shift_window(shift, previous, tz)
            if local_dt <= end + margin:
                return previous, shift, reason
        night = None
        for candidate in self._retail_shift_candidates(previous, previous_policy, shift,
                                                           reason, in_force, row(previous)):
            if candidate and candidate != shift and candidate.crosses_midnight:
                start, end = self._retail_shift_window(candidate, previous, tz)
                if local_dt <= end + margin and (night is None or end < night[2]):
                    night = (candidate, start, end)
        # An allowed night shift claims the scan only as its check-out: somebody checked in for
        # it and has not checked out. A 06:50 arrival with no such check-in is this morning's,
        # however near last night's end it is.
        if night and self._retail_open_check_in(
                night[1] - timedelta(hours=self._retail_margin(previous_policy, 'early')),
                local_dt):
            return previous, night[0], 'matched'

        today_policy = policy_of(today)
        shift, reason = self._retail_expected_shift(today, today_policy,
                                                        roster=row(today), in_force=in_force)
        # The shift this scan was worked on, of the planned and the allowed ones (change 2).
        shift, reason = self._retail_match_shift(today, local_dt, today_policy, shift,
                                                     reason, in_force, row(today))
        # The day after wins when its shift starts at or just after midnight and this scan is an
        # early arrival for it, today's own shift being long over: a night shift of 00:00-09:00
        # started at 23:47 was put on the day before, whose shift had ended at nine that morning --
        # 24 hours of overtime a night, and the real day left with no scans.
        following = today + timedelta(days=1)
        following_policy = policy_of(following)
        early = timedelta(hours=self._retail_margin(following_policy, 'early'))
        # No shift of the day after starts before its midnight: a scan further from it than the
        # early margin is today's, and the day after's roster is not read for it.
        if local_dt < datetime.combine(following, datetime.min.time()).replace(tzinfo=tz) - early:
            return today, shift, reason
        today_claims = self._retail_claims(shift, today, today_policy, local_dt, tz)
        allowed = self._retail_allowed_shifts(following_policy)
        if today_claims and not allowed:
            return today, shift, reason
        next_shift, next_reason = self._retail_expected_shift(
            following, following_policy, roster=row(following), in_force=in_force)
        if not today_claims and next_shift:
            start, _end = self._retail_shift_window(next_shift, following, tz)
            if start - early <= local_dt < start:
                return following, next_shift, next_reason
        # Change 2, three shifts round the clock: a 23:50 arrival for an allowed 00:00-08:00
        # shift is that night's, ten minutes early -- not the evening shift's, eight hours late,
        # merely because the evening shift's late margin still reaches it. The day after wins
        # when one of its shifts, planned or allowed, starts nearer the scan than today's, and
        # the scan is an arrival: a 23:10 check-out of today's 15:00-23:00 stays today's. Without
        # allowed shifts none of this applies, and the scan is placed as it always was.
        if not allowed:
            return today, shift, reason
        today_distance = None
        if today_claims:
            today_start = self._retail_shift_window(shift, today, tz)[0]
            if self._retail_open_check_in(
                    today_start - timedelta(hours=self._retail_margin(today_policy, 'early')),
                    local_dt):
                return today, shift, reason
            today_distance = abs(today_start - local_dt)
        for order, candidate in enumerate(self._retail_shift_candidates(
                following, following_policy, next_shift, next_reason, in_force,
                row(following))):
            if not candidate or (order == 0 and candidate == next_shift and not today_claims):
                continue
            start, _end = self._retail_shift_window(candidate, following, tz)
            if start - early <= local_dt < start and (
                    today_distance is None or start - local_dt < today_distance):
                return following, candidate, \
                    next_reason if candidate == next_shift else 'matched'
        return today, shift, reason

    def _retail_claims(self, shift, day, policy, local_dt, tz):
        """Whether `shift` on `day`, with its early and late margins, reaches `local_dt`."""
        if not shift:
            return False
        start, end = self._retail_shift_window(shift, day, tz)
        early = timedelta(hours=self._retail_margin(policy, 'early'))
        late = timedelta(hours=self._retail_margin(policy, 'late'))
        return start - early <= local_dt <= end + late

    def _retail_open_check_in(self, since, local_dt):
        """Whether this person checked in from `since` and had not checked out before `local_dt`:
        an attendance still open then (or closed by this very scan), or an odd number of their
        scans not paired yet, a finger read twice counting once. Tells the end of one shift from
        the start of the next when a scan lies near both."""
        self.ensure_one()
        utc = ZoneInfo('UTC')
        since_utc = since.astimezone(utc).replace(tzinfo=None)
        until_utc = local_dt.astimezone(utc).replace(tzinfo=None)
        if self.env['hr.attendance'].sudo().search_count([
                ('employee_id', '=', self.id), ('check_in', '>=', since_utc),
                ('check_in', '<', until_utc),
                '|', ('check_out', '=', False), ('check_out', '>=', until_utc)], limit=1):
            return True
        Punch = self.env['retail.attendance.punch'].sudo()
        window = Punch._pairing_settings()['duplicate_window']
        scans = Punch.search([
            ('employee_id', '=', self.id), ('attendance_id', '=', False),
            ('state', 'in', ('matched', 'review')),
            ('punch_time', '>=', since_utc), ('punch_time', '<', until_utc - window)])
        return len(Punch._collapse_repeat_scans(scans, window)) % 2 == 1

    @api.model
    def _retail_rosters(self, employees, first, last):
        """{employee id: {date: roster row}} from `first` to `last`, in one query -- for a run
        that resolves many days or scans of the same people."""
        rows = self.env['retail.shift.roster'].sudo().search([
            ('employee_id', 'in', employees.ids), ('date', '>=', first), ('date', '<=', last)])
        result = {employee_id: {} for employee_id in employees.ids}
        for line in rows:
            result.setdefault(line.employee_id.id, {})[line.date] = line
        return result

    @api.model
    def _retail_margin(self, policy, which):
        """Early-arrival or late-leave margin in hours, branch first, company default second."""
        if which == 'early':
            value = policy.early_arrival_margin_hours if policy else 0
            return value or DEFAULT_EARLY_ARRIVAL_MARGIN_HOURS
        value = policy.late_leave_margin_hours if policy else 0
        return value or DEFAULT_LATE_LEAVE_MARGIN_HOURS
