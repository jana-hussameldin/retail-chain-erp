"""Who is in the building right now, answered from the scans.

THE PROBLEM THIS SOLVES
=======================
The kanban circle never went green from device data, and could not. Odoo decides
attendance_state from an OPEN hr.attendance -- one with a check_in and no check_out -- and the
pairing deliberately only ever writes CLOSED ones, because Odoo permits a single open record per
employee and one of those blocks the next import for that person entirely. So the dashboard said
"absent" for a branch full of people who had scanned in that morning, and the only employee it
ever showed as present was the one with a stray manual record open since August.

Creating open attendances to fix the display would trade a wrong colour for a stalled import.
The colour is what was asked for, so the colour is what is computed.

THE RULE, AND WHY IT IS THE ONLY HONEST ONE AVAILABLE
====================================================
A terminal records scans, not directions -- the hardware has no in/out distinction here, which is
why the pairing exists at all. What can be said from the evidence is how many times somebody
scanned today: an odd count means the last scan took them in, an even count means it took them
back out. That is exactly the inference the pairing already makes to build a day, so the circle
and the attendance record cannot disagree with each other.

Somebody who scanned once and never again reads as present. That is not a guess being hidden --
it is the same thing Odoo does with an open attendance, and roughly one branch day in five looks
like this, which is a fact about the site that belongs on the screen rather than out of it.

WHAT IS NOT TOUCHED
===================
attendance_state stays exactly as Odoo computes it, from real hr.attendance rows. It drives the
check in/out machinery, and telling that machinery somebody is checked in when no open record
exists would produce a check-out with nothing to close. Only hr_presence_state -- the indicator --
is answered from the scans.
"""
import logging
from datetime import datetime, time, timedelta

import pytz

from odoo import api, models

from .retail_biometric_device import LINK_FRESH_HOURS

_logger = logging.getLogger(__name__)

# Somebody with no schedule whose last scan yesterday took them in, and who scans again before
# this hour, is finishing last night's shift, not starting today's.
NIGHT_TAIL_END = time(6, 0)


class HrEmployeePresence(models.Model):
    _inherit = 'hr.employee'

    @api.model
    def _retail_today_local_midnight_utc(self):
        """Today's midnight, in the branches' own timezone, as a naive UTC datetime.

        The same key the pairing uses. One company, one timezone: two settings that could
        disagree about which day a 22:30 UTC scan belongs to is worse than one shared. Factored
        out so anything that needs "today's scans" -- the presence check below, the dashboard's
        own drill-down into who is actually in -- reads the same boundary.
        """
        zone = pytz.timezone(self.env['retail.attendance.punch']._pairing_settings()['tz'].key)
        return zone.localize(datetime.combine(
            datetime.now(zone).date(), time.min)).astimezone(pytz.utc).replace(tzinfo=None)

    def _retail_scanned_in_now(self):
        """The subset of these employees whose last scan today took them in."""
        if not self:
            return self.browse()
        scans = self._retail_todays_scans(self)
        return self.browse([employee_id for employee_id, times in scans.items()
                            if len(times) % 2])

    @api.model
    def _retail_todays_scans(self, employees):
        """{employee id: [scan times]} of today's working day so far, oldest first, naive UTC.

        From midnight, less the scans that close last night's shift: their 01:50 scan belongs to the day the shift started, and counted
        here it put them in the building for this morning. The night shift is known from the
        roster or the branch's fixed shift, with the same reach past its end the day engine gives
        it. With neither, a last scan yesterday that took them in makes every scan before
        NIGHT_TAIL_END the end of that night.
        """
        tz = self._punch_activity_timezone()
        today = datetime.now(tz).date()
        yesterday = today - timedelta(days=1)

        def utc(day):
            return datetime.combine(day, time.min, tzinfo=tz).astimezone(
                pytz.utc).replace(tzinfo=None)

        midnight, since = utc(today), utc(yesterday)
        times = {employee.id: [] for employee in employees}
        for punch in self.env['retail.attendance.punch'].sudo().search_fetch(
                [('employee_id', 'in', employees.ids), ('punch_time', '>=', since),
                 # A quarantined scan is a dead terminal clock claiming the year 2001. Counting
                 # it would put somebody in the building on the strength of a broken battery.
                 ('state', '!=', 'error')],
                ['employee_id', 'punch_time'], order='punch_time'):
            times[punch.employee_id.id].append(punch.punch_time)

        Roster = self.env['retail.shift.roster']
        rosters = self._retail_roster_by_employee(employees, yesterday)
        policies = self.env['retail.branch.policy']._retail_policies_by_department(
            employees.department_id)
        in_force = {}
        tail_end = datetime.combine(today, NIGHT_TAIL_END, tzinfo=tz).astimezone(
            pytz.utc).replace(tzinfo=None)
        result = {}
        for employee in employees:
            before = [t for t in times[employee.id] if t < midnight]
            after = [t for t in times[employee.id] if t >= midnight]
            if after:
                policy = policies.get(employee.department_id.id,
                                      self.env['retail.branch.policy'].browse())
                shift, reason = employee._retail_expected_shift(
                    yesterday, policy=policy, roster=rosters.get(employee.id, Roster),
                    in_force=in_force)
                if shift and shift.crosses_midnight:
                    _start, end = self._retail_shift_window(shift, yesterday, tz)
                    reach = end + timedelta(hours=self._retail_margin(policy, 'late'))
                    cutoff = reach.astimezone(pytz.utc).replace(tzinfo=None)
                    after = [t for t in after if t > cutoff]
                elif reason in ('unset', 'nopolicy') and len(before) % 2:
                    after = [t for t in after if t >= tail_end]
            result[employee.id] = after
        return result

    @api.model
    def _retail_on_leave_ids(self, employees, day):
        """The ids among `employees` on approved leave on `day`. ar_leave answers it; without Time
        Off installed nobody can be on leave."""
        return set()

    @api.model
    def _retail_terminals_today(self, today, tz):
        """(ids of the terminals that recorded a scan today, {terminal id: last heard from})."""
        midnight = datetime.combine(today, time.min, tzinfo=tz)
        recording = {device.id for device, _count in
                     self.env['retail.attendance.punch'].sudo()._read_group(
                         [('punch_time', '>=', midnight.astimezone(pytz.utc).replace(tzinfo=None)),
                          ('device_id', '!=', False)], ['device_id'], ['__count'])}
        heard = {device.id: device.last_seen for device in
                 self.env['retail.biometric.device'].sudo().search([('active', '=', True)])}
        return recording, heard

    @api.model
    def _retail_today_details(self):
        """Every active employee's day so far, as {employee id: facts}: the expected shift, the
        first and last scan, and which of the board's answers apply. Read with sudo -- the
        callers narrow it to who the viewer may see.

        present scanned today, whatever the schedule says
        late the shift began more than the grace period ago and they either scanned after that
                 or have not scanned yet while the shift is still running (also counted present
                 once they have scanned)
        absent on the schedule today, not on approved leave, a terminal number registered, the
                 shift has ENDED and not one scan arrived -- the owner's definition
        pending would be late or absent, but their terminal has not delivered since: their scan
                 may be sitting on it. Late or absent once the terminal delivers. Also somebody with no schedule
                 and no scan whose every terminal is among the silent ones.
        later on the schedule, the shift has not begun yet, no scan
        leave on approved leave, or rostered a rest day
        unknown nobody said what they were meant to work today, or they have no terminal number
                 so no scan of theirs could ever be recognised: nothing is claimed about them
        """
        tz = self._punch_activity_timezone()
        now = datetime.now(tz)
        today = now.date()

        employees = self.sudo().search([('active', '=', True), ('retail_is_executive', '=', False)])
        terminals_of = {}
        for employee, device in self.env['retail.device.enrolment'].sudo()._read_group(
                [('active', '=', True), ('employee_id', 'in', employees.ids)],
                ['employee_id', 'device_id']):
            terminals_of.setdefault(employee.id, set()).add(device.id)
        enrolled = set(terminals_of)
        # Only their own branch's terminals answer for somebody enrolled there too (see
        # _retail_terminals_that_matter). Everybody asked below has no scan today, so no other
        # terminal holds one of theirs.
        matter = self._retail_terminals_that_matter(employees, today, terminals_of)

        def holds(employee_id, test):
            terminals, every = matter.get(employee_id, ((), False))
            return bool(terminals) and (all if every else any)(map(test, terminals))
        # A person whose terminal has neither recorded anybody today nor spoken since their shift
        # ended is not absent: the terminal is silent, the same rule the judged day applies.
        recording, heard = self._retail_terminals_today(today, tz)

        def terminal_delivered(employee_id, end):
            shift_end = end.astimezone(pytz.utc).replace(tzinfo=None)
            return holds(employee_id, lambda device: device in recording
                         and (heard.get(device) or datetime.min) >= shift_end)

        # While the shift runs, "not in yet" needs the terminal to have delivered since lateness
        # began AND within the hour the terminals' traffic light calls Connected. The agent posts
        # only when it has new scans, so a terminal quiet for longer may hold the very scan that is
        # missing: eleven of the 26 "not in yet" stood at a terminal that had not delivered for
        # three days.
        fresh_since = now.astimezone(pytz.utc).replace(tzinfo=None) - timedelta(
            hours=LINK_FRESH_HOURS)

        def terminal_live(employee_id, late_from):
            since = max(late_from.astimezone(pytz.utc).replace(tzinfo=None), fresh_since)
            return holds(employee_id, lambda device: (heard.get(device) or datetime.min) >= since)

        # Every terminal that knows them is on the list of terminals that stopped sending. With no
        # schedule to judge them against they were "unknown", and a whole branch whose terminal had
        # been off since the day before showed nobody waiting for it.
        silent_before = now.astimezone(pytz.utc).replace(tzinfo=None) - timedelta(
            hours=self.env['retail.biometric.device']._silent_hours())

        def terminal_silent(employee_id):
            terminals = matter.get(employee_id, ((), False))[0]
            return bool(terminals) and all(
                heard.get(device) and heard.get(device) < silent_before for device in terminals)

        scans = {employee_id: (len(times), times[0], times[-1])
                 for employee_id, times in self._retail_todays_scans(employees).items()
                 if times}
        on_leave = self._retail_on_leave_ids(employees, today)
        missions = {m.employee_id.id: m for m in self.env[
            'retail.attendance.mission'].sudo().search(
            [('employee_id', 'in', employees.ids), ('date_from', '<=', today),
             ('date_to', '>=', today), ('state', '=', 'recorded')])}

        # The roster and the branch policies are looked up ONCE for the whole set. Both used to
        # be asked per employee inside the loop -- the roster a search each, the policy a search
        # per ancestor while it walked up the department tree -- which put this board at roughly
        # two to four queries per active employee, growing with every hire and every new branch.
        rosters = employees._retail_roster_by_employee(employees, today)
        policies = self.env['retail.branch.policy']._retail_policies_by_department(
            employees.department_id)
        in_force = {}
        Day = self.env['retail.attendance.day']
        holidays = {}

        def holiday_on(employee):
            key = (employee.resource_calendar_id.id, employee.company_id.id)
            if key not in holidays:
                holidays[key] = Day._retail_public_holiday(employee, today, tz)
            return holidays[key]

        details = {}
        for employee in employees:
            count, first, last = scans.get(employee.id, (0, False, False))
            policy = policies.get(employee.department_id.id,
                                  self.env['retail.branch.policy'].browse())
            shift, reason = employee._retail_expected_shift(
                today, policy=policy,
                roster=rosters.get(employee.id,
                                   self.env['retail.shift.roster'].browse()),
                in_force=in_force)
            start = end = False
            # The fixed shift gives way to an official holiday, as on the judged day: head office
            # is closed, not absent.
            if reason == 'fixed' and holiday_on(employee):
                reason = 'rest'
            if shift and reason in ('roster', 'fixed'):
                start, end = self._retail_shift_window(shift, today, tz)
            grace = policy.grace_minutes if policy else 0
            fact = {
                'shift': shift, 'reason': reason, 'start': start, 'end': end,
                'scan_count': count, 'first_scan': first, 'last_scan': last,
                'late_minutes': 0, 'buckets': set(),
            }
            mission = missions.get(employee.id)
            # The day's own rule, so the board and the judged day agree: whole minutes, strictly
            # past the grace, and a first-half errand excuses the arrival. It compared to the
            # second and ignored the errand, and showed late people the day itself called on time.
            arrival_excused = bool(mission) and mission.half_period == 'first_half'
            if mission:
                fact['buckets'].add('mission')
                # A full-day errand needs no scan and answers for the whole day on its own -- the
                # owner's own words are "not present, not absent, not unknown". A half-day errand
                # only excuses one end of it, so the ordinary checks below still run and can add
                # 'present' or 'late' alongside 'mission' for the half that is not excused.
                if mission.mission_type == 'full':
                    details[employee.id] = fact
                    continue
            if count:
                fact['buckets'].add('present')
                if start and not arrival_excused:
                    arrived = first.replace(tzinfo=pytz.utc).astimezone(tz)
                    minutes = int((arrived - start).total_seconds() // 60)
                    if minutes > grace:
                        fact['buckets'].add('late')
                        fact['late_minutes'] = minutes
            elif employee.id in on_leave or reason == 'rest':
                fact['buckets'].add('leave')
            elif start and employee.id in enrolled:
                if now >= end:
                    fact['buckets'].add(
                        'absent' if terminal_delivered(employee.id, end) else 'pending')
                elif not arrival_excused and int((now - start).total_seconds() // 60) > grace:
                    if terminal_live(employee.id, start + timedelta(minutes=grace)):
                        fact['buckets'].add('late')
                        fact['late_minutes'] = int((now - start).total_seconds() // 60)
                    else:
                        fact['buckets'].add('pending')
                else:
                    fact['buckets'].add('later')
            elif employee.id in enrolled and terminal_silent(employee.id):
                fact['buckets'].add('pending')
            else:
                fact['buckets'].add('unknown')
            details[employee.id] = fact
        return details

    @api.model
    def _retail_today_board(self, scope=None):
        """Where everybody is today, as {answer: [employee ids]}, restricted to what the caller
        may read and to `scope` (a domain on hr.employee) when given. See
        _retail_today_details for what each answer means."""
        details = self._retail_today_details()
        board = {key: [] for key in
                ('present', 'late', 'absent', 'pending', 'later', 'leave', 'unknown', 'mission')}
        for employee_id, fact in details.items():
            for bucket in fact['buckets']:
                board[bucket].append(employee_id)
        visible = self.search([('id', 'in', list(details))])
        if scope:
            visible = self.sudo().search(list(scope) + [('id', 'in', visible.ids)])
        allowed = set(visible.ids)
        return {key: [i for i in ids if i in allowed] for key, ids in board.items()}

    @api.depends('user_id.im_status', 'attendance_state')
    def _compute_presence_state(self):
        super()._compute_presence_state()
        inside = self._retail_scanned_in_now()
        for employee in self:
            if employee.id in inside.ids and employee.active:
                employee.hr_presence_state = 'present'
