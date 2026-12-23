"""Invoices a cashier takes in an hour: the invoices
of the mirror over the cashiers the fingerprint saw at work, branch by branch and hour by hour. The
one figure no other system here can give, because the attendance and the sales are in one place.

A cashier is a person whose job is one of CASHIER_JOBS; the hours counted are the minutes of their
attendance inside each hour of the day, on the business days of the period, so a cashier who left at
half past counts half. A branch's figure for an hour is its invoices in that hour over the whole period,
divided by its cashier-hours in that hour over the same days."""
from datetime import datetime, time, timedelta
from zoneinfo import ZoneInfo

from odoo import fields, models

from ..advice.engine import _note
from ..core.sections import _drill, _kpi, _matrix, _notes, _num
from ..core.sql import SALE
from .sales import DAY_STARTS_AT

CAIRO, UTC = ZoneInfo('Africa/Cairo'), ZoneInfo('UTC')
CASHIER_JOBS = ('كاشير',)
# Invoices one cashier takes in an hour: comfortable below the first, a queue above the second.
LABOR_BANDS = (15, 25)
# An hour a branch is staffed for this little (cashier-hours over the period) says nothing yet.
MIN_CASHIER_HOURS = 1.0
# Fewer invoices than this a cashier, with two cashiers or more on average: more tills than needed.
OVERSTAFFED_BELOW = 8
OVERSTAFFED_FROM_CASHIERS = 2
# An attendance without a check-out counts this long after the check-in at most.
OPEN_MAX_HOURS = 16


def _runs(indexes):
    """[[3, 4, 5], [9]] from [3, 4, 5, 9]: the hours next to each other, as stretches."""
    runs = []
    for index in indexes:
        if runs and runs[-1][-1] == index - 1:
            runs[-1].append(index)
        else:
            runs.append([index])
    return runs


class RetailSmartSalesLabor(models.AbstractModel):
    _inherit = 'retail.smart.sales'

    def _cashier_hours(self, start, end, stores):
        """{sto_id: {hour: cashier-hours}} over the business days start..end, each from DAY_STARTS_AT
        to the next (the invoices of one at night are its day's, as on the hours page), Cairo time,
        from the attendance of the cashiers of each store's branch. One still at work counts to now,
        and at most OPEN_MAX_HOURS after the check-in: a check-out forgotten is not a cashier at work
        for days. One query, however long the period."""
        Store = self.env['retail.sales.store'].sudo()
        domain = [('department_id', '!=', False)] + ([('sto_id', 'in', stores)] if stores is not None else [])
        store_of = {}
        for store in Store.search(domain, order='sto_id'):
            store_of.setdefault(store.department_id.id, store.sto_id)
        if not store_of:
            return {}
        cashiers = self.env['hr.employee'].sudo().with_context(active_test=False).search([
            ('job_id.name', 'in', CASHIER_JOBS), ('department_id', 'child_of', list(store_of))])
        sto_of_employee = {}
        for employee in cashiers:
            # The nearest branch above the person's own section.
            for department in reversed(employee.department_id.parent_path.strip('/').split('/')):
                if int(department) in store_of:
                    sto_of_employee[employee.id] = store_of[int(department)]
                    break
        if not sto_of_employee:
            return {}
        first = datetime.combine(start, time(DAY_STARTS_AT), CAIRO).astimezone(UTC).replace(tzinfo=None)
        last = datetime.combine(end + timedelta(days=1), time(DAY_STARTS_AT), CAIRO).astimezone(UTC).replace(tzinfo=None)
        self.env['hr.attendance'].flush_model(['employee_id', 'check_in', 'check_out'])
        # Cairo is a whole number of hours from UTC, so an hour of one is an hour of the other.
        self.env.cr.execute("""
            WITH spans AS (
                SELECT employee_id, greatest(check_in, %(first)s) AS a,
                       least(coalesce(check_out, least(%(now)s, check_in + %(open)s * interval '1 hour')),
                             %(last)s) AS b
                FROM hr_attendance
                WHERE employee_id = ANY(%(employees)s) AND check_in < %(last)s
                      AND coalesce(check_out, %(now)s) > %(first)s)
            SELECT employee_id,
                   extract(hour FROM (slot AT TIME ZONE 'UTC') AT TIME ZONE 'Africa/Cairo')::int,
                   sum(extract(epoch FROM least(b, slot + interval '1 hour') - greatest(a, slot))) / 3600
            FROM spans, generate_series(date_trunc('hour', a), b - interval '1 microsecond', interval '1 hour') AS slot
            WHERE b > a
            GROUP BY 1, 2""", {'first': first, 'last': last, 'now': fields.Datetime.now(), 'open': OPEN_MAX_HOURS,
                               'employees': list(sto_of_employee)})
        hours = {}
        for employee, hour, worked in self.env.cr.fetchall():
            row = hours.setdefault(sto_of_employee[employee], {})
            row[hour] = row.get(hour, 0.0) + float(worked)
        return hours

    def _labor(self, p, stores, names, cells, hours):
        """The hours page's card, matrix and suggestions for invoices a cashier takes in an hour.
        `cells` is {hour: {sto_id: invoices}} over the period, `hours` the hours in the page's order."""
        _ = self.env._
        staffed = self._cashier_hours(p['start'], p['end'], stores)
        low, high = LABOR_BANDS

        def rate(sto, hour):
            worked = staffed.get(sto, {}).get(hour, 0.0)
            if worked < MIN_CASHIER_HOURS:
                return None
            return _num(cells.get(hour, {}).get(sto, 0) / worked, 1)

        store_ids = [s for s in sorted(staffed, key=lambda s: names.get(s, str(s))) if staffed[s]]
        rows = [{
            'label': names.get(sto, str(sto)),
            'cells': [rate(sto, hour) for hour in hours],
            'cell_drills': [_drill('invoices', start=p['start'], end=p['end'], stores=[sto], hour=hour,
                                   doc_type=SALE) for hour in hours],
            'drill': _drill('invoices', start=p['start'], end=p['end'], stores=[sto], doc_type=SALE),
        } for sto in store_ids]

        # The card reads the same cells as the matrix: an hour without a cashier at work is left out
        # of both sides, not counted as invoices nobody took.
        rated = [(s, h) for s in store_ids for h in hours if staffed[s].get(h, 0.0) >= MIN_CASHIER_HOURS]
        invoices = sum(cells.get(h, {}).get(s, 0) for s, h in rated)
        worked = sum(staffed[s][h] for s, h in rated)
        days = p['days'] or 1
        notes = []
        for sto, row in zip(store_ids, rows):
            name = names.get(sto, str(sto))
            busy = [i for i, value in enumerate(row['cells']) if value is not None and value > high]
            idle = [i for i, value in enumerate(row['cells'])
                    if value is not None and value < OVERSTAFFED_BELOW
                    and staffed[sto].get(hours[i], 0.0) / days >= OVERSTAFFED_FROM_CASHIERS]
            for run in _runs(busy):
                notes.append(_note('bad', name, _(
                    "%(branch)s, from %(start)s to %(end)s: a cashier takes more than %(high)s invoices an "
                    "hour. Another cashier at these hours shortens the queue.", branch=name, high=high,
                    start=self._egyptian_hour(hours[run[0]]), end=self._egyptian_hour((hours[run[-1]] + 1) % 24)),
                    impact=len(run), drill=row['drill']))
            for run in _runs(idle):
                notes.append(_note('warn', name, _(
                    "%(branch)s, from %(start)s to %(end)s: fewer than %(low)s invoices a cashier an hour, with "
                    "two cashiers or more at work. One of them can cover the busy hours instead.", branch=name,
                    low=OVERSTAFFED_BELOW, start=self._egyptian_hour(hours[run[0]]),
                    end=self._egyptian_hour((hours[run[-1]] + 1) % 24)),
                    impact=len(run), drill=row['drill']))
        kpi = _kpi('per_cashier', _("Invoices a cashier takes an hour"),
                   _num(invoices / worked, 1) if worked else None, kind='num',
                   sub=_("the fingerprint's cashiers at work against the invoices"),
                   hint=_("The branches' invoices over the hours their cashiers were at work by the "
                          "fingerprint, in the period. Below %(low)s a cashier is comfortable, above "
                          "%(high)s there is a queue.", low=low, high=high))
        sections = [
            _matrix('labor', _("Invoices a cashier takes in an hour"), _("Branch"),
                    [{'key': h, 'label': self._egyptian_hour(h, short=True)} for h in hours], rows,
                    sub=_("green comfortable (under %(low)s), amber busy, red a queue (over %(high)s); "
                          "empty where the fingerprint saw no cashier", low=low, high=high),
                    value_kind='num', bands=[low, high]),
            _notes('labor_moves', _("Cashiers to move"),
                   sorted(notes, key=lambda n: (n['tone'] != 'bad', -n['impact'])),
                   sub=_("from the hours above; no new hire, the same people at other hours")),
        ] if rows else []
        return kpi, sections
