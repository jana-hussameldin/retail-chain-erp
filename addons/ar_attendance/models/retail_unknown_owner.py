"""Who an unknown terminal number probably is.

A number nobody is enrolled under is somebody of that branch whose finger was registered on the
terminal and never linked here. The terminals send no names, so the suggestion comes from what
the system does know, and says why for each person it offers:

  * whoever of the branch has no scans of their own on the days the number scanned -- a person
    scanning under an unknown number shows up nowhere else;
  * whoever joined shortly before the number first appeared -- a new hire is registered on the
    terminal on their first days;
  * whoever was marked absent on the days the number scanned.

Ruled out: anybody already enrolled on that terminal, anybody hired after the number had already
been scanning for a week, anybody who had left before it first appeared.

A suggestion only: HR still picks the person, and nothing is linked until they do.
"""
from collections import defaultdict
from zoneinfo import ZoneInfo

from odoo import _, api, models

NEW_HIRE_DAYS = 14
HIRED_AFTER_TOLERANCE = 7
SUGGESTIONS = 3


class RetailUnknownOwner(models.Model):
    _inherit = 'retail.attendance.punch'

    @api.model
    def _retail_suggest_owners(self, device, number, memo=None):
        """[(employee, score, [reason, ...])] most likely first, at most three.

        `memo` (a dict) shares one terminal's reading between its numbers: the list of unknown
        numbers asked this for every row, about seven queries each, reading the same terminal's
        people and scans again for every number on it."""
        device = device.sudo()
        branch = device.department_id
        if not branch:
            return []
        known = self._retail_suggest_terminal(device, {} if memo is None else memo)
        days = known['days_of'].get(number)
        candidates = known['candidates']
        if not days or not candidates:
            return []
        first = min(days)
        own_days, absent_days = known['own_days'], known['absent_days']

        suggestions = []
        for employee in candidates:
            hired, left = employee.hire_date, employee.departure_date
            if hired and (hired - first).days > HIRED_AFTER_TOLERANCE:
                continue
            if left and left < first:
                continue
            score, reasons = 0.0, []
            overlap = len(own_days[employee.id] & days) / len(days)
            if not overlap:
                score += 2
                reasons.append(_("no scans of their own on the days this number scanned"))
            else:
                score -= 2 * overlap
            if hired and 0 <= (first - hired).days <= NEW_HIRE_DAYS:
                score += 3
                reasons.append(_("joined on %(date)s, %(days)s day(s) before the number first "
                                 "scanned", date=hired, days=(first - hired).days))
            absent = len(absent_days[employee.id] & days)
            if absent:
                score += absent / len(days)
                reasons.append(_("marked absent on %(count)s of those days", count=absent))
            if score > 0:
                suggestions.append((employee, score, reasons))
        suggestions.sort(key=lambda item: (-item[1], item[0].name or ''))
        return suggestions[:SUGGESTIONS]

    @api.model
    def _retail_suggest_terminal(self, device, memo):
        """What every number on `device` is weighed against, read once: the local days each
        unknown number scanned, the branch's people not enrolled on it, and their own scan days
        and absence days over the whole span those numbers cover."""
        if device.id in memo:
            return memo[device.id]
        Punch = self.sudo()
        tz = self.env['retail.attendance.punch']._pairing_settings()['tz']
        utc = ZoneInfo('UTC')
        local_day = lambda moment: moment.replace(tzinfo=utc).astimezone(tz).date()  # noqa: E731
        days_of = defaultdict(set)
        times = []
        for punch in Punch.search_read([('device_id', '=', device.id),
                                        ('state', '=', 'unmatched')],
                                       ['device_user_id', 'punch_time']):
            days_of[punch['device_user_id']].add(local_day(punch['punch_time']))
            times.append(punch['punch_time'])
        enrolled = self.env['retail.device.enrolment'].sudo().search(
            [('device_id', '=', device.id)]).employee_id
        candidates = self.env['hr.employee'].sudo().search([
            ('department_id', 'child_of', device.department_id.id),
            ('id', 'not in', enrolled.ids)]) if times else self.env['hr.employee']
        own_days, absent_days = defaultdict(set), defaultdict(set)
        if candidates:
            for punch in Punch.search_read([
                    ('employee_id', 'in', candidates.ids), ('state', '!=', 'unmatched'),
                    ('punch_time', '>=', min(times)), ('punch_time', '<=', max(times))],
                    ['employee_id', 'punch_time']):
                own_days[punch['employee_id'][0]].add(local_day(punch['punch_time']))
            every_day = sorted(set().union(*days_of.values()))
            for day in self.env['retail.attendance.day'].sudo().search_read([
                    ('employee_id', 'in', candidates.ids), ('state', '=', 'absent'),
                    ('date', 'in', every_day)], ['employee_id', 'date']):
                absent_days[day['employee_id'][0]].add(day['date'])
        memo[device.id] = {'days_of': days_of, 'candidates': candidates,
                           'own_days': own_days, 'absent_days': absent_days}
        return memo[device.id]
