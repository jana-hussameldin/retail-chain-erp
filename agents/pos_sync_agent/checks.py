"""The controls run on True5 itself before anything is written.

A hard control that fails stops the run: nothing is written and the screens stay on the last
verified pull. They are not sanity checks bolted on afterwards -- each one is a rule the numbers
depend on, proven on five months of data and re-proven on every backup, so a change
in how True5 records things shows up here instead of as a wrong total on a screen.

Except a few invoices that break one of the controls an invoice passes on its own (DOCUMENT_CHECKS):
those are named, and only their days and stores are held back while the rest is written
(agent.py `run`). One sale whose payments did not add up to its net, typed in,
stopped the whole chain's sales for eight days, and no run said which sale it was. More than
MAX_HELD such invoices is True5 recording things another way, and stops the run as before.

Amounts are compared to half a piastre: True5 keeps five decimals, and a looser bound would hide
exactly the drift these exist to catch.
"""
from __future__ import annotations

from dataclasses import dataclass

from model import RETURN, SALE, STOCK_DOC_TYPES

TOLERANCE = '0.005'
# The most invoices a control may fail on and still hold back only their days and stores.
MAX_HELD = 20


@dataclass
class Check:
    name: str
    hard: bool
    total: int = 0
    ok: int = 0
    error: str = ''
    # The invoices it failed on, of a control in DOCUMENT_CHECKS: (month, STH_ID, invoice number,
    # store, net, what it was checked against). At most MAX_HELD + 1 are read.
    documents: list | None = None

    @property
    def passed(self):
        return not self.error and self.ok == self.total

    @property
    def holdable(self):
        """Whether its failures are the few invoices it names, each to be held back on its own."""
        return (not self.error and self.documents is not None
                and 0 < len(self.documents) == self.total - self.ok <= MAX_HELD)

    def as_dict(self, held=None):
        """`held`, {(month, STH_ID): (day, store)} of the invoices held back, dates each one."""
        found = {'name': self.name, 'hard': self.hard, 'total': self.total, 'ok': self.ok,
                 'passed': self.passed, 'error': self.error}
        if self.documents:
            held = held or {}
            found['documents'] = [{'month': m, 'sth_id': sth, 'doc_no': no, 'sto_id': sto, 'net': str(net),
                                   'against': str(other),
                                   'day': str(held[(m, sth)][0]) if held.get((m, sth)) else None}
                                  for m, sth, no, sto, net, other in self.documents]
        return found


def _union(template, month_list):
    return ' UNION ALL '.join(template.format(m=m) for m in month_list)


def _parts(month_list):
    """The sales and returns (h), their lines (l), payments (p) and the stock documents (d), each a
    UNION over the month tables, and the per-invoice sums of the lines and of the payments."""
    h = _union(f"SELECT '{{m}}' AS m, STH_ID, SSTT_ID, STH_STATUS, STH_NET_VALUE, PS_ID, STO_ID, "
               f"CAST(STH_DOC_NO AS nvarchar(30)) AS STH_DOC_NO "
               f"FROM STO_TRANS_HEADER_{{m}} WHERE SSTT_ID IN ({SALE}, {RETURN})", month_list)
    l = _union("SELECT '{m}' AS m, STH_ID, ITEM_ID, UNIT_ID, STL_QTY, STL_UNIT_FACTOR, STL_ITEM_NET_VALUE, "
               "STL_ITEM_COST, STL_ITEM_PRICE FROM STO_TRANS_LINES_{m}", month_list)
    p = _union("SELECT '{m}' AS m, STH_ID, STP_TYPE, STP_VALUE FROM STO_TRANS_POS_{m}", month_list)
    types = ', '.join(str(t) for t in STOCK_DOC_TYPES)
    d = _union(f"SELECT '{{m}}' AS m, STH_ID, SSTT_ID, STH_NET_VALUE, STO_ID "
               f"FROM STO_TRANS_HEADER_{{m}} WHERE SSTT_ID IN ({types})", month_list)
    line_sum = "SELECT m, STH_ID, SUM(STL_ITEM_NET_VALUE) AS v FROM l GROUP BY m, STH_ID"
    paid_sum = "SELECT m, STH_ID, SUM(STP_VALUE) AS v FROM p GROUP BY m, STH_ID"
    return h, l, p, d, line_sum, paid_sum


# The controls an invoice passes or fails on its own: (name, its rows, their sum per invoice, the
# sign the sum is added to the net with, the document type). A refund pays money out, so its
# payment lines are the net with the sign turned.
DOCUMENT_CHECKS = (
    ('sale lines = sale header', 'l', 'line_sum', '-', SALE),
    ('return lines = return header', 'l', 'line_sum', '-', RETURN),
    ('sale payments = sale net', 'p', 'paid_sum', '-', SALE),
    ('return payments = -return net', 'p', 'paid_sum', '+', RETURN),
)


def _documents(month_list):
    """{control name: the SQL naming the invoices it fails on}, at most MAX_HELD + 1 of them."""
    h, l, p, _d, line_sum, paid_sum = _parts(month_list)
    rows, sums = {'l': l, 'p': p}, {'line_sum': line_sum, 'paid_sum': paid_sum}
    return {name: (f"WITH h AS ({h}), {part} AS ({rows[part]}) "
                   f"SELECT TOP {MAX_HELD + 1} h.m, h.STH_ID, h.STH_DOC_NO, h.STO_ID, h.STH_NET_VALUE, "
                   f"ISNULL(x.v, 0) FROM h LEFT JOIN ({sums[total]}) x ON x.m = h.m AND x.STH_ID = h.STH_ID "
                   f"WHERE h.SSTT_ID = {doc_type} AND ABS(h.STH_NET_VALUE {sign} ISNULL(x.v, 0)) >= {TOLERANCE} "
                   f"ORDER BY h.m, h.STH_ID")
            for name, part, total, sign, doc_type in DOCUMENT_CHECKS}


def _queries(month_list):
    h, l, p, d, line_sum, paid_sum = _parts(month_list)
    within = f"< {TOLERANCE} THEN 1 ELSE 0 END)"

    return [
        # True5 writes PS_TOTAL_SALES only when a shift closes (status 2 = still open), so open
        # shifts are not comparable yet; they are verified by the first backup after closing.
        ('closed shift total = True5 PS_TOTAL_SALES', True,
         f"WITH h AS ({h}) SELECT COUNT(*), SUM(CASE WHEN ABS(ps.PS_TOTAL_SALES - ISNULL(x.v, 0)) {within} "
         f"FROM POS_SHIFTS ps LEFT JOIN (SELECT PS_ID, SUM(CASE WHEN SSTT_ID = {SALE} THEN STH_NET_VALUE "
         f"ELSE -STH_NET_VALUE END) AS v FROM h GROUP BY PS_ID) x ON x.PS_ID = ps.PS_ID "
         f"WHERE ps.PS_START_DATE IS NOT NULL AND ISNULL(ps.PS_STATUS, 0) <> 2"),
        ('sale lines = sale header', True,
         f"WITH h AS ({h}), l AS ({l}) SELECT COUNT(*), SUM(CASE WHEN ABS(h.STH_NET_VALUE - ISNULL(x.v, 0)) {within} "
         f"FROM h LEFT JOIN ({line_sum}) x ON x.m = h.m AND x.STH_ID = h.STH_ID WHERE h.SSTT_ID = {SALE}"),
        ('return lines = return header', True,
         f"WITH h AS ({h}), l AS ({l}) SELECT COUNT(*), SUM(CASE WHEN ABS(h.STH_NET_VALUE - ISNULL(x.v, 0)) {within} "
         f"FROM h LEFT JOIN ({line_sum}) x ON x.m = h.m AND x.STH_ID = h.STH_ID WHERE h.SSTT_ID = {RETURN}"),
        ('sale payments = sale net', True,
         f"WITH h AS ({h}), p AS ({p}) SELECT COUNT(*), SUM(CASE WHEN ABS(h.STH_NET_VALUE - ISNULL(x.v, 0)) {within} "
         f"FROM h LEFT JOIN ({paid_sum}) x ON x.m = h.m AND x.STH_ID = h.STH_ID WHERE h.SSTT_ID = {SALE}"),
        # A refund pays money out, so its payment lines are the net with the sign turned.
        ('return payments = -return net', True,
         f"WITH h AS ({h}), p AS ({p}) SELECT COUNT(*), SUM(CASE WHEN ABS(h.STH_NET_VALUE + ISNULL(x.v, 0)) {within} "
         f"FROM h LEFT JOIN ({paid_sum}) x ON x.m = h.m AND x.STH_ID = h.STH_ID WHERE h.SSTT_ID = {RETURN}"),
        # The reader joins every document to its shift for the sales day; one without a shift
        # would drop out of that join without an error.
        ('every sale/return has a started shift', True,
         f"WITH h AS ({h}) SELECT COUNT(*), SUM(CASE WHEN ps.PS_START_DATE IS NOT NULL THEN 1 ELSE 0 END) "
         f"FROM h LEFT JOIN POS_SHIFTS ps ON ps.PS_ID = h.PS_ID"),
        # The sales day is the day its shift started. One started after now -- a till's clock, a
        # start typed wrong -- files its sales under a day still to come.
        ('every sale/return shift started before now', False,
         f"WITH h AS ({h}) SELECT COUNT(*), SUM(CASE WHEN ps.PS_START_DATE <= GETDATE() THEN 1 ELSE 0 END) "
         f"FROM h JOIN POS_SHIFTS ps ON ps.PS_ID = h.PS_ID"),
        ('every sale/return store exists', True,
         f"WITH h AS ({h}) SELECT COUNT(*), SUM(CASE WHEN s.STO_ID IS NOT NULL THEN 1 ELSE 0 END) "
         f"FROM h LEFT JOIN STORES s ON s.STO_ID = h.STO_ID"),
        ('every sale/return line item exists', True,
         f"WITH h AS ({h}), l AS ({l}) SELECT COUNT(*), SUM(CASE WHEN i.ITEM_ID IS NOT NULL THEN 1 ELSE 0 END) "
         f"FROM l JOIN h ON h.m = l.m AND h.STH_ID = l.STH_ID LEFT JOIN ITEMS i ON i.ITEM_ID = l.ITEM_ID"),
        # Net sales counts every sale whatever its status; that is only right while the statuses
        # are the two whose meaning is known (1 normal, 99 later returned).
        ('sale status is 1 or 99', True,
         f"WITH h AS ({h}) SELECT COUNT(*), SUM(CASE WHEN STH_STATUS IN (1, 99) THEN 1 ELSE 0 END) "
         f"FROM h WHERE SSTT_ID = {SALE}"),
        # Cash (0) and card (1) are the payment types whose meaning is known. Another one is kept as
        # the day's other_value rather than stopping the mirror, and this says it has appeared, so
        # the screens' cash and card split can be told what it is.
        ('sale/return payment type is 0 or 1', False,
         f"WITH h AS ({h}), p AS ({p}) SELECT COUNT(*), SUM(CASE WHEN p.STP_TYPE IN (0, 1) THEN 1 ELSE 0 END) "
         f"FROM p JOIN h ON h.m = p.m AND h.STH_ID = p.STH_ID"),
        # Every line so far has factor 1 -- an item is sold in its own unit. If a carton line ever
        # carries a factor, quantities are still right per unit, but a "pieces" total would need
        # the conversion, so this says so instead of the totals quietly drifting.
        ('sale/return unit factor is 1', False,
         f"WITH h AS ({h}), l AS ({l}) SELECT COUNT(*), SUM(CASE WHEN l.STL_UNIT_FACTOR = 1 THEN 1 ELSE 0 END) "
         f"FROM l JOIN h ON h.m = l.m AND h.STH_ID = l.STH_ID"),
        ('sale line unit exists', True,
         f"WITH h AS ({h}), l AS ({l}) SELECT COUNT(*), SUM(CASE WHEN u.UNIT_ID IS NOT NULL THEN 1 ELSE 0 END) "
         f"FROM l JOIN h ON h.m = l.m AND h.STH_ID = l.STH_ID LEFT JOIN UNITS u ON u.UNIT_ID = l.UNIT_ID"),
        ('sale line cost > 0 and <= price', False,
         f"WITH h AS ({h}), l AS ({l}) SELECT COUNT(*), SUM(CASE WHEN l.STL_ITEM_COST > 0 "
         f"AND l.STL_ITEM_COST <= l.STL_ITEM_PRICE THEN 1 ELSE 0 END) "
         f"FROM l JOIN h ON h.m = l.m AND h.STH_ID = l.STH_ID WHERE h.SSTT_ID = {SALE}"),
        # The stock documents (receipts, returns, transfers, adjustments) are new to the mirror:
        # until a few backups have shown they hold, a break here is reported without stopping the
        # sales.
        ('stock document lines = document', False,
         f"WITH d AS ({d}), l AS ({l}) SELECT COUNT(*), SUM(CASE WHEN ABS(d.STH_NET_VALUE - ISNULL(x.v, 0)) {within} "
         f"FROM d LEFT JOIN ({line_sum}) x ON x.m = d.m AND x.STH_ID = d.STH_ID"),
        ('every stock document store exists', False,
         f"WITH d AS ({d}) SELECT COUNT(*), SUM(CASE WHEN s.STO_ID IS NOT NULL THEN 1 ELSE 0 END) "
         f"FROM d LEFT JOIN STORES s ON s.STO_ID = d.STO_ID"),
        ('one stock row per store and item', False,
         "SELECT COUNT(*), SUM(CASE WHEN n = 1 THEN 1 ELSE 0 END) FROM "
         "(SELECT STO_ID, ITEM_ID, COUNT(*) AS n FROM COM_STO_ITEMS GROUP BY STO_ID, ITEM_ID) x"),
        # Every column the stock side reads for the supplier names, so a table or column named
        # otherwise shows in `check` and `--dry-run` rather than first in a real sync.
        ('one supplier row per supplier', False,
         "SELECT COUNT(*), SUM(CASE WHEN n = 1 THEN 1 ELSE 0 END) FROM "
         "(SELECT SUPP_ID, COUNT(*) AS n, MAX(CAST(SUPP_NAME1 AS nvarchar(120))) AS name, "
         "MAX(SUPP_STATUS) AS status FROM SUPPLIERS GROUP BY SUPP_ID) x"),
        # The supplier balances read every column the agent copies, for the same reason; and a
        # balance whose supplier is not in SUPPLIERS would show on the page by number.
        ('every supplier balance has its supplier', False,
         "SELECT COUNT(*), SUM(CASE WHEN s.SUPP_ID IS NOT NULL THEN 1 ELSE 0 END) FROM "
         "(SELECT CP_ID, COM_ID, SUPP_ID, CP_START_BALANCE, CP_DB_BALANCE, CP_CR_BALANCE, CP_TOT_PURS, "
         "CP_TOT_RPURS, CP_PAPER_IN, CP_PAPER_OUT, cp_credit_limit, AC_ID, as_id FROM COM_SUPPLIERS) c "
         "LEFT JOIN SUPPLIERS s ON s.SUPP_ID = c.SUPP_ID"),
        # The page reads the company's balance; the branches' are mirrored beside it. Whether they
        # add up to it is not known yet: until it is, a supplier whose branches do not is reported.
        # Opening + credit - debit on both sides, so the sign each side is read with does not matter.
        ('supplier branch balances add up to the company balance', False,
         f"SELECT COUNT(*), SUM(CASE WHEN ABS(c.v - ISNULL(b.v, 0)) {within} FROM "
         "(SELECT SUPP_ID, SUM(ISNULL(CP_START_BALANCE, 0) + ISNULL(CP_CR_BALANCE, 0) - ISNULL(CP_DB_BALANCE, 0)) "
         "AS v FROM COM_SUPPLIERS GROUP BY SUPP_ID) c LEFT JOIN "
         "(SELECT supp_id, SUM(ISNULL(bp_start_balance, 0) + ISNULL(bp_cr_balance, 0) - ISNULL(bp_db_balance, 0)) "
         "AS v FROM brh_suppliers GROUP BY supp_id) b ON b.supp_id = c.SUPP_ID"),
    ]


def run(cnx, month_list, log=None):
    results = []
    documents = _documents(month_list)
    for name, hard, sql in _queries(month_list):
        check = Check(name, hard)
        if log:
            log.info("check: %s ...", name)
        try:
            cur = cnx.cursor()
            cur.execute(sql)
            total, ok = cur.fetchone()
            check.total, check.ok = int(total or 0), int(ok or 0)
            if name in documents and check.ok < check.total:
                cur.execute(documents[name])
                check.documents = [tuple(row) for row in cur.fetchall()]
        except Exception as exc:  # noqa: BLE001
            check.error = str(exc)
        results.append(check)
    return results
