"""The Profit menu: the recorded margin, where its cost cannot be right, and what the margin would
be if each wrong cost were the cost of one.

The margin is the sale lines' own (`_margins`): sales before tax less each line's cost, on the lines
with a real cost. The stock's average cost and the purchase prices are never part of it."""
from odoo import models

from ..advice.engine import WARN_BAD_COST, _kpi_of, _note, _rows_of
from ..core.sections import _column, _drill, _fmt_money, _fmt_pct, _kpi, _num, _share, _table
from ..core.sql import COST, EX_TAX, PACK_COST_TIMES, REAL_COST, RETURN, SALE, line_vat, vat_join, without_vat

# A cost above the price that is a whole number of times (2 or more, give or take this much of it)
# what one of the item costs is the cost of a pack of that many on a line that sold one: the fix is
# dividing, not a loss. The cost page reads it from `_pack_size`, for the pack each wrong cost is of;
# which costs are wrong is the margin's own rule (sql.BAD_COST), read from the price on every line.
PACK_TOLERANCE = 0.15
# The cost page lists this many items; its cards count them all.
COST_ROWS = 100


def _pack_size(cost, unit_cost):
    """SQL: how many units `cost` is the cost of -- cost ÷ the item's own cost a unit, when that is
    within PACK_TOLERANCE of a whole number of 2 or more -- or NULL. Measured against the price it
    would be the pack size times the margin and the tax, and never a whole number."""
    ratio = f"({cost} / nullif({unit_cost}, 0))"
    return (f"CASE WHEN round({ratio}) >= 2 AND abs({ratio} - round({ratio})) <= {PACK_TOLERANCE} * round({ratio}) "
            f"THEN round({ratio}) END")


class RetailSmartSalesProfit(models.AbstractModel):
    _inherit = 'retail.smart.sales'

    @staticmethod
    def _own_cost():
        """SQL (item_id, unit_id, unit_cost): what one of each item's unit costs, the median cost
        without VAT of its sale lines of the period whose cost can be right (sql.BAD_COST): a sale
        below its cost is still the cost of one. Over every
        store, so a branch's drill compares with the cost the chain's page did. Only the cost column
        of the lines: an item with no such line has no cost of one, and none of
        its lines is read as a pack's cost -- the stock's average cost is not a line's cost."""
        cost = without_vat('r.cost', line_vat('r'))
        return f"""
            SELECT r.item_id, r.unit_id,
                   (percentile_cont(0.5) WITHIN GROUP (ORDER BY {cost})
                        FILTER (WHERE {cost} > 0 AND {cost} < {PACK_COST_TIMES} * r.price))::numeric AS unit_cost
            FROM invoice_line r {vat_join('r')}
            WHERE r.doc_type = {SALE} AND r.business_day BETWEEN %(start)s AND %(end)s
            GROUP BY 1, 2"""

    # ------------------------------------------------------------------ margin

    def _page_profit(self, cur, p, stores, names):
        _ = self.env._
        by_store = self._margins(cur, p['start'], p['end'], stores)
        # A line whose item is missing from the item list is under no department, as its drill
        # (margin_items) and the branches' (margin_depts) count it: the departments add up to the total.
        by_dept = self._margins(cur, p['start'], p['end'], stores, group='i.dept_id',
                                join='LEFT JOIN item i ON i.item_id = l.item_id')
        depts = self._class_names(cur, 'dept')
        period = {'start': p['start'], 'end': p['end']}

        def row(name, m, **extra):
            return {'name': name, 'ex_tax': _num(m['ex_tax'], 0), 'cost': _num(m['cost'], 0),
                    'margin': _num(m['margin'], 0), 'margin_pct': self._margin_pct(m),
                    'cost_missing': _num(m['cost_missing'], 0), 'bad_pct': _share(m['bad'], m['lines']), **extra}
        store_rows = [row(names.get(s, str(s)), m, drill=_drill('margin_depts', stores=[s], **period))
                      for s, m in sorted(by_store.items(), key=lambda kv: -kv[1]['ex_tax'])]
        dept_rows = [row(depts.get(d) or _("No department"), m,
                         drill=_drill('margin_items', dept_id=d, stores=stores, **period),
                         tone='bad' if m['ex_tax'] and m['cost'] > m['ex_tax'] else None)
                     for d, m in sorted(by_dept.items(), key=lambda kv: -kv[1]['ex_tax'])]
        total = self._margin_total(by_store)
        by_vat = self._margins(cur, p['start'], p['end'], stores, group=f"round({line_vat()} * 100, 2)")
        vat_rows = [row(_("Exempt") if not rate else _("VAT %(rate)s", rate=f"{float(rate):g}%"), m,
                        sales_vat=_num(m['sales_vat'], 0), cost_vat=_num(m['cost_vat'], 0),
                        margin_vat=_num(m['sales_vat'] - m['cost_vat'], 0),
                        drill=_drill('margin_items', vat=float(rate), stores=stores, **period),
                        drills={'sales_vat': None, 'cost_vat': None, 'margin_vat': None})
                    for rate, m in sorted(by_vat.items(), key=lambda kv: -kv[1]['ex_tax'])]
        columns = [_column('name', _("Name"), 'text'),
                   _column('ex_tax', _("Sales before tax with a real cost"), 'amount'),
                   _column('cost', _("Cost without VAT"), 'amount'),
                   # A sale below its cost takes the margin down, a branch's or a department's below
                   # zero with it: a difference, signed, never money below zero.
                   _column('margin', _("Margin"), 'signed_amount'),
                   _column('margin_pct', _("Margin %"), 'pct'), _column('cost_missing', _("Missing cost"), 'amount'),
                   _column('bad_pct', _("Lines with a missing cost"), 'pct')]
        missing = _drill('lines', kind='bad_cost', stores=stores, **period)
        return {'kpis': [
            _kpi('ex_tax', _("Sales before tax with a real cost"), _num(total['ex_tax']),
                 sub=_("without VAT, the returns taken off"),
                 drill=_drill('margin_depts', stores=stores, **period),
                 hint=_("What the lines with a real cost sold for, tax taken off: the margin is read on them.")),
            _kpi('margin', _("Recorded margin"), _num(total['margin']),
                 sub=_("%(pct)s · without VAT", pct=_fmt_pct(self._margin_pct(total))),
                 drill=_drill('margin_depts', stores=stores, **period),
                 hint=self._money_hints()['margin']),
            _kpi('cost_missing', _("Missing cost"), _num(total['cost_missing']),
                 tone='warn' if total['bad'] else None, drill=missing,
                 sub=_("%(count)s lines: no cost, or a pack's cost (%(times)s times the price or more); left out "
                       "of the margin", count=total['bad'], times=PACK_COST_TIMES),
                 hint=self._money_hints()['cost_missing']),
            _kpi('bad', _("Lines with a missing cost"), _share(total['bad'], total['lines']), kind='pct',
                 tone='warn' if total['bad'] else None, sub=_("of every sale line; the cost errors page reads them"),
                 page='cost'),
        ], 'sections': [
            _table('branches', _("Margin in every branch"), columns, store_rows, span=6,
                   sub=_("click a branch for its departments")),
            _table('departments', _("Margin by department"), columns, dept_rows, span=6,
                   sub=_("red: the recorded cost is above the sales; click for its items")),
            _table('vat', _("Margin by VAT rate"), [
                *columns[:5], _column('sales_vat', _("Sales with VAT"), 'amount'),
                _column('cost_vat', _("Cost with VAT"), 'amount'),
                _column('margin_vat', _("Margin with VAT"), 'signed_amount'),
            ], vat_rows, sub=_("every figure without VAT first, then the same with VAT as True5 keeps it; the rate "
                               "is the item's True5 tax class; click for its items")),
        ]}

    def _advise_profit(self, data):
        _ = self.env._
        notes = []
        bad, missing = _kpi_of(data, 'bad'), _kpi_of(data, 'cost_missing')
        if bad['value'] and bad['value'] >= WARN_BAD_COST:
            notes.append(_note('warn', _("Profit"),
                               _("%(share)s of sale lines carry no real cost, %(value)s EGP of sales before tax: "
                                 "they are left out of the margin until True5 corrects their cost.",
                                 share=_fmt_pct(bad['value']), value=_fmt_money(missing['value'])),
                               missing['value'], drill=missing['drill']))
        for row in [r for r in _rows_of(data, 'departments') if r.get('tone') == 'bad'][:3]:
            # By how much the cost is above the sales: never the margin below zero as money.
            notes.append(_note('bad', _("Profit"),
                               _("%(dept)s: the recorded cost is above the sales (%(margin)s EGP).", dept=row['name'],
                                 margin=_fmt_money(-row['margin'])),
                               -row['margin'], drill=row['drill']))
        return notes

    def _page_cost(self, cur, p, stores, names):
        """Where the recorded cost cannot be right, and what the margin would be if it were the cost
        of one. Nothing is changed: correcting the cost is True5's (decision pending)."""
        _ = self.env._
        args = {'start': p['start'], 'end': p['end'], 'stores': stores}
        bad = self._odd_where('bad_cost')
        pack = _pack_size(COST, 'o.unit_cost')
        # Each line is read on its own: only the lines carrying a pack's cost are divided, by their own
        # pack, and the item's other lines keep their cost. The recorded margin is the profit page's, on
        # the lines with a real cost; dividing a pack's cost brings its line into the margin, and the
        # other lines with no real cost stay out of both. The returned lines take their margin off, as the
        # profit page does; the counts are the sale lines'. Only a line whose cost cannot be right is
        # divided: a pack's cost under PACK_COST_TIMES the price is a real cost, already in the recorded
        # margin, and dividing it too counted its sales twice.
        cur.execute(f"""
            WITH own AS ({self._own_cost()}),
            lines AS (
                SELECT l.item_id, l.unit_id, l.qty, {COST} AS cost, {bad} AS bad, {REAL_COST} AS costed,
                       {EX_TAX} AS ex_tax, l.doc_type = {SALE} AS sold,
                       CASE WHEN l.doc_type = {RETURN} THEN -1 ELSE 1 END AS sign,
                       CASE WHEN {COST} > l.price THEN {COST} / nullif(o.unit_cost, 0) END AS ratio,
                       CASE WHEN {COST} > l.price THEN {pack} END AS pack
                FROM invoice_line l {vat_join('l')}
                LEFT JOIN own o ON o.item_id = l.item_id AND o.unit_id = l.unit_id
                WHERE l.business_day BETWEEN %(start)s AND %(end)s AND l.doc_type IN ({SALE}, {RETURN}) AND l.qty > 0
                      {self._where_store(stores, 'l.sto_id')})
            SELECT item_id, unit_id, count(*) FILTER (WHERE sold), count(*) FILTER (WHERE bad AND sold),
                   percentile_cont(0.5) WITHIN GROUP (ORDER BY ratio) FILTER (WHERE ratio IS NOT NULL AND sold),
                   mode() WITHIN GROUP (ORDER BY pack) FILTER (WHERE pack IS NOT NULL AND sold),
                   coalesce(sum(sign * (ex_tax - qty * cost)) FILTER (WHERE costed), 0),
                   count(*) FILTER (WHERE coalesce(cost, 0) <= 0 AND sold),
                   coalesce(sum(sign * (ex_tax - qty * cost / pack)) FILTER (WHERE pack IS NOT NULL AND bad), 0)
            FROM lines
            GROUP BY 1, 2 HAVING count(*) FILTER (WHERE bad AND sold) > 0
            ORDER BY 4 DESC, 1, 2""", args)  # nosec B608 # SQL constants only; values are %(name)s params
        found = cur.fetchall()
        recorded_total = sum(r[6] for r in found)
        corrected_total = sum(r[6] + r[8] for r in found)
        listed = found[:COST_ROWS]
        info = self._items_info(cur, {r[0] for r in listed})
        units = self._units(cur)
        period = {'start': p['start'], 'end': p['end']}
        rows = []
        for item, unit, lines, bad_lines, ratio, pack, recorded, no_cost, divided in listed:
            if no_cost == bad_lines:
                reading = _("No cost recorded")
            elif pack:
                reading = _("The cost of a pack of %(count)s on a line of one", count=int(pack))
            else:
                # A pack's cost by the price (sql.BAD_COST) whose pack the item's own cost of one does
                # not tell. A cost above the price by less is a sale below cost, in the margin, and not
                # here.
                reading = _("%(times)s times the price or more", times=PACK_COST_TIMES)
            rows.append({
                'name': info.get(item, {}).get('name'), 'unit': units.get(unit, ''), 'bad': bad_lines,
                'of_lines': _share(bad_lines, lines), 'ratio': _num(ratio, 2), 'reading': reading,
                'recorded': _num(recorded, 0),
                'corrected': _num(recorded + divided, 0) if pack else None,
                'tone': 'warn' if pack else 'bad',
                # The recorded margin opens the item's lines with a real cost, which add up to it;
                # the corrected one is a suggestion with no lines of its own.
                'drills': {'recorded': _drill('lines', kind='margin', item_id=item, unit_id=unit, stores=stores,
                                              **period),
                           'corrected': None},
                'drill': _drill('lines', kind='bad_cost', item_id=item, unit_id=unit, stores=stores, **period),
            })
        sub = _("cost ÷ what one costs on the item's other lines, near a whole number = the cost of the pack on a "
                "line that sold one")
        if len(rows) < len(found):
            sub = _("the first %(shown)s of %(count)s, by their lines with a wrong cost; %(sub)s",
                    shown=len(rows), count=len(found), sub=sub)
        return {'kpis': [
            _kpi('items', _("Items with a wrong cost"), len(found), kind='int'),
            _kpi('recorded', _("Their recorded margin"), _num(recorded_total), kind='signed_amount'),
            _kpi('corrected', _("If each cost were for one"), _num(corrected_total), kind='signed_amount',
                 sub=_("a suggestion only: True5's cost is not changed")),
        ], 'sections': [_table('cost', _("Costs that cannot be right"), [
            _column('name', _("Item"), 'text'), _column('unit', _("Unit"), 'text'),
            _column('bad', _("Lines"), 'int'), _column('of_lines', _("Of its lines"), 'pct'),
            _column('ratio', _("Cost ÷ its own cost"), 'num'), _column('reading', _("Most likely"), 'text'),
            _column('recorded', _("Recorded margin"), 'signed_amount'),
            _column('corrected', _("Margin if corrected"), 'signed_amount'),
        ], rows, sub=sub)]}

    def _advise_cost(self, data):
        _ = self.env._
        recorded, corrected = _kpi_of(data, 'recorded'), _kpi_of(data, 'corrected')
        # No pack's cost found (every wrong cost a missing one, or above the price by no whole pack):
        # dividing would change nothing, and the profit page already says the costs are wrong.
        if not _rows_of(data, 'cost') or recorded['value'] is None or corrected['value'] is None \
                or corrected['value'] == recorded['value']:
            return []
        # The cost page lists every item behind both figures; one item's lines would not add up to them.
        return [_note('warn', _("Profit"),
                      _("The margin of these items reads %(recorded)s EGP; with each pack's cost divided it would be "
                        "%(corrected)s EGP. Correcting the costs is True5's.",
                        recorded=_fmt_money(recorded['value']), corrected=_fmt_money(corrected['value'])),
                      corrected['value'] - recorded['value'], page='cost')]
