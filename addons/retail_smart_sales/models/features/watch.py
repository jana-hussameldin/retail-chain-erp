"""One day against its own normal, for the alerts said at once: a cashier's own
discounts and a branch's net sales on the last complete day, each set against the same day of the
week in the NORMAL_WEEKS weeks before, as the returns rate is (`_returns_vs_normal`). The review
board files them and OdooBot says them (models/review/board.py); the discounts and owner pages show
the same figures, and Zaki says them, when a single day is chosen.
"""
from datetime import timedelta

from odoo import models

from ..core.sql import PRICE_TOLERANCE
from .control import NORMAL_MIN_WEEKS, NORMAL_WEEKS

# An item out of stock and still asked for is said only when what it sold a day before it ran out
# reaches this: the reorder page lists hundreds of small ones, and a chat line for each would bury
# the few that matter. Smaller ones stay on the page and the board.
OUT_MIN_A_DAY = 500
# One chat message per kind lists at most this many, the most money first; the rest are on the board.
TELL_TOP = 10
# A cashier's own discounts under the price of the day (D2, never the offers) are far above the
# cashier's normal at DISCOUNT_TIMES it and DISCOUNT_MIN EGP over it at once: three times a normal of
# 20 EGP is 60, which is nobody's business. The normal is the cashier's own, a day of the weeks that
# cashier worked that weekday, so a cashier who never discounts and one on the fresh counter who
# always does are each set against themselves.
DISCOUNT_TIMES = 3.0
DISCOUNT_MIN = 300
# A branch's net sales dropped sharply at DROP_SHARE of its normal or less, and only for a branch
# whose normal for that weekday is DROP_MIN_NORMAL or more: a small branch's quiet Tuesday is not
# news. A branch with no figures on the day is a backup that did not bring it, not a drop: it is
# left out, never said as one.
DROP_SHARE = 0.6
DROP_MIN_NORMAL = 10000
# {(the mirror, its newest finished sync, the merges, a day): what each cashier gave up that day}. A
# single day's discounts and owner pages set it against the same weekday NORMAL_WEEKS weeks back,
# about 70,000 sale lines a day, 1.4 s each: 12 of the discounts page's 16 s on 1 December. Until
# the next sync those days are the same for every page, language and branch chosen, so a worker
# reads each once a sync.
_GIVEN_UP = {}
_GIVEN_UP_KEPT = 64


class RetailSmartSalesWatch(models.AbstractModel):
    _inherit = 'retail.smart.sales'

    def _given_up_by_cashier(self, cur, day):
        """{cashier_id: (given up on their own under the price of `day`, [sto_id])} for every cashier
        who rang up a sale that day. The offer test of D2 reads that day alone, as the discounts page
        reads a day: a longer window would pool other days' tills into it."""
        sync = self._finished_sync(cur)
        key = sync and (cur.connection.dsn, sync[0], getattr(cur, 'merges', ()), day)
        if key and key in _GIVEN_UP:
            return _GIVEN_UP[key]
        cur.execute(f"""
            WITH {self._day_priced(None, points=True)}
            SELECT cashier_id, coalesce(sum((list_price - paid) * qty) FILTER (WHERE NOT offer), 0),
                   array_agg(DISTINCT sto_id)
            FROM classified GROUP BY 1""", {'start': day, 'end': day, 'tol': PRICE_TOLERANCE})  # nosec B608 # SQL constants only; values are %(name)s params
        found = {cid: (float(lost or 0), sorted(stores or [])) for cid, lost, stores in cur.fetchall()}
        if key:
            if len(_GIVEN_UP) >= _GIVEN_UP_KEPT:
                _GIVEN_UP.clear()
            _GIVEN_UP[key] = found
        return found

    def _discounts_vs_normal(self, cur, day):
        """{cashier_id: {'lost', 'normal', 'stores', 'above'}} for `day`. 'normal' is None without
        NORMAL_MIN_WEEKS weeks of that cashier working that weekday."""
        now = self._given_up_by_cashier(cur, day)
        past = {}
        for week in range(1, NORMAL_WEEKS + 1):
            for cid, (lost, _stores) in self._given_up_by_cashier(cur, day - timedelta(days=7 * week)).items():
                weeks, total = past.get(cid, (0, 0))
                past[cid] = (weeks + 1, total + lost)
        found = {}
        for cid, (lost, stores) in now.items():
            weeks, total = past.get(cid, (0, 0))
            normal = total / weeks if weeks >= NORMAL_MIN_WEEKS else None
            above = (normal is not None and lost >= normal * DISCOUNT_TIMES and lost >= normal + DISCOUNT_MIN)
            found[cid] = {'lost': round(lost), 'normal': None if normal is None else round(normal),
                          'stores': stores, 'above': above}
        return found

    def _net_vs_normal(self, cur, day, stores=None):
        """{sto_id: {'net', 'normal', 'share', 'dropped'}} for the stores with figures on `day`: one
        missing from the backup that day is not in it. 'share' is the day's net ÷ its normal, in
        percent."""
        totals = self._store_totals(cur, day, day, stores)
        cur.execute(f"""
            SELECT s.sto_id, count(*), sum(s.net_sales)
            FROM generate_series(1, {NORMAL_WEEKS}) AS w(k)
            JOIN sales_day_store s ON s.business_day = %(day)s::date - 7 * w.k
            WHERE s.sales_value > 0 {self._where_store(stores, 's.sto_id')}
            GROUP BY s.sto_id""", {'day': day, 'stores': stores})  # nosec B608 # SQL constants only; values are %(name)s params
        past = {sto: (weeks, float(net or 0)) for sto, weeks, net in cur.fetchall()}
        found = {}
        for sto, v in totals.items():
            weeks, total = past.get(sto, (0, 0))
            normal = total / weeks if weeks >= NORMAL_MIN_WEEKS else None
            net = float(v['net'] or 0)
            dropped = normal is not None and normal >= DROP_MIN_NORMAL and net <= normal * DROP_SHARE
            found[sto] = {'net': round(net), 'normal': None if normal is None else round(normal),
                          'share': round(net / normal * 100, 1) if normal else None, 'dropped': dropped}
        return found
