"""The month at a glance: one row per person, one square per day, coloured by
how the day was judged, and each row's share of scheduled days kept.

"Attendance Days" lists a branch's month as three thousand rows; who is late every other day only
shows by filtering and counting. Here it is a row with orange in it. Read through the reader's own
access to the days, so HR sees the chain, and a square or a name
opens the person's month (retail_month_person.py).
"""
from collections import defaultdict

from odoo import _, api, fields, models
from odoo.tools.misc import babel_locale_parse
from babel.dates import format_date as babel_format_date

# The day's verdict as the map colours it.
TONES = {
    'ok': 'present', 'permission': 'present', 'mission': 'present',
    'warning': 'late', 'deduction': 'late',
    'absent': 'absent', 'leave': 'leave', 'rest': 'rest', 'review': 'review',
    'none': 'none',
}
# Rest days a month holds before the next one is shown to HR to decide. Shown, not judged: HR opens
# it and decides.
RESTS_A_MONTH = 4
# Days that count in the share kept: the ones a person was expected in and that are judged. A day
# waiting for HR's review is not held against anyone yet. A day left before the end was expected and
# is not kept: the share measures punctuality, the money is separate.
EXPECTED = ('present', 'late', 'absent', 'motammem')


class RetailMonthMap(models.AbstractModel):
    _name = 'retail.attendance.month.map'
    _description = "Attendance Month Map"

    @api.model
    def _retail_month_bands(self, dates):
        """The calendar months the financial month spans, each with its number of days: the 21st
        to the 20th crosses one, and the map has to show where."""
        locale = babel_locale_parse(self.env.lang or 'en_US')
        bands = []
        for day in dates:
            if bands and bands[-1]['key'] == (day.year, day.month):
                bands[-1]['span'] += 1
            else:
                bands.append({'key': (day.year, day.month), 'span': 1,
                              'label': babel_format_date(day, 'MMMM y', locale=locale)})
        return [{'label': band['label'], 'span': band['span']} for band in bands]

    # Called from the screen with the branch and the anchor date as plain values: without api.model,
    # Odoo read the first as record ids, so the date landed in department_id and every step back or
    # other branch opened this month again.
    @api.model
    def retail_month_map(self, department_id=False, anchor=False):
        """{branches, department_id, date_from, date_to, label, days, rows, totals} for one
        branch at a time; `branches` carries every branch's own figures for the cards above."""
        Company = self.env['res.company']
        date_from, date_to = Company._retail_financial_month(
            fields.Date.to_date(anchor) if anchor else None)
        Day = self.env['retail.attendance.day']
        # Read through the reader's own access. With the rows that only keep the days in order
        # (active=False: a rest day nobody scanned on, a day before the branch's terminal worked),
        # so every square opens and HR can decide it. They count in no figure: those read the judged
        # days only.
        days = Day.with_context(active_test=False).search(
            [('date', '>=', date_from), ('date', '<=', date_to)], order='date')
        Department = self.env['hr.department']
        branches = Department.search(Department._retail_branches_domain(), order='name')
        tree = {branch: set(branch._retail_subtree().ids) for branch in branches}
        by_branch = defaultdict(lambda: Day.browse())
        for branch, ids in tree.items():
            by_branch[branch] = days.filtered(lambda record: record.department_id.id in ids)
        branches = branches.filtered(lambda branch: by_branch[branch])
        branch = branches.filtered(lambda b: b.id == department_id)[:1] or branches[:1]
        dates = []
        day = date_from
        while day <= date_to:
            dates.append(day)
            day = fields.Date.add(day, days=1)
        states = dict(Day._fields['state']._description_selection(self.env))
        by_employee = defaultdict(dict)
        for record in by_branch[branch] if branch else Day.browse():
            by_employee[record.employee_id][record.date] = record
        # Short enough for a column a square wide; Monday first, as date.weekday counts.
        weekdays = (_("Mon"), _("Tue"), _("Wed"), _("Thu"), _("Fri"), _("Sat"), _("Sun"))
        absent_by_day = defaultdict(int)
        rows = []
        for employee, judged in by_employee.items():
            cells, counts = [], defaultdict(int)
            rests = 0
            for day in dates:
                record = judged.get(day)
                tone = _tone(record) if record else 'none'
                title = "%s · %s" % (day.strftime('%d/%m'), states[record.state])                     if record else ''
                # Left before the end: its own square with the minutes. A late day stays late; its
                # minutes of «المتمم» go in the title.
                if record and record.motammem_minutes:
                    title = _("%(title)s · %(minutes)s min not worked", title=title,
                              minutes=record.motammem_minutes)
                if record and record.late_forgiven:
                    title = _("%(title)s · %(minutes)s min late, not charged: the full day was "
                              "worked", title=title, minutes=record.late_minutes)
                if tone == 'rest':
                    rests += 1
                    if rests > RESTS_A_MONTH:
                        tone = 'rest_extra'
                        title = _("%(title)s · rest day no. %(n)s this month: for HR to decide",
                                  title=title, n=rests)
                if record and record.active:
                    counts[_tone(record)] += 1
                    if tone == 'absent':
                        absent_by_day[day] += 1
                cells.append({
                    'id': record.id if record else False, 'tone': tone,
                    'late': (record.late_minutes if record.late_forgiven
                             else record.excess_minutes) if record and tone == 'late' else 0,
                    'motammem': record.motammem_minutes if tone == 'motammem' else 0,
                    'title': title})
            rows.append({
                'id': employee.id, 'name': employee.name, 'cells': cells,
                'kept': _kept(counts), 'present': counts['present'], 'late': counts['late'],
                'motammem': counts['motammem'],
                'absent': counts['absent'], 'leave': counts['leave'],
            })
        rows.sort(key=lambda row: row['name'])
        totals = _tally(by_branch[branch].filtered('active')) if branch else defaultdict(int)
        return {
            'branches': [dict(_branch_card(by_branch[b].filtered('active')), id=b.id, name=b.name)
                         for b in branches],
            'department_id': branch.id,
            'date_from': fields.Date.to_string(date_from),
            'date_to': fields.Date.to_string(date_to),
            'label': _("%(start)s to %(end)s", start=date_from.strftime('%d/%m/%Y'),
                       end=date_to.strftime('%d/%m/%Y')),
            'days': [{'date': fields.Date.to_string(day), 'day': day.day,
                      'weekday': weekdays[day.weekday()],
                      'friday': day.weekday() == 4, 'absent': absent_by_day[day],
                      'month_start': day.day == 1}
                     for day in dates],
            'months': self._retail_month_bands(dates),
            'rows': rows,
            'totals': {'kept': _kept(totals), 'present': totals['present'],
                       'late': totals['late'], 'absent': totals['absent'],
                       'leave': totals['leave'], 'review': totals['review'],
                       'motammem': totals['motammem']},
        }


def _tone(record):
    """The day's square. A lateness the full day made up stays late, and a kept day left before
    the end is «المتمم»: neither is kept."""
    tone = TONES.get(record.state, 'review')
    if tone == 'present' and record.late_forgiven:
        return 'late'
    if tone == 'present' and record.motammem_minutes:
        return 'motammem'
    return tone


def _tally(days):
    counts = defaultdict(int)
    for record in days:
        counts[_tone(record)] += 1
    return counts


def _kept(counts):
    expected = sum(counts[tone] for tone in EXPECTED)
    return round(100 * counts['present'] / expected) if expected else None


def _branch_card(days):
    counts = _tally(days)
    return {'kept': _kept(counts), 'late': counts['late'], 'absent': counts['absent'],
            'people': len(days.employee_id)}
