"""The Sales menu: departments in every branch, hours and the tills, quantities by unit."""
from odoo import models

from ..advice.engine import GOOD_BRANCH, _kpi_of, _note, _rows_of
from ..core.sections import _column, _drill, _fmt_money, _fmt_pct, _kpi, _matrix, _num, _pct, _share, _table
from ..core.sql import SALE

# The business hours read as a day: a shift that runs past midnight sells at 00:00-03:00 of the
# same sales day, so the hours are listed from the morning round to the small hours.
DAY_STARTS_AT = 6
WARN_SECTOR = -10.0
# A department's pounds this many points above its quantity: the price, not the customers, holds it.
PRICE_HOLDS = 5.0
PEAK_SHARE = 12.0          # one hour carrying this share of the invoices is the hour to staff for
QUIET_FLOOR = 2.0          # an hour under this share of the invoices is a till open early or late
TILL_LOAD = 2.0            # a cashier ringing up this many times the middle cashier's rate an hour


class RetailSmartSalesSales(models.AbstractModel):
    _inherit = 'retail.smart.sales'

    # ------------------------------------------------------------------ departments in every branch

    def _page_departments(self, cur, p, stores, names):
        _ = self.env._
        args = {'start': p['start'], 'end': p['end'], 'stores': stores,
                'pstart': p['prev_start'], 'pend': p['prev_end']}
        cur.execute(f"""
            SELECT i.dept_id, s.sto_id, sum(s.sales_value - s.return_value)
            FROM sales_day_item s JOIN item i ON i.item_id = s.item_id
            WHERE s.business_day BETWEEN %(start)s AND %(end)s {self._where_store(stores, 's.sto_id')}
            GROUP BY 1, 2""", args)  # nosec B608 # SQL constants only; values are %(name)s params
        cells = {}
        for dept, sto, value in cur.fetchall():
            cells.setdefault(dept, {})[sto] = value or 0
        margin = self._margins(cur, p['start'], p['end'], stores, group='i.dept_id',
                               join='JOIN item i ON i.item_id = l.item_id')
        cur.execute(f"""
            SELECT i.dept_id, count(DISTINCT (l.month, l.sth_id))
            FROM invoice_line l JOIN item i ON i.item_id = l.item_id
            WHERE l.business_day BETWEEN %(start)s AND %(end)s AND l.doc_type = {SALE}
                  {self._where_store(stores, 'l.sto_id')}
            GROUP BY 1""", args)  # nosec B608 # SQL constants only; values are %(name)s params
        invoices = dict(cur.fetchall())
        dept_names = self._class_names(cur, 'dept')
        store_ids = sorted({s for row in cells.values() for s in row},
                           key=lambda s: -sum(row.get(s, 0) for row in cells.values()))
        depts = sorted(cells, key=lambda d: -sum(cells[d].values()))
        total = sum(sum(r.values()) for r in cells.values())
        rows = []
        for dept in depts:
            m = margin.get(dept, {})
            rows.append({
                'label': dept_names.get(dept) or _("No department"),
                'drill': _drill('dept_items', dept_id=dept, start=p['start'], end=p['end'], stores=stores),
                'cell_drills': [_drill('dept_items', dept_id=dept, start=p['start'], end=p['end'], stores=[s])
                                for s in store_ids],
                'cells': [_num(cells[dept].get(s, 0), 0) for s in store_ids],
                'total': _num(sum(cells[dept].values()), 0),
                'share': _share(sum(cells[dept].values()), total),
                'margin_pct': self._margin_pct(m),
                'invoices': invoices.get(dept, 0),
            })
        matrix = _matrix('departments', _("Departments in every branch"), _("Department"),
                         [{'key': s, 'label': names.get(s, str(s))} for s in store_ids], rows,
                         sub=_("net sales; click a cell for its items"), extra=[
                             _column('total', _("All"), 'amount'), _column('share', _("Share"), 'pct'),
                             _column('margin_pct', _("Margin"), 'pct'), _column('invoices', _("Invoices"), 'int'),
                         ])

        # Growth over the stores that already sold when the days compared began, as the owner card's
        # same branches: a new branch would read as every sector growing. The sales are every store's.
        args['comparable'] = sorted(self._comparable(cur, p['prev_start']))
        cur.execute(f"""
            SELECT i.sector_id,
                   sum(s.sales_value - s.return_value) FILTER (WHERE s.business_day >= %(start)s),
                   sum(s.sales_value - s.return_value)
                       FILTER (WHERE s.business_day >= %(start)s AND s.sto_id = ANY(%(comparable)s)),
                   sum(s.sales_value - s.return_value)
                       FILTER (WHERE s.business_day <= %(pend)s AND s.sto_id = ANY(%(comparable)s))
            FROM sales_day_item s JOIN item i ON i.item_id = s.item_id
            WHERE (s.business_day BETWEEN %(start)s AND %(end)s OR s.business_day BETWEEN %(pstart)s AND %(pend)s)
                  {self._where_store(stores, 's.sto_id')}
            GROUP BY 1""", args)  # nosec B608 # SQL constants only; values are %(name)s params
        sectors = sorted(cur.fetchall(), key=lambda r: -(r[1] or 0))
        sector_names = self._class_names(cur, 'sector')
        sector_rows = [{
            'name': sector_names.get(sector) or _("No sector"), 'net': _num(value or 0, 0),
            'share': _share(value, total), 'growth': None if p['partial'] else _pct(same_now, same_before),
            'drill': _drill('depts', sector_id=sector, start=p['start'], end=p['end'], stores=stores),
        } for sector, value, same_now, same_before in sectors if value]
        if p['partial']:
            sub = _("%(day)s is not over: not compared", day=p['last'])
        else:
            sub = _("net sales of every branch; growth of the branches already selling when the days compared began")
        units = self._dept_units(cur, p, stores, _("Quantities of each department"))
        return {'kpis': self._sales_totals(cur, p, stores, units), 'sections': [
            matrix, units, self._branch_ranking(cur, p, stores, names), _table('sectors', _("Sectors"), [
            _column('name', _("Sector"), 'text'), _column('net', _("Net sales"), 'amount'),
            _column('share', _("Share"), 'pct'), _column('growth', self._compared(p)['vs'], 'delta'),
        ], sector_rows, span=6, sub=sub)]}

    def _advise_departments(self, data):
        _ = self.env._
        notes = []
        sectors = [] if data.get('partial') else [r for r in _rows_of(data, 'sectors') if r['growth'] is not None]
        if sectors:
            worst = min(sectors, key=lambda r: r['growth'])
            if worst['growth'] <= WARN_SECTOR:
                notes.append(_note('warn', _("Items"),
                                   _("%(sector)s is %(growth)s %(vs)s, same branches.", vs=data.get('vs_compared') or _("vs the days compared"),
                                     sector=worst['name'], growth=_fmt_pct(worst['growth'], True)),
                                   (worst['net'] or 0) * abs(worst['growth']) / 100, drill=worst['drill']))
            best = max(sectors, key=lambda r: r['growth'])
            if best['growth'] >= GOOD_BRANCH:
                notes.append(_note('good', _("Items"),
                                   _("%(sector)s is %(growth)s %(vs)s, same branches.", vs=data.get('vs_compared') or _("vs the days compared"),
                                     sector=best['name'], growth=_fmt_pct(best['growth'], True)),
                                   (best['net'] or 0) * best['growth'] / 100, drill=best['drill']))
        notes += self._advise_dept_units(data)
        # A department selling below its recorded cost is the profit page's note, not repeated here.
        return notes

    # ------------------------------------------------------------------ quantities of each department

    def _dept_units(self, cur, p, stores, title, item_ids=None, key='dept_units', what=None):
        """Each department's quantities in each unit it sells by, and its level of sales: kilos, pieces, boxes and cartons in columns of their own, added up within a
        column only, as two cartons and five pieces are not seven. True5 has no factor from a carton
        to its pieces, so none is guessed.

        The level is read in the department's main unit, the one that brought most of its value:
        a day of it over the period, and its growth on the branches already selling when the days
        compared began, as every growth here. `item_ids` keeps it to those items (our products);
        `what` names them in the drill's title."""
        _ = self.env._
        args = {'start': p['start'], 'end': p['end'], 'pstart': p['prev_start'], 'pend': p['prev_end'],
                'stores': stores, 'ids': item_ids, 'comparable': sorted(self._comparable(cur, p['prev_start']))}
        items = "AND s.item_id = ANY(%(ids)s)" if item_ids is not None else ''
        cur.execute(f"""
            SELECT i.dept_id, s.unit_id,
                   sum(s.sold_qty - s.returned_qty) FILTER (WHERE s.business_day >= %(start)s),
                   sum(s.sales_value - s.return_value) FILTER (WHERE s.business_day >= %(start)s),
                   sum(s.sold_qty - s.returned_qty)
                       FILTER (WHERE s.business_day >= %(start)s AND s.sto_id = ANY(%(comparable)s)),
                   sum(s.sold_qty - s.returned_qty)
                       FILTER (WHERE s.business_day <= %(pend)s AND s.sto_id = ANY(%(comparable)s)),
                   sum(s.sales_value - s.return_value)
                       FILTER (WHERE s.business_day >= %(start)s AND s.sto_id = ANY(%(comparable)s)),
                   sum(s.sales_value - s.return_value)
                       FILTER (WHERE s.business_day <= %(pend)s AND s.sto_id = ANY(%(comparable)s))
            FROM sales_day_item s JOIN item i ON i.item_id = s.item_id
            WHERE (s.business_day BETWEEN %(start)s AND %(end)s OR s.business_day BETWEEN %(pstart)s AND %(pend)s)
                  {items} {self._where_store(stores, 's.sto_id')}
            GROUP BY 1, 2""", args)  # nosec B608 # SQL constants only; values are %(name)s params
        depts = {}
        for dept, unit, qty, value, same, before, value_same, value_before in cur.fetchall():
            depts.setdefault(dept, {})[unit] = {'qty': qty or 0, 'net': value or 0, 'same': same or 0,
                                                'before': before or 0, 'value_same': value_same or 0,
                                                'value_before': value_before or 0}
        units = self._units(cur)
        dept_names = self._class_names(cur, 'dept')
        value_of = {}
        for per in depts.values():
            for unit, c in per.items():
                if c['qty']:
                    value_of[unit] = value_of.get(unit, 0) + c['net']
        order = sorted(value_of, key=lambda u: -value_of[u])
        period = {'start': p['start'], 'end': p['end'], 'stores': stores}
        compare = not p['partial']

        def opens(dept, unit=None):
            label = dept_names.get(dept) or _("No department")
            extra = {'item_ids': item_ids, 'title': f"{what} · {label}"} if item_ids is not None else {}
            return _drill('dept_items', dept_id=dept, unit_id=unit, **extra, **period)

        rows = []
        for dept, per in depts.items():
            sold = {u: c for u, c in per.items() if c['qty']}
            if not sold:
                continue        # sold only in the days compared
            main = max(sold, key=lambda u: sold[u]['net'])
            level = sold[main]
            rows.append({
                'name': dept_names.get(dept) or _("No department"),
                **{f'u{u}': _num(per[u]['qty'], 1) if u in sold else None for u in order},
                'main': units.get(main, str(main)),
                'per_day': _num(level['qty'] / p['days'], 1), 'per_day_unit': units.get(main, ''),
                'growth': _pct(level['same'], level['before']) if compare else None,
                # Not a column: what the main unit's sales did in pounds, for Zaki to set against its
                # quantity.
                'value_growth': _pct(level['value_same'], level['value_before']) if compare else None,
                'net': _num(sum(c['net'] for c in per.values()), 0),
                # A cell opens the department's items in that unit; a level or a growth is worked
                # out from the main unit's column, which opens the same items.
                'drills': {**{f'u{u}': opens(dept, u) for u in order if u in sold},
                           'per_day': opens(dept, main), 'growth': None},
                'drill': opens(dept),
            })
        # The name breaks a tie: in the order the database grouped them, two departments of the same
        # sales swapped places whenever the plan changed.
        rows.sort(key=lambda r: (-(r['net'] or 0), r['name']))
        if rows:
            unit_drills = {f'u{u}': (_drill('unit_items', unit_id=u, **period) if item_ids is None
                                     else _drill('dept_items', item_ids=item_ids, unit_id=u, title=what, **period))
                           for u in order}
            rows.append({
                'name': _("All departments"), 'total_row': True,
                **{f'u{u}': _num(sum(per[u]['qty'] for per in depts.values() if u in per), 1) for u in order},
                'net': _num(sum(r['net'] or 0 for r in rows), 0),
                'drills': {**unit_drills, 'net': None}, 'drill': None,
            })
        if compare:
            sub = _("sold less returned, each unit in its own column and added up within it only; the level is the "
                    "department's main unit, the one that brought most of its sales: a day of it, and its growth on "
                    "the branches already selling when the days compared began")
        else:
            sub = _("sold less returned, each unit in its own column and added up within it only; "
                    "%(day)s is not over: not compared", day=p['last'])
        return _table(key, title, [
            _column('name', _("Department"), 'text'),
            *[_column(f'u{u}', units.get(u) or str(u), 'num') for u in order],
            _column('main', _("Main unit"), 'text'), _column('per_day', _("A day"), 'qty'),
            _column('growth', self._compared(p)['vs'], 'delta'), _column('net', _("Net sales"), 'amount'),
        ], rows, sub=sub)

    def _sales_totals(self, cur, p, stores, units):
        """The departments page's totals on top:
        net sales, every unit's quantity from the total row of the quantities table, and the
        discount rate, each opening its own rows."""
        _ = self.env._
        totals = self._store_totals(cur, p['start'], p['end'], stores)
        net = self._sum(totals, 'net')
        period = {'start': p['start'], 'end': p['end'], 'stores': stores}
        kpis = [_kpi('net', _("Net sales"), _num(net), drill=_drill('branches', **period),
                     hint=_("What customers paid, after discounts and tax, less what was returned."))]
        total_row = next((r for r in units['rows'] if r.get('total_row')), None)
        for key, label, _kind in units['columns']:
            if key.startswith('u') and key[1:].isdigit() and total_row and total_row.get(key):
                kpis.append(_kpi(f'qty_{key}', label, total_row[key], kind='num',
                                 sub=_("sold less returned, every department"),
                                 drill=_drill('unit_items', unit_id=int(key[1:]), **period)))
        given = self._given_up(cur, p, stores)
        offers, cashiers, sold = (sum(g[i] for g in given.values()) for i in (0, 1, 2))
        kpis.append(self._discount_kpi(offers, cashiers, sold, page='discounts'))
        return kpis

    def _branch_ranking(self, cur, p, stores, names):
        """Every branch ranked by its sales, with its share of the chain and its growth on the days
        compared. A branch that
        was not selling when the days compared began has no growth: it is new."""
        _ = self.env._
        now = self._store_totals(cur, p['start'], p['end'], stores)
        before = self._store_totals(cur, p['prev_start'], p['prev_end'], stores)
        comparable = self._comparable(cur, p['prev_start'])
        total = self._sum(now, 'net')
        ranked = sorted(now, key=lambda s: -(now[s]['net'] or 0))
        rows = []
        for rank, sto in enumerate(ranked, 1):
            n, b = now[sto], before.get(sto)
            new = sto not in comparable
            rows.append({
                'rank': rank, 'name': names.get(sto, str(sto)), 'net': _num(n['net'], 0),
                'share': _share(n['net'], total),
                'growth': _pct(n['net'], b['net']) if b and not new and not p['partial'] else None,
                'badges': {'growth': _("New")} if new else {},
                'gap': _num((n['net'] or 0) - (now[ranked[0]]['net'] or 0), 0) if rank > 1 else None,
                'tone': None if len(ranked) < 2 else 'good' if rank == 1 else 'bad' if rank == len(ranked) else None,
                'drills': {'growth': None, 'gap': None, 'share': None, 'rank': None},
                'drill': _drill('branch_days', sto_id=sto, start=p['start'], end=p['end']),
            })
        return _table('ranking', _("Branches ranked by sales"), [
            _column('rank', _("Rank"), 'int'), _column('name', _("Branch"), 'text'),
            _column('net', _("Net sales"), 'amount'), _column('share', _("Of the chain"), 'pct'),
            _column('growth', self._compared(p)['vs'], 'delta'),
            _column('gap', _("Behind the first"), 'signed_amount'),
        ], rows, span=6, sub=_("the first in green, the last in red; behind the first: what the branch sold less "
                               "than the branch that sold most"))

    def _advise_dept_units(self, data):
        """A department selling clearly fewer kilos or pieces of its main unit while its pounds held
        up better, same branches: the price is carrying the figure, and fewer customers or a gap on
        the shelf hide under it. A fall in both is the sectors' note already."""
        _ = self.env._
        rows = [r for r in _rows_of(data, 'dept_units')
                if r.get('growth') is not None and r.get('value_growth') is not None
                and r['growth'] <= WARN_SECTOR and r['value_growth'] - r['growth'] >= PRICE_HOLDS]
        if data.get('partial') or not rows:
            return []
        worst = min(rows, key=lambda r: r['growth'])
        return [_note('warn', _("Items"),
                      _("%(dept)s sold %(growth)s of its %(unit)s %(vs)s while its sales moved "
                        "%(value)s, same branches: the price holds the figure up, the customers or the shelf do not.",
                        vs=data.get('vs_compared') or _("vs the days compared"), dept=worst['name'], growth=_fmt_pct(worst['growth'], True), unit=worst['main'],
                        value=_fmt_pct(worst['value_growth'], True)),
                      (worst['net'] or 0) * abs(worst['growth']) / 100, drill=worst['drill'])]

    # ------------------------------------------------------------------ hours and the tills

    def _page_hours(self, cur, p, stores, names):
        _ = self.env._
        args = {'start': p['start'], 'end': p['end'], 'stores': stores}
        cur.execute(f"""
            SELECT hour, sto_id, sum(sales_count), sum(sales_value)
            FROM sales_day_hour
            WHERE business_day BETWEEN %(start)s AND %(end)s {self._where_store(stores)}
            GROUP BY 1, 2""", args)  # nosec B608 # SQL constants only; values are %(name)s params
        cells, values = {}, {}
        for hour, sto, count, value in cur.fetchall():
            cells.setdefault(hour, {})[sto] = count
            values[hour] = values.get(hour, 0) + (value or 0)
        store_ids = sorted({s for row in cells.values() for s in row},
                           key=lambda s: -sum(row.get(s, 0) for row in cells.values()))
        total = sum(sum(r.values()) for r in cells.values())
        hours = sorted(cells, key=lambda h: (h - DAY_STARTS_AT) % 24)
        rows = [{
            'label': self._egyptian_hour(hour), 'hour': hour,
            'cells': [cells[hour].get(s, 0) for s in store_ids],
            'cell_drills': [_drill('invoices', start=p['start'], end=p['end'], stores=[s], hour=hour,
                                   doc_type=SALE) for s in store_ids],
            'drill': _drill('invoices', start=p['start'], end=p['end'], stores=stores, hour=hour, doc_type=SALE),
            'total': sum(cells[hour].values()), 'share': _share(sum(cells[hour].values()), total),
            'net': _num(values.get(hour, 0), 0),
        } for hour in hours]
        peak = max(hours, key=lambda h: sum(cells[h].values())) if hours else None
        # The quietest hour the shop really trades in: an hour of a till opened early or closed late
        # (a handful of invoices) is not a quiet time to staff down for.
        trading = [h for h in hours if (_share(sum(cells[h].values()), total) or 0) >= QUIET_FLOOR]
        quiet = min(trading, key=lambda h: sum(cells[h].values())) if len(trading) > 1 else None

        cur.execute(f"""
            SELECT cashier_id, count(*), count(DISTINCT (business_day, extract(hour FROM sold_at))),
                   sum(net_value), mode() WITHIN GROUP (ORDER BY extract(hour FROM sold_at)),
                   array_agg(DISTINCT sto_id)
            FROM invoice
            WHERE business_day BETWEEN %(start)s AND %(end)s AND doc_type = {SALE} {self._where_store(stores)}
            GROUP BY 1 ORDER BY 2 DESC LIMIT 40""", args)  # nosec B608 # SQL constants only; values are %(name)s params
        found = cur.fetchall()
        cashiers = self._cashier_names(cur)
        tills = [{
            'name': cashiers.get(cid, str(cid)), 'branches': ', '.join(names.get(s, str(s)) for s in sto_ids),
            'invoices': n, 'hours': worked, 'per_hour': _num(n / worked, 1) if worked else None,
            'peak': self._egyptian_hour(peak_hour), 'net': _num(value, 0),
            'drill': _drill('invoices', start=p['start'], end=p['end'], stores=stores, cashier_id=cid,
                            doc_type=SALE),
        } for cid, n, worked, value, peak_hour, sto_ids in found]
        days = p['days'] or 1
        labor_kpi, labor_sections = self._labor(p, stores, names, cells, hours)
        return {'kpis': [
            _kpi('peak', _("Busiest hour"), self._egyptian_hour(peak), kind='text',
                 sub=_("%(share)s of the invoices", share=_fmt_pct(_share(sum(cells[peak].values()), total)))
                 if peak is not None else None,
                 drill=_drill('invoices', start=p['start'], end=p['end'], stores=stores, hour=peak, doc_type=SALE)
                 if peak is not None else None),
            _kpi('quiet', _("Quietest hour"), self._egyptian_hour(quiet), kind='text',
                 sub=_("%(share)s of the invoices", share=_fmt_pct(_share(sum(cells[quiet].values()), total)))
                 if quiet is not None else None,
                 hint=_("The hour with the fewest invoices among the hours that each carry %(floor)s of them or more: "
                        "a till opened early or closed late is not a quiet time.", floor=_fmt_pct(QUIET_FLOOR)),
                 drill=_drill('invoices', start=p['start'], end=p['end'], stores=stores, hour=quiet, doc_type=SALE)
                 if quiet is not None else None),
            _kpi('invoices', _("Invoices a day"), _num(total / days, 0), kind='int',
                 drill=_drill('invoices', start=p['start'], end=p['end'], stores=stores, doc_type=SALE)),
            labor_kpi,
        ], 'sections': [
            _matrix('hours', _("Invoices by hour in every branch"), _("Hour"),
                    [{'key': s, 'label': names.get(s, str(s))} for s in store_ids], rows,
                    sub=_("how many invoices each hour; click a cell for them"), value_kind='int', extra=[
                        _column('total', _("All"), 'int'), _column('share', _("Share"), 'pct'),
                        _column('net', _("Sales"), 'amount')]),
            *labor_sections,
            _table('tills', _("Each cashier's load"), [
                _column('name', _("Cashier"), 'text'), _column('branches', _("Branches"), 'text'),
                _column('invoices', _("Invoices"), 'int'), _column('hours', _("Hours with sales"), 'int'),
                _column('per_hour', _("Invoices an hour"), 'num'), _column('peak', _("Busiest hour"), 'text'),
                _column('net', _("Sales"), 'amount'),
            ], tills, sub=_("an hour with sales is an hour in which the account rang up at least one invoice")),
        ]}

    def _advise_hours(self, data):
        _ = self.env._
        notes = []
        peak = _kpi_of(data, 'peak')
        hours = {r['label']: r for r in _rows_of(data, 'hours')}
        if peak['value'] and (hours.get(peak['value'], {}).get('share') or 0) >= PEAK_SHARE:
            notes.append(_note('info', _("Tills"),
                               _("%(hour)s carries %(share)s of the invoices: the hour to have every till open.",
                                 hour=peak['value'], share=_fmt_pct(hours[peak['value']]['share'])),
                               drill=peak['drill']))
        rates = sorted(r['per_hour'] for r in _rows_of(data, 'tills') if r['per_hour'])
        if len(rates) >= 3:
            middle = rates[len(rates) // 2]
            busiest = max(_rows_of(data, 'tills'), key=lambda r: r['per_hour'] or 0)
            if middle and busiest['per_hour'] >= TILL_LOAD * middle:
                notes.append(_note('warn', _("Tills"),
                                   _("%(name)s rings up %(rate)s invoices an hour, against %(middle)s for most: "
                                     "the queue is at that till.", name=busiest['name'], rate=busiest['per_hour'],
                                     middle=middle),
                                   drill=busiest['drill']))
        return notes

    # ------------------------------------------------------------------ quantities by unit

    def _page_quantities(self, cur, p, stores, names):
        _ = self.env._
        args = {'start': p['start'], 'end': p['end'], 'stores': stores}
        cur.execute(f"""
            SELECT unit_id, sto_id, sum(sold_qty - returned_qty), sum(sales_value - return_value), sum(sale_lines)
            FROM sales_day_unit
            WHERE business_day BETWEEN %(start)s AND %(end)s {self._where_store(stores)}
            GROUP BY 1, 2""", args)  # nosec B608 # SQL constants only; values are %(name)s params
        cells, values, lines = {}, {}, {}
        for unit, sto, qty, value, count in cur.fetchall():
            cells.setdefault(unit, {})[sto] = qty or 0
            values[unit] = values.get(unit, 0) + (value or 0)
            lines[unit] = lines.get(unit, 0) + (count or 0)
        units = self._units(cur)
        store_ids = sorted({s for row in cells.values() for s in row},
                           key=lambda s: -sum(values.get(u, 0) for u in cells if s in cells[u]))
        order = sorted(cells, key=lambda u: -values.get(u, 0))
        rows = [{
            'label': units.get(unit) or str(unit),
            'cells': [_num(cells[unit].get(s, 0), 1) for s in store_ids],
            'cell_drills': [_drill('unit_items', unit_id=unit, start=p['start'], end=p['end'], stores=[s])
                            for s in store_ids],
            'drill': _drill('unit_items', unit_id=unit, start=p['start'], end=p['end'], stores=stores),
            'total': _num(sum(cells[unit].values()), 1), 'net': _num(values.get(unit, 0), 0),
            'lines': lines.get(unit, 0),
        } for unit in order]
        kpis = [_kpi(f'unit_{unit}', units.get(unit) or str(unit), _num(sum(cells[unit].values()), 0),
                     kind='num', sub=_("worth %(value)s", value=_fmt_money(values.get(unit, 0))),
                     drill=_drill('unit_items', unit_id=unit, start=p['start'], end=p['end'], stores=stores))
                for unit in order]
        return {'kpis': kpis, 'sections': [
            _matrix('units', _("Quantities by unit in every branch"), _("Unit"),
                    [{'key': s, 'label': names.get(s, str(s))} for s in store_ids], rows,
                    sub=_("sold less returned, never added across units; click a cell for its items"),
                    value_kind='num', extra=[
                        _column('total', _("All"), 'num'), _column('net', _("Value"), 'amount'),
                        _column('lines', _("Sale lines"), 'int')]),
            self._dept_units(cur, p, stores, _("Quantities of each department")),
        ]}
