from datetime import datetime, time, timedelta
from zoneinfo import ZoneInfo

from odoo import _, api, fields, models

from .clock import format_clock


class HrEmployee(models.Model):
    """Bridge between an employee gaining a badge number and the terminal that reported it.

    Matching is on the pair (device, number), so a badge number by itself is not enough to enrol
    anybody -- which is the whole point of retail.device.enrolment. But the ordinary
    "create employee" route only knows the number, because it is the standard hr.employee form
    with barcode pre-filled. This closes that gap without reintroducing the ambiguity:

    * If the action that opened the form said which terminal the number came from
      (`retail_enrol_device_id` in the context), enrol against that terminal. No guessing.
    * Otherwise, look at the punches still waiting under that number. If they all come from one
      terminal, the pairing is unambiguous and the enrolment is created. If they come from two or
      more, it is genuinely unknowable which person this is, so nothing happens and the punches
      stay in the unknown list for the linking wizard, which asks per terminal.

    The second case is the important one. The obvious implementation -- enrol this employee on
    every terminal reporting that number -- is precisely the bug this model was written to fix,
    dressed up as a convenience.
    """
    _inherit = 'hr.employee'

    # Change 2: the shifts this person may work, set once by HR. Replaces the branch's list
    # (retail.branch.policy.allowed_shift_type_ids) when set.
    retail_allowed_shift_type_ids = fields.Many2many(
        'retail.shift.type', 'retail_employee_allowed_shift_rel', 'employee_id',
        'shift_id', string="Allowed Shifts", groups='hr.group_hr_user',
        help="Shifts this employee may work besides the planned one. Empty: the branch's list.")

    unmatched_punch_count = fields.Integer(
        compute='_compute_unmatched_punch_count',
        string="Waiting Punches",
        help="Punches recorded under this employee's badge number that are still unattached, "
             "because no terminal enrolment names them yet.",
    )
    enrolment_ids = fields.One2many(
        'retail.device.enrolment', 'employee_id', string="Terminal Enrolments",
        help="Which number this employee is enrolled under on each terminal. One person may be "
             "enrolled on several terminals under different numbers.",
    )
    enrolment_count = fields.Integer(compute='_compute_enrolment_count')

    # ------------------------------------------------------------------ today's device activity
    #
    # A live indicator read straight from the raw punch table, with no relationship whatsoever to
    # hr.attendance. It exists because the two questions are genuinely different and were being
    # confused:
    #
    #   "is this person in the building right now?" <- this, from raw scans, immediate
    #   "how many hours did they work?" <- hr.attendance, from paired scans, official
    #
    # Attendance records are only created when a shift closes, so somebody who scanned in this
    # morning and has not left has no attendance record yet and shows as absent. That is correct
    # for payroll and useless for a supervisor looking at the floor. These fields answer the
    # supervisor without touching the payroll figure.
    #
    # Deliberately not stored: it is a view of right now, and a stored copy would go stale between
    # the punch arriving and whatever recomputed it.

    punch_activity_today = fields.Selection(
        [('none', "No device punch today"),
         ('seen', "Punched today"),
         ('in', "Present now")],
        compute='_compute_punch_activity_today',
        search='_search_punch_activity_today',
        string="Today's Device Activity",
        help="Whether this employee's badge was read by a terminal today. This is live device "
             "activity, NOT the official attendance status: it is taken from the raw punches "
             "before any pairing, and must not be used for pay, absence or discipline decisions. "
             "Use the attendance records for those.",
    )
    last_punch_today = fields.Datetime(
        compute='_compute_punch_activity_today',
        string="Last Punch Today",
        help="The most recent time a terminal read this employee's badge today.",
    )
    punch_count_today = fields.Integer(
        compute='_compute_punch_activity_today',
        string="Punches Today",
    )
    # The first scan against the shift's start, past the branch's grace. The judged day's own rule:
    # whole minutes, strictly past the grace, and a first-half errand excuses the arrival.
    punch_late_minutes_today = fields.Integer(
        compute='_compute_punch_activity_today',
        string="Minutes Late Today",
    )
    punch_activity_label = fields.Char(
        compute='_compute_punch_activity_today',
        string="Today's Activity",
        help="A short summary of today's device activity, for display.",
    )

    # Some people genuinely have no finger on any terminal, and it is a decision rather than an
    # oversight: the operations manager who spends the day moving between branches, the six staff
    # HR's own sheet marks "مكان العمل في الفروع فقط على قوة الادارة بدون كود", the acting branch
    # manager whose row says "لا يوجد له بصمة". Their card said "not linked to any terminal", which
    # is a to-do list item, so it asked somebody to fix a thing that was already right -- every
    # day, forever. This is the difference between the two, said once by the person who knows.
    # HR's field: on hr.employee alone, with no hr.employee.public twin, so without groups any
    # screen reading employees through the public model (Time Off's overview) asked for it and
    # raised for everybody outside HR. The board reads it in sudo.
    no_fingerprint_expected = fields.Boolean(
        string="No Fingerprint Expected", groups='hr.group_hr_user',
        help="Tick for an employee who has no fingerprint: not enrolled on any terminal, and not "
             "judged by one. A day without a scan is no absence and a scan is no lateness; HR "
             "records their absences as leave or a deduction.",
    )
    # Sales reps work outside and scan in once a day: any scan of the day is the day, present in
    # full -- never a forgotten punch, never late. A working day with no scan at all is judged like
    # anybody's.
    retail_check_in_only = fields.Boolean(
        string="Check-in Only", groups='hr.group_hr_user',
        help="One scan a day is the day: present in full, no forgotten punch, no lateness. A "
             "working day with no scan at all is still an absence.")
    # The same answer as a choice on the Work tab, asked when the employee is set up.
    retail_fingerprint_mode = fields.Selection(
        [('linked', "Linked to a terminal"), ('check_in', "Check-in only"),
         ('none', "No fingerprint")],
        string="Fingerprint", groups='hr.group_hr_user',
        compute='_compute_retail_fingerprint_mode',
        inverse='_inverse_retail_fingerprint_mode',
        help="No fingerprint: a day without a scan is no absence and a scan is no lateness; HR "
             "records their absences as leave or a deduction. Check-in only: one scan a day is "
             "the day, present in full; a working day with no scan is an absence.")

    @api.depends('no_fingerprint_expected', 'retail_check_in_only')
    def _compute_retail_fingerprint_mode(self):
        for employee in self:
            employee.retail_fingerprint_mode = (
                'none' if employee.no_fingerprint_expected
                else 'check_in' if employee.retail_check_in_only else 'linked')

    def _inverse_retail_fingerprint_mode(self):
        for employee in self:
            employee.no_fingerprint_expected = employee.retail_fingerprint_mode == 'none'
            employee.retail_check_in_only = \
                employee.retail_fingerprint_mode == 'check_in'

    # The shift, on the employee record rather than only inside the attendance screens. "Is this
    # person here?" and "were they supposed to be?" are asked in the same breath and used to live
    # two menus apart, so the answer to the second was normally guessed. It is a plain read of the
    # same resolution the lateness engine uses -- roster first, then the branch's fixed shift, and
    # nothing invented when nobody has said -- so the form and the deduction cannot end up quoting
    # different hours for one day. Not stored and deliberately not put on any list view: it costs a
    # roster lookup per employee, and the board already has the badge, which is the cheap version of
    # the same answer.
    shift_today_label = fields.Char(
        compute='_compute_shift_today_label',
        string="Today's Shift",
        help="The shift this employee is expected on today, resolved the same way the lateness "
             "calculation resolves it. 'Not rostered' is a real answer and is left as one: an "
             "employee nobody has scheduled is not measured against an invented shift.",
    )

    # 'lang' is not decoration. The label is built with _ at compute time, so without it the English
    # string computed for the first reader is cached and handed to every other language.
    @api.depends_context('lang', 'uid')
    def _compute_punch_activity_today(self):
        """One query for the whole board.

        The kanban asks for this on every card at once, so a per-employee search would turn a
        board of two hundred people into two hundred queries. Employees with no punch today are
        filled in first and then overwritten, so nobody is left unset -- an unset compute raises
        rather than rendering.
        """
        for employee in self:
            employee.punch_activity_today = 'none'
            employee.last_punch_today = False
            employee.punch_count_today = 0
            employee.punch_late_minutes_today = 0
            employee.punch_activity_label = _("No punch today")

        if not self.ids:
            return

        tz = self._punch_activity_timezone()
        # Midnight where the employee actually is, converted back to the UTC the punches are
        # stored in. Using the server's midnight would cut the day in the wrong place.
        local_midnight = datetime.combine(datetime.now(tz).date(), time.min, tzinfo=tz)
        since = local_midnight.astimezone(ZoneInfo('UTC')).replace(tzinfo=None)

        Punch = self.env['retail.attendance.punch'].sudo()
        grouped = Punch._read_group(
            [('employee_id', 'in', self.ids),
             ('punch_time', '>=', since),
             ('state', '!=', 'error')],
            ['employee_id'],
            ['__count', 'punch_time:min', 'punch_time:max'],
        )
        # Keyed by id, and then iterated over `self`, which is not a stylistic choice. _read_group
        # ran on a sudo model, so the records it hands back live in the SUDO environment. Assigning
        # a computed field on one of those fills the sudo cache and leaves the record in `self`'s
        # own environment holding the value set above -- so the badge read correctly for the
        # superuser, whose environment happened to be the same one, and told every real user "no
        # punch today" no matter who had scanned. Nothing raised, nothing was logged, and the only
        # way to see it was to read the field as somebody other than root.
        by_employee = {employee.id: (count, first, latest)
                       for employee, count, first, latest in grouped}
        # The shift note needs each scanner's policy and roster: read once for all of them, not
        # once per card (a board of fifty scanners was two hundred queries).
        punched = self.filtered(lambda e: e.id in by_employee)
        today = local_midnight.date()
        policies = self.env['retail.branch.policy']._retail_policies_by_department(
            punched.department_id)
        rosters = self._retail_rosters(punched, today - timedelta(days=1), today)
        excused = set(self.env['retail.attendance.mission'].sudo().search(
            [('employee_id', 'in', punched.ids), ('date_from', '<=', today),
             ('date_to', '>=', today), ('state', '=', 'recorded'),
             ('half_period', '=', 'first_half')]).employee_id.ids)
        in_force = {}
        seen = self.browse(())
        for employee in self:
            found = by_employee.get(employee.id)
            if not found:
                continue
            count, first, latest = found
            seen |= employee
            employee.last_punch_today = latest
            employee.punch_count_today = count
            local = latest.replace(tzinfo=ZoneInfo('UTC')).astimezone(tz)
            # An odd number of scans means the last one took them in. The terminal records scans
            # and not directions, so this is the only reading the evidence supports -- and it is
            # the same one the pairing makes when it builds a day, which is why the badge and the
            # attendance record cannot end up telling two different stories about one morning.
            inside = count % 2 == 1
            employee.punch_activity_today = 'in' if inside else 'seen'
            arrived = first.replace(tzinfo=ZoneInfo('UTC')).astimezone(tz)
            label = (
                _("Present - since %(time)s", time=format_clock(self.env, local)) if inside
                else _("In %(first)s - out %(last)s", first=format_clock(self.env, arrived),
                       last=format_clock(self.env, local))
            )
            policy = policies.get(employee.department_id.id, self.env['retail.branch.policy'])
            employee_rosters = rosters.get(employee.id, {})
            late = 0 if employee.id in excused else employee._punch_late_minutes(
                arrived, policy=policy, rosters=employee_rosters, in_force=in_force)
            employee.punch_late_minutes_today = late
            if late:
                label = _("%(label)s - late %(minutes)s min", label=label, minutes=late)
            shift = employee._punch_activity_shift_note(
                local, policy=policy, rosters=employee_rosters, in_force=in_force)
            employee.punch_activity_label = "%s - %s" % (label, shift) if shift else label

        # Everyone left over has no scan today, and "no scan" has three different meanings that
        # look identical on a card. Saying which one it is here is the whole difference between a
        # board a supervisor can act on and one they learn to distrust.
        (self - seen)._explain_missing_punch(since)

    def _punch_late_minutes(self, arrived, policy=None, rosters=None, in_force=None):
        """Minutes the first scan of the day came after the shift began, past the branch's grace;
        0 on time, and 0 with no shift set -- nobody is late against a shift nobody assigned."""
        self.ensure_one()
        shift_day, shift, _reason = self._retail_shift_day_for(
            arrived, policy=policy, rosters=rosters, in_force=in_force)
        # A scan closing last night's shift is the end of that day, not a late start to this one.
        if not shift or shift_day != arrived.date():
            return 0
        start, _end = self._retail_shift_window(shift, shift_day, arrived.tzinfo)
        minutes = int((arrived - start).total_seconds() // 60)
        grace = policy.grace_minutes if policy else 0
        return minutes if minutes > grace else 0

    def _punch_activity_shift_note(self, local_dt, policy=None, rosters=None, in_force=None):
        """Which shift the person is being seen against, in the words the branch uses.

        Resolved only for the people who actually punched -- normally a handful out of the board --
        because it costs a roster lookup each, and the one-query rule above exists so that a board
        of two hundred cards does not become two hundred queries.

        An employee nobody has rostered gets no shift and is told so. Filling one in would be the
        same mistake the lateness engine refuses to make: a person measured against a shift nobody
        assigned them.
        """
        self.ensure_one()
        shift_day, shift, _reason = self._retail_shift_day_for(
            local_dt, policy=policy, rosters=rosters, in_force=in_force)
        if not shift:
            return _("no shift set for today")
        start, end = self._retail_shift_window(shift, shift_day, local_dt.tzinfo)
        # The hours, not the shift's name. Every shift here is already named after its own hours
        # ("الإدارة 09:00-17:00"), so printing both put the same times on the badge three times
        # over. The window is also the computed one, which is what a shift crossing midnight
        # actually resolves to.
        return _(
            "shift %(start)s-%(end)s",
            start=format_clock(self.env, start),
            end=format_clock(self.env, end),
        )

    @api.depends_context('lang')
    def _compute_shift_today_label(self):
        tz = self._punch_activity_timezone()
        today = datetime.now(tz).date()
        for employee in self:
            shift, reason = employee._retail_expected_shift(today)
            if reason == 'rest':
                employee.shift_today_label = _("Rest day")
            elif not shift:
                employee.shift_today_label = (
                    _("The branch has no attendance policy yet") if reason == 'nopolicy'
                    else _("Not rostered for today"))
            else:
                start, end = employee._retail_shift_window(shift, today, tz)
                employee.shift_today_label = _(
                    "%(start)s-%(end)s (%(source)s)",
                    start=format_clock(self.env, start),
                    end=format_clock(self.env, end),
                    source=(_("from the roster") if reason == 'roster'
                            else _("the branch's fixed shift")),
                )

    def _explain_missing_punch(self, since):
        """Why there is no scan today: nobody came, nobody is enrolled, or nothing arrived.

        The three are not the same thing and only one of them is about the employee:

        * enrolled, and their terminal reported today -- they have not scanned. Their absence.
        * enrolled, and their terminal has said nothing since before today began -- the branch
          agent is down and nobody knows whether they came. Reading that card as an absence is
          how a working day gets marked against somebody because a PC in a branch was switched off.
        * enrolled nowhere -- their finger cannot produce a punch under any circumstances, so this
          card will read "no punch today" every day forever until somebody links them to a
          terminal. That is a setup task, not attendance, and it has to say so or it never gets done.
        """
        if not self:
            return
        enrolments = self.env['retail.device.enrolment'].sudo().search(
            [('employee_id', 'in', self.ids)])
        # sudo throughout: reading terminals is a device-administrator right, and this is a
        # supervisor's board. Unioning a sudo recordset into a plain empty one would carry the
        # plain environment forward and fail on last_seen for exactly the people who need it.
        Device = self.env['retail.biometric.device'].sudo()
        devices_by_employee = {}
        for enrolment in enrolments:
            current = devices_by_employee.get(enrolment.employee_id.id, Device)
            devices_by_employee[enrolment.employee_id.id] = current | enrolment.device_id

        for employee in self:
            devices = devices_by_employee.get(employee.id)
            if employee.sudo().no_fingerprint_expected and not devices:
                employee.punch_activity_label = _("No fingerprint (by decision)")
            elif not devices:
                employee.punch_activity_label = _("Not linked to any terminal")
            elif not any(device.last_seen and device.last_seen >= since for device in devices):
                employee.punch_activity_label = _("Nothing received from the branch terminal today")

    def _search_punch_activity_today(self, operator, value):
        """Make "who has not shown up yet" a filter rather than a reading exercise.

        The value is computed and not stored, so without this Odoo cannot filter on it at all --
        the same reason the key-status fields on the device carry a search method.
        """
        # Odoo 19 normalises `= 'seen'` on a selection into `in ['seen']` before a search method
        # ever sees it, so accepting only '=' rejects the very filter that produced it.
        negate = operator in ('!=', 'not in')
        if operator not in ('=', '!=', 'in', 'not in'):
            raise ValueError(_("Today's device activity can only be searched for equality."))
        # A string is one value; anything else iterable is a collection of them. Odoo passes its own
        # OrderedSet here, which is not hashable, so wrapping it in a set would raise.
        wanted_values = {value} if isinstance(value, str) else set(value)
        if not wanted_values <= {'none', 'seen', 'in'}:
            raise ValueError(_("Today's device activity is 'in', 'seen' or 'none'."))
        # There is only one axis to search on -- did a punch arrive today or not. 'in' and 'seen'
        # both mean it did; they differ only in whether the last one was an arrival, which is a
        # reading of the same punches, not a separate query. So the set collapses to that axis.
        asks_punched = bool(wanted_values & {'seen', 'in'})
        asks_none = 'none' in wanted_values
        if asks_punched == asks_none:
            # Both, or neither: not a filter. Let the caller have everybody (or nobody, negated).
            return [] if not negate else [('id', '=', False)]
        wanted = 'seen' if asks_punched else 'none'
        if negate:
            wanted = 'none' if wanted == 'seen' else 'seen'

        tz = self._punch_activity_timezone()
        local_midnight = datetime.combine(datetime.now(tz).date(), time.min, tzinfo=tz)
        since = local_midnight.astimezone(ZoneInfo('UTC')).replace(tzinfo=None)

        punched = self.env['retail.attendance.punch'].sudo()._read_group(
            [('punch_time', '>=', since), ('state', '!=', 'error'),
             ('employee_id', '!=', False)],
            ['employee_id'], ['__count'],
        )
        seen_ids = [employee.id for employee, _count in punched]
        if wanted == 'seen':
            return [('id', 'in', seen_ids)]
        # "not in" with an empty list matches everybody, which is the right answer here: if nobody
        # has punched, nobody has punched.
        return [('id', 'not in', seen_ids)]

    @api.model
    def _punch_activity_timezone(self):
        """The wall clock the branch reads, so that "today" means their today."""
        name = (self.env['ir.config_parameter'].sudo().get_param(
            'ar_attendance.timezone') or 'Africa/Cairo').strip()
        try:
            return ZoneInfo(name)
        except Exception:  # noqa: BLE001
            return ZoneInfo('Africa/Cairo')

    def action_view_punches_today(self):
        self.ensure_one()
        tz = self._punch_activity_timezone()
        local_midnight = datetime.combine(datetime.now(tz).date(), time.min, tzinfo=tz)
        since = local_midnight.astimezone(ZoneInfo('UTC')).replace(tzinfo=None)
        return {
            'type': 'ir.actions.act_window',
            'name': _("Today's Device Punches"),
            'res_model': 'retail.attendance.punch',
            'view_mode': 'list,form',
            'domain': [('employee_id', '=', self.id), ('punch_time', '>=', since)],
        }

    def _compute_enrolment_count(self):
        counts = dict(self.env['retail.device.enrolment']._read_group(
            [('employee_id', 'in', self.ids)], ['employee_id'], ['__count'],
        ))
        for employee in self:
            employee.enrolment_count = counts.get(employee, 0)

    def _compute_unmatched_punch_count(self):
        # Employees without a badge cannot own any waiting punch, and grouping on an empty value
        # would count every unmatched punch in the table against each of them.
        with_badge = self.filtered('barcode')
        counts = {}
        if with_badge:
            grouped = self.env['retail.attendance.punch'].sudo()._read_group(
                [('state', '=', 'unmatched'),
                 ('device_user_id', 'in', with_badge.mapped('barcode'))],
                ['device_user_id'], ['__count'],
            )
            counts = {code: count for code, count in grouped}
        for employee in self:
            employee.unmatched_punch_count = counts.get(employee.barcode, 0) if employee.barcode else 0

    def _enrol_from_badge(self):
        """Create the terminal enrolment implied by this employee's badge, when it is unambiguous.

        Only HR enrols. The enrolment is written as superuser, so the check is
        on who is asking: anybody else reaching a badge write -- through their own preferences, or
        a terminal named in the context they send -- would take over the scans on that number.
        """
        user = self.env.user
        if not (user._is_superuser() or user.has_group('hr.group_hr_user')):
            return
        Punch = self.env['retail.attendance.punch'].sudo()
        named_device = self.env.context.get('retail_enrol_device_id')

        for employee in self.filtered('barcode'):
            code = employee.barcode.strip()

            if named_device:
                devices = [named_device]
            else:
                # Only the terminals of the employee's own branch, walked up from their section as
                # the enrolment form does: every terminal numbers its staff from 1, and another
                # branch's 55 is somebody else. Somebody with no department yet has no branch to
                # check: the one terminal waiting on the number, as before.
                branch_ids = []
                department = employee.department_id
                while department:
                    branch_ids.append(department.id)
                    department = department.parent_id
                domain = [('state', '=', 'unmatched'), ('device_user_id', '=', code)]
                if branch_ids:
                    domain.append(('device_id.department_id', 'in', branch_ids))
                waiting = Punch.search(domain)
                devices = list(set(waiting.mapped('device_id').ids))
                if len(devices) != 1:
                    # Nothing waiting, or waiting on more than one terminal. Enrolling on all of
                    # them would hand one person several branches' attendance.
                    continue

            for device_id in devices:
                employee._retail_enrol(device_id, code,
                                           "Created automatically from the employee's badge number.")

    def _retail_enrol(self, device_id, code, note):
        """Enrol this employee on one terminal under `code`; an archived enrolment is reused."""
        self.ensure_one()
        Enrolment = self.env['retail.device.enrolment'].sudo()
        already = Enrolment.with_context(active_test=False).search(
            [('device_id', '=', device_id), ('device_user_id', '=', code)], limit=1)
        if already:
            # Archived means given back, usually by a leaver: the number is free.
            if not already.active:
                already.write({'employee_id': self.id, 'active': True})
            return
        Enrolment.create({'device_id': device_id, 'device_user_id': code,
                          'employee_id': self.id, 'note': note})

    def _enrol_from_terminal_number(self):
        """Enrol on the terminal a new employee was made from when its number could not become
        the badge, being another employee's badge already (see action_create_employee)."""
        device_id = self.env.context.get('retail_enrol_device_id')
        code = (self.env.context.get('retail_enrol_device_user_id') or '').strip()
        user = self.env.user
        if not (device_id and code) or not (user._is_superuser() or user.has_group('hr.group_hr_user')):
            return
        for employee in self.filtered(lambda e: not e.barcode):
            employee._retail_enrol(device_id, code,
                                       "Created from the terminal's number; the badge is another's.")

    @api.model_create_multi
    def create(self, vals_list):
        employees = super().create(vals_list)
        employees._enrol_from_badge()
        employees._enrol_from_terminal_number()
        return employees

    def write(self, vals):
        result = super().write(vals)
        if 'barcode' in vals:
            self._enrol_from_badge()
        return result

    # ------------------------------------------------------------------ the permission balance
    # Owner's rule: the employee's own card, and the permission screen itself, show what is left of
    # the monthly balance -- not just what a deduction line cost after the fact. Computed live from
    # the same helper the day engine charges against (_permission_minutes_used_in_month), so the
    # number on the card and the number that actually gates a lateness can never disagree. Not
    # stored: it changes with every lateness and every permission recorded, and a stored copy would
    # be another place to remember to invalidate.

    retail_permission_balance_minutes = fields.Integer(
        string="Monthly Permission Balance", compute='_compute_retail_permission_balance',
        help="The full monthly allowance from this branch's policy, in minutes -- 240 (4 hours) "
             "unless HR has set this branch differently.")
    retail_permission_used_minutes = fields.Integer(
        string="Used This Month", compute='_compute_retail_permission_balance',
        help="Spent so far in the current financial month (the 21st to the 20th), automatically "
             "by a lateness or early departure past the grace period, or by a permission recorded "
             "in advance -- both draw on the same balance.")
    retail_permission_left_minutes = fields.Integer(
        string="Permission Balance Left", compute='_compute_retail_permission_balance',
        help="What is left to spend before the next lateness becomes a violation instead.")
    retail_late_balance_left = fields.Integer(
        string="Lateness Balance Left", compute='_compute_retail_permission_balance',
        help="Half of the monthly balance is for lateness and half for permissions asked for. "
             "When one runs out the rest comes from the other, and pay is deducted only once "
             "both are spent.")
    retail_requested_balance_left = fields.Integer(
        string="Requested Permissions Balance Left",
        compute='_compute_retail_permission_balance',
        help="Half of the monthly balance is for lateness and half for permissions asked for. "
             "When one runs out the rest comes from the other, and pay is deducted only once "
             "both are spent.")
    retail_permission_renews_on = fields.Date(
        string="Balance Renews On", compute='_compute_retail_permission_balance',
        help="The balance resets to the full monthly allowance on this date -- the first day of "
             "the next financial month.")

    @api.depends('department_id')
    def _compute_retail_permission_balance(self):
        Day = self.env['retail.attendance.day'].sudo()
        today = fields.Date.context_today(self)
        date_from, date_to = self.env.company._retail_financial_month(today)
        # The whole board in two queries, not two per card: the same days
        # _permission_minutes_used_in_month counts -- through today, inside today's own month
        # (asked as "before tomorrow", the 20th read the next month's window and showed the whole
        # balance as unspent).
        policies = self.env['retail.branch.policy']._retail_policies_by_department(
            self.department_id)
        charged = Day._read_group([
            ('employee_id', 'in', self.ids), ('permission_used', '=', True),
            ('roster_unapproved', '=', False), ('date', '>=', date_from), ('date', '<=', today),
        ], ['employee_id', 'permission_requested'], ['permission_minutes_charged:sum']) \
            if self.ids else []
        used_by_id = {(employee.id, requested): minutes
                      for employee, requested, minutes in charged}
        for employee in self:
            policy = policies.get(employee.department_id.id)
            total = policy.permission_balance_minutes if policy else 0
            late = used_by_id.get((employee.id, False), 0)
            requested = used_by_id.get((employee.id, True), 0)
            used = late + requested
            late_used, requested_used = Day._retail_split_balance(total, late, requested)
            employee.retail_late_balance_left = total // 2 - late_used
            employee.retail_requested_balance_left = total // 2 - requested_used
            employee.retail_permission_balance_minutes = total
            employee.retail_permission_used_minutes = used
            employee.retail_permission_left_minutes = max(0, total - used)
            employee.retail_permission_renews_on = date_to + timedelta(days=1)

    def action_view_enrolments(self):
        self.ensure_one()
        return {
            'type': 'ir.actions.act_window',
            'name': _("Terminal Enrolments"),
            'res_model': 'retail.device.enrolment',
            'view_mode': 'list,form',
            'domain': [('employee_id', '=', self.id)],
            'context': {'default_employee_id': self.id},
        }
