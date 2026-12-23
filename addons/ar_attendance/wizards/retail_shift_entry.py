"""Enter a branch's shifts by sweeping names, a week at a time as a draft
HR approves.

. The branch's people
are names on one screen: pick a shift and tick the names that work it, then a day and the names
resting on it -- for the whole week or for one day of it.

A week starts as a draft (retail.roster.week): «same as last week» copies the week before into
it day by day, every change is kept as it is made, and nothing reaches the roster before it
is approved. While it is a draft the screen says what needs a look and nothing else
: a shift with fewer people than last week,
somebody given a shift on a day of leave or errand, two shifts that overlap, a change after weeks
of the same, whoever has no shift, whoever leaves or starts during the week. Beside that, the week
against the last, day by day and person by person, showing only what changed.

Approving writes through the same writer and the same checks as every other way into the roster:
the branch, whose people, whose order, the week lock and its reason. It is the one
way in: My Tasks, the Shifts menu, the home tile and the week grid all open it.
"""
from collections import Counter
from datetime import date, timedelta

from odoo import SUPERUSER_ID, _, api, fields, models
from odoo.exceptions import UserError

from .retail_roster_board import _clock
from .retail_roster_wizard import RetailRosterWizard

ORDER = RetailRosterWizard._ORDER
# A day of the plan: [shift id or False, day off, supervises]. Supervises None leaves the mark
# as it is.
EMPTY_DAY = [False, False, False, []]
# The day states the yearly history marks over the roster: a day absent or on leave says so,
# whatever shift it was given.
HISTORY_STATES = ('absent', 'leave')
# Who reads anybody's history besides HR and operations: those who read every employee file.
HISTORY_READERS = ('ar_hr.group_ceo', 'ar_hr.group_executive_viewer')
# How many changes of pattern the history lists, newest first.
HISTORY_CHANGES = 12
# A change of shift or day off after this many weeks of the same is worth a second look.
UNUSUAL_AFTER_WEEKS = 4
# How far back the screen reads a person's weeks to know whether their week was steady.
STEADY_LOOKBACK_WEEKS = 8
# How the screen ranks what needs a look, the most pressing first.
SEVERITY = {'short': 'attention', 'overlap': 'attention', 'away': 'away', 'unusual': 'notice',
            'unassigned': 'quiet', 'leaving': 'quiet'}


class RetailShiftEntry(models.AbstractModel):
    _name = 'retail.shift.entry'
    _inherit = ['retail.roster.entry.mixin']
    _description = "Shift Entry by Sweeping Names"

    # ------------------------------------------------------------------ the screen

    @api.model
    def retail_shift_entry(self, department_id=False, week_start=False):
        """Everything the screen shows for one branch and one week."""
        Department = self.env['hr.department']
        Roster = self.env['retail.shift.roster']
        branches = Department.search(self._branch_domain(), order='name')
        department = branches.filtered(lambda b: b.id == department_id)[:1] or branches[:1]
        week = Roster._snap_to_saturday(
            fields.Date.to_date(week_start) if week_start else self._default_week_start())
        days = [week + timedelta(days=offset) for offset in range(7)]
        day_names = self._day_names()
        locked = Roster._retail_week_closed(week)
        result = {
            'branches': [{'id': b.id, 'name': b.name} for b in branches],
            'department_id': department.id,
            'week_start': fields.Date.to_string(week),
            'week_label': _("%(start)s to %(end)s", start=days[0].strftime('%d/%m'),
                            end=days[-1].strftime('%d/%m')),
            'days': [{'key': key, 'name': day_names[key], 'date': day.strftime('%d/%m')}
                     for key, day in zip(ORDER, days)],
            'locked': locked,
            # HR's changes to a started or past week go on the roster as they are made: no draft, no
            # approval, no reason.
            'writes_directly': locked and self._writes_directly(),
            'can_edit': self._may_assign(department),
            'shifts': [], 'people': [],
            'ordered_by': self._may_assign(department) and self.env.user.sudo().name,
            'ask_same': False, 'same_count': 0, 'state': 'new', 'draft': False, 'stamp': False,
            'review': False,
            'repeats': bool(department.sudo().retail_roster_repeats),
        }
        if not department:
            return result
        for shift in self._shown_shifts():
            result['shifts'].append({
                'id': shift.id, 'code': shift.code, 'label': self._family(shift),
                'family': shift.shift_family, 'title': shift.name, 'hours': self._hours(shift)})

        context = self._week_context(department, week, can_edit=result['can_edit'])
        record = context['record']
        shown_ids = {shift['id'] for shift in result['shifts']}
        for employee in context['employees']:
            person = context['people'][employee.id]
            shift_id, rest_day = self._pattern_of_days(person['days'])
            last_shift_id, last_rest_day = self._pattern_of_days(person['last_days'])
            result['people'].append({
                'id': employee.id, 'name': employee.name,
                'job': employee.job_id.name or employee.job_title or '',
                'days': person['days'], 'last_days': person['last_days'],
                'away': person['away'], 'employed': person['employed'],
                # As the week stands, and as the week before stood: «it was evening».
                'shift_id': shift_id if shift_id in shown_ids else False, 'rest_day': rest_day,
                'last_shift_id': last_shift_id if last_shift_id in shown_ids else False,
                'last_rest_day': last_rest_day,
                # The week is written for whoever is not yet wholly and finally entered.
                'pending': person['pending'],
                'editable': person['editable'],
            })
        # Every shift a day of this week or the last points at, shown or not: its colour and name.
        result['shift_info'] = {
            shift.id: {'label': self._family(shift), 'hours': self._hours(shift),
                       'family': shift.shift_family}
            for shift in self.env['retail.shift.type'].sudo().browse(
                context['shift_ids'] | {day[0] for person in context['people'].values()
                                        for day in person['last_days'] if day[0]})}
        if record.state == 'approved':
            result['state'] = 'approved'
            result['stamp'] = self._stamp(record)
        elif record.plan:
            result['state'] = 'draft'
        elif context['any_entered']:
            # Entered before weeks were approved as a whole, or partly by the repeat: as it stands.
            result['state'] = 'entered'
        if record.plan:
            result['draft'] = {'by': record.drafted_by_id.name or '',
                               'on': self._when(record.drafted_on)}
        # : asked of a week nobody has entered or drafted yet, when last week has somebody's entered
        # days to repeat.
        result['same_count'] = len(self._same_as_last_rows(context['employees'], week)[1])
        result['ask_same'] = (result['can_edit'] and not context['any_entered']
                              and not record.plan and bool(result['same_count']))
        result['review'] = self._review(context)
        return result

    # ------------------------------------------------------------------ the draft

    @api.model
    def retail_shift_entry_start(self, department_id, week_start):
        """«Same as last week»: a draft of this week
        made from last week's entered days, day by day -- each person's shift on each day, their
        day off and the supervisor mark -- for everybody this week has nothing entered for yet and
        who still works on the day. Nothing is written to the roster; whoever enters it approves
        the draft. A week has one draft: asked again, the one there is opened."""
        department, week = self._entry_week(department_id, week_start)
        Week = self.env['retail.roster.week']
        record = Week._retail_get(department, week)
        if not record.plan:
            rows, _people = self._same_as_last_rows(self._branch_employees(department), week)
            if not rows:
                raise UserError(_("Last week has nobody's roster to repeat for %(branch)s.",
                                  branch=department.name))
            plan = {}
            for row in rows:
                days = plan.setdefault(str(row.employee_id.id), [list(EMPTY_DAY) for _d in ORDER])
                days[(row.date - (week - timedelta(days=7))).days] = self._day_of(row)
            self._save_draft(department, week, plan)
        return self.retail_shift_entry(department.id, fields.Date.to_string(week))

    @api.model
    def retail_shift_entry_draft(self, department_id, week_start, plan, acknowledged=None):
        """Keep the draft as it now stands -- the screen sends whom it changed after every
        change -- and say what it means: the coverage, what changed, and what needs a look."""
        department, week = self._entry_week(department_id, week_start)
        context = self._week_context(department, week, can_edit=True)
        plan = self._clean_plan(context, plan)
        self._save_draft(department, week, plan, acknowledged)
        context = self._week_context(department, week, can_edit=True)
        return self._review(context)

    def _save_draft(self, department, week, plan, acknowledged=None):
        """The people sent replace their days in the draft; the others keep theirs."""
        record = self.env['retail.roster.week']._retail_get(department, week, create=True)
        values = {'plan': dict(record.plan or {}, **plan) or False, 'drafted_by_id': self.env.uid,
                  'drafted_on': fields.Datetime.now()}
        if acknowledged is not None:
            values['acknowledged'] = sorted(set(acknowledged))
        record.write(values)

    def _clean_plan(self, context, plan):
        """The draft as sent, kept to the branch's people the screen may change and to days that
        make sense: a known shift or a day off, one or the other."""
        allowed = set(context['shift_ids'])
        clean = {}
        for key, days in (plan or {}).items():
            person = context['people'].get(int(key))
            if not person:
                raise UserError(_("Some of these people do not work in %(branch)s, so they cannot "
                                  "be given a shift here.", branch=context['department'].name))
            if not person['editable']:
                continue
            if len(days) != 7:
                raise UserError(_("Each day is either a shift or a rest day."))
            week = []
            for shift_id, rest, supervises, *more in days:
                # The day's other shifts, as many as HR gives, the scans picking.
                others = [other for other in self._others_of(more) if other != shift_id]
                if rest:
                    week.append([False, True, False, []])
                elif shift_id:
                    if shift_id not in allowed or not set(others) <= allowed:
                        raise UserError(_("Each day is either a shift or a rest day."))
                    week.append([shift_id, False, bool(supervises), others])
                else:
                    week.append([False, False, False, []])
            clean[str(int(key))] = week
        return clean

    @api.model
    def _others_of(self, more):
        """A day's other shifts as sent: a list of ids, or one id from a draft kept before the
        list, in the order given and each once."""
        value = more[0] if more else []
        value = value if isinstance(value, list) else [value] if value else []
        return list(dict.fromkeys(int(other) for other in value if other))

    @api.model
    def retail_shift_entry_acknowledge(self, department_id, week_start, key, done=True):
        """«Fine as it is»: an exception looked at and let stand for this week."""
        department, week = self._entry_week(department_id, week_start)
        record = self.env['retail.roster.week']._retail_get(department, week, create=True)
        keys = set(record.acknowledged or [])
        keys = keys | {key} if done else keys - {key}
        record.acknowledged = sorted(keys)
        return self._review(self._week_context(department, week, can_edit=True))

    # ------------------------------------------------------------------ approving

    @api.model
    def retail_shift_entry_approve(self, department_id, week_start, plan=None, repeat=False,
                                       repeat_until=False, reason=False):
        """Approve the week: the draft written
        to the roster day by day, over this week or every week up to `repeat_until`, and the week
        stamped with who approved it and when. `repeat` has the branch's weeks written by
        themselves from now on (hr.department.retail_roster_repeats), HR's choice only."""
        department, week = self._entry_week(department_id, week_start)
        context = self._week_context(department, week, can_edit=True)
        if plan is None:
            plan = context['record'].plan or {}
        plan = self._clean_plan(context, plan)
        message = self._approve(context, plan, repeat_until, reason)
        if repeat:
            department.sudo().retail_roster_repeats = True
        return message

    def _writes_directly(self):
        return self.env.user.has_group('hr.group_hr_user')

    @api.model
    def retail_shift_entry_write(self, department_id, week_start, plan):
        """HR's change to a started or past week, written to the roster at once: the managers move rest days
        and shifts mid-week as the work needs, and HR follow it on the roster as it happened. The
        same writing as approving the week, for the people changed and nobody else, and the week
        stays approved. Returns the review of the week as it now stands."""
        department, week = self._entry_week(department_id, week_start)
        if not self._writes_directly() \
                or not self.env['retail.shift.roster']._retail_week_closed(week):
            raise UserError(_("Only HR change a started week straight on the roster."))
        context = self._week_context(department, week, can_edit=True)
        plan = self._clean_plan(context, plan or {})
        if any(shift or rest for days in plan.values() for shift, rest, _s, *_x in days) \
                or self._emptied_rows(context, plan):
            self._approve(context, plan, False, None)
        return self._review(self._week_context(department, week, can_edit=True))

    def _emptied_rows(self, context, plan):
        """The week's roster rows on days the plan leaves with nothing: «Nothing» picked on a day
        that had a shift was kept on the screen and stayed on the roster.
        Approving a draft leaves alone what reached the roster after it was drafted: nobody took
        that off."""
        week = context['week']
        rows = self.env['retail.shift.roster'].sudo().search([
            ('employee_id', 'in', [int(key) for key in plan]),
            ('date', '>=', week), ('date', '<=', week + timedelta(days=6))])
        if not self.env['retail.shift.roster']._retail_week_closed(week):
            drafted = context['record'].drafted_on
            rows = rows.filtered(lambda row: drafted and row.write_date <= drafted)
        return rows.filtered(
            lambda row: not any(plan[str(row.employee_id.id)][(row.date - week).days][:2]))

    def _approve(self, context, plan, repeat_until, reason):
        Roster = self.env['retail.shift.roster']
        Shift = self.env['retail.shift.type'].sudo()
        Week = self.env['retail.roster.week']
        department, week = context['department'], context['week']
        until = fields.Date.to_date(repeat_until) if repeat_until else False
        weeks = Roster._week_starts(week, until)
        last_day = weeks[-1] + timedelta(days=6)
        if until:
            last_day = min(last_day, until)
        employees = context['employees'].filtered(lambda e: str(e.id) in plan)
        rows = {(row.employee_id.id, row.date): row for row in Roster.sudo().search([
            ('employee_id', 'in', employees.ids), ('date', '>=', week), ('date', '<=', last_day)])}
        emptied = self._emptied_rows(context, plan)
        if not emptied and not any(
                shift or rest for days in plan.values() for shift, rest, _s, *_x in days):
            raise UserError(_("Nobody has a shift yet, so there is nothing to save."))

        entries, people = [], set()
        for employee in employees:
            for start in weeks:
                for offset, (shift_id, rest, supervises, *more) in enumerate(
                        plan[str(employee.id)]):
                    others = sorted(self._others_of(more)) if more else None
                    day = start + timedelta(days=offset)
                    if (not shift_id and not rest) or day > last_day \
                            or not employee._retail_employed_on(day):
                        continue
                    row = rows.get((employee.id, day))
                    if row and not row.is_temporary and row.is_rest == bool(rest) \
                            and row.shift_type_id.id == (False if rest else shift_id) \
                            and (supervises is None
                                 or row.is_shift_supervisor == bool(supervises)) \
                            and (others is None or sorted(row.other_shift_type_ids.ids)
                                 == ([] if rest else others)):
                        continue
                    entries.append((employee, day, Shift.browse(shift_id or []), bool(rest),
                                    None if supervises is None else bool(supervises))
                                   + (() if others is None else (Shift.browse(others),)))
                    people.add(employee.id)
        # sudo, as on every entry screen: the checks above decide who may do this, and saving a
        # day writes on the scans it releases.
        done = Roster.sudo()._write_plan(
            entries, ordered_by=self._my_order(), defer_pairing=len(weeks) > 1,
            enforce_week_lock=True, override_reason=reason or None)
        removed = len(emptied)
        emptied.with_context(retail_enforce_week_lock=True,
                             retail_lock_override_reason=reason or None).unlink()
        for start in weeks:
            Week._retail_stamp(department, start)
        if removed:
            return _("%(people)s people: %(created)s days added, %(updated)s updated, "
                     "%(removed)s taken off the roster.", people=len(people),
                     created=done['created'], updated=done['updated'], removed=removed)
        if not entries:
            return _("Nothing changed: the week is approved as it stands.")
        return _("%(people)s people: %(created)s days added, %(updated)s updated.",
                 people=len(people), created=done['created'], updated=done['updated'])

    @api.model
    def retail_shift_entry_save(self, department_id, week_start, people, repeat_until=False,
                                    reason=False):
        """The week as one shift and one day off each -- `people` is [{employee_id, shift_id,
        rest_day}] -- approved over the week shown or every week up to `repeat_until`. Somebody
        with no shift is left as unscheduled as they were, and the supervisor mark is left as it
        is. The same approval as the screen's, for a plan written the short way."""
        department, week = self._entry_week(department_id, week_start)
        context = self._week_context(department, week, can_edit=True)
        allowed = set(context['shift_ids'])
        plan = {}
        for person in people:
            employee_id = person.get('employee_id')
            if employee_id not in context['people']:
                raise UserError(_("Some of these people do not work in %(branch)s, so they cannot "
                                  "be given a shift here.", branch=department.name))
            rest_day = person.get('rest_day') or False
            if rest_day and rest_day not in ORDER:
                raise UserError(_("Each day is either a shift or a rest day."))
            shift_id = person.get('shift_id')
            if shift_id not in allowed:
                continue
            plan[str(employee_id)] = [[False, True, None] if key == rest_day
                                      else [shift_id, False, None] for key in ORDER]
        if not plan:
            raise UserError(_("Nobody has a shift yet, so there is nothing to save."))
        return self._approve(context, plan, repeat_until, reason)

    @api.model
    def retail_shift_entry_repeat(self, department_id, repeats):
        """Switch the weekly repeat on or off for the branch."""
        department = self._entry_department(department_id)
        department.sudo().retail_roster_repeats = bool(repeats)
        return bool(repeats)

    # ------------------------------------------------------------------ reading the week

    def _week_context(self, department, week, can_edit):
        """What the screen and the review read about the week, once: each person's seven days as
        they stand (the draft where there is one), last week's, the days away on leave or an
        errand, the days employed, and how steady their weeks have been."""
        Roster = self.env['retail.shift.roster']
        can_edit = can_edit and self._may_assign(department)
        record = self.env['retail.roster.week']._retail_get(department, week)
        # HR on a started week edit the roster itself: a draft left from before the deadline is
        # not what is on the roster, and showing it would have HR write it unseen.
        direct = Roster._retail_week_closed(week) and self._writes_directly()
        plan = {} if direct else (record.plan or {})
        employees = self._branch_employees(department).sorted('name')
        previous = week - timedelta(days=7)
        dates = [week + timedelta(days=offset) for offset in range(7)]
        this_week = self._rows_by_employee(employees, week)
        last_week = self._rows_by_employee(employees, previous)
        away = self._away(employees, dates)
        steady = self._steady(employees, week)
        people, any_entered = {}, False
        shift_ids = set(self._shown_shifts().ids)
        for employee in employees:
            rows = this_week.get(employee.id, [])
            entered = [row for row in rows if not row.is_temporary]
            any_entered = any_entered or bool(entered)
            days = plan.get(str(employee.id)) if can_edit else None
            people[employee.id] = {
                'employee': employee,
                'days': days or self._days_of(rows, week),
                'last_days': self._days_of(last_week.get(employee.id, []), previous),
                'away': away.get(employee.id, [False] * 7),
                'employed': [employee._retail_employed_on(day) for day in dates],
                'steady': steady.get(employee.id, (None, 0)),
                'pending': len(entered) < 7,
                'editable': can_edit,
            }
            # A shift the person already has stays a shift they may keep, shown or not.
            shift_ids |= {shift for day in people[employee.id]['days']
                          for shift in [day[0]] + self._others_of(day[3:]) if shift}
        return {
            'department': department, 'week': week, 'dates': dates, 'record': record,
            'employees': employees, 'people': people, 'any_entered': any_entered,
            'shift_ids': shift_ids, 'acknowledged': set(record.acknowledged or []),
        }

    def _rows_by_employee(self, employees, week):
        rows = self.env['retail.shift.roster'].sudo().search([
            ('employee_id', 'in', employees.ids),
            ('date', '>=', week), ('date', '<=', week + timedelta(days=6))])
        by_employee = {}
        for row in rows:
            by_employee.setdefault(row.employee_id.id, []).append(row)
        return by_employee

    @api.model
    def _day_of(self, row):
        return [False, True, False, []] if row.is_rest else [
            row.shift_type_id.id or False, False, row.is_shift_supervisor,
            row.other_shift_type_ids.ids]

    def _days_of(self, rows, week):
        days = [list(EMPTY_DAY) for _d in ORDER]
        for row in rows:
            days[(row.date - week).days] = self._day_of(row)
        return days

    def _away(self, employees, dates):
        """{employee id: per day False, 'leave' or 'mission'}: approved leave and full-day
        errands, the days somebody given a shift will not be there to work it."""
        away = {}

        def mark(employee_id, start, end, what):
            days = away.setdefault(employee_id, [False] * 7)
            for index, day in enumerate(dates):
                if start <= day <= end:
                    days[index] = days[index] or what

        # Leave is another module's (ar_leave); a database without it has no leave to read.
        if 'hr.leave' in self.env:
            for leave in self.env['hr.leave'].sudo().search([
                    ('employee_id', 'in', employees.ids), ('state', '=', 'validate'),
                    ('request_date_from', '<=', dates[-1]), ('request_date_to', '>=', dates[0])]):
                mark(leave.employee_id.id, leave.request_date_from, leave.request_date_to, 'leave')
        for mission in self.env['retail.attendance.mission'].sudo().search([
                ('employee_id', 'in', employees.ids), ('state', '=', 'recorded'),
                ('mission_type', '=', 'full'),
                ('date_from', '<=', dates[-1]), ('date_to', '>=', dates[0])]):
            mark(mission.employee_id.id, mission.date_from, mission.date_to, 'mission')
        return away

    def _steady(self, employees, week):
        """{employee id: (last week's (shift code, day off), how many weeks in a row it held)}."""
        Roster = self.env['retail.shift.roster'].sudo()
        start = week - timedelta(days=7 * STEADY_LOOKBACK_WEEKS)
        weeks = {}
        for row in Roster.search([('employee_id', 'in', employees.ids), ('date', '>=', start),
                                  ('date', '<', week)]):
            monday = Roster._snap_to_saturday(row.date)
            weeks.setdefault(row.employee_id.id, {}).setdefault(monday, []).append(row)
        steady = {}
        for employee_id, by_week in weeks.items():
            pattern, count = None, 0
            for offset in range(1, STEADY_LOOKBACK_WEEKS + 1):
                rows = by_week.get(week - timedelta(days=7 * offset))
                if not rows:
                    break
                shift_id, rest = self._pattern(rows, week - timedelta(days=7 * offset))
                this = (self.env['retail.shift.type'].sudo().browse(shift_id).code
                        if shift_id else False, rest)
                if pattern is None:
                    pattern = this
                elif this != pattern:
                    break
                count += 1
            steady[employee_id] = (pattern, count)
        return steady

    @api.model
    def _pattern(self, rows, week):
        """A week of rows as the screen says it: the shift worked most, and the first rest day."""
        if not rows:
            return False, False
        shifts = Counter(row.shift_type_id.id for row in rows if not row.is_rest and row.shift_type_id)
        rest = sorted((row.date - week).days % 7 for row in rows if row.is_rest)
        return (shifts.most_common(1)[0][0] if shifts else False,
                ORDER[rest[0]] if rest else False)

    @api.model
    def _pattern_of_days(self, days):
        """The same for seven planned days."""
        shifts = Counter(shift for shift, rest, _s, *_x in days if shift and not rest)
        rest = [ORDER[index] for index, (_shift, is_rest, _s, *_x) in enumerate(days) if is_rest]
        return (shifts.most_common(1)[0][0] if shifts else False, rest[0] if rest else False)

    def _same_as_last_rows(self, employees, week):
        """(last week's entered rows that would be written again this week, the employees they
        are for): whoever this week has nothing entered for yet, still working on the day."""
        Roster = self.env['retail.shift.roster'].sudo()
        previous = week - timedelta(days=7)
        rows = Roster.search([
            ('employee_id', 'in', employees.ids), ('date', '>=', previous),
            ('date', '<', week), ('is_temporary', '=', False)])
        entered = {row.employee_id.id for row in Roster.search([
            ('employee_id', 'in', employees.ids), ('date', '>=', week),
            ('date', '<', week + timedelta(days=7)), ('is_temporary', '=', False)])}
        rows = rows.filtered(lambda row: row.employee_id.id not in entered
                             and row.employee_id._retail_employed_on(row.date + timedelta(days=7)))
        return rows, rows.employee_id

    # ------------------------------------------------------------------ the review

    def _review(self, context):
        """What the draft means, from the week as it now stands against the week before:
        {'coverage': each shift day by day, 'diff': only what changed, 'exceptions': what needs a
        look, 'counts': how many of each are still open}."""
        Shift = self.env['retail.shift.type'].sudo()
        people = context['people']
        names = self._day_names()
        day_name = [names[key] for key in ORDER]
        ids = {shift for person in people.values()
               for days in (person['days'], person['last_days'])
               for shift, _r, _s, *_x in days if shift}
        shifts = {shift.id: shift for shift in Shift.browse(ids)}

        def code(day):
            shift_id, rest, _s, *_x = day
            return shifts[shift_id].code if shift_id and not rest else False

        # One line per shift, by its code: a shift whose times changed is still the same shift.
        by_code = {}
        for person in people.values():
            for days in (person['days'], person['last_days']):
                for day in days:
                    if code(day):
                        by_code.setdefault(code(day), shifts[day[0]])
        for person in people.values():
            for day in person['days']:
                if code(day):
                    by_code[code(day)] = shifts[day[0]]
        order = sorted(by_code, key=lambda c: (by_code[c].hour_from, by_code[c].name))

        coverage, short = [], []
        for shift_code in order:
            cells, days_short = [], []
            for index in range(7):
                working = [p for p in people.values() if code(p['days'][index]) == shift_code]
                away = [p for p in working if p['away'][index]]
                last = sum(1 for p in people.values() if code(p['last_days'][index]) == shift_code)
                present = len(working) - len(away)
                state = ('down' if len(working) < last else 'away' if present < last
                         else 'up' if present > last else 'same')
                cells.append({'now': present, 'away': len(away), 'last': last, 'state': state})
                if state == 'down':
                    days_short.append(index)
            shift = by_code[shift_code]
            coverage.append({'code': shift_code, 'shift_id': shift.id, 'label': self._family(shift),
                             'hours': self._hours(shift), 'family': shift.shift_family,
                             'cells': cells})
            if days_short:
                short.append((shift, days_short, cells))

        exceptions = []

        def add(kind, key, title, detail='', employees=(), shift=False, day=False, can_ack=True):
            exceptions.append({
                'key': key, 'kind': kind, 'severity': SEVERITY[kind], 'title': title,
                'detail': detail, 'employee_ids': [e.id for e in employees],
                'shift_id': shift.id if shift else False, 'day': day, 'can_ack': can_ack,
                'done': can_ack and key in context['acknowledged']})

        for shift, days_short, cells in short:
            moved = [p['employee'] for p in people.values()
                     if any(code(p['last_days'][i]) == shift.code
                            and code(p['days'][i]) != shift.code for i in days_short)]
            add('short', 'short:%s:%s' % (shift.code, ','.join(map(str, days_short))),
                _("%(shift)s: fewer than last week on %(days)s",
                  shift=self._label(shift), days=self._join([day_name[i] for i in days_short])),
                self._join([_("%(day)s %(now)s instead of %(last)s", day=day_name[i],
                              now=cells[i]['now'] + cells[i]['away'], last=cells[i]['last'])
                            for i in days_short]),
                employees=moved, shift=shift, day=days_short[0])

        for person in people.values():
            employee, days = person['employee'], person['days']
            working = [i for i in range(7) if code(days[i])]
            # Away on a day with a shift: they count, but will not be there.
            on_leave = _("%(name)s is on approved leave on %(days)s")
            on_errand = _("%(name)s is out on an errand on %(days)s")
            for what, text in (('leave', on_leave), ('mission', on_errand)):
                hit = [i for i in working if person['away'][i] == what]
                if hit:
                    shift = shifts[days[hit[0]][0]]
                    add('away', 'away:%s:%s:%s' % (employee.id, what, ','.join(map(str, hit))),
                        text % {'name': employee.name, 'days': self._join([day_name[i] for i in hit])},
                        _("Given %(shift)s on those days, so not counted on it.",
                          shift=self._label(shift)),
                        employees=employee, shift=shift, day=hit[0])
            # Two shifts in a row that overlap: the first not over when the second starts.
            previous_days = [person['last_days'][6]] + days
            for index in range(7):
                first, second = previous_days[index], previous_days[index + 1]
                if not (code(first) and code(second)):
                    continue
                ends = shifts[first[0]].hour_to + (24 if shifts[first[0]].crosses_midnight else 0)
                if ends > 24 + shifts[second[0]].hour_from:
                    before = day_name[index - 1] if index else _("last Friday")
                    add('overlap', 'overlap:%s:%s' % (employee.id, index),
                        _("%(name)s: %(first)s on %(day1)s and %(second)s on %(day2)s",
                          name=employee.name, first=self._label(shifts[first[0]]), day1=before,
                          second=self._label(shifts[second[0]]), day2=day_name[index]),
                        _("The two shifts overlap: the first is not over when the second starts."),
                        employees=employee, shift=shifts[second[0]], day=index, can_ack=False)
            # A change after weeks of the same, and a week with no day off.
            if person['editable'] and working:
                pattern, weeks = person['steady']
                shift_id, rest_day = self._pattern_of_days(days)
                now = (shifts[shift_id].code if shift_id else False, rest_day)
                if pattern and weeks >= UNUSUAL_AFTER_WEEKS and now != pattern:
                    if now[0] and pattern[0] and now[0] != pattern[0]:
                        add('unusual', 'unusual:%s:shift:%s' % (employee.id, now[0]),
                            _("%(name)s moves to %(shift)s", name=employee.name,
                              shift=self._label(shifts[shift_id])),
                            _("The same shift for the last %(weeks)s weeks.", weeks=weeks),
                            employees=employee, shift=shifts[shift_id])
                    if now[1] and pattern[1] and now[1] != pattern[1]:
                        add('unusual', 'unusual:%s:rest:%s' % (employee.id, now[1]),
                            _("%(name)s: day off now %(after)s instead of %(before)s",
                              name=employee.name, after=names[now[1]], before=names[pattern[1]]),
                            _("%(before)s for the last %(weeks)s weeks.",
                              before=names[pattern[1]], weeks=weeks), employees=employee)
                if not any(rest for _shift, rest, _s, *_x in days) \
                        and all(code(days[i]) for i in range(7) if person['employed'][i]) \
                        and all(person['employed']):
                    add('unusual', 'unusual:%s:norest' % employee.id,
                        _("%(name)s works all seven days, with no day off", name=employee.name),
                        employees=employee)
            # Days with nothing on them, among the days they work here.
            if person['editable']:
                empty = [i for i in range(7) if person['employed'][i] and not days[i][0]
                         and not days[i][1]]
                if empty and len(empty) == sum(person['employed']):
                    add('unassigned', 'unassigned:%s' % employee.id,
                        _("%(name)s has no shift this week", name=employee.name),
                        _("Not on last week's roster either.") if not any(
                            code(day) for day in person['last_days']) else '',
                        employees=employee)
                elif empty:
                    add('unassigned', 'unassigned:%s:%s' % (employee.id, ','.join(map(str, empty))),
                        _("%(name)s has nothing on %(days)s", name=employee.name,
                          days=self._join([day_name[i] for i in empty])),
                        employees=employee, day=empty[0])
            # Leaving or starting during the week: the days outside it are not written.
            employed = person['employed']
            if any(employed) and not all(employed):
                if employed[0]:
                    last = max(i for i in range(7) if employed[i])
                    add('leaving', 'leaving:%s' % employee.id,
                        _("%(name)s leaves on %(day)s", name=employee.name, day=day_name[last]),
                        _("The days after it are not written."), employees=employee)
                else:
                    first = min(i for i in range(7) if employed[i])
                    add('leaving', 'starting:%s' % employee.id,
                        _("%(name)s starts on %(day)s", name=employee.name, day=day_name[first]),
                        _("The days before it are not written."), employees=employee)

        exceptions.sort(key=lambda e: (e['done'], list(SEVERITY).index(e['kind'])))
        counts = Counter(e['kind'] for e in exceptions if not e['done'])
        return {
            'coverage': coverage,
            'diff': self._diff(context, shifts, code, day_name, names),
            'exceptions': exceptions,
            'counts': {kind: counts.get(kind, 0) for kind in SEVERITY},
            'open': sum(counts.values()),
        }

    def _diff(self, context, shifts, code, day_name, names):
        """Only what changed against last week, person by person, and shifts whose times did."""
        Shift = self.env['retail.shift.type'].sudo()
        diff = {'added': [], 'removed': [], 'moved': [], 'rest': [], 'times': []}
        for person in context['people'].values():
            employee, days, last = person['employee'], person['days'], person['last_days']
            now_has, last_has = any(code(d) for d in days), any(code(d) for d in last)
            if now_has and not last_has:
                diff['added'].append({'name': employee.name, 'note': _("new this week")})
                continue
            if last_has and not now_has:
                employed = person['employed']
                note = (_("leaves on %(day)s", day=day_name[max(
                    i for i in range(7) if employed[i])]) if any(employed) and not all(employed)
                    and employed[0] else _("no shift this week"))
                diff['removed'].append({'name': employee.name, 'note': note})
                continue
            if not now_has:
                continue
            shift_now, rest_now = self._pattern_of_days(days)
            shift_last, rest_last = self._pattern_of_days(last)
            if shifts[shift_now].code != shifts[shift_last].code:
                diff['moved'].append({'name': employee.name, 'before': self._label(shifts[shift_last]),
                                      'after': self._label(shifts[shift_now]), 'note': ''})
            else:
                other = [i for i in range(7) if code(days[i]) and code(last[i])
                         and code(days[i]) != code(last[i])]
                if other:
                    diff['moved'].append({
                        'name': employee.name, 'before': self._label(shifts[last[other[0]][0]]),
                        'after': self._label(shifts[days[other[0]][0]]),
                        'note': _("%(days)s only", days=self._join([day_name[i] for i in other]))})
            if rest_now and rest_last and rest_now != rest_last:
                diff['rest'].append({'name': employee.name, 'before': names[rest_last],
                                     'after': names[rest_now], 'note': ''})
        # A shift whose times changed between the weeks (a new version of it in force).
        codes = Counter(code(d) for p in context['people'].values() for d in p['days'] if code(d))
        for shift_code, count in codes.items():
            for index, day in enumerate(context['dates']):
                now = Shift._in_force(shift_code, day)
                before = Shift._in_force(shift_code, day - timedelta(days=7))
                if now and before and (now.hour_from, now.hour_to) != (before.hour_from, before.hour_to):
                    diff['times'].append({
                        'name': self._family(now), 'before': self._hours(before),
                        'after': self._hours(now),
                        'note': _("from %(day)s, %(count)s people on it", day=day_name[index],
                                  count=count)})
                    break
        return diff

    # ------------------------------------------------------------------ small helpers

    def _entry_department(self, department_id):
        department = self.env['hr.department'].browse(department_id).exists()
        if not department or department not in self.env['hr.department'].search(
                self._branch_domain()):
            raise UserError(_("Choose a branch you may enter the roster of."))
        self._check_may_enter()
        return department

    def _entry_week(self, department_id, week_start):
        """The branch and the Saturday, for a call that changes the week."""
        department = self._entry_department(department_id)
        week = self.env['retail.shift.roster']._snap_to_saturday(
            fields.Date.to_date(week_start))
        return department, week

    def _shown_shifts(self):
        # Not the office's fixed day: a branch on a weekly roster is never given it.
        return self.env['retail.shift.type'].search(
            [('active', '=', True), ('shift_family', '!=', 'fixed')], order='hour_from, name')

    def _day_names(self):
        return dict(self.env['retail.shift.assignment.line']._fields['rest_day']
                    ._description_selection(self.env))

    def _family(self, shift):
        families = dict(self.env['retail.shift.type']._fields['shift_family']
                        ._description_selection(self.env))
        return families.get(shift.shift_family, shift.name)

    def _hours(self, shift):
        return self.env._("%(start)s to %(end)s", start=_clock(shift.hour_from),
                          end=_clock(shift.hour_to))

    def _label(self, shift):
        return self.env._("%(family)s %(start)s to %(end)s", family=self._family(shift),
                          start=_clock(shift.hour_from), end=_clock(shift.hour_to))

    def _join(self, items):
        # The reader's own comma: a term with no letters never reaches the translations.
        return ("، " if (self.env.lang or '').startswith('ar') else ", ").join(items)

    def _when(self, moment):
        if not moment:
            return ''
        local = fields.Datetime.context_timestamp(self, moment)
        return local.strftime('%d/%m %H:%M')

    def _stamp(self, record):
        return {'by': record.approved_by_id.name or '', 'on': self._when(record.approved_on),
                'repeat': record.origin == 'repeat'}

    # ------------------------------------------------------------------ one person's year

    @api.model
    def retail_shift_history(self, employee_id, year=False):
        """One person's shifts over a calendar year: every day's shift or day off as the roster gave it, with
        its times as they were then, the days absent or on leave over it, the totals, the weeks
        their shift or day off changed, and every change made to a day already entered
        (retail.shift.roster.log) -- nothing about a day is lost by correcting it.

        Read by HR, operations and whoever reads every file."""
        employee = self._history_employee(employee_id)
        today = fields.Date.context_today(self)
        year = int(year or today.year)
        start, end = date(year, 1, 1), date(year, 12, 31)
        Roster = self.env['retail.shift.roster'].sudo()
        rows = Roster.search([('employee_id', '=', employee.id), ('date', '>=', start),
                              ('date', '<=', end)], order='date')
        families = dict(self.env['retail.shift.type']._fields['shift_family']
                        ._description_selection(self.env))
        day_names = self._day_names()
        edits = self.env['retail.shift.roster.log'].sudo().search([
            ('employee_id', '=', employee.id), ('date', '>=', start), ('date', '<=', end)])
        edited = set(edits.mapped('date'))

        days, counts = {}, Counter()
        for row in rows:
            if row.is_rest:
                days[row.date] = ['rest', _("Day off"), row.is_temporary, row.date in edited]
            elif row.shift_type_id:
                days[row.date] = [row.shift_type_id.shift_family, self._label(row.shift_type_id),
                                  row.is_temporary, row.date in edited]
        states = dict(self.env['retail.attendance.day']._fields['state']
                      ._description_selection(self.env))
        for day in self.env['retail.attendance.day'].sudo().search_read(
                [('employee_id', '=', employee.id), ('date', '>=', start), ('date', '<=', end),
                 ('state', 'in', HISTORY_STATES)], ['date', 'state']):
            shown = days.get(day['date'])
            days[day['date']] = [day['state'], " · ".join(
                filter(None, [states[day['state']], shown and shown[0] != 'rest' and shown[1]])),
                False, day['date'] in edited]
        for code, _label, _copied, _edited in days.values():
            counts[code] += 1
        # Days that should have had a roster and had none: from hire to today, this year.
        hired = employee.hire_date or employee.create_date.date()
        last = min(today, end)
        first = max(start, hired)
        counts['none'] = sum(1 for offset in range(max(0, (last - first).days + 1))
                             if first + timedelta(days=offset) not in days)

        totals = [{'key': key, 'label': families.get(key, key), 'count': counts[key]}
                  for key in ('morning', 'evening', 'split', 'night', 'fixed') if counts[key]]
        labels = {'rest': _("Day off"), 'absent': states['absent'], 'leave': states['leave'],
                  'none': _("No roster")}
        totals += [{'key': key, 'label': text, 'count': counts[key]}
                   for key, text in labels.items()]
        rest_days = Counter(ORDER[(row.date.weekday() + 2) % 7] for row in rows if row.is_rest)
        return {
            'employee_id': employee.id, 'name': employee.name,
            'job': employee.job_id.name or employee.job_title or '',
            'branch': (employee.department_id._retail_branch() or employee.department_id).name or '',
            'year': year, 'this_year': today.year, 'today': fields.Date.to_string(today),
            'has_before': bool(Roster.search_count([('employee_id', '=', employee.id),
                                                    ('date', '<', start)])),
            'days': {fields.Date.to_string(day): value for day, value in days.items()},
            'totals': totals,
            'usual_rest': day_names[rest_days.most_common(1)[0][0]] if rest_days else '',
            'changes': self._history_changes(rows, day_names),
            'edits': [self._history_edit(edit) for edit in edits],
        }

    def _history_edit(self, edit):
        def what(shift, is_rest):
            return _("Day off") if is_rest else self._label(shift) if shift else _("No roster")

        return {
            'date': fields.Date.to_string(edit.date),
            'before': what(edit.old_shift_type_id, edit.old_is_rest),
            'after': _("Taken off the roster") if edit.removed
            else what(edit.new_shift_type_id, edit.new_is_rest),
            'copied': edit.old_is_temporary,
            'by': _("the system") if edit.user_id.id == SUPERUSER_ID else edit.user_id.name or '',
            'on': self._when(edit.create_date),
            'reason': edit.reason or '',
        }

    def _history_changes(self, rows, day_names):
        """[{'date', 'what', 'before', 'after', 'by'}], newest first: the weeks whose shift or day
        off differs from the week before, each week read as the entry screen reads it, with who
        entered it."""
        Roster = self.env['retail.shift.roster']
        weeks = {}
        for row in rows:
            weeks.setdefault(Roster._snap_to_saturday(row.date), []).append(row)
        Shift = self.env['retail.shift.type'].sudo()
        changes, previous = [], None
        for week in sorted(weeks):
            pattern = self._pattern(weeks[week], week)
            if previous and pattern != previous:
                when, week_changes = fields.Date.to_string(week), []
                author = weeks[week][0].create_uid
                by = _("the system") if author.id == SUPERUSER_ID else author.name or ''
                if pattern[0] and previous[0] and pattern[0] != previous[0]:
                    week_changes.append({'date': when, 'what': 'shift', 'by': by,
                                         'before': self._label(Shift.browse(previous[0])),
                                         'after': self._label(Shift.browse(pattern[0]))})
                if pattern[1] and previous[1] and pattern[1] != previous[1]:
                    week_changes.append({'date': when, 'what': 'rest', 'by': by,
                                         'before': day_names[previous[1]],
                                         'after': day_names[pattern[1]]})
                changes = week_changes + changes
            previous = pattern if any(pattern) else previous
        return changes[:HISTORY_CHANGES]

    def _history_employee(self, employee_id):
        employee = self.env['hr.employee'].sudo().browse(employee_id).exists()
        user = self.env.user
        if employee and (self._may_enter_rosters() or any(user.has_group(g) for g in HISTORY_READERS)):
            return employee
        raise UserError(_("The shifts of the year are read by HR, operations and the management."))
