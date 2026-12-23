import logging
from datetime import timedelta
from zoneinfo import ZoneInfo

from odoo import _, api, fields, models
from odoo.exceptions import UserError, ValidationError

_logger = logging.getLogger(__name__)

# Company-wide fallbacks, read from ir.config_parameter so they can be changed without a deploy:
# Settings > Technical > System Parameters. Any branch may override each of them on its own
# retail.branch.policy record -- these are only what a branch gets when it says nothing.
PARAM_DUPLICATE_WINDOW = 'ar_attendance.duplicate_window_seconds'
PARAM_OPEN_GRACE_HOURS = 'ar_attendance.open_punch_grace_hours'
PARAM_EMPLOYEES_PER_RUN = 'ar_attendance.employees_per_run'
PARAM_TIMEZONE = 'ar_attendance.timezone'
# A guideline, not a rule. See _build_attendances_for.
PARAM_SHIFT_WARNING_HOURS = 'ar_attendance.shift_length_warning_hours'

DEFAULT_DUPLICATE_WINDOW = 90      # seconds
DEFAULT_OPEN_GRACE_HOURS = 20
DEFAULT_EMPLOYEES_PER_RUN = 200
DEFAULT_TIMEZONE = 'Africa/Cairo'
DEFAULT_SHIFT_WARNING_HOURS = 12


class RetailAttendancePunch(models.Model):
    """Turning raw scans into hr.attendance.

    Kept in its own file because it is a different job from capture: everything else on this model
    is about receiving and preserving what a terminal said, and this is about interpreting it.

    The interpretation is deliberately reversible. A punch is never edited or deleted here -- it is
    stamped with the attendance it produced, so any pairing decision can be audited against the
    original scan and re-derived if the rules change.

    THE PAIRING RULE: THE SHIFT DAY, NOT THE CALENDAR DAY
    ----------------------------------------------------
    Two scans are paired when they belong to the same *shift*.

    Three versions of this rule have existed, and the difference between them is worth keeping,
    because each fixed the previous one's failure and introduced its own:

    1. Pair any two consecutive scans, refuse only when the gap exceeds a maximum shift length.
       Failed because length is not the fault. On a day where somebody arrived and never scanned
       out, the evening departure had no partner and paired with the *next morning's arrival* --
       sixteen such records existed in real data, every one shaped `~17:1x -> ~09:1x`.

    2. Pair only within one calendar day, with a narrow exception for a night shift, recognised as
       'first scan after 18:00 and the span is short'. Fixed the phantom shifts. Failed on the real
       branch roster: of the eight shift patterns HR actually runs, three cross midnight from an
       entry *before* 18:00 -- 16:00-01:00, 17:00-02:00 and 15:00-00:00 -- so all three were
       refused and sent to review. Measured, not assumed: a simulation of all eight patterns
       against that rule paired five and rejected three.

    3. What is here now. The expected shift is looked up (roster row, or the branch's fixed shift),
       and its window is start plus duration, which lands past midnight by itself when the shift
       runs that way. A scan pairs when it falls inside that window plus a late-leave margin. There
       is no hour threshold anywhere, and no branch on 'is this a night shift' -- a shift that
       crosses midnight is not a special case, it is a shift whose end happens to be tomorrow.

    When no shift is known, the scan is not judged against an invented one. It goes to review
    naming the day HR has not filled in. Guessing here would put a number in a deduction.
    """
    _inherit = 'retail.attendance.punch'

    pairing_warning = fields.Text(
        readonly=True, copy=False,
        help="Set when a pair was accepted but looks unusual -- a shift longer than the guideline, "
             "for instance. The attendance still exists; this only asks somebody to glance at it.",
    )
    # Why pairing parked a scan, as a fact the code can ask about. The engine used to look for its
    # own Arabic sentence in error_message to find the scans waiting on a late check-out, so any
    # rewording of that sentence would have silently switched the repair off. The sentence stays
    # for people; this is for the engine and for grouping the review list.
    review_reason = fields.Selection(
        [('no_shift', "No shift on the day"),
         ('rest_day', "Scanned on a rest day"),
         ('no_check_out', "No check-out after it"),
         ('before_shift', "Too early for the shift"),
         ('outside_shift', "Next scan outside the shift"),
         ('no_pair_same_day', "No check-out the same day"),
         ('create_failed', "Attendance could not be created")],
        string="Review Reason", readonly=True, copy=False, index='btree_not_null')
    retail_shift_label = fields.Char(
        string="Expected Shift", compute='_compute_retail_shift_label',
        help="The shift this scan is measured against: the roster for its working day, or the "
             "branch's fixed shift. A scan after midnight belongs to the evening before when that "
             "evening's shift runs past it.")

    @api.depends('employee_id', 'punch_time')
    def _compute_retail_shift_label(self):
        """What the roster says about this scan's working day, shown beside the scan so whether
        the roster reached it can be read off the screen instead of inferred from a review
        reason. Resolved exactly the way pairing resolves it, so the two cannot disagree."""
        settings = self._pairing_settings()
        # The policies, the rosters and the shifts in force read once for the page, not per row: a
        # page of eighty scans was three to five hundred queries.
        scanned = self.filtered(lambda p: p.employee_id and p.punch_time)
        employees = scanned.employee_id.sudo()
        policies = self.env['retail.branch.policy']._retail_policies_by_department(
            employees.department_id)
        locals_ = {punch.id: self._local(punch.punch_time, settings) for punch in scanned}
        rosters = employees._retail_rosters(
            employees, min(l.date() for l in locals_.values()) - timedelta(days=2),
            max(l.date() for l in locals_.values())) if locals_ else {}
        in_force = {}
        Policy, Roster = self.env['retail.branch.policy'], self.env['retail.shift.roster']
        for punch in self:
            label = False
            if punch in scanned:
                employee = punch.employee_id.sudo()
                policy = policies.get(employee.department_id.id, Policy)
                local = locals_[punch.id]
                days = rosters.get(employee.id, {})
                shift_day, shift, reason = employee._retail_shift_day_for(
                    local, policy, rosters=days, in_force=in_force)
                if shift:
                    # Same rule as _may_pair: a scan further before the start than anybody
                    # arrives early belongs to the night before, whatever that night says.
                    start, _end = employee._retail_shift_window(shift, shift_day, local.tzinfo)
                    if local < start - timedelta(
                            hours=employee._retail_margin(policy, 'early')):
                        shift_day = shift_day - timedelta(days=1)
                        shift, reason = employee._retail_expected_shift(
                            shift_day, policy, roster=days.get(shift_day, Roster),
                            in_force=in_force)
                day = shift_day.strftime('%Y-%m-%d')
                if reason == 'rest':
                    label = _("راحة (%(day)s)", day=day)
                elif shift:
                    label = "%s (%s)" % (shift.name, day)
                elif reason == 'unset':
                    label = _("لا توجد وردية (%(day)s)", day=day)
            punch.retail_shift_label = label

    # ------------------------------------------------------------------ configuration

    @api.model
    def _pairing_settings(self):
        get = self.env['ir.config_parameter'].sudo().get_param

        def number(key, default):
            try:
                value = float(get(key, default))
            except (TypeError, ValueError):
                _logger.warning("retail: %s is not a number, using %s", key, default)
                return float(default)
            return value if value > 0 else float(default)

        tz_name = (get(PARAM_TIMEZONE) or DEFAULT_TIMEZONE).strip()
        try:
            tz = ZoneInfo(tz_name)
        except Exception:  # noqa: BLE001 -- a typo here must not stop attendance company-wide
            _logger.warning("retail: unknown timezone %r, using %s", tz_name, DEFAULT_TIMEZONE)
            tz = ZoneInfo(DEFAULT_TIMEZONE)

        return {
            'duplicate_window': timedelta(seconds=number(PARAM_DUPLICATE_WINDOW,
                                                         DEFAULT_DUPLICATE_WINDOW)),
            'open_grace': timedelta(hours=number(PARAM_OPEN_GRACE_HOURS, DEFAULT_OPEN_GRACE_HOURS)),
            'employees_per_run': int(number(PARAM_EMPLOYEES_PER_RUN, DEFAULT_EMPLOYEES_PER_RUN)),
            'shift_warning': timedelta(hours=number(PARAM_SHIFT_WARNING_HOURS,
                                                    DEFAULT_SHIFT_WARNING_HOURS)),
            'tz': tz,
        }

    @api.model
    def _settings_for_policy(self, settings, policy):
        """The company settings with this branch's overrides applied.

        A branch that leaves a field empty keeps the company value. Zero is treated as empty
        deliberately: a duplicate window of zero seconds, or a grace of zero hours, is far more
        likely to be an unfilled field than a considered choice, and getting it wrong silently
        would corrupt every pair at that branch.
        """
        if not policy:
            return settings
        local = dict(settings)
        if policy.duplicate_window_seconds:
            local['duplicate_window'] = timedelta(seconds=policy.duplicate_window_seconds)
        if policy.open_punch_grace_hours:
            local['open_grace'] = timedelta(hours=policy.open_punch_grace_hours)
        if policy.shift_length_warning_hours:
            local['shift_warning'] = timedelta(hours=policy.shift_length_warning_hours)
        return local

    def _local(self, when, settings):
        """A stored UTC punch time as the wall clock the employee actually read."""
        return when.replace(tzinfo=ZoneInfo('UTC')).astimezone(settings['tz'])

    # ------------------------------------------------------------------ the cron

    @api.model
    def _cron_build_attendances(self, employee_ids=None, employees_per_run=None):
        """Convert matched punches that have not become attendance yet.

        `employee_ids` narrows the run to specific people -- used to rebuild one employee after a
        correction, and by the tests, which must not drag the whole company's history through
        every assertion.

        The run is capped by employee rather than by punch. Cutting a batch mid-employee would
        split one person's day between two runs, and the second half would then be paired starting
        from a check-out, swapping every in and out after it. Whole employees or none.
        """
        settings = self._pairing_settings()
        if employee_ids is None:
            self._retail_retry_intake()
        domain = [
            ('state', '=', 'matched'),
            ('attendance_id', '=', False),
            ('employee_id', '!=', False),
        ]
        if employee_ids is not None:
            domain.append(('employee_id', 'in', list(employee_ids)))
        pending = self.sudo().search(domain, order='employee_id, punch_time')
        if self._release_check_ins_awaiting(pending):
            pending = self.sudo().search(domain, order='employee_id, punch_time')

        summary = {
            'punches_considered': len(pending),
            'attendances_created': 0,
            'punches_processed': 0,
            'duplicates_absorbed': 0,
            'sent_to_review': 0,
            'left_open': 0,
            'flagged_long': 0,
            'night_shifts_paired': 0,
            'no_shift_assigned': 0,
            'employees': 0,
        }
        if not pending:
            _logger.info("retail pairing: nothing to do")
            return summary

        by_employee = {}
        for punch in pending:
            by_employee.setdefault(punch.employee_id, self.browse())
            by_employee[punch.employee_id] |= punch

        employees = list(by_employee)
        cap = employees_per_run or settings['employees_per_run']
        if cap and len(employees) > cap:
            _logger.info("retail pairing: %s employees pending, taking %s this run",
                         len(employees), cap)
            summary['employees_deferred'] = len(employees) - cap
            employees = employees[:cap]
        summary['employees'] = len(employees)

        for employee in employees:
            self._build_attendances_for(employee, by_employee[employee], settings, summary)

        _logger.info(
            "retail pairing: %(employees)s employees, %(punches_considered)s punches -> "
            "%(attendances_created)s attendances, %(duplicates_absorbed)s duplicates absorbed, "
            "%(sent_to_review)s to review, %(no_shift_assigned)s with no shift assigned, "
            "%(flagged_long)s flagged long, %(left_open)s still open",
            summary,
        )
        return summary

    def _release_check_ins_awaiting(self, pending):
        """A check-in parked for want of a check-out goes back to pairing when scans arrive
        within a day after it.

        The branch PC holds scans while it is off and sends them later. The check-in that came in
        on time was parked once its grace ran out, the check-out arrived a day later, and nothing
        ever put the two together: the day became a forgotten punch and a deduction. September
        alone had 58 such days.
        """
        released = self.browse()
        for employee in pending.employee_id:
            first = min(pending.filtered(lambda p: p.employee_id == employee).mapped('punch_time'))
            released |= self.sudo().search([
                ('employee_id', '=', employee.id), ('state', '=', 'review'),
                ('attendance_id', '=', False),
                # 'no_shift' as well: on a branch day nobody rostered, a check-in that arrived
                # before its check-out is parked for want of a shift, not of a check-out, and was
                # never released -- the pair the scans alone would make never formed, and the day
                # read as a scan with no partner.
                ('review_reason', 'in', ('no_check_out', 'no_shift')),
                ('punch_time', '>=', first - timedelta(days=1)), ('punch_time', '<', first),
            ])
        if released:
            released.write({'state': 'matched', 'error_message': False})
        return released

    @api.model
    def _retail_rejoin_late_check_outs(self):
        """The same repair for the days already lost to it, before _release_check_ins_awaiting
        existed: both scans sit in review, the check-in for want of a check-out and the check-out
        that arrived after it. Put back to pairing together; the hourly run pairs them if the
        shift allows it and parks them again if not."""
        Punch = self.sudo()
        parked = Punch.search([('state', '=', 'review'), ('attendance_id', '=', False),
                               ('employee_id', '!=', False),
                               ('review_reason', '=', 'no_check_out')],
                              order='employee_id, punch_time')
        release = Punch.browse()
        for punch in parked:
            later = Punch.search([
                ('employee_id', '=', punch.employee_id.id), ('state', '=', 'review'),
                ('attendance_id', '=', False), ('punch_time', '>', punch.punch_time),
                ('punch_time', '<=', punch.punch_time + timedelta(hours=20)),
                ('create_date', '>', punch.create_date + timedelta(hours=20)),
            ], limit=1)
            if later:
                release |= punch | later
        if release:
            release.write({'state': 'matched', 'error_message': False})
            _logger.info("retail pairing: %s scans parked by a late check-out released",
                         len(release))
        return release

    # ------------------------------------------------------------------ per employee

    def _build_attendances_for(self, employee, punches, settings, summary):
        policy = employee._retail_policy()
        # {department id: policy}, for the scans of days spent in another branch before a move.
        policies = {}
        settings = self._settings_for_policy(settings, policy)
        groups = self._collapse_repeat_scans(punches, settings['duplicate_window'])
        # {shift day: its latest closed attendance}, read once the first time a day may be
        # stretched and kept current below, so stretching costs no search per scan.
        pairs = {}
        summary['duplicates_absorbed'] += sum(len(g) - 1 for g in groups)

        now = fields.Datetime.now()
        index = 0
        while index < len(groups):
            entry = groups[index]
            # From the regulation's date a scan after the day's pair is that day's new check-out,
            # whatever came between (rc_time): the pair is stretched instead of a second one made.
            if self._retail_stretch_day(employee, entry, settings, policies, pairs, groups):
                summary['punches_processed'] += len(entry)
                index += 1
                continue
            exit_ = groups[index + 1] if index + 1 < len(groups) else None

            if exit_ is None:
                # Nothing to pair with. Either they are still inside -- in which case the next run
                # will find the check-out -- or they never scanned out. Only the second is a
                # problem, and the only thing separating them is how long ago it was.
                if entry[0].punch_time < now - settings['open_grace']:
                    self._send_to_review(entry, _("لا يوجد انصراف بعد هذه البصمة"),
                                         'no_check_out')
                    summary['sent_to_review'] += 1
                else:
                    summary['left_open'] += 1
                break

            entry_local = self._local(entry[0].punch_time, settings)
            exit_local = self._local(exit_[0].punch_time, settings)
            # The shift, and the margins around it, of the branch the person was in on that day:
            # scans from before a transfer are paired by the old branch's roster, not measured
            # against the new branch's shift.
            shift_day, shift, reason = employee._retail_shift_day_for(
                entry_local, policy_memo=policies)
            day_policy = employee._retail_policy_on(shift_day, policies)

            accepted, refusal = self._may_pair(
                employee, day_policy, settings, shift, reason, shift_day, entry_local, exit_local)
            on_scans_alone = not accepted and self._pairs_on_scans_alone(
                employee, reason, shift_day, entry_local, exit_local)
            if on_scans_alone:
                accepted = True
            if not accepted:
                if reason in ('unset', 'rest'):
                    summary['no_shift_assigned'] += 1
                self._send_to_review(entry, *reversed(refusal))
                summary['sent_to_review'] += 1
                index += 1
                continue

            span = exit_[0].punch_time - entry[0].punch_time
            warning = False
            if span > settings['shift_warning']:
                # Accepted, not refused. Length alone is not evidence of a mistake once the two
                # scans belong to the same shift -- it is evidence worth a human glance.
                warning = _(
                    "الوردية %(hours).1f ساعة، أطول من المعتاد (%(limit).0f)",
                    hours=span.total_seconds() / 3600.0,
                    limit=settings['shift_warning'].total_seconds() / 3600.0,
                )
                summary['flagged_long'] += 1
            if on_scans_alone:
                note = _("لا يوجد جدول معتمد لهذا اليوم: الدخول والخروج من البصمات نفسها")
                warning = "%s\n%s" % (note, warning) if warning else note
                summary['paired_on_scans_alone'] = summary.get('paired_on_scans_alone', 0) + 1
            if shift and shift.crosses_midnight:
                summary['night_shifts_paired'] += 1

            attendance = self._create_attendance(employee, entry[0], exit_[0], shift_day)
            if attendance and 'days' in pairs:
                latest = pairs['days'].get(shift_day)
                if not latest or latest.check_out < attendance.check_out:
                    pairs['days'][shift_day] = attendance
            if attendance:
                # The terminal reports no direction at all, and the calendar-day guess made at
                # capture calls a 02:00 check-out the "check-in" of the new date. Once the pair is
                # known, the pair is the answer.
                for group, direction in ((entry, 'in'), (exit_, 'out')):
                    for punch in group:
                        punch.attendance_id = attendance
                        punch.state = 'processed'
                        punch.pairing_warning = warning
                        punch.punch_type = direction
                summary['attendances_created'] += 1
                summary['punches_processed'] += len(entry) + len(exit_)
            else:
                summary['sent_to_review'] += 2
            index += 2

    def _may_pair(self, employee, policy, settings, shift, reason, shift_day,
                  entry_local, exit_local):
        """Do these two scans belong to the same shift? Returns (bool, refusal), the refusal a
        (review_reason, message) pair.

        Three cases, and which one applies depends entirely on how much is known about the day:

        * A shift is known -- the window decides, and it already extends past midnight when the
          shift does. No hour threshold is consulted.
        * The employee is rostered as resting, or nobody has rostered them at all -- refuse, and
          say which. Measuring a scan against a shift nobody assigned is how a guess becomes a
          deduction.
        * The department has no attendance policy at all -- fall back to the calendar day, which
          is what the whole system did before branches had policies. Correct for a day shift, and
          it keeps departments outside this design working rather than blocking them.
        """
        if reason == 'rest':
            return False, ('rest_day', _("يوم راحة (%(day)s) وسُجّلت بصمة",
                                         day=shift_day.strftime('%Y-%m-%d')))

        if reason == 'unset':
            return False, ('no_shift', _("لا توجد وردية محددة ليوم %(day)s",
                                         day=shift_day.strftime('%Y-%m-%d')))

        if not shift:
            # No policy at all. The old calendar-day rule, kept deliberately.
            if entry_local.date() == exit_local.date():
                return True, False
            return False, ('no_pair_same_day', _("لا يوجد انصراف مطابق يوم %(day)s",
                                                 day=entry_local.strftime('%Y-%m-%d')))

        start, end = employee._retail_shift_window(shift, shift_day, settings['tz'])
        earliest = start - timedelta(hours=employee._retail_margin(policy, 'early'))
        latest = end + timedelta(hours=employee._retail_margin(policy, 'late'))
        if entry_local < earliest:
            # The arrival is not this shift's arrival: it is further before the start than anybody
            # arrives early. In practice it is the check-out of the night before, which
            # _retail_shift_day_for could not attach there because that night is not rostered.
            # Only the exit used to be checked, so a 02:00 check-out paired with the same day's
            # 17:08 arrival as one "15.1 hour" evening shift, and that night's real 02:02
            # check-out was left without a partner.
            previous = shift_day - timedelta(days=1)
            # Asked of that night's own branch, which a transfer may have made another one.
            _shift, previous_reason = employee._retail_expected_shift(previous)
            if previous_reason == 'unset':
                return False, ('no_shift', _("لا توجد وردية محددة ليوم %(day)s",
                                             day=previous.strftime('%Y-%m-%d')))
            return False, ('before_shift', _(
                "البصمة قبل بداية وردية %(shift)s ليوم %(day)s بأكثر من المسموح",
                shift=self._arabic_name(shift),
                day=shift_day.strftime('%Y-%m-%d')))
        if earliest <= exit_local <= latest:
            return True, False
        # Arabic shift name, because the sentence around it is Arabic and this runs from the
        # scheduled job, which has no user language -- the English name inside an Arabic reason
        # was half of why the review column read as a riddle. The next scan's own time is the
        # other half: it is what somebody needs to see to decide what really happened.
        return False, ('outside_shift', _(
            "لا يوجد انصراف ضمن وردية %(shift)s ليوم %(day)s، والبصمة التالية كانت %(next)s",
            shift=self._arabic_name(shift),
            day=shift_day.strftime('%Y-%m-%d'),
            next=exit_local.strftime('%Y-%m-%d %H:%M')))

    def _retail_stretch_day(self, employee, group, settings, policies, pairs, groups):
        """Make `group` the check-out of its shift day's attendance, if the day reads its first
        scan in and its last scan out and already has its pair. True when it did.

        The first scan is the check-in and the last the check-out, whatever was scanned between
        (rc_time). The scans arrive in runs through the day, so the pair made from the first two
        is stretched by every later scan of the same shift: 09:00 and 12:00 make 09:00-12:00,
        13:00 makes it 09:00-13:00 and 17:00 09:00-17:00. The scans between stay on the
        attendance as its evidence. Only a scan the shift itself would have taken as this
        check-in's check-out stretches it, and never a pair somebody decided something about.
        """
        scan = group[0]
        local = self._local(scan.punch_time, settings)
        shift_day, shift, reason = employee._retail_shift_day_for(local, policy_memo=policies)
        day_policy = employee._retail_policy_on(shift_day, policies)
        if not day_policy or not day_policy._retail_first_and_last_scan(shift_day):
            return False
        if 'days' not in pairs:
            pairs['days'] = self._retail_closed_pairs(employee, groups)
        attendance = pairs['days'].get(shift_day)
        if not attendance or attendance.check_in >= scan.punch_time \
                or attendance.check_out >= scan.punch_time:
            return False
        accepted, _refusal = self._may_pair(
            employee, day_policy, self._settings_for_policy(settings, day_policy), shift, reason,
            shift_day, self._local(attendance.check_in, settings), local)
        if not accepted and not self._pairs_on_scans_alone(
                employee, reason, shift_day, self._local(attendance.check_in, settings), local):
            return False
        if attendance - self.env['retail.shift.roster']._retail_unwindable(attendance):
            return False
        try:
            with self.env.cr.savepoint():
                attendance.write({'check_out': scan.punch_time})
        except ValidationError:
            return False
        evidence = self.search([('attendance_id', '=', attendance.id), ('punch_type', '=', 'out')])
        evidence.write({'punch_type': 'unknown'})
        for punch in group:
            punch.attendance_id = attendance
            punch.state = 'processed'
            punch.punch_type = 'out'
        return True

    def _retail_closed_pairs(self, employee, groups):
        """{shift day: latest closed attendance} for the shift days these scans can fall on, in
        one search. A shift day starts at most a day before its scans, hence the two days' margin.
        """
        latest = {}
        for attendance in self.env['hr.attendance'].sudo().search([
                ('employee_id', '=', employee.id), ('check_out', '!=', False),
                ('check_in', '>=', groups[0][0].punch_time - timedelta(days=2)),
                ('check_in', '<', groups[-1][-1].punch_time)], order='check_out asc'):
            latest[attendance.retail_shift_day] = attendance
        return latest

    # How far apart two scans may be and still be read as one stint of work when no approved plan
    # says what the stint was: a nine-hour shift and a long overrun, never an evening and the next
    # morning.
    SCANS_ALONE_MAX_HOURS = 14

    def _pairs_on_scans_alone(self, employee, reason, shift_day, entry_local, exit_local):
        """May two scans the shift refused still be paired, as nothing but what they say?

        Only on a day nobody planned: no roster row at all, or one the system copied forward from the week before and
        nobody approved. That copy is what judged a man working 17:00 to 02:00 every evening
        against a 09:00 to 18:00 shift -- a week of rows typed once on 24 September and copied
        forward ever since -- and refused both his scans every day, so his days read as forgotten
        punches. The day those scans make is judged by nobody: _evaluate_day sends it to HR with
        no deduction, and HR confirms a full day by hand.

        An approved roster still decides, exactly as before; this never pairs against one.
        """
        if reason == 'unset':
            pass
        elif reason in ('roster', 'rest'):
            if not self.env['retail.attendance.day']._retail_roster_row_is_temporary(
                    employee, shift_day):
                return False
        else:
            return False
        span = exit_local - entry_local
        return timedelta() < span <= timedelta(hours=self.SCANS_ALONE_MAX_HOURS)

    @api.model
    def _retail_repair_unplanned_days(self, date_from, apply=False, employee_ids=None):
        """Pair again, from `date_from`, the scans parked before _pairs_on_scans_alone existed,
        and judge their days again. Run by hand once the owner has seen the counts; apply=False only counts. `employee_ids` narrows
        it to those people, as the tests must on a database holding real staff.

        Closed months are left alone by the day rebuild as always.
        """
        people = [('employee_id', '!=', False)] if employee_ids is None             else [('employee_id', 'in', list(employee_ids))]
        parked = self.sudo().search(people + [
            ('state', '=', 'review'), ('attendance_id', '=', False),
            ('review_reason', 'in', ('no_shift', 'rest_day', 'before_shift', 'outside_shift',
                                      'no_check_out')),
            ('punch_time', '>=', fields.Datetime.to_datetime(date_from) - timedelta(hours=3)),
        ])
        result = {'scans': len(parked), 'employees': len(parked.employee_id)}
        if not apply or not parked:
            return result
        employees = parked.employee_id
        parked.write({'state': 'matched', 'error_message': False, 'review_reason': False})
        result.update(self._cron_build_attendances(employee_ids=employees.ids,
                                                   employees_per_run=len(employees)))
        result['days'] = self.env['retail.attendance.day'].sudo()._cron_build_days(
            employee_ids=employees.ids, date_from=fields.Date.to_date(date_from) - timedelta(days=1),
            date_to=fields.Date.context_today(self))
        return result

    def _arabic_name(self, record):
        """A record's name in Arabic when Arabic is installed, as-is otherwise. with_context on a
        language that is not installed raises, and a database without Arabic -- the test one,
        a fresh install -- must still be able to pair."""
        lang = self.env['res.lang']._get_code('ar_001')
        return record.with_context(lang=lang).name if lang else record.name

    def _collapse_repeat_scans(self, punches, window):
        """Group scans that are really one event.

        A finger read twice because the first beep was missed is two rows on the terminal and one
        arrival in reality. Pairing them as check-in and check-out would produce a shift of four
        seconds and, worse, push every later scan one position out of step so that check-ins and
        check-outs swap for the rest of the day.

        Note this is *not* the duplicate protection on the model. That one refuses a punch with an
        identical timestamp, which is the terminal replaying its buffer. This one is about two
        genuinely different timestamps a few seconds apart, which the database is right to keep.
        """
        groups = []
        for punch in punches.sorted('punch_time'):
            if groups and punch.punch_time - groups[-1][0].punch_time <= window:
                groups[-1].append(punch)
            else:
                groups.append([punch])
        return groups

    def _send_to_review(self, group, message, reason):
        for punch in group:
            punch.state = 'review'
            punch.error_message = message
            punch.review_reason = reason

    def _create_attendance(self, employee, entry, exit_, shift_day=None):
        """One closed attendance. Never an open one.

        hr.attendance allows a single open record per employee and refuses a second, so a run that
        left one open would block the next employee's import and mark somebody as permanently at
        work. Every record this produces has both ends.

        Nor one inside a closed month: the rebuild leaves a closed day alone, so the attendance
        would never reach its day, and its overtime would be paid after the figures were final.
        A roster entered late for a closed day releases its parked scans to pairing, and so does
        a terminal delivering an old scan; both stay in review instead.
        """
        if shift_day and self.env['retail.attendance.month.close']._retail_locked_days(
                employee, [shift_day]):
            self._send_to_review([entry, exit_], _(
                "الشهر الذي يقع فيه يوم %(day)s مُقفل، فلا يُسجَّل فيه حضور جديد",
                day=shift_day.strftime('%Y-%m-%d')), 'create_failed')
            return False
        try:
            with self.env.cr.savepoint():
                values = {
                    'employee_id': employee.id,
                    'check_in': entry.punch_time,
                    'check_out': exit_.punch_time,
                }
                if shift_day:
                    values['retail_shift_day'] = shift_day
                # No "Attendance created" note in the chatter: some 41,000 a year, each saying
                # only what the record's own create date already says.
                return self.env['hr.attendance'].sudo().with_context(
                    mail_create_nolog=True).create(values)
        except ValidationError as exc:
            # Usually an overlap with an attendance created by some other route -- the systray
            # check-in button, or a hand-entered record. The punches keep their evidence and go to
            # a human rather than being silently dropped.
            self._send_to_review([entry, exit_], _(
                "تعذّر إنشاء الحضور: %(reason)s", reason=str(exc),
            ), 'create_failed')
            return False
        except Exception as exc:  # noqa: BLE001
            # HR reads this on the scan; the exception is for whoever reads the log.
            self._send_to_review([entry, exit_], _(
                "The attendance could not be created for an unexpected reason; the details are in "
                "the server log."), 'create_failed')
            _logger.exception("retail pairing: unexpected failure for employee %s: %s",
                              employee.id, exc)
            return False

    # ------------------------------------------------------------------ manual re-run

    def action_build_attendances(self):
        """Run pairing from a button, for the selected punches' employees only."""
        employees = self.mapped('employee_id')
        return self._cron_build_attendances(employee_ids=employees.ids)

    def action_rebuild_attendances(self):
        """Throw away the attendance these punches produced and pair them again.

        For correcting a decision the rules used to make differently. The punches are the source of
        truth and were never modified, so the attendance can always be rebuilt from them -- which
        is the entire reason raw scans are stored separately in the first place.
        """
        attendances = self.mapped('attendance_id')
        # Never a pair somebody decided something about: deleting it took with it a confirmation
        # by hand, overtime approved or already paid, or a day of a closed month.
        protected = attendances - self.env['retail.shift.roster']._retail_unwindable(
            attendances)
        if protected:
            raise UserError(_(
                "%(count)s of these attendances carry a decision -- confirmed by hand, overtime "
                "put forward, approved or paid, or a closed month -- and pairing them again "
                "would delete it. Leave those scans out.", count=len(protected)))
        punches = self.search([('attendance_id', 'in', attendances.ids)]) | self
        punches.write({'state': 'matched', 'attendance_id': False,
                       'error_message': False, 'pairing_warning': False})
        attendances.sudo().unlink()
        return self._cron_build_attendances(employee_ids=punches.mapped('employee_id').ids)
