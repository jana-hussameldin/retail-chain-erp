"""Scans that landed on the wrong person, put back on the right one.

At the Al-Na'am terminal number 60112 is Ali's. HR, linking it, picked Khaled by mistake, and from
to 11-15 Ali's scans landed on Khaled -- two of them already paired into attendance on
Khaled's 11-11 and 11-12. HR then pointed the number at Ali, which fixed every scan from then on
and none before it: a plain change of who holds a number moves nothing already matched, and that
is on purpose (retail.device.enrolment: a number passed to a new hire leaves the old owner's
history with the old owner). So the scans stayed on Khaled, and nothing HR could press moved them.

The owner's answer: -- not a fix for those two people,
a fix for everybody. A data review found other numbers whose scans sit on two people; some are the
same mistake and some are a number passed on as it should be, and only HR can tell which. So this
is a tool HR uses on one number at a time (the wizard, opened from the enrolment, from a scan, or
from the list of split numbers at the end of this file), never a rule that runs by itself, and a
plain enrolment write still moves nothing.

What moving the scans takes is everything they fed, on both people:
  * the attendance made from them is taken apart -- the whole pair, so the other half, when it is
    the old owner's own scan, is paired again on its owner -- and only when the engine alone made
    it (_retail_unwindable): a pair somebody decided something about is refused, not deleted;
  * the scans are moved and both people's days put in order again: directions, pairing, the daily
    check in / out, and the attendance days, to the end of the financial month and today;
  * the old owner's days that only those scans held are removed: nothing names them any more, and
    the rebuild would otherwise leave them standing with yesterday's verdict (a day judged from
    scans alone is only ever judged again while it has scans);
  * both people's files say who moved what, and when.
Nothing inside a closed month moves, and neither does a scan a confirmation by hand waiting for
approval holds.
"""
from datetime import datetime, time, timedelta
from zoneinfo import ZoneInfo

from odoo import _, api, fields, models, tools
from odoo.exceptions import UserError

UTC = ZoneInfo('UTC')

# How many of the days a correction touches the preview names before it only counts the rest.
PREVIEW_DAYS = 12


def _utc(day, tz):
    """Local midnight at the start of `day`, as the naive UTC the scans are stored in."""
    return datetime.combine(day, time.min, tzinfo=tz).astimezone(UTC).replace(tzinfo=None)


def _local_day(moment, tz):
    return moment.replace(tzinfo=UTC).astimezone(tz).date()


class RetailDeviceEnrolmentOwner(models.Model):
    _inherit = 'retail.device.enrolment'

    def _retail_correct_owner(self, date_from, date_to=False):
        """Move this number's scans, from local `date_from` (to `date_to` when given), off
        whoever else they sit on and onto the person this enrolment names. Archived scans move
        too -- they are the same person's history -- and a scan quarantined as an error does not.

        Returns {'scans', 'attendances_unwound', 'days_rebuilt', 'days_removed',
        'from_employee_ids'}. Refuses, moving nothing, when a closed month, a decided attendance
        or a confirmation by hand waiting for approval stands in the way.
        """
        self.ensure_one()
        return self._retail_move_scans(self.device_id, self.device_user_id,
                                           self.employee_id, date_from, date_to)

    # ------------------------------------------------------------------ what it would do

    @api.model
    def _retail_first_wrong_scan(self, device, code, employee):
        """The first scan of the latest stretch of this number's scans on somebody other than
        `employee` -- where the wizard's from-date starts.

        Not simply the first scan on anybody else: a number is passed on legitimately too, and
        its earlier holder's scans are no part of the mistake. Walking back from the latest scan,
        the right person's own scans are stepped over (HR may have fixed the number halfway
        through) and the walk stops at a third person. Archived scans are left out, as every
        count of the live data leaves them out.
        """
        Punch = self.env['retail.attendance.punch'].sudo()
        code = (code or '').strip()
        if not (device and code and employee):
            return Punch.browse()
        first, other = Punch.browse(), None
        for scan in Punch.search([
                ('device_id', '=', device.id), ('device_user_id', '=', code),
                ('employee_id', '!=', False), ('state', '!=', 'error')],
                order='punch_time desc, id desc'):
            if scan.employee_id == employee:
                continue
            if other is None:
                other = scan.employee_id
            elif scan.employee_id != other:
                break
            first = scan
        return first

    @api.model
    def _retail_shift_days(self, employee, scans, tz):
        """{scan id: the shift day it would belong to as `employee`'s}, the roster read once."""
        employee = employee.sudo()
        if not scans:
            return {}
        moments = {scan.id: scan.punch_time.replace(tzinfo=UTC).astimezone(tz) for scan in scans}
        first = min(moment.date() for moment in moments.values())
        last = max(moment.date() for moment in moments.values())
        rosters = employee._retail_rosters(
            employee, first - timedelta(days=1), last + timedelta(days=1)).get(employee.id, {})
        in_force, policies = {}, {}
        return {scan_id: employee._retail_shift_day_for(
                    moment, rosters=rosters, in_force=in_force, policy_memo=policies)[0]
                for scan_id, moment in moments.items()}

    @api.model
    def _retail_owner_plan(self, device, code, employee, date_from, date_to=False):
        """What correcting the owner would do, without doing any of it.

        The wizard's preview and the correction itself read this one answer, so what HR is shown
        before pressing is what happens -- and a refusal is shown before anybody presses.

        {'scans': the scans that move, 'released': every scan of the pairs taken apart,
         'attendances': those pairs, 'days': {employee: {shift days touched}},
         'emptied': {old owner: [days left with no scan of theirs]}, 'refusal': text or False}
        """
        Punch = self.env['retail.attendance.punch'].sudo()
        Every = Punch.with_context(active_test=False)
        plan = {'scans': Every.browse(), 'released': Every.browse(),
                'attendances': self.env['hr.attendance'].sudo().browse(), 'days': {},
                'emptied': {}, 'refusal': False}
        code = (code or '').strip()
        date_from = fields.Date.to_date(date_from) if date_from else False
        date_to = fields.Date.to_date(date_to) if date_to else False
        if not (device and code and employee and date_from):
            return plan
        if date_to and date_to < date_from:
            plan['refusal'] = _("The until date is before the from date.")
            return plan

        tz = Punch._pairing_settings()['tz']
        domain = [('device_id', '=', device.id), ('device_user_id', '=', code),
                  ('employee_id', '!=', False), ('employee_id', '!=', employee.id),
                  ('state', '!=', 'error'), ('punch_time', '>=', _utc(date_from, tz))]
        if date_to:
            domain.append(('punch_time', '<', _utc(date_to + timedelta(days=1), tz)))
        scans = Every.search(domain, order='punch_time, id')
        if not scans:
            return plan
        attendances = scans.attendance_id.sudo()
        # The right person's own pairs around these scans, made from what the engine had without
        # them: a check-out paired with the next morning's check-in, say, which left the moved
        # check-in with nothing to pair with. Taken apart too, the ones only the engine decided,
        # and paired again with the moved scans among them.
        local_days = [_local_day(scan.punch_time, tz) for scan in scans]
        own_pairs = self.env['hr.attendance'].sudo().search([
            ('employee_id', '=', employee.id),
            ('check_in', '<', _utc(max(local_days) + timedelta(days=2), tz)),
            '|', ('check_out', '=', False),
            ('check_out', '>=', _utc(min(local_days) - timedelta(days=1), tz))])
        attendances |= self.env['retail.shift.roster']._retail_unwindable(own_pairs)
        plan.update(scans=scans, attendances=attendances,
                    released=Every.search([('attendance_id', 'in', attendances.ids)])
                    if attendances else Every.browse())

        # The days each person's figures change on: where the scans fall as the old owner's and
        # as the new owner's (a shift past midnight can put them on different dates), and the
        # days of the pairs taken apart.
        days = {}
        employee = employee.sudo()
        for shift_day in self._retail_shift_days(employee, scans, tz).values():
            days.setdefault(employee, set()).add(shift_day)
        for owner in scans.employee_id.sudo():
            owned = scans.filtered(lambda scan, o=owner: scan.employee_id == o)
            for shift_day in self._retail_shift_days(owner, owned, tz).values():
                days.setdefault(owner, set()).add(shift_day)
        for attendance in attendances:
            day = attendance.retail_shift_day or _local_day(attendance.check_in, tz)
            days.setdefault(attendance.employee_id.sudo(), set()).add(day)
        plan['days'] = days
        plan['emptied'] = self._retail_days_left_empty(scans, days, tz)
        plan['refusal'] = self._retail_owner_refusal(plan, tz)
        return plan

    @api.model
    def _retail_days_left_empty(self, scans, days, tz):
        """{old owner: [their days that keep no scan once these move]} -- shown before the
        correction, since a rostered day left with nothing is judged an absence afterwards."""
        Punch = self.env['retail.attendance.punch'].sudo()
        emptied = {}
        for owner in scans.employee_id.sudo():
            touched = days.get(owner, set())
            if not touched:
                continue
            first, last = min(touched), max(touched)
            others = Punch.search([
                ('employee_id', '=', owner.id), ('state', '!=', 'error'),
                ('id', 'not in', scans.ids),
                ('punch_time', '>=', _utc(first - timedelta(days=1), tz)),
                ('punch_time', '<', _utc(last + timedelta(days=2), tz))])
            kept = set(self._retail_shift_days(owner, others, tz).values())
            left = sorted(day for day in touched if day not in kept)
            if left:
                emptied[owner] = left
        return emptied

    @api.model
    def _retail_owner_refusal(self, plan, tz):
        """Why the correction cannot be made, in words HR can act on, or False."""
        Close = self.env['retail.attendance.month.close']
        for person, touched in plan['days'].items():
            locked = Close._retail_locked_days(person, list(touched))
            if locked:
                return _(
                    "%(employee)s's day of %(day)s is in a month that has been closed, and "
                    "moving these scans would change it. Ask the General Manager to reopen the "
                    "month, or correct from a later day.",
                    employee=person.name, day=min(locked))
        # HR's decision on a day holds through every rebuild, and the move would rebuild these
        # days under it -- or remove the old owner's, decision and all. HR takes it back first,
        # and decides the day again once the scans are where they belong.
        Day = self.env['retail.attendance.day'].sudo()
        for person, touched in plan['days'].items():
            decided_day = Day.search([('employee_id', '=', person.id),
                                      ('date', 'in', list(touched)),
                                      ('hr_decision', '!=', False)], order='date', limit=1)
            if decided_day:
                return _(
                    "%(employee)s's day of %(day)s carries HR's decision by hand, and moving "
                    "these scans would change that day. Take the decision back on the day first "
                    "(«Back to the automatic calculation»), then decide it again after the "
                    "correction.", employee=person.name, day=decided_day.date)
        attendances = plan['attendances']
        decided = attendances - self.env['retail.shift.roster']._retail_unwindable(
            attendances)
        if decided:
            first = decided.sorted(lambda a: (a.check_in, a.id))[0]
            return _(
                "%(employee)s's attendance of %(day)s is made from these scans and carries a "
                "decision: confirmed by hand, overtime put forward, approved or paid, or a closed "
                "month. Moving the scans would delete that decision, so they cannot move.",
                employee=first.employee_id.sudo().name,
                day=first.retail_shift_day or _local_day(first.check_in, tz))
        held = self.env['retail.manual.attendance.request'].sudo().search([
            ('state', '=', 'pending'),
            ('punch_ids', 'in', (plan['scans'] | plan['released']).ids)], limit=1)
        if held:
            return _(
                "A confirmation by hand of %(employee)s's day of %(day)s is waiting for approval "
                "and holds some of these scans. They cannot move until it is confirmed or "
                "refused.",
                employee=held.employee_id.sudo().name, day=held.shift_day or '')
        return False

    # ------------------------------------------------------------------ doing it

    @api.model
    def _retail_move_scans(self, device, code, employee, date_from, date_to=False):
        """_retail_correct_owner for a number and a person given outright: the wizard's way
        in when the number is enrolled to somebody else now and stays so (a past stretch is
        corrected, and the number has legitimately passed on since)."""
        plan = self._retail_owner_plan(device, code, employee, date_from, date_to)
        if plan['refusal']:
            raise UserError(plan['refusal'])
        scans, attendances = plan['scans'], plan['attendances']
        result = {'scans': len(scans), 'attendances_unwound': len(attendances),
                  'days_rebuilt': 0, 'days_removed': 0,
                  'from_employee_ids': scans.employee_id.ids}
        if not scans:
            return result

        Punch = self.env['retail.attendance.punch'].sudo()
        tz = Punch._pairing_settings()['tz']
        employee = employee.sudo()
        previous = scans.employee_id.sudo()
        people = previous | employee
        local_days = [_local_day(scan.punch_time, tz) for scan in scans]
        first_local, last_local = min(local_days), max(local_days)
        moved_from = {owner: len(scans.filtered(lambda scan, o=owner: scan.employee_id == o))
                      for owner in previous}

        # Whole pairs, as Pair Again takes them apart: the half that stays with its owner is
        # released with the half that moves, or it would sit paired to nothing.
        if attendances:
            plan['released'].write({'state': 'matched', 'attendance_id': False,
                                    'error_message': False, 'pairing_warning': False})
            attendances.unlink()
        scans.write({'employee_id': employee.id, 'state': 'matched', 'attendance_id': False,
                     'error_message': False, 'pairing_warning': False})

        # The scans either side that pairing parked because these were in the way, or missing:
        # the check-out the terminal gave the right person once HR had fixed the number, parked
        # for want of the check-in that was still on the wrong one. Pairing only ever reads
        # matched scans, so without this the two never meet. Not a scan a confirmation by hand
        # waiting for approval holds, nor one of a closed day.
        window = (_utc(first_local - timedelta(days=1), tz),
                  _utc(last_local + timedelta(days=2), tz))
        self._retail_release_parked(people, window, tz)

        in_window = Punch.search([('employee_id', 'in', people.ids),
                                  ('punch_time', '>=', window[0]),
                                  ('punch_time', '<', window[1])])
        in_window._retail_assign_direction()
        Punch._cron_build_attendances(employee_ids=people.ids, employees_per_run=len(people))

        Daily = self.env['ar.daily.attendance'].sudo()
        daily_tz = Daily._local_timezone()
        for person in people:
            Daily._rebuild_employee(person, first_local, last_local + timedelta(days=1),
                                    daily_tz)

        removed = self._retail_drop_emptied_days(previous, plan['days'], tz)
        Day = self.env['retail.attendance.day'].sudo()
        touched = set().union(*plan['days'].values())
        summary = Day._retail_rejudge_from(
            people, min(touched), max(max(touched), Day._retail_local_today()))
        result.update(days_rebuilt=(summary or {}).get('days', 0), days_removed=len(removed))
        self._retail_note_moved(device, code, employee, moved_from, first_local, last_local)
        return result

    @api.model
    def _retail_note_moved(self, device, code, employee, moved_from, first, last):
        """Who moved what, on both people's files. A scan keeps no trace of an owner it no longer
        has, and a correction is a person's act with their name on it, like a confirmation by
        hand."""
        who = self.env.user.name
        number = (code or '').strip()
        for owner, count in moved_from.items():
            owner.sudo().message_post(body=_(
                "%(who)s moved %(count)s scans of number %(number)s on %(device)s, from %(first)s "
                "to %(last)s, from this employee to %(name)s, whose they were.",
                who=who, count=count, number=number, device=device.display_name, first=first,
                last=last, name=employee.name))
        comma = "، " if (self.env.lang or '').startswith('ar') else ", "
        employee.sudo().message_post(body=_(
            "%(who)s moved %(count)s scans of number %(number)s on %(device)s, from %(first)s to "
            "%(last)s, to this employee from %(names)s: they were this employee's.",
            who=who, count=sum(moved_from.values()), number=number, device=device.display_name,
            first=first, last=last, names=comma.join(owner.name for owner in moved_from)))

    @api.model
    def _retail_release_parked(self, people, window, tz):
        """Put these people's scans parked in review inside `window` back to pairing, but for
        those a pending confirmation by hand holds and those of a closed day."""
        Punch = self.env['retail.attendance.punch'].sudo()
        parked = Punch.search([('employee_id', 'in', people.ids), ('state', '=', 'review'),
                               ('attendance_id', '=', False),
                               ('punch_time', '>=', window[0]), ('punch_time', '<', window[1])])
        if not parked:
            return parked
        parked -= self.env['retail.manual.attendance.request'].sudo().search([
            ('state', '=', 'pending'), ('punch_ids', 'in', parked.ids)]).punch_ids
        Close = self.env['retail.attendance.month.close']
        release = Punch.browse()
        for person in parked.employee_id:
            owned = parked.filtered(lambda scan, p=person: scan.employee_id == p)
            shift_days = self._retail_shift_days(person, owned, tz)
            locked = Close._retail_locked_days(person, list(set(shift_days.values())))
            release |= owned.filtered(lambda scan: shift_days[scan.id] not in locked)
        release.write({'state': 'matched', 'error_message': False, 'pairing_warning': False})
        return release

    @api.model
    def _retail_drop_emptied_days(self, previous, days, tz):
        """Remove the old owners' days, among those the moved scans touched, that now hold no
        attendance and no scan of theirs -- in open months only.

        The rebuild judges again every day something names: an attendance, a scan, the roster,
        the fixed shift, an errand. A day only the moved scans named is named by nothing now, and
        a day judged from scans alone is never put back in front of the judge without them
        (_retail_add_stored_days), so it would stand with the verdict those scans gave it.
        Removed before the rebuild, which makes again whichever of them a schedule still asks
        for -- a rostered day left with nothing is an absence, as it would be for anybody.
        """
        Day = self.env['retail.attendance.day'].sudo()
        Attendance = self.env['hr.attendance'].sudo()
        Close = self.env['retail.attendance.month.close']
        removed = Day.browse()
        for person in previous:
            touched = days.get(person)
            if not touched:
                continue
            records = Day.search([('employee_id', '=', person.id), ('is_closed', '=', False),
                                  ('date', 'in', list(touched))])
            if not records:
                continue
            first, last = min(touched), max(touched)
            kept = set(Day._pending_scan_days(
                [person.id], first - timedelta(days=2), last + timedelta(days=2)).get(person, ()))
            for attendance in Attendance.search([
                    ('employee_id', '=', person.id),
                    ('check_in', '>=', _utc(first - timedelta(days=2), tz)),
                    ('check_in', '<', _utc(last + timedelta(days=2), tz))]):
                kept.add(attendance.retail_shift_day or _local_day(attendance.check_in, tz))
            locked = Close._retail_locked_days(person, list(records.mapped('date')))
            stale = records.filtered(lambda r: r.date not in kept and r.date not in locked)
            stale.with_context(retail_rebuild=True).unlink()
            removed |= stale
        return removed

    # ------------------------------------------------------------------ the way in

    def action_open_owner_correction(self):
        """«تصحيح صاحب البصمة», for this number, towards whoever it is enrolled to."""
        self.ensure_one()
        return self.env['retail.punch.owner.wizard']._retail_open(
            self.device_id, self.device_user_id, self.employee_id)


class RetailPunchOwnerCorrection(models.Model):
    _inherit = 'retail.attendance.punch'

    def action_open_owner_correction(self):
        """«تصحيح صاحب البصمة» from one scan. Its number's enrolment names the right person once
        HR has fixed it; while it still names this scan's owner, HR chooses."""
        self.ensure_one()
        enrolled = self.env['retail.device.enrolment']._employee_for(
            self.device_id.id, self.device_user_id)
        employee = enrolled if enrolled and enrolled != self.employee_id \
            else self.env['hr.employee']
        return self.env['retail.punch.owner.wizard']._retail_open(
            self.device_id, self.device_user_id, employee)


class RetailSplitNumber(models.Model):
    """: every number on a terminal whose scans
    sit on two people or more, a row per person, beside who holds the number now.

    The review after the Al-Na'am mistake found several. Some are that mistake again; some are a
    number passed to a new hire, as it should be, whose old scans rightly stay with the leaver.
    The list cannot tell which -- HR can -- so it only shows, and «Correct» opens the wizard on
    the number. Archived scans stay out, as in every count of the live data.
    """
    _name = 'retail.split.number'
    _description = "Terminal number with scans on more than one employee"
    _auto = False
    _order = 'device_id, device_user_id, first_seen'
    _rec_name = 'device_user_id'
    # Read from the tables: these tell the ORM to write pending changes first.
    _depends = {
        'retail.attendance.punch': ['device_id', 'device_user_id', 'employee_id', 'state',
                                        'punch_time', 'active', 'department_id'],
        'retail.device.enrolment': ['device_id', 'device_user_id', 'employee_id', 'active'],
        'retail.biometric.device': ['department_id'],
    }

    device_id = fields.Many2one('retail.biometric.device', string="Terminal", readonly=True)
    department_id = fields.Many2one('hr.department', string="Branch", readonly=True)
    device_user_id = fields.Char(string="Number", readonly=True)
    employee_id = fields.Many2one('hr.employee', string="Employee", readonly=True)
    punch_count = fields.Integer(string="Scans", readonly=True)
    first_seen = fields.Datetime(string="First Scan", readonly=True)
    last_seen = fields.Datetime(string="Last Scan", readonly=True)
    enrolled_employee_id = fields.Many2one(
        'hr.employee', string="Enrolled to Now", readonly=True,
        help="Who this number on this terminal is enrolled to now. The scans it sends from now "
             "on go to them.")
    enrolled_now = fields.Boolean(
        string="Holds the Number Now", readonly=True,
        help="This employee is the one the number is enrolled to now.")

    def init(self):
        tools.drop_view_if_exists(self.env.cr, self._table)
        # min(id) of each person's scans of the number is a stable, unique row id: every scan
        # belongs to exactly one row.
        self.env.cr.execute("""
            CREATE VIEW %s AS
            WITH owned AS (
                SELECT min(p.id) AS id, p.device_id, btrim(p.device_user_id) AS device_user_id,
                       p.employee_id, count(*) AS punch_count,
                       min(p.punch_time) AS first_seen, max(p.punch_time) AS last_seen,
                       (array_agg(p.department_id ORDER BY p.punch_time DESC)
                            FILTER (WHERE p.department_id IS NOT NULL))[1] AS department_id
                  FROM retail_attendance_punch p
                 WHERE p.employee_id IS NOT NULL AND p.device_user_id IS NOT NULL
                   AND p.state != 'error' AND p.active
              GROUP BY p.device_id, btrim(p.device_user_id), p.employee_id
            ), counted AS (
                SELECT owned.*,
                       count(*) OVER (PARTITION BY device_id, device_user_id) AS owners
                  FROM owned
            )
            SELECT c.id, c.device_id, coalesce(c.department_id, d.department_id) AS department_id,
                   c.device_user_id, c.employee_id, c.punch_count, c.first_seen, c.last_seen,
                   e.employee_id AS enrolled_employee_id,
                   coalesce(e.employee_id = c.employee_id, false) AS enrolled_now
              FROM counted c
              JOIN retail_biometric_device d ON d.id = c.device_id
         LEFT JOIN retail_device_enrolment e
                ON e.device_id = c.device_id AND e.device_user_id = c.device_user_id
               AND e.active
             WHERE c.owners > 1
        """ % self._table)  # nosec B608 # the model's own _table, never input

    def action_open_owner_correction(self):
        self.ensure_one()
        return self.env['retail.punch.owner.wizard']._retail_open(
            self.device_id, self.device_user_id, self.enrolled_employee_id)
