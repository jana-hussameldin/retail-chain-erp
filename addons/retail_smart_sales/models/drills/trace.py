"""How a balance below zero came about.

A shelf cannot hold less than nothing, so a negative balance is True5 telling that it sold what it never
saw come in. Wherever one shows -- the negatives page, a store item, an item in every branch -- the
pointer reads a short account of it (`titles` on the row, the screen's tooltip) and a click opens
`negative_trace`: every movement of that item in that store that the mirror holds, from its documents
and its sale lines, the balance they add up to, True5's own balance, and what is between the two.

THE MIRROR HOLDS SOME MONTHS, AND TRUE5 NEVER RECORDED AN OPENING BALANCE
The documents start on the mirror's first day, not on the day the branch opened, and True5's
opening-balance table is empty (OPENBAL_ITEMS, docs/reference/27-true5-sales.md): stock that was on the
shelf before was sold without ever being received. So the documents rarely add up to True5's balance,
and the trace says by how much instead of pretending they do. It counts units in the item's base unit
(quantity × unit factor), as True5 keeps the balance; it shows no money, so no value below zero.
"""
from odoo import models
from odoo.exceptions import UserError

from ..core.sections import _column, _drill, _iso, _num
from ..core.sql import (COUNT_SETTLEMENT, DRILL_PAGE, PURCHASE, PURCHASE_RETURNS, RETURN, SALE, STOCK_IN, STOCK_OUT,
                        TRANSFER_IN, TRANSFER_OUT, TRANSFER_STORE)

# Each kind of movement, in the trace's order, and which way it moves the balance.
EFFECT = {'received': 1, 'sold': -1, 'customer_returns': 1, 'supplier_returns': -1, 'transfers_out': -1,
          'stock_out': -1, 'count_short': -1, 'count_over': 1}
# Smaller than this many units apart, the documents add up to True5's balance: it keeps 7 decimals.
SAME = 0.0005
_RETURNED = ', '.join(str(t) for t in PURCHASE_RETURNS)

# A movement's kind as what it does to the balance, in SQL: the stock page reads a store item's balance
# back day by day from the same movements the trace lists (features/stock.py `_shelf_steps`).
EFFECT_SQL = "CASE kind " + ' '.join(f"WHEN '{kind}' THEN {sign}" for kind, sign in EFFECT.items()) + " END"


def doc_moves(since=None):
    """SQL: the stock document lines of the store items of a CTE `wanted` (sto_id, item_id), one row a
    line (sto_id, item_id, kind, qty, day, source, month, sth_id, line_no, doc_type), from the day
    `since` (an SQL expression) on when given. A store-to-store note (8) takes the units out of its
    store and into the line's `to_sto`. A count settlement's sign is its value's, as the loss page
    reads it (the quantity on its line is the units counted short or over); a value settlement (21)
    moves no units."""
    day = f"AND l.doc_day >= {since}" if since else ''
    return f"""
        SELECT l.sto_id, l.item_id,
               CASE WHEN l.doc_type IN ({PURCHASE}, {TRANSFER_IN}, {STOCK_IN}) THEN 'received'
                    WHEN l.doc_type IN ({_RETURNED}) THEN 'supplier_returns'
                    WHEN l.doc_type IN ({TRANSFER_OUT}, {TRANSFER_STORE}) THEN 'transfers_out'
                    WHEN l.doc_type = {STOCK_OUT} THEN 'stock_out'
                    WHEN l.net_value < 0 THEN 'count_short' ELSE 'count_over' END AS kind,
               CASE WHEN l.doc_type = {COUNT_SETTLEMENT} THEN abs(l.qty) ELSE l.qty END
                   * coalesce(nullif(l.unit_factor, 0), 1) AS qty, l.doc_day AS day, 'doc' AS source,
               l.month, l.sth_id, l.line_no, l.doc_type
        FROM stock_doc_line l JOIN wanted w ON w.sto_id = l.sto_id AND w.item_id = l.item_id
        WHERE l.doc_type IN ({PURCHASE}, {TRANSFER_IN}, {STOCK_IN}, {_RETURNED}, {TRANSFER_OUT}, {TRANSFER_STORE},
                             {STOCK_OUT}, {COUNT_SETTLEMENT})
              AND NOT (l.doc_type = {TRANSFER_STORE} AND l.to_sto IS NOT DISTINCT FROM l.sto_id) {day}
        UNION ALL
        SELECT l.to_sto, l.item_id, 'received', l.qty * coalesce(nullif(l.unit_factor, 0), 1), l.doc_day, 'doc',
               l.month, l.sth_id, l.line_no, l.doc_type
        FROM stock_doc_line l JOIN wanted w ON w.sto_id = l.to_sto AND w.item_id = l.item_id
        WHERE l.doc_type = {TRANSFER_STORE} AND l.to_sto IS DISTINCT FROM l.sto_id {day}"""


# Every movement of the wanted store items: their sale lines and their stock document lines
# (`doc_moves`), one row a line, with its kind and its units.
MOVES = f"""
    wanted AS (SELECT * FROM unnest(%(stos)s::int[], %(items)s::int[]) AS w(sto_id, item_id)),
    moves AS (
        SELECT l.sto_id, l.item_id, CASE WHEN l.doc_type = {SALE} THEN 'sold' ELSE 'customer_returns' END AS kind,
               l.qty * coalesce(nullif(l.unit_factor, 0), 1) AS qty, l.business_day AS day,
               'invoice' AS source, l.month, l.sth_id, l.line_no, l.doc_type
        FROM invoice_line l JOIN wanted w ON w.sto_id = l.sto_id AND w.item_id = l.item_id
        WHERE l.doc_type IN ({SALE}, {RETURN})
        UNION ALL
        {doc_moves()})"""


def _units_text(value):
    """Units as the trace writes them in a sentence: 3, 12.5, -0.25, never 3.000."""
    text = f'{float(value or 0):,.3f}'.rstrip('0').rstrip('.')
    return _iso('0' if text in ('-0', '') else text)


class RetailSmartSalesNegativeTrace(models.AbstractModel):
    _inherit = 'retail.smart.sales'

    def _kind_labels(self):
        _ = self.env._
        return {
            'received': _("Received (purchases, transfers in, stock-in notes)"), 'sold': _("Sold"),
            'customer_returns': _("Returned by customers"), 'supplier_returns': _("Returned to suppliers"),
            'transfers_out': _("Transferred out"), 'stock_out': _("Stock-out notes"),
            'count_short': _("Count settlements: short"), 'count_over': _("Count settlements: over"),
        }

    def _mirror_first_day(self, cur):
        """The first day the mirror holds sales or stock documents of: nothing before it is here."""
        cur.execute("SELECT least((SELECT min(business_day) FROM sales_day_store), "
                    "(SELECT min(doc_day) FROM stock_doc_day_store))")
        return cur.fetchone()[0]

    def _negative_traces(self, cur, pairs):
        """{(sto_id, item_id): how its balance came about} for the store items `pairs`, in three
        statements whatever their number, so a table of forty negatives explains every row at once.

        Each: 'balance' (True5's), 'moved' {kind: units} and 'last' {kind: its newest day},
        'received_on' (the day of the last receipt and the units received that day, or None),
        'sold_since' (sales less customer returns from that day on, or over all the mirror holds),
        'documents' (what the movements add up to), 'gap' (True5's balance less that) and 'first'
        (the mirror's first day). The tooltip and the trace both read it: they never disagree."""
        pairs = sorted(set(pairs))
        if not pairs:
            return {}
        args = {'stos': [s for s, _i in pairs], 'items': [i for _s, i in pairs]}
        cur.execute("""
            SELECT s.sto_id, s.item_id, s.balance FROM stock_item s
            JOIN unnest(%(stos)s::int[], %(items)s::int[]) AS w(sto_id, item_id)
                 ON w.sto_id = s.sto_id AND w.item_id = s.item_id""", args)
        balances = cur.fetchall()
        first = self._mirror_first_day(cur)
        out = {(sto, item): {'balance': float(balance or 0), 'moved': {}, 'last': {}, 'received_on': None,
                             'sold_since': 0.0, 'first': first}
               for sto, item, balance in balances}
        cur.execute(f"""
            WITH {MOVES},
            last_in AS (SELECT sto_id, item_id, max(day) AS day FROM moves WHERE kind = 'received' GROUP BY 1, 2)
            SELECT m.sto_id, m.item_id, m.kind, sum(m.qty), max(m.day), li.day,
                   coalesce(sum(m.qty) FILTER (WHERE li.day IS NULL OR m.day >= li.day), 0)
            FROM moves m LEFT JOIN last_in li ON li.sto_id = m.sto_id AND li.item_id = m.item_id
            GROUP BY m.sto_id, m.item_id, m.kind, li.day""", args)  # nosec B608 # SQL constants only; values are %(name)s params
        for sto, item, kind, qty, last, received_day, since in cur.fetchall():
            facts = out.get((sto, item))
            if facts is None:
                continue
            facts['moved'][kind] = float(qty or 0)
            facts['last'][kind] = last
            if kind == 'received':
                # The receipts of the last day are the units since it: the day is their newest.
                facts['received_on'] = (received_day, float(since))
            elif kind == 'sold':
                facts['sold_since'] += float(since)
            elif kind == 'customer_returns':
                facts['sold_since'] -= float(since)
        for facts in out.values():
            facts['documents'] = sum(EFFECT[kind] * qty for kind, qty in facts['moved'].items())
            facts['gap'] = facts['balance'] - facts['documents']
        return out

    def _trace_hint(self, facts):
        """The account a negative balance gives on the pointer: a few short sentences of the trace."""
        _ = self.env._
        if facts['received_on']:
            day, qty = facts['received_on']
            said = [_("Last receipt on %(day)s: %(qty)s. Sold since: %(sold)s.", day=day, qty=_units_text(qty),
                      sold=_units_text(facts['sold_since']))]
        else:
            said = [_("No receipt recorded: True5 never recorded opening balances. Sold in the mirror's months: "
                      "%(sold)s.", sold=_units_text(facts['sold_since']))]
        if abs(facts['gap']) < SAME:
            said.append(_("The documents since %(first)s add up to True5's %(balance)s.", first=facts['first'],
                          balance=_units_text(facts['balance'])))
        else:
            said.append(_("The documents since %(first)s add up to %(documents)s, not True5's %(balance)s: "
                          "%(gap)s is not in the mirror.", first=facts['first'],
                          documents=_units_text(facts['documents']), balance=_units_text(facts['balance']),
                          gap=_units_text(facts['gap'])))
        said.append(_("Click for how it came about."))
        return ' '.join(said)

    def _explain_negative(self, row, facts, sto, item):
        """`row`'s balance, when it is below zero, with its account on the pointer and its trace on a
        click. Every table that shows a store item's balance calls it, so each explains it the same."""
        if not facts or facts['balance'] >= 0:
            return row
        row.setdefault('drills', {})['balance'] = _drill('negative_trace', sto_id=sto, item_id=item)
        row.setdefault('titles', {})['balance'] = self._trace_hint(facts)
        return row

    def _explain_negatives(self, cur, rows, pairs):
        """_explain_negative on each of `rows`, `pairs` being their (sto_id, item_id) in order."""
        traces = self._negative_traces(cur, [pair for pair in pairs if pair])
        for row, pair in zip(rows, pairs):
            if pair:
                self._explain_negative(row, traces.get(tuple(pair)), *pair)
        return rows

    # ------------------------------------------------------------------ the drills

    def _drill_negative_trace(self, cur, params, names, offset):
        """How one store item's balance came about: the last receipt and what sold since, then every
        kind of movement the mirror holds with its effect, what they add up to, True5's balance, and
        the difference, said plainly. The movements' effects add up to the documents' balance, and
        that and the difference to True5's (tests/test_negative_trace.py)."""
        _ = self.env._
        sto = self._number_param(params, 'sto_id', int, required=True)
        item = self._number_param(params, 'item_id', int, required=True)
        facts = self._negative_traces(cur, [(sto, item)]).get((sto, item))
        if facts is None:
            raise UserError(_("This store item is no longer in the sales mirror."))
        labels = self._kind_labels()
        first = facts['first']

        def moves(kinds, **more):
            return _drill('item_moves', sto_id=sto, item_id=item, kinds=list(kinds), **more)

        def step(key, what, qty=None, effect=None, last=None, note='', drill=None, **more):
            # The effect is worked out, not listed: only the units open the lines they add up to.
            return {'step': key, 'what': what, 'qty': None if qty is None else _num(qty, 3),
                    'effect': None if effect is None else _num(effect, 3),
                    'last': last.isoformat() if last else None, 'note': note, 'drills': {'effect': None},
                    'drill': drill, **more}

        day = facts['received_on'] and facts['received_on'][0]
        if day:
            rows = [step('last_receipt', _("Last receipt"), facts['received_on'][1], last=day,
                         note=_("the units received that day"), drill=moves(['received'], since=day, until=day)),
                    step('sold_since', _("Sold since the last receipt"), facts['sold_since'],
                         last=facts['last'].get('sold'), note=_("sales less customer returns"),
                         drill=moves(['sold', 'customer_returns'], since=day))]
        else:
            rows = [step('last_receipt', _("Last receipt"), tone='warn',
                         note=_("No receipt recorded: True5 never recorded opening balances (its opening-balance "
                                "table is empty), so what was on the shelf before was sold without being received.")),
                    step('sold_since', _("Sold in the mirror's months"), facts['sold_since'],
                         last=facts['last'].get('sold'), note=_("sales less customer returns"),
                         drill=moves(['sold', 'customer_returns']))]
        for kind, sign in EFFECT.items():
            qty = facts['moved'].get(kind, 0)
            if qty or kind in ('received', 'sold'):
                rows.append(step(kind, labels[kind], qty, sign * qty, last=facts['last'].get(kind),
                                 note=_("adds to the balance") if sign > 0 else _("takes off the balance"),
                                 drill=moves([kind]) if qty else None))
        # The days go in their own column, which the screen reads as a day: inside an Arabic sentence
        # an ISO date reads backwards.
        rows += [
            step('documents', _("What the mirror's documents add up to"), effect=facts['documents'], last=first,
                 note=_("since the mirror's first day"), total_row=True),
            step('true5', _("True5's balance"), effect=facts['balance'], last=self._stock_day(cur),
                 note=_("as True5 had it on the day of the backup"), total_row=True),
        ]
        if abs(facts['gap']) < SAME:
            rows.append(step('gap', _("Not in the mirror"), effect=0, tone='good',
                             note=_("The documents add up to True5's balance.")))
        else:
            rows.append(step('gap', _("Not in the mirror"), effect=facts['gap'], tone='bad',
                             note=_("The documents in the mirror do not add up to True5's balance: the mirror holds "
                                    "the months since its first day only, and what moved before that is in True5's "
                                    "balance but not here.")))
        name = self._items_info(cur, [item]).get(item, {}).get('name') or item
        return {'title': _("%(item)s in %(branch)s: True5 holds %(balance)s; how it came about", item=name,
                           branch=names.get(sto, sto), balance=_units_text(facts['balance'])),
                'columns': [_column('what', _("Movement"), 'text'), _column('qty', _("Units"), 'num'),
                            _column('effect', _("On the balance"), 'num'), _column('last', _("Day"), 'date'),
                            _column('note', _("How"), 'wrap')],
                'rows': rows, 'total': len(rows), 'offset': 0}

    def _drill_item_moves(self, cur, params, names, offset):
        """One store item's movements of the `kinds` asked, a line each, newest first, from `since` to
        `until` when given; each opens its receipt or its document. The sales listed with the
        customer returns take those back (below zero), so the list adds up to the units sold net."""
        _ = self.env._
        sto = self._number_param(params, 'sto_id', int, required=True)
        item = self._number_param(params, 'item_id', int, required=True)
        kinds = [k for k in params.get('kinds') or [] if k in EFFECT]
        if not kinds:
            raise UserError(_("Unknown drill %s.", params.get('kinds')))
        args = {'stos': [sto], 'items': [item], 'kinds': kinds, 'since': params.get('since'),
                'until': params.get('until'), 'limit': DRILL_PAGE, 'offset': offset}
        net = 'sold' in kinds
        where = "kind = ANY(%(kinds)s)"
        if args['since']:
            where += " AND day >= %(since)s"
        if args['until']:
            where += " AND day <= %(until)s"
        signed = "CASE WHEN m.kind = 'customer_returns' THEN -m.qty ELSE m.qty END" if net else "m.qty"
        cur.execute(f"WITH {MOVES} SELECT count(*), coalesce(sum({signed}), 0) FROM moves m WHERE {where}", args)  # nosec B608 # SQL constants only; values are %(name)s params
        total, units = cur.fetchone()
        cur.execute(f"""
            WITH {MOVES}
            SELECT m.kind, m.day, m.source, m.month, m.sth_id, {signed}, m.doc_type,
                   coalesce(i.doc_no, d.doc_no), coalesce(i.sold_at, d.doc_at), d.sto_id
            FROM moves m
            LEFT JOIN invoice i ON m.source = 'invoice' AND i.month = m.month AND i.sth_id = m.sth_id
            LEFT JOIN stock_doc d ON m.source = 'doc' AND d.month = m.month AND d.sth_id = m.sth_id
            WHERE {where}
            ORDER BY m.day DESC, m.month DESC, m.sth_id DESC, m.line_no DESC, m.source
            LIMIT %(limit)s OFFSET %(offset)s""", args)  # nosec B608 # SQL constants only; values are %(name)s params
        labels, types = self._kind_labels(), self._doc_types()
        rows = [{
            'at': (at.strftime('%Y-%m-%d %H:%M') if at else day.isoformat()), 'what': labels[kind],
            'type': (_("Return") if doc_type == RETURN else _("Sale")) if source == 'invoice'
            else types.get(doc_type, str(doc_type)),
            'doc_no': no, 'from': names.get(from_sto, from_sto) if from_sto not in (None, sto) else '',
            'qty': _num(qty, 3),
            'drill': _drill('invoice' if source == 'invoice' else 'doc', month=month, sth_id=sth),
        } for kind, day, source, month, sth, qty, doc_type, no, at, from_sto in cur.fetchall()]
        name = self._items_info(cur, [item]).get(item, {}).get('name') or item
        what = ' + '.join(self._kind_labels()[k] for k in kinds)
        return {'title': _("%(item)s in %(branch)s, %(what)s: %(lines)s lines, %(units)s units", item=name,
                           branch=names.get(sto, sto), what=what, lines=f'{total:,}', units=_units_text(units)),
                'columns': [_column('at', _("Time"), 'text'), _column('what', _("Movement"), 'text'),
                            _column('type', _("Type"), 'text'), _column('doc_no', _("Document no."), 'text'),
                            _column('from', _("From store"), 'text'), _column('qty', _("Units"), 'num')],
                'rows': rows, 'total': total, 'offset': offset, 'page': DRILL_PAGE}
