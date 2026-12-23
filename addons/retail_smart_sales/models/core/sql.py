"""True5's document codes, the thresholds every page and drill shares, and the SQL fragments they
all read, so no page writes its own copy."""
import re

from .families import _LOOSE, _WEIGHED_UNITS

SALE, RETURN = 51, 17
PURCHASE, PURCHASE_RETURNS, TRANSFER_OUT, TRANSFER_IN = 2, (6, 16), 15, 22
TRANSFER_STORE, STOCK_IN, STOCK_OUT, COUNT_SETTLEMENT, VALUE_SETTLEMENT = 8, 9, 10, 19, 21
# A transfer out is closed (99) when the receiving store books it in; a sale carries the same 99
# once it has been returned.
RECEIVED = RETURNED = 99
# A shift True5 has not closed yet: it writes the shift's totals only on closing.
SHIFT_OPEN = 2
# A shift still open this many days before the mirror's last day was never closed (one opened on 16
# May was still open in October): it holds back no day from being complete, and the screen names it.
STUCK_SHIFT_DAYS = 2
# On a closed shift (`s`), a count typed in and different from the system's figure. True5 copies the
# figure into the count when nobody types one, so an equal count is a count that never happened.
CASH_COUNTED = "s.actual_cash IS NOT NULL AND s.actual_cash IS DISTINCT FROM s.calc_cash"
# A count off the system's figure by more than the figure itself (and by CASH_TYPO_MIN at least) is a
# count typed wrong, not cash short or over: Giza's 75,720 against 7,540 on 26 September is a digit too
# many. So is a digit too few: a count that, times 10 or times 100, is the figure give or take
# CASH_TYPO_NEAR of it, off it by CASH_TYPO_MIN at least. Either is listed apart for someone to
# correct, never added to the short or the over.
CASH_TYPO_MIN = 1000
CASH_TYPO_NEAR = 0.1
CASH_TYPO = (f"(abs(s.actual_cash - s.calc_cash) > greatest(s.calc_cash, {CASH_TYPO_MIN}) "
             f"OR (s.actual_cash > 0 AND abs(s.actual_cash - s.calc_cash) >= {CASH_TYPO_MIN} "
             f"AND (abs(s.actual_cash * 10 - s.calc_cash) <= {CASH_TYPO_NEAR} * s.calc_cash "
             f"OR abs(s.actual_cash * 100 - s.calc_cash) <= {CASH_TYPO_NEAR} * s.calc_cash)))")
CASH_SHORT = f"({CASH_COUNTED} AND NOT {CASH_TYPO} AND s.actual_cash < s.calc_cash)"
CASH_OVER = f"({CASH_COUNTED} AND NOT {CASH_TYPO} AND s.actual_cash > s.calc_cash)"
CASH_MISTYPED = f"({CASH_COUNTED} AND {CASH_TYPO})"
DRILL_PAGE = 80
# Below the price by more than this per unit counts as sold under it: True5 keeps five decimals and
# a rounding piastre is not a discount. On a cheap item the margin is TOLERANCE_SHARE of its price
# when that is less: 0.45 off a 4 EGP item is 11% and was never seen.
PRICE_TOLERANCE = 0.5
TOLERANCE_SHARE = 0.02
# Sold under the day's price by this many tills, or in this many branches, it was an offer and not
# one cashier's discount.
OFFER_CASHIERS, OFFER_BRANCHES = 3, 2
# Counted over the sales at that price this many days either side of the line's own day, whatever
# period a page shows: over a month one cashier's habitual price rung up by three tills became an
# offer that the same day alone called the cashier's, and a fixed week split a branch's offer that
# ran across its last day.
OFFER_DAYS = 6
# An offer rung up in this many branches or more is the chain's; under it, a branch's own offer.
CHAIN_BRANCHES = 3
# The reorder page's horizon: what will be gone within this many days at the recent speed.
RUNS_OUT_WITHIN = 3
# Sales speed is read over the last two weeks: long enough to smooth a slow day, short enough to
# notice a new favourite.
SPEED_DAYS = 14
# ... and divided by the days of them the item was on the shelf (a balance above zero at the day's
# end) or sold, never by fewer than these: an empty shelf sells nothing, and one day's sale over one
# day would make a best seller of it (features/stock.py `_runs_out`).
SPEED_MIN_DAYS = 3
# An item out for the whole of those days is still listed while it sold within these days: its speed
# is its last SPEED_DAYS days on the shelf before it ran out (features/stock.py `_long_out`).
OUT_LOOKBACK_DAYS = 90
# The days of sales the stock covers are counted at the cost of this many complete days.
COVER_DAYS = 30
# Stock received in this many days and never sold yet is not stagnant: it has not had the time to sell
# (features/stock.py `_stagnant_case`).
RECEIVED_DAYS = 30
# A receipt typed in more than this many days after the date on it is late.
LATE_AFTER_DAYS = 1

# THE ITEM A ROW REALLY IS An approved merge reads two True5 items as one (core/db.py), and its
# views give every row the id of the item shown. A price is each item's own, though: True5 charges
# the two their own prices, and one price timeline for both called every sale of the cheaper one at
# its own price a cashier's discount -- on the discounts page, the lines drill and the alert that
# names the cashier. So the merged invoice_line and item_price also carry `orig_item_id`, and a sale
# is priced from its own item's prices; the merge still groups, counts and shows them as one.
# Without a merge there is no view and no such column, and `own_item_rows` reads both: an
# unqualified name is looked up in the nearest FROM first, so `orig_item_id` is the table's own
# column when it has one and the NULL of `unmerged` beside it when it does not. No flag has to
# travel from the cursor to every query.
def own_item_rows(table, where=''):
    """`table`'s rows, `where` applied (' AND ...'), with `own_item_id`: the True5 item the row
    really is, before any merge (the comment above)."""
    return (f"(SELECT o.*, coalesce(o.orig_own, o.item_id) AS own_item_id "
            f"FROM (SELECT NULL::int AS orig_item_id) unmerged CROSS JOIN LATERAL "
            f"(SELECT *, orig_item_id AS orig_own FROM {table} WHERE true {where}) o)")


# THE PRICE A LINE WAS SOLD UNDER The newest price row of the line's item and unit saved at or before
# the moment it was sold: the chain's, or its own store's when that is newer. From the moment it was
# saved, not the start of its day: raised at 15:00, the morning's sales at the old price are no
# discount. A row saved with no price is no price, so the line keeps the one before it; of two rows
# at the same moment the higher id wins, as True5 shows them. Looked up for each line on
# item_price_item_date (item, unit, date), a few rows an item: 1.9 s for a month of the chain's
# 190,000 lines on production. It was a join of every line to every price span (a window over the
# whole price list), which the planner could only sort and merge: a million rows re-read and spilled
# to disk, 12 s for the discounts page alone. Read from public.item_price, by the item each line
# really is (own_item_id): a merge's view would give the rows the merged item's id (THE ITEM A ROW
# REALLY IS, above).
def day_price(line='l', invoice='i'):
    """SQL: `LEFT JOIN LATERAL ... day_price`, whose `day_price.price` is the price `line` (an
    own_item_rows invoice_line) was sold under when `invoice` rang it up (the comment above)."""
    return f"""LEFT JOIN LATERAL (
                    SELECT p.price FROM public.item_price p
                    WHERE p.item_id = {line}.own_item_id AND p.unit_id = {line}.unit_id
                          AND p.price_date <= {invoice}.sold_at AND p.price IS NOT NULL
                          AND (p.sto_id IS NULL OR p.sto_id = 0 OR p.sto_id = {line}.sto_id)
                    ORDER BY p.price_date DESC, p.cip_id DESC LIMIT 1) day_price ON true"""
# The conditions every page shares, so no page writes its own copy. On invoice_line `l`: what a
# line brought in before tax, and a unit of it (the cost it is compared with is before tax too), and
# a cost that cannot be right -- none at all, or a pack's cost on a line that sold one (BAD_COST, see
# the cost page). On a `priced` line (_day_priced): sold under the price of its day by more than
# PRICE_TOLERANCE, passed as %(tol)s.
EX_TAX = "(l.net_value - coalesce(l.tax_value, 0) - coalesce(l.head_tax, 0))"
PAID_EX_TAX = f"{EX_TAX} / l.qty"

# VAT ON THE COST True5 keeps a taxed item's cost with the VAT paid on its purchase, while its price
# is before tax. How much of the cost that VAT is was read off the rate, the cost divided by 1.14 on
# a 14% item -- but a line's cost against the purchase price before tax is 1.12 on the 14% items,
# 1.048 on the 5% ones and 1.000 on the exempt, so the cost read without VAT came out too low and
# the margin too high. It is measured now, not assumed: on the purchases of the COST_VAT_DAYS days
# to the newest one, the cost True5 booked on each line against the price before tax on the same
# line; an item's ratio is the median of its lines, a rate's the median of its items
# (COST_VAT_RATIOS). A rate bought on fewer than COST_VAT_MIN_ITEMS items, or measured outside 1 to
# 1 + the rate (by COST_VAT_SLACK: whatever that is, it is not the VAT), keeps 1 + the rate. It is
# worked out once a sync, by the session that reads the mirror (core/db.py), and every cost
# `without_vat` reads is divided by it. If the accountant finds the input VAT is not recovered, set
# COST_INCLUDES_VAT to False: every cost is then read as True5 keeps it, in this one place.
COST_INCLUDES_VAT = True
COST_VAT_DAYS = 90
COST_VAT_MIN_ITEMS = 20
COST_VAT_SLACK = 0.01


def _item_vat(items):
    """SQL: each item of the table `items` with its VAT rate from its tax class: the class code ('0',
    '5', '14'), or a rate in its name ('14%'); NULL for an item with no class or a class that names
    no rate. No percent sign is written in the SQL (chr(37)): the queries carry psycopg2 parameters."""
    return r"""SELECT vi.item_id AS vat_item,
           CASE WHEN vt.code ~ '^\s*[0-9]+([.][0-9]+)?\s*$' THEN trim(vt.code)::numeric / 100
                WHEN strpos(vt.name, chr(37)) > 0 AND replace(vt.name, chr(37), '') ~ '^\s*[0-9]+([.][0-9]+)?\s*$'
                    THEN trim(replace(vt.name, chr(37), ''))::numeric / 100
           END AS vat_rate
    FROM """ + items + """ vi LEFT JOIN item_class vt ON vt.level = 'tax' AND vt.class_id = vi.tax_id"""


ITEM_VAT = _item_vat('item')
# (rate, items, ratio) for each VAT rate bought in the COST_VAT_DAYS days to the newest purchase (the
# comment above). Read from the tables themselves, past the merged items' views (core/db.py): what
# True5 adds to a purchase price is the same however the items are shown.
COST_VAT_RATIOS = f"""
    WITH bought AS (
        SELECT round(v.vat_rate, 2) AS rate, l.item_id, l.cost / l.price AS ratio
        FROM public.stock_doc_line l JOIN ({_item_vat('public.item')}) v ON v.vat_item = l.item_id
        WHERE l.doc_type = {PURCHASE} AND l.price > 0 AND l.cost > 0 AND v.vat_rate IS NOT NULL
              AND l.doc_day > (SELECT max(doc_day) FROM public.stock_doc_line WHERE doc_type = {PURCHASE})
                              - {COST_VAT_DAYS}),
    items AS (
        SELECT rate, item_id, percentile_cont(0.5) WITHIN GROUP (ORDER BY ratio) AS ratio
        FROM bought GROUP BY 1, 2)
    SELECT rate, count(*), percentile_cont(0.5) WITHIN GROUP (ORDER BY ratio) FROM items GROUP BY 1"""
# What `without_vat` writes around a cost's divisor, 1 + its rate, for the session to put the
# measured ratio in its place (cost_vat_measured). A comment: a statement nobody filled in still
# runs, at 1 + the rate.
COST_VAT_MARK = '/*cost_vat*/'
# A statement that reads where the agent is, never what it wrote: whether a sync has finished, the
# newest competitor run. The warm-up keeps what a statement read for its other languages
# (core/db.py `_SalesCursor`); a statement marked so is read every time, or a sync that starts
# halfway through a run goes unseen.
FRESH = '/*fresh*/ '
# Around the whole chain's classified sale lines of a period (model.py `_day_priced` with points,
# no store, no filter): core/db.py works that block out once a connection into a temporary table
# and reads it from there in every statement that names it (`_SalesCursor`).
SHARED_BEGIN, SHARED_END = '/*classified:begin*/', '/*classified:end*/'
_COST_VAT_DIVISOR = re.compile(re.escape(COST_VAT_MARK) + r'\(1 \+ (.*?)\)' + re.escape(COST_VAT_MARK), re.S)


def cost_vat_divisors(found):
    """{rate: ratio} from COST_VAT_RATIOS' rows, `found`: the rates measured on COST_VAT_MIN_ITEMS
    items or more, within 1 to 1 + the rate (by COST_VAT_SLACK). Every other rate keeps 1 + itself."""
    return {round(float(rate), 2): round(float(ratio), 4) for rate, items, ratio in found
            if rate is not None and ratio is not None and items >= COST_VAT_MIN_ITEMS
            and 1 - COST_VAT_SLACK <= float(ratio) <= 1 + float(rate) + COST_VAT_SLACK}


def cost_vat_measured(query, divisors):
    """`query` with every cost's divisor (`without_vat`) the ratio measured for its rate in
    `divisors` ({rate: ratio}): a CASE on the rate, 1 + the rate where none was measured. Numbers
    worked out here, never anything typed in."""
    if not divisors or COST_VAT_MARK not in query:
        return query
    whens = ' '.join(f"WHEN {rate:.2f} THEN {ratio:.4f}" for rate, ratio in sorted(divisors.items()))

    def divisor(found):
        rate = found.group(1)
        return f"(CASE round(({rate})::numeric, 2) {whens} ELSE 1 + ({rate}) END)"
    return _COST_VAT_DIVISOR.sub(divisor, query)


def vat_join(alias):
    """SQL: the VAT rate of the item of the row `alias`, as `<alias>_vat.vat_rate`."""
    return f"LEFT JOIN ({ITEM_VAT}) {alias}_vat ON {alias}_vat.vat_item = {alias}.item_id"


def line_vat(alias='l'):
    """SQL: the VAT rate of a sale line `alias` (with vat_join(alias)): its item's class, else the
    VAT the line itself carried, which is none on an exempt line."""
    tax = f"(coalesce({alias}.tax_value, 0) + coalesce({alias}.head_tax, 0))"
    return (f"coalesce({alias}_vat.vat_rate, {tax} / nullif({alias}.net_value - {tax}, 0), 0)")


def without_vat(cost, rate):
    """SQL: `cost` as it is read, without the VAT at `rate` while COST_INCLUDES_VAT: divided by the
    ratio measured for that rate on the purchases, which the session puts in (cost_vat_measured),
    else by 1 + the rate."""
    return f"({cost} / {COST_VAT_MARK}(1 + {rate}){COST_VAT_MARK})" if COST_INCLUDES_VAT else f"({cost})"


# A line's unit cost without VAT, and the same as True5 keeps it. Every query that reads them joins
# vat_join('l').
COST = without_vat('l.cost', line_vat())
COST_VAT = "l.cost"
# A cost that cannot be right: none at all, or the cost of a pack on a line that sold one of it --
# PACK_COST_TIMES the line's price or more. Any other cost above the price is a real sale below cost,
# and the margin counts it: every cost above the price was left out as one that cannot be right, and
# the margin read the loss leaders as if they had not been sold. A pack's cost is told from the price
# alone, on every line, with no reading of the item's other lines: against the price a pack of n
# reads n × (1 − the item's margin), never a whole number (features/profit.py, `_pack_size`, which
# the cost page measures against the item's own cost of one), and a sale at about half its cost or
# less is a pack's cost far more often than a sale.
PACK_COST_TIMES = 1.9
BAD_COST = f"(coalesce({COST}, 0) <= 0 OR {COST} >= {PACK_COST_TIMES} * l.price)"
# Every line is one or the other, a line without a price included: BAD_COST is NULL there, and a
# plain NOT would leave it out of both. The margin is read on these lines only, a sale below its cost
# included, and a line whose cost is missing is never given a guessed one: it is counted apart.
REAL_COST = f"({BAD_COST}) IS NOT TRUE"


def stock_value(alias='stock_item'):
    """SQL: what a store item `alias` is worth (with vat_join(alias)): its balance at True5's average
    cost without VAT, and nothing for a balance below zero. Most negatives are goods on the shelf whose receipt was never typed in: they
    need a settlement, not a value. An item with no tax class is read at its cost as True5 keeps it,
    and the stock page counts them."""
    return (f"greatest({alias}.balance, 0) * "
            f"coalesce({without_vat(f'{alias}.avg_cost', f'coalesce({alias}_vat.vat_rate, 0)')}, 0)")


STOCK_VALUE = stock_value()
STOCK_VAT = vat_join('stock_item')
# On a `priced` line (_day_priced): its price paid a unit and the price of its day are both before
# tax, so the VAT on a taxed item is never read as a price above the day's.
def _under(alias):
    a = f'{alias}.' if alias else ''
    return f"{a}list_price - least(%(tol)s, {a}list_price * {TOLERANCE_SHARE})"


def below_price(alias=''):
    """SQL: the line was sold under the price of its day (PRICE_TOLERANCE, TOLERANCE_SHARE)."""
    return f"{alias + '.' if alias else ''}paid < {_under(alias)}"


def at_price(alias=''):
    """SQL: the line was sold at the price of its day, within the tolerance."""
    return f"{alias + '.' if alias else ''}paid >= {_under(alias)}"


def paid_at(alias=''):
    """SQL: the price point a line was sold at, the key of the offer test: to the piastre, or to the
    ten piastres on an item sold by weight, whose price a kilo is its rounded net over a fractional
    weight and would split one offer into a point a weight. Read by the item
    (`weighed` on a `priced` line), never by the line's own quantity: a kilo weighed exactly and
    0.75 of one, at the same offer, are one point."""
    a = f'{alias}.' if alias else ''
    return f"round({a}paid, CASE WHEN {a}weighed THEN 1 ELSE 2 END)"


# An item sold by weight, as core/families.py `sold_loose` reads it: its name or its department says
# so, or the line is rung up in a weighed unit. `weighed_items` and `weighed_units` are the bodies of
# `_day_priced`'s two CTEs of them.
_LOOSE_RE = r"(^|[\s/()\-.,،])(" + '|'.join(sorted(_LOOSE)) + r")($|[\s/()\-.,،])"


def weighed_items():
    """SQL: the item ids whose name or department says they are sold by weight."""
    return (f"SELECT i.item_id FROM item i "
            f"LEFT JOIN item_class d ON d.level = 'dept' AND d.class_id = i.dept_id "
            f"WHERE i.name ~ '{_LOOSE_RE}' OR d.name ~ '{_LOOSE_RE}'")


def weighed_units():
    """SQL: the unit ids True5 weighs in (the kilo)."""
    names = ', '.join(f"'{u}'" for u in sorted(_WEIGHED_UNITS))
    return f"SELECT unit_id FROM unit WHERE lower(btrim(name)) IN ({names})"


BELOW_PRICE = below_price()

# What True5 holds against each supplier as of the newest backup, one row a supplier with its
# companies summed. A supplier's account is a liability: what was bought on account is credited to it,
# and what was paid or sent back is debited, so what is owed is the opening balance + credit - debit,
# and below zero it was paid ahead. The agent copies the three as True5 keeps them; this is the one
# place the sign is read, until a supplier's statement confirms it.
SUPPLIER_BALANCES = """
    SELECT supp_id, sum(coalesce(start_balance, 0)) AS start_balance, sum(coalesce(debit, 0)) AS debit,
           sum(coalesce(credit, 0)) AS credit,
           sum(coalesce(start_balance, 0) + coalesce(credit, 0) - coalesce(debit, 0)) AS owed,
           sum(purchases) AS purchases, sum(purchase_returns) AS purchase_returns, sum(credit_limit) AS credit_limit
    FROM supplier_balance GROUP BY supp_id"""

# Set on the transaction (cr.cache) when the advisor lost a page to the statement timeout: the page
# built then is not kept (core/cache.py, advice/engine.py).
UNFINISHED = 'retail_smart_sales_unfinished'
# The parts of pages worked out in this transaction (core/model.py `_part`), and the sync they read.
PARTS_KEPT, SYNC_READ = 'retail_smart_sales_parts', 'retail_smart_sales_sync'
# The mirror's reads the warm-up keeps for every language it works a page out in (core/db.py
# `_SalesCursor`, core/cache.py).
READS_KEPT = 'retail_smart_sales_reads'
