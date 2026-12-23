from datetime import datetime, time, timedelta, timezone

from odoo import Command, _, api, fields, models
from odoo.exceptions import UserError, ValidationError

from odoo.addons.ar_hr.models.hr_employee import watch_only_employee_ids

# A fill spanning years is a legitimate one-off: a branch whose terminal has just been connected
# arrives with its entire history at once, and every day of it needs a shift before any of those
# scans can be judged. But an unbounded end date would build rows until the request died, so the
# span is capped well past any real roster -- far enough not to obstruct, near enough that a
# mistyped year is refused rather than becoming an outage.
MAX_WEEKS = 260

# An attendance carrying one of these has had a person decide something about it -- the branch put
# its overtime forward, operations approved or refused it. Re-deriving that pair would throw the
# decision away, so it is left as it is even when the roster under it changes.
DECIDED_OVERTIME_STATES = ('proposed', 'approved', 'refused', 'compensated')


class RetailShiftRoster(models.Model):
    """Which shift one employee is expected on, on one day.

    Branch hours are agreed weekly between HR and the branch manager, so there is no rule to derive
    them from -- somebody has to say it. This model is that statement, one row per employee per
    day, and the attendance engine reads it rather than guessing.

    A rest day is a row too, not a missing row. The difference matters: a missing row means HR has
    not said anything yet, and a scan on such a day goes to review rather than being judged against
    an assumption. A rest day means HR has said 'not expected today', and a scan on it is recorded
    without any lateness attached. Silence and 'no' are not the same answer.
    """
    _name = 'retail.shift.roster'
    _inherit = ['retail.dated.branch.mixin']
    _description = 'Weekly Shift Roster'
    _order = 'date desc, employee_id'
    _retail_branch_date = 'date'

    employee_id = fields.Many2one('hr.employee', required=True, ondelete='cascade', index=True)
    date = fields.Date(required=True, index=True)
    shift_type_id = fields.Many2one('retail.shift.type', ondelete='restrict')
    # More than one shift a day, the scans picking: as many other shifts as HR wants, the person
    # works one of them, and the day is judged on whichever the first arrival is nearest
    # (hr.employee._retail_match_shift). The first stays the plan and wins a tie.
    other_shift_type_ids = fields.Many2many(
        'retail.shift.type', 'retail_roster_other_shift_rel', 'roster_id', 'shift_id',
        string="Or Shifts",
        help="Other shifts this person may work on this day instead of the first. The day is "
             "judged on whichever of them the scans fit, so working any of them is never late.")
    is_rest = fields.Boolean(
        string='Rest day',
        help="Tick instead of choosing a shift. The employee is not expected in, and a scan on "
             "this day carries no lateness.")

    department_id = fields.Many2one(
        'hr.department', compute='_compute_retail_dated_branch', store=True, index=True,
        readonly=True, string='Section',
        help="The branch the employee belonged to on this record's own date, not the one they"
             " are in today: a transfer leaves the past where it happened.")
    # The branch itself, where department_id is the section inside it: the people of a branch sit in
    # its sections, so the list read «التشغيل» and «الكاشير» under «Branch». Head office's people
    # show their own department.
    retail_branch_id = fields.Many2one(
        'hr.department', string="Branch", compute='_compute_retail_branch', store=True,
        index=True)
    note = fields.Char()
    is_shift_supervisor = fields.Boolean(
        string="Shift Supervisor",
        help="The person in charge of the branch on this shift -- the branch manager by day, the "
             "night manager or supervisor by night. A violation recorded on 'the shift "
             "supervisor' of the branch at a given time goes to whoever is marked here.")
    ordered_by_id = fields.Many2one(
        'hr.employee', string="Ordered by", ondelete='set null', index=True,
        help="Whose order this row records: the employee of the account that entered it.")

    # The whole line above the section (parent_path), not its parent alone: the branch is found by
    # climbing the tree, and a section moved two levels up is another branch.
    @api.depends('department_id', 'department_id.parent_path')
    def _compute_retail_branch(self):
        for record in self:
            department = record.department_id
            record.retail_branch_id = department and (department._retail_branch() or department)

    # ------------------------------------------------------------------ the missed deadline Owner's
    # rule: a branch that has not entered next week's plan by the time it starts is not locked out
    # of attendance over it -- last week's pattern is copied forward instead, so the day is still
    # judged and nobody lands in "unknown". What it must not do is carry a deduction for a schedule
    # the branch itself never confirmed, which is why the day engine reads this flag rather than
    # treating a temporary row like an ordinary one.
    is_temporary = fields.Boolean(
        string="Unapproved (Copied Forward)", copy=False,
        help="Written by the system because no roster was entered 24 hours before the week, not "
             "entered by anyone. Carries no attendance deduction until HR confirm the week by "
             "editing it, which clears this flag.")
    retail_lock_override_reason = fields.Char(
        string="Reason (Started Week)", copy=False,
        help="Required from HR or operations to touch a day whose week has already started. The "
             "branch itself cannot change a started week at all.")

    _override_groups = ('hr.group_hr_user', 'ar_hr.group_operations_manager')

    def _retail_week_started(self, day):
        return self._snap_to_saturday(day) <= fields.Date.context_today(self)

    ROSTER_DUE_HOURS = 24

    @api.model
    def _retail_week_deadline(self, week_start):
        """When a week's roster is due: 24 hours before the week begins, in the branches' own clock."""
        tz = self.env['hr.department']._retail_roster_timezone()
        return datetime.combine(week_start, time.min, tzinfo=tz) - timedelta(
            hours=self.ROSTER_DUE_HOURS)

    def _retail_week_closed(self, day):
        """Past its deadline: from then on a change to the week is HR's, or
        the operations manager's with the reason."""
        tz = self.env['hr.department']._retail_roster_timezone()
        return datetime.now(tz) >= self._retail_week_deadline(self._snap_to_saturday(day))

    def _retail_check_week_lock(self, dates, vals=None):
        """Owner's rule: a week freezes at its deadline. HR corrects it freely, and
        the operations manager with a reason on record -- the same shape as a deduction waiver
        elsewhere in this project. `vals` carries the reason on a create or write; unlink
        has none, so it is also read from the context.

        Opt-in through the `retail_enforce_week_lock` context key, checked here rather than
        made the default for every create/write/unlink on this model: the roster is also
        written directly by tests building fixture history, by the copy-forward job below, and
        potentially by a future import, none of which should have to pass a reason to set up a
        scenario. Only the entry screens a person actually uses set the flag.

        Checked against self.env.user rather than skipped whenever the call is sudo'd: the entry
        screens sudo every write they make after their own checks, so self.env.su is true on
        every one and would exempt precisely the writes this rule exists to catch.
        """
        if not self.env.context.get('retail_enforce_week_lock'):
            return
        started = sorted({d for d in dates if d and self._retail_week_closed(d)})
        if not started:
            return
        if not any(self.env.user.has_group(g) for g in self._override_groups):
            raise UserError(_(
                "%(dates)s belong to a week whose roster deadline has passed (24 hours before it "
                "begins). Only HR or the operations manager can enter or change it now.",
                dates=", ".join(str(d) for d in started)))
        # HR change a started or past week as it happened, with no reason asked: a branch moves a
        # rest day or a shift mid-week and HR follow it.
        if self.env.user.has_group('hr.group_hr_user'):
            return
        reason = (vals or {}).get('retail_lock_override_reason') or self.env.context.get(
            'retail_lock_override_reason')
        if not reason:
            raise UserError(_(
                "Say why %(dates)s is being changed after its roster deadline.",
                dates=", ".join(str(d) for d in started)))

    @api.model
    def _retail_protected_orderer_ids(self):
        """Employees nobody else may name as having ordered a roster: the
        General Manager and the operations manager, who give their own orders, and whoever only
        watches, who gives none."""
        Users = self.env['res.users']
        users = Users._retail_general_managers() | Users._retail_operations_managers()
        return self.env['hr.employee'].sudo().with_context(active_test=False).search(
            [('user_id', 'in', users.ids)]).ids + watch_only_employee_ids(self.env)

    def _retail_check_orderer(self, orderer_ids):
        """The same rule as the entry screens, for a create or write that does not come through
        them -- HR and operations have write access to this model over RPC. The screens write
        under sudo after their own, fuller check, so the system acting is let through.

        Takes every orderer of the call at once: a long 'Repeat until' backfill creates tens of
        thousands of rows naming one orderer, and the lookups here must not run per row."""
        orderer_ids = set(orderer_ids) - {False, None}
        if self.env.su or not orderer_ids:
            return
        refused = orderer_ids & set(self._retail_protected_orderer_ids())
        # Naming yourself is what the GM and operations do, but a watcher keeps whatever HR or
        # operations group they had, and must not become an orderer that way either.
        me = self.env.user._retail_own_employee()
        if me and me.id not in watch_only_employee_ids(self.env):
            refused.discard(me.id)
        if refused:
            raise UserError(_(
                "%(name)s can only be named as ordering a roster by themselves.",
                name=self.env['hr.employee'].sudo().browse(min(refused)).name))
        # HR and operations name themselves, as every entry screen does, or somebody from HR.
        if any(self.env.user.has_group(g) for g in self._override_groups):
            outside = orderer_ids - set(self._retail_hr_orderers().ids) - {me.id}
            if outside:
                raise UserError(_("%(name)s cannot be named as ordering this roster: name somebody "
                                  "from HR.",
                                  name=self.env['hr.employee'].sudo().browse(min(outside)).name))

    @api.model
    def _retail_hr_orderers(self):
        """HR's own people, whom HR and operations name under «Ordered by»: the employee of an
        active, internal HR user who is not a system account. The protected orderers are the
        caller's to take out (_retail_protected_orderer_ids)."""
        users = self.env.ref('hr.group_hr_user').sudo().all_user_ids.filtered(
            lambda u: u.active and not u.share and not u._is_system())
        return self.env['hr.employee'].sudo().search(
            [('user_id', 'in', users.ids), ('active', '=', True)])

    _employee_day_unique = models.Constraint(
        'unique (employee_id, date)',
        "This employee already has a shift assigned on that day.",
    )

    @api.constrains('shift_type_id', 'is_rest', 'other_shift_type_ids')
    def _check_has_an_answer(self):
        for line in self:
            if line.is_rest and (line.shift_type_id or line.other_shift_type_ids):
                raise ValidationError(_(
                    "A rest day has no shift. Either clear the shift or untick rest."))
            if line.shift_type_id and line.shift_type_id in line.other_shift_type_ids:
                raise ValidationError(_("A day's other shifts are other than its first shift."))
            if not line.is_rest and not line.shift_type_id:
                raise ValidationError(_(
                    "Choose a shift, or tick rest. An empty row says nothing, and the attendance "
                    "engine cannot tell it apart from a day nobody filled in."))

    @api.depends('employee_id', 'date', 'shift_type_id', 'is_rest')
    def _compute_display_name(self):
        for line in self:
            what = _('Rest') if line.is_rest else (line.shift_type_id.display_name or '')
            line.display_name = "%s - %s - %s" % (line.employee_id.name or '', line.date or '', what)

    # ------------------------------------------------------------------ who was in charge

    @api.model
    def _retail_shift_supervisor(self, branch, moment):
        """Who was in charge of `branch` at `moment` (naive UTC): (employee, roster row).

        a violation on the shift is booked to whoever was supervising it --
        the branch manager by day, the night manager by night -- as the roster says. Yesterday's
        rows count too, because a night shift that began then is still running after midnight.
        When two marked shifts overlap (a handover), the one that began last is in charge.
        Falls back to the branch's own manager, with no row, when nobody is marked -- unless that
        manager has left by then, when it is nobody: the department keeps a leaver as its manager
        until somebody is appointed, and a violation was booked on a person already gone.
        """
        Employee = self.env['hr.employee'].sudo()
        tz = self.env['hr.department']._retail_roster_timezone()
        local = moment.replace(tzinfo=timezone.utc).astimezone(tz)
        rows = self.sudo().search([
            ('department_id', 'child_of', branch.id),
            ('is_shift_supervisor', '=', True), ('is_rest', '=', False),
            ('date', 'in', [local.date(), local.date() - timedelta(days=1)]),
        ])
        best, best_start = self.browse(), None
        for row in rows:
            if not row.employee_id._retail_employed_on(row.date):
                continue
            start, end = Employee._retail_shift_window(row.shift_type_id, row.date, tz)
            if start <= local < end and (best_start is None or start > best_start):
                best, best_start = row, start
        if best:
            return best.employee_id, best
        manager = branch.sudo().manager_id
        if manager and not (manager.active and manager._retail_employed_on(local.date())):
            manager = Employee.browse()
        return manager, self.browse()

    # ------------------------------------------------------------------ the period

    @api.model
    def _snap_to_saturday(self, day):
        # Python's weekday: Monday is 0, Saturday is 5. Stepping back (weekday + 2) % 7 days lands
        # on the Saturday at or before `day`.
        return day - timedelta(days=(day.weekday() + 2) % 7)

    @api.model
    def _week_starts(self, start, until):
        """The Saturdays a run writes -- just the one when no end date was given."""
        if not until:
            return [start]
        if until < start:
            raise UserError(_(
                "The end date %(end)s falls before %(start)s, the Saturday this week begins on, "
                "so there is no period to write.",
                end=until.strftime('%Y-%m-%d'), start=start.strftime('%Y-%m-%d')))
        weeks = []
        # Deliberately not named cursor or cr: Odoo works out the language for a translated
        # string by inspecting this frame for a local by those names and treating it as a
        # database cursor, so a date called cursor turns every UserError raised here into an
        # AssertionError from deep inside the translation machinery. Caught by a test.
        week = start
        while week <= until:
            weeks.append(week)
            if len(weeks) > MAX_WEEKS:
                raise UserError(_(
                    "That end date covers more than %(max)s weeks. Check the year on it -- and if "
                    "the span really is that long, enter it in a few passes so you can see what "
                    "each one wrote.", max=MAX_WEEKS))
            week += timedelta(days=7)
        return weeks

    # ------------------------------------------------------------------ writing days

    @api.model
    def _write_days(self, employees, days, overwrite=True, ordered_by=None, defer_pairing=False,
                    enforce_week_lock=False, override_reason=None, supervisors=None):
        """Write (date, shift, is_rest) for every employee, updating rows that already exist.

        One read for the whole span instead of a query per employee per day. Over a couple of
        years times a branch's staff, that is the difference between a screen that returns and one
        that times out.

        `defer_pairing` is for a span of several weeks: it un-parks thousands of scans at once.
        They are still released -- see the model -- but rebuilding attendances from them is left
        to the quarter-hourly cron that exists for exactly that, rather than run inside the
        request that saved the roster. A single week stays immediate, which is what makes a
        correction visible the moment it is made.

        `enforce_week_lock` is set by the two wizards a person actually enters a roster through,
        never by a bare call: see _retail_check_week_lock for why the model itself defaults
        to trusting the caller. `override_reason` is what a caller passing it must have already
        collected from HR or operations.

        `supervisors`, when given, marks which of `employees` supervise their shifts on these
        days; everybody else written is unmarked. None leaves the mark alone.

        Returns how many rows were added, updated and left untouched.
        """
        return self._write_plan(
            [(employee, day, shift, rest,
              None if supervisors is None else (not rest and employee in supervisors))
             for day, shift, rest in days for employee in employees],
            overwrite=overwrite, ordered_by=ordered_by, defer_pairing=defer_pairing,
            enforce_week_lock=enforce_week_lock, override_reason=override_reason)

    @api.model
    def _write_plan(self, plan, overwrite=True, ordered_by=None, defer_pairing=False,
                    enforce_week_lock=False, override_reason=None):
        """_write_days for a plan that differs person by person and day by day: `plan` is
        [(employee, date, shift, is_rest, supervises[, others])], `supervises` None to leave the
        mark alone, `others` the day's other shifts (a recordset, empty for none) and the other
        shifts left alone when it is not given.
        The shift entry screen writes a week this way; _write_days is the same
        plan with one shift for everybody.

        Rows already there are updated, the rest created, each set of equal values in one write."""
        if not plan:
            return {'created': 0, 'updated': 0, 'skipped': 0}
        employee_ids = {employee.id for employee, *_rest in plan}
        dates = [day for _employee, day, *_rest in plan]
        existing = self.search([
            ('employee_id', 'in', list(employee_ids)),
            ('date', '>=', min(dates)),
            ('date', '<=', max(dates)),
        ])
        already = {(line.employee_id.id, line.date): line.id for line in existing}

        to_create = []
        to_write = {}
        skipped = 0
        for employee, day, shift, rest, supervises, *more in plan:
            others = (() if rest else tuple(sorted(more[0].ids))) if more else None
            values = (False if rest else shift.id, bool(rest), supervises, others)
            line_id = already.get((employee.id, day))
            if line_id:
                if not overwrite:
                    skipped += 1
                    continue
                to_write.setdefault(values, []).append(line_id)
            else:
                row = {
                    'employee_id': employee.id,
                    'date': day,
                    'shift_type_id': values[0],
                    'is_rest': values[1],
                }
                if others:
                    row['other_shift_type_ids'] = [Command.set(list(others))]
                if supervises is not None:
                    row['is_shift_supervisor'] = supervises
                if ordered_by:
                    row['ordered_by_id'] = ordered_by.id
                if override_reason:
                    row['retail_lock_override_reason'] = override_reason
                to_create.append(row)

        target = self
        if defer_pairing:
            target = target.with_context(retail_defer_pairing=True)
        if enforce_week_lock:
            target = target.with_context(retail_enforce_week_lock=True)
        created = updated = 0
        if to_create:
            target.create(to_create)
            created = len(to_create)
        for (shift_id, is_rest, supervises, others), ids in to_write.items():
            changes = {'shift_type_id': shift_id, 'is_rest': is_rest}
            if others is not None or is_rest:
                changes['other_shift_type_ids'] = [Command.set(list(others or ()))]
            if supervises is not None:
                changes['is_shift_supervisor'] = supervises
            if ordered_by is not None:
                # An updated row carries the newest order, and nobody's rather than the last one's
                # when the account that changed it has no employee.
                changes['ordered_by_id'] = ordered_by.id
            if override_reason:
                changes['retail_lock_override_reason'] = override_reason
            target.browse(ids).write(changes)
            updated += len(ids)
        return {'created': created, 'updated': updated, 'skipped': skipped}

    # ------------------------------------------------------------------ bulk entry

    @api.model
    def _fill_week(self, employees, monday, shift_type, rest_dayofweek=None):
        """Assign one shift to a whole week for several employees at once.

        The weekly conversation with a branch manager settles on 'these people, this shift, this
        week', so that is the shape HR should be able to enter in one action rather than as
        forty-two individual rows.

        Existing rows are updated, not duplicated -- re-running after a correction is safe.
        """
        created = updated = 0
        for offset in range(7):
            day = monday + timedelta(days=offset)
            is_rest = rest_dayofweek is not None and str(day.weekday()) == str(rest_dayofweek)
            for employee in employees:
                existing = self.search(
                    [('employee_id', '=', employee.id), ('date', '=', day)], limit=1)
                values = {
                    'shift_type_id': False if is_rest else shift_type.id,
                    'is_rest': is_rest,
                }
                if existing:
                    existing.write(values)
                    updated += 1
                else:
                    self.create(dict(values, employee_id=employee.id, date=day))
                    created += 1
        return {'created': created, 'updated': updated}

    # ------------------------------------------------------------------ fixed-shift departments

    @api.model
    def _retail_rejudge_fixed_shift_days(self):
        """Judge again, once, the days of anybody on a fixed shift who had roster rows.

        Those rows were entered through the week grid, which offered Administration like a
        branch, and they won over its 9 to 5. They now count for nothing
        (_retail_expected_shift), and are left where they are: a closed month keeps the
        figures it closed on, and the rebuild below leaves closed months alone the same way.
        """
        marker = 'ar_attendance.fixed_shift_days_rejudged'
        parameters = self.env['ir.config_parameter'].sudo()
        if parameters.get_param(marker):
            return
        fixed = self.env['retail.branch.policy'].sudo().search(
            [('shift_policy', '=', 'fixed')]).department_id
        employees = self.env['hr.employee'].sudo().with_context(active_test=False).search(
            [('department_id', 'child_of', fixed.ids)]) if fixed else self.env['hr.employee']
        rows = self.sudo().search([('employee_id', 'in', employees.ids)], order='date')
        if rows:
            self.env['retail.attendance.day'].sudo()._cron_build_days(
                employee_ids=rows.employee_id.ids, date_from=rows[0].date,
                date_to=fields.Date.context_today(self))
        parameters.set_param(marker, fields.Date.context_today(self).isoformat())

    @api.model
    def _retail_repeat_week(self, department, source_week, target_week):
        """A branch whose roster repeats (hr.department.retail_roster_repeats): the week at
        `source_week`, day by day, written again for `target_week` -- the same shift, the same day
        off and the same supervisor mark, under the same order -- for whoever has nothing at all in
        the target week yet. Entered rows, not placeholders: the branch said the week repeats.

        Only what somebody planned is repeated, never a copy, and nobody is put back on a week they
        no longer work. A week the branch has a draft of is the branch's to approve,
        and is left to it. Returns how many rows were written."""
        Week = self.env['retail.roster.week']
        week = Week._retail_get(department, target_week)
        if week.plan:
            return 0
        source = self.sudo().search([
            ('department_id', 'child_of', department.id),
            ('date', '>=', source_week), ('date', '<', source_week + timedelta(days=7)),
            ('is_temporary', '=', False),
        ])
        if not source:
            return 0
        taken = {row.employee_id.id for row in self.sudo().search([
            ('employee_id', 'in', source.employee_id.ids),
            ('date', '>=', target_week), ('date', '<', target_week + timedelta(days=7)),
        ])}
        shift = target_week - source_week
        values = []
        for row in source:
            day = row.date + shift
            employee = row.employee_id
            if employee.id in taken or not (employee.active and employee._retail_employed_on(day)):
                continue
            values.append({
                'employee_id': employee.id, 'date': day,
                'shift_type_id': False if row.is_rest else row.shift_type_id.id,
                'is_rest': row.is_rest, 'is_shift_supervisor': row.is_shift_supervisor,
                'other_shift_type_ids': [Command.set(row.other_shift_type_ids.ids)],
                'ordered_by_id': row.ordered_by_id.id,
            })
        if values:
            self.sudo().with_context(retail_system_write=True).create(values)
            if week.state != 'approved':
                Week._retail_stamp(department, target_week, origin='repeat')
        return len(values)

    # ------------------------------------------------------------------ closing the loop

    @api.model_create_multi
    def create(self, vals_list):
        for vals in vals_list:
            if vals.get('date'):
                self._retail_check_week_lock([fields.Date.to_date(vals['date'])], vals)
        self._retail_check_orderer(vals.get('ordered_by_id') for vals in vals_list)
        lines = super().create(vals_list)
        lines._repair_punches_waiting_on_a_shift()
        lines._recalculate_days(lines.employee_id, lines.mapped('date'))
        return lines

    def write(self, vals):
        # The supervisor mark freezes with the week too: it decides who carries a violation on
        # that shift, and moving it afterwards would move the blame.
        self._retail_check_orderer([vals.get('ordered_by_id')])
        # A day moved onto one of its other shifts: that shift is now the first, and no longer
        # an other one -- every writer that names only the shift (a change request, a week
        # written whole) would otherwise trip the constraint below.
        if vals.get('shift_type_id') and 'other_shift_type_ids' not in vals:
            vals = dict(vals, other_shift_type_ids=[Command.unlink(vals['shift_type_id'])])
        if {'shift_type_id', 'other_shift_type_ids', 'is_rest', 'date', 'is_shift_supervisor'} \
                & set(vals):
            dates = self.mapped('date') + (
                [fields.Date.to_date(vals['date'])] if vals.get('date') else [])
            self._retail_check_week_lock(dates, vals)
            # An edit that actually changes the plan is the branch confirming it -- HR and
            # operations are the only ones who can even reach this point on a started week, and
            # the system's own copy-forward passes its own context flag, so anything else landing
            # here is a real correction and the placeholder it replaces is no longer a placeholder.
            if not self.env.context.get('retail_system_write'):
                vals.setdefault('is_temporary', False)
        result = super().write(vals)
        if {'shift_type_id', 'other_shift_type_ids', 'is_rest', 'date'} & set(vals):
            self._repair_punches_waiting_on_a_shift()
            self._recalculate_days(self.employee_id, self.mapped('date'))
        return result

    def unlink(self):
        self._retail_check_week_lock(self.mapped('date'))
        employees, dates = self.employee_id, self.mapped('date')
        result = super().unlink()
        self._recalculate_days(employees, dates)
        return result

    @api.model
    def _recalculate_days(self, employees, dates):
        """Judge the days again as soon as the roster changes, not at the next scheduled run.

        The lateness and the deduction on a day are worked out against the shift the roster gives
        it, so a roster entered or corrected afterwards changes the answer. Left to the hourly
        rebuild, whoever has just filled in the week would look at last week's days
        still saying "not rostered" for up to an hour and reasonably conclude that it had not
        worked.

        From the day before the earliest change to the end of that financial month, not just the
        days that changed: whether a day spends the permission balance or becomes a violation
        depends on what the earlier days of the month already used, so a day that moves changes the
        ones after it.

        A range fill (a branch newly connected, arriving with its history) is left to the scheduled
        run, for the reason given on `_repair_punches_waiting_on_a_shift`.
        """
        dates = [day for day in dates if day]
        if not employees or not dates or self.env.context.get('retail_defer_pairing'):
            return
        # To the end of the FINANCIAL month (the 20th), not the calendar one: the permission
        # balance and the violation ladder are counted from the 21st to the 20th, so a change on
        # the 25th moves every day up to the next 20th -- stopping at the 1st left those judged
        # against the old count.
        self.env['retail.attendance.day']._retail_rejudge_from(
            employees, min(dates), max(dates))

    def _repair_punches_waiting_on_a_shift(self):
        """Re-pair the scans that were parked because this day had no shift.

        Without this, filling in a forgotten roster entry fixes nothing. Pairing only ever looks at
        punches in the `matched` state, and a scan refused for having no shift is sitting in
        `review` -- so the day would keep its verdict of "not rostered" for ever, and HR would have
        corrected the cause without touching the consequence.

        Driven from the model rather than from a button, for the same reason enrolment is: the
        roster is written from the wizard, from the list view, from an import and from the API, and
        a repair that only runs on one of those paths is a repair that mostly does not run.
        """
        Punch = self.env['retail.attendance.punch'].sudo()
        employees = self.mapped('employee_id')
        dates = [line.date for line in self if line.date]
        if not employees or not dates:
            return

        # A shift may reach a day either side of its own date, so the window is widened rather
        # than being exactly the rostered day.
        start = fields.Datetime.to_datetime(min(dates)) - timedelta(days=1)
        end = fields.Datetime.to_datetime(max(dates)) + timedelta(days=2)
        unwound = self._unwind_guessed_pairs(employees, start, end)
        waiting = Punch.search([
            ('employee_id', 'in', employees.ids),
            ('state', '=', 'review'),
            ('attendance_id', '=', False),
            ('punch_time', '>=', start),
            ('punch_time', '<=', end),
        ])
        # The scans just unwound need pairing again as much as the parked ones do -- returning
        # because nothing was parked would leave a corrected day with no attendance at all.
        if not waiting and not unwound:
            return
        waiting.write({'state': 'matched', 'error_message': False, 'pairing_warning': False})

        if self.env.context.get('retail_defer_pairing'):
            # A range fill -- a branch newly connected, arriving with years of history at once --
            # releases thousands of scans in one go. Releasing them is one cheap write and still
            # happens above, so no scan is left claiming it has no shift; building attendances out
            # of them is the expensive half, and the quarter-hourly cron exists to do exactly that.
            # Running it inline would put a multi-minute rebuild inside the request that saved the
            # roster, and the roster would appear to fail when only the rebuild had timed out.
            return

        Punch._cron_build_attendances(employee_ids=employees.ids)

    @api.model
    def _retail_unwindable(self, attendances):
        """The attendances among these that only the engine decided, so may be taken apart and
        paired again: not confirmed by hand, no overtime somebody put forward or decided, no
        overtime a confirmed payslip paid, nothing in a closed month."""
        attendances = attendances.sudo()
        if not attendances:
            return attendances
        days = [a.retail_shift_day for a in attendances if a.retail_shift_day]
        closed = self.env['retail.attendance.day'].sudo().search([
            ('employee_id', 'in', attendances.employee_id.ids), ('is_closed', '=', True),
            ('date', 'in', days),
        ]) if days else self.env['retail.attendance.day']
        closed_days = {(day.employee_id.id, day.date) for day in closed}
        settled = attendances._retail_overtime_restamp_excluded()
        return attendances.filtered(
            lambda a: not a.retail_manually_confirmed
            and a.retail_overtime_state not in DECIDED_OVERTIME_STATES
            and a not in settled
            and (a.employee_id.id, a.retail_shift_day) not in closed_days)

    @api.model
    def _unwind_guessed_pairs(self, employees, start, end):
        """Take apart the attendances the engine paired in this window before the roster said
        which shift they belonged to, so they are paired again against it.

        Releasing only the scans in `review` was not enough. A scan already paired stays paired,
        and a pair made without the roster is often wrong in a way that pushes the scans after it
        out of step: an evening worker's 02:00 check-out paired with the same day's 17:08 arrival
        (a "15.1 hour shift"), leaving that night's real 02:02 check-out to be measured against the
        next evening and sent to review as "outside the shift". Entering the roster afterwards
        released the 02:02 scan and nothing else, so it was paired wrongly a second time.

        Only what the engine guessed is taken apart. An attendance HR confirmed by hand, one whose
        overtime somebody has put forward or decided, and anything in a closed month are left
        exactly as they are. Every scan of an unwound pair is released -- the partner too, even
        when it falls just outside the window -- so nothing is left half-paired.
        """
        Punch = self.env['retail.attendance.punch'].sudo()
        paired = Punch.search([
            ('employee_id', 'in', employees.ids),
            ('state', '=', 'processed'),
            ('attendance_id', '!=', False),
            ('punch_time', '>=', start),
            ('punch_time', '<=', end),
        ])
        attendances = paired.attendance_id
        if not attendances:
            return Punch
        unwound = self._retail_unwindable(attendances)
        if not unwound:
            return Punch
        scans = Punch.search([('attendance_id', 'in', unwound.ids)])
        scans.write({'attendance_id': False, 'state': 'matched',
                     'error_message': False, 'pairing_warning': False})
        unwound.unlink()
        return scans
