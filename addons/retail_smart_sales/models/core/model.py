"""The figures behind «المبيعات الذكية», read from retail_sales (the True5 mirror).

EVERY FIGURE COMES FROM ONE QUERY, AND OPENS THE ROWS IT WAS COMPUTED FROM
A card, a table cell or a bar is sent with the drill that lists what it counted: the chain's sales
open the branches, a branch opens its days, a day its invoices, an invoice its lines. The drill uses
the same filters as the figure, so the rows it lists add up to the number that was clicked -- the
check that a figure is right is that it can be taken apart.

ONE SHAPE FOR EVERY PAGE
A page is {'kpis': [...], 'sections': [...]} built by _page_<name>, and the client draws every page
with the same few section kinds (table, matrix, bars, notes). A new screen is a Python method and a
menu line, not a template. The pages live by menu group in features/<group>.py, each beside the
advisor's rules for it, and the drills by subject in drills/. core/ holds what they share: this
model's plumbing and lookups here, the constants and SQL fragments in sql.py, the section builders
in sections.py.

THE DATA'S "TODAY" IS THE BACKUP'S, NOT THE CLOCK'S
The mirror is a restored backup, hours old. "Today" is the last sales day in it, and a day whose
shifts are still open is partial: a month is compared up to the last complete day, so a half day is
never set against a whole one. A period that still runs into that day ("today") says so in
`partial`, for the pages to leave the comparison out.

GROWTH IS AGAINST THE DAYS THAT READ RIGHT BESIDE IT, AND SAME STORES
Each period is set against its own kind of days before it (`_compared_days`): 1-11 October against
1-11 September, as many days ending a calendar month before (owner, D3); a whole calendar month
against the whole month before it, September's 30 days against August's 31, and the last 7 days
against the 7 just before them; a single day against the same weekday a week
before. A range longer than a month would overlap its month-before window, so it is compared with as
many days just before it. The screen says which (`_compared`), and a drill compares the days its page
did. The chain figure includes branches that did not trade last month, so it also shows the
like-for-like figure: only the stores that already sold before the compared period began. Without
it, two new branches read as 25% growth for a chain that was flat.

A PAGE SAYS WHICH DAYS ITS FIGURES READ
The stock pages read the newest backup, reorder the last SPEED_DAYS complete days and the forecast
the month to the last complete day, whatever period is chosen (PAGE_SCOPE). Every page carries
`scope` and a `scope_note` naming its real window, so the screen and the paper never print a period
over figures that ignore it.

EVERY METHOD TRANSLATES THROUGH ITS ENVIRONMENT
A method that labels anything starts with `_ = self.env._`. The plain `_` finds the language by
looking for `self` in the calling frame, which a list comprehension or a generator does not have,
and outside a web request (the noon send runs from cron) nothing else supplies it: those labels
stayed English in Arabic.

ADMIN AND THE OWNERS, AND MARKETING ON THREE PAGES
Who opens which page and which drill is said once, in core/access.py (PART_GROUPS, DRILL_GROUPS):
the administrator and the owners (FULL) everything, the marketing group our products, the offers and
the movers, with every cost, margin and stock figure taken out on the server. get_options, get_page,
search_items and drill check it; check_invoice, the review board and the store refresh stay FULL's
(_check_smart_sales_access). Past those checks the branch names and the store links are read with
sudo: a branch department belongs to its branch company, and an administrator who narrowed the
company switcher to one branch must still see the chain.
"""
import contextlib
import copy
import json
from collections import OrderedDict
from datetime import date, datetime, timedelta, timezone
from zoneinfo import ZoneInfo

from dateutil.relativedelta import relativedelta

from odoo import api, models, tools
from odoo.exceptions import AccessError, UserError

from .db import configured_dsn, sales_cursor
from .families import build_families, family_key, item_to_family
from .sections import _comma, _drill, _num, _share
from .sql import (BAD_COST, BELOW_PRICE, COST, COST_VAT, COUNT_SETTLEMENT, COVER_DAYS, EX_TAX, FRESH, ITEM_VAT,
                  OFFER_BRANCHES, OFFER_CASHIERS, OFFER_DAYS, PARTS_KEPT, PURCHASE, REAL_COST, RETURN, SALE, SHIFT_OPEN, SPEED_DAYS,
                  STOCK_IN, STOCK_OUT, STUCK_SHIFT_DAYS, SYNC_READ, TRANSFER_IN, TRANSFER_OUT, TRANSFER_STORE,
                  READS_KEPT, SHARED_BEGIN, SHARED_END, UNFINISHED,
                  VALUE_SETTLEMENT, day_price, line_vat, own_item_rows, paid_at, vat_join, weighed_items,
                  weighed_units)

CAIRO = ZoneInfo('Africa/Cairo')

PERIODS = ('today', 'yesterday', 'week', 'month', 'last_month', 'custom')
# The periods whose dates alone do not say which days they are compared with (`_compared_days`): the
# week's 7 days are set against the 7 before them, a custom range of the same 7 days against the same
# days a month before. A drill opened on such a period's days carries it (`_carry_period`).
PERIOD_CARRIED = ('week',)
# The screen's pages, in the screen's order.
PAGES = ('owner', 'advisor', 'best', 'decisions', 'glossary', 'departments', 'hours', 'items', 'spread', 'basket', 'market', 'own',
         'receipts', 'suppliers', 'profit', 'stock', 'reorder', 'stagnant', 'negatives', 'returns', 'loyalty',
         'discounts', 'odd', 'loss', 'forecast', 'match')
# How many days the search reads (search_items), which runs on every key pressed: the sales that
# order the items found, and the invoices a number is looked for in.
SEARCH_DAYS = 31
SEARCH_INVOICE_DAYS = 92
# The parts of pages one transaction keeps (`_part`): one page of the warm-up, in each of the three
# languages it is read in, and the parts the next page shares with it.
PARTS_KEPT_MAX = 120
# Pages read from this database and never kept (core/cache.py): a decision taken must leave the
# decisions page at once.
LIVE = ('decisions',)
# A page is built from parts: a part is a `_page_<part>` with its own advisor rules, and a page that
# is not listed here is the one part of its name. A merged page shows its parts' figures as they
# were, nothing worked out again, so what was printed from a page before prints the same now.
# Each part: (part, the cards it brings, the sections it brings), None for all of them; what it
# leaves out is shown by an earlier part of the page already.
PARTS = {
    'owner': (('owner', None, None), ('summary', (), ('top', 'growth')),
              ('best', ('best_item', 'best_dept', 'best_branch', 'best_own'), ()),
              ('scorecard', ('flagged',), ()), ('review', None, None)),
    'departments': (('departments', None, None), ('quantities', (), ('units',))),
    'items': (('items', None, None), ('movers', None, None), ('changes', None, None)),
    'suppliers': (('suppliers', None, None), ('supplier_costs', None, None)),
    'stock': (('stock', None, None), ('dept_stock', None, None)),
    'discounts': (('discounts', None, None), ('offers', None, None)),
    'odd': (('odd', None, None), ('cost', None, None)),
}

# The administrator, and the owners and senior management: the General Manager's group holds Tarek
# Fouad and the owner, the senior management viewer the owner and Hesham Nabil. The Operations Manager
# is in neither, on purpose. core/access.py gates the pages by it.
FULL = ('base.group_system', 'ar_hr.group_ceo', 'ar_hr.group_executive_viewer')


def parts_of(page):
    return PARTS.get(page, ((page, None, None),))


def _whole_month(start, end):
    """Whether start..end is one calendar month from its 1st to its last day: 1-30 September."""
    return start.day == 1 and (start.year, start.month) == (end.year, end.month) and (end + timedelta(days=1)).day == 1


PART_NAMES = tuple(dict.fromkeys(part for page in PAGES for part, _c, _s in parts_of(page)))
# The page a part is shown on: a note or a card that opens a part opens that page.
HOST = {part: page for page in PAGES for part, _c, _s in parts_of(page)}
# A page's tabs: (tab, the sections under it), labelled by core/compose.py. A section in no tab is
# shown under every one, and a part's cards go under the tab all its sections are under.
TABS = {
    'best': (('items', ('best_items',)), ('depts', ('best_depts',)), ('branches', ('best_branches',)),
             ('own', ('best_own',))),
    'discounts': (('offers', ('offer_results', 'offers', 'offers_ended')), ('cashiers', ('cashiers',)),
                  ('points', ('points',))),
    # The competitor prices: the comparison, the links to our items, their offers apart from it, and
    # the tables.
    'market': (('compare', ('advice', 'rivals', 'risk', 'opportunity', 'market_items')), ('links', ('links',)),
               ('market_offers', ('market_offers',)),
               ('details', ('kvi', 'stores', 'prices', 'branches', 'collection', 'nights'))),
}
# The pages whose figures do not read the chosen period: the newest backup's stock ('snapshot'),
# the speed of the last SPEED_DAYS complete days against it ('recent'), or the month to the last
# complete day ('month'). Every other page reads the period.
PAGE_SCOPE = {'stock': 'snapshot', 'stagnant': 'snapshot', 'negatives': 'snapshot', 'reorder': 'recent',
              'forecast': 'month', 'glossary': 'none', 'match': 'sync', 'decisions': 'none'}
DRILLS = ('branches', 'branch_days', 'invoices', 'invoice', 'item', 'item_prices', 'dept_items',
          'depts', 'margin_items', 'unit_items', 'lines', 'docs', 'doc', 'stock_items', 'shifts',
          'item_points', 'category_items', 'margin_depts', 'offer_lines', 'supplier_balances', 'negative_trace',
          'item_moves', 'market_prices', 'branch', 'doc_lines', 'price_changes', 'supplier_raises', 'long_out')


class RetailSmartSales(models.AbstractModel):
    _name = 'retail.smart.sales'
    _description = "Smart Sales figures"

    # ------------------------------------------------------------------ plumbing

    def _check_smart_sales_access(self):
        """The gate of the administrator and the senior management (access.FULL): check_invoice, the review board and the store refresh
        (retail.sales.store). The pages and drills are gated by core/access.py. Not `_check_access`:
        that is Odoo's own (operation) check, which has_access calls on every model, the model
        selector of a property field included."""
        _ = self.env._
        if not any(self.env.user.has_group(group) for group in FULL):
            raise AccessError(_("Smart Sales is open to the administrator and the senior management only."))

    def _dsn(self):
        return configured_dsn()

    def _cursor(self):
        # The approved merges, read merged by every query (core/db.py).
        shown = self.env['retail.sales.merge']._merge_map()
        return sales_cursor(self._dsn(), self.env, merges=sorted((m, s) for m, s in shown.items() if m != s),
                            reads=self.env.cr.cache.get(READS_KEPT))

    def _excluded_items(self):
        """The True5 items left out of the items most asked for, the basket and the lines an invoice
        (settings/excluded_item.py), as a query reads them: an item merged into another is read as
        that other one (core/db.py), so a bag listed under either of its two numbers is left out.
        Both numbers are kept, for a mirror user the merge could not be laid over."""
        shown = self.env['retail.sales.merge']._merge_map()
        listed = self.env['retail.sales.excluded.item']._item_ids()
        return sorted({*listed, *(shown.get(item, item) for item in listed)})

    @api.model
    def _branch_departments(self):
        # Sudo: each branch department belongs to its branch company, and the switcher may show one.
        root = self.env.ref('ar_hr.branches_department', raise_if_not_found=False)
        head_office = self.env.ref('hr.dep_administration', raise_if_not_found=False)
        domain = [('parent_id', '=', root.id)] if root else [('branch_company_id', '!=', False)]
        branches = self.env['hr.department'].sudo().search(domain, order='name')
        return (head_office.sudo() | branches) if head_office else branches

    def _store_names(self, cur):
        """sto_id -> the name to show: the linked branch, else True5's name marked not linked."""
        _ = self.env._
        cur.execute("SELECT sto_id, name FROM store")
        mirror = {sto: (name or '').strip() for sto, name in cur.fetchall()}
        linked = {s.sto_id: s for s in self.env['retail.sales.store'].sudo().search([])}
        names = {}
        for sto, name in mirror.items():
            store = linked.get(sto)
            if store and store.department_id:
                names[sto] = store.department_id.name
            else:
                names[sto] = _("%(name)s (not linked)", name=name or sto)
        return names

    def _stores_for(self, branch_ids):
        """The True5 stores of the chosen branches; None means every store, linked or not.

        A chosen branch no store is linked to is refused rather than read: it would print as a
        branch that sold nothing, which is how production's reports came out empty before any
        store was linked."""
        _ = self.env._
        if not branch_ids:
            return None
        stores = self.env['retail.sales.store'].sudo().search([('department_id', 'in', branch_ids)])
        missing = self.env['hr.department'].sudo().browse(branch_ids) - stores.department_id
        if missing:
            raise UserError(_(
                "No True5 store is linked to %(branches)s, so it would read as selling nothing. Link it in "
                "Smart Sales > Settings > True5 Stores, with the button «Read the stores from True5».",
                branches=", ".join(missing.mapped('name'))))
        return stores.mapped('sto_id')

    @staticmethod
    def _where_store(stores, column='sto_id'):
        return f"AND {column} = ANY(%(stores)s)" if stores is not None else ''

    @staticmethod
    def _mirror_last(cur):
        """The last sales day in the mirror that is not after today in Cairo, or None.

        True5 files a sale under the day its shift started, and a till whose clock ran ahead or a
        shift start typed wrong files it under a day that has not happened. The
        agent only warns about such a shift (checks.py, a soft control) and mirrors it, and a bare
        max(business_day) made that day "today": every page read a month holding one stray shift,
        today's real open shifts were named as never closed, and the watch cron stamped the future
        day as told, so the real days' alerts never came. Every reader of the mirror's last day
        comes through here."""
        cur.execute("SELECT max(business_day) FROM sales_day_store WHERE business_day <= %s",
                    (datetime.now(CAIRO).date(),))
        return cur.fetchone()[0]

    @staticmethod
    def _last_days(cur):
        """(the last sales day in the mirror, the last one with every shift closed), or (None, None)
        on an empty mirror. A day with a shift still open, in any branch, is partial: the
        whole-period comparisons and the noon report stop the day before the first of them. A shift
        open for more than STUCK_SHIFT_DAYS was never closed in True5: it holds back no day, and
        `_stuck_shifts` names it instead (owner rule, docs 27: an open shift's figures are real but
        not checked, and the screen says so). A day after today is never the last (_mirror_last)."""
        last = RetailSmartSales._mirror_last(cur)
        if not last:
            return None, None
        cur.execute("SELECT min(business_day) FROM shift WHERE status = %s AND business_day > %s AND business_day <= %s",
                    (SHIFT_OPEN, last - timedelta(days=STUCK_SHIFT_DAYS), last))
        first_open = cur.fetchone()[0]
        return last, first_open - timedelta(days=1) if first_open else last

    def _held_note(self, cur, checks):
        """The branch days the agent held back on the run shown, each until its invoice is corrected in
        True5 (pos_sync_agent/agent.py), or None: their sales are not in the figures, so a short total says
        why instead of passing for the real one."""
        held = sorted({(d['day'], d['sto_id'], d['doc_no']) for c in checks or ()
                       for d in c.get('documents') or () if d.get('day')})
        if not held:
            return None
        names = self._store_names(cur)
        return self.env._(
            "Left out until their invoice is corrected in True5: %(list)s",
            list=_comma(self.env).join(self.env._(
                "%(branch)s on %(day)s, invoice %(invoice)s", branch=names.get(sto, str(sto)),
                day=date.fromisoformat(day).strftime('%d/%m'), invoice=doc_no) for day, sto, doc_no in held))

    def _stuck_shifts(self, cur):
        """[(branch name, the day it started)] of the shifts open for more than STUCK_SHIFT_DAYS before
        the mirror's last day, the oldest first: every sale rung up on one is filed under the day it
        started, whatever day it was sold on."""
        last = self._mirror_last(cur)
        if not last:
            return []
        cur.execute("""
            SELECT (SELECT min(i.sto_id) FROM invoice i WHERE i.ps_id = s.ps_id), s.business_day
            FROM shift s WHERE s.status = %s AND s.business_day <= %s ORDER BY s.business_day, s.ps_id""",
                    (SHIFT_OPEN, last - timedelta(days=STUCK_SHIFT_DAYS)))
        found = cur.fetchall()
        names = self._store_names(cur)
        return [(names.get(sto, str(sto)) if sto is not None else self.env._("no sale"), day) for sto, day in found]

    @api.model
    def _complete_through(self):
        """The last whole sales day, or None when there is no mirror to read."""
        if not self._dsn():
            return None
        with self._cursor() as cur:
            return self._last_days(cur)[1]

    def _period(self, cur, filters):
        """The days a page reads and the days they are compared with. Every page, the printed reports
        and the noon send take their dates from here, and the drills from the page.

        'start'..'end' is the period and 'days' its length. 'last' is the last sales day in the
        mirror, 'complete' the last one with every shift closed, and 'partial' is true when the
        period runs past 'complete' into a day still being sold ('today' on a backup taken during
        trading): the pages leave the comparison out then, as a half day set against a whole one
        reads as a loss. A custom range is put in order and cut at 'last', so a day the mirror does
        not hold yet is not counted as a day without sales.

        'prev_start'..'prev_end' are the days the period is compared with (`_compared_days`): the
        same days a month before, the whole month before a whole month, the 7 days before the week
        and the same weekday a week before a single day. Its first day is also the one the pages'
        «same branches» start from (`_comparable`), so a branch that opened inside the compared days
        is never read as growth, whichever days they are.
        """
        _ = self.env._
        last, complete = self._last_days(cur)
        if not last:
            raise UserError(_("The sales mirror is empty: the agent has not synced yet."))
        period = filters.get('period') if filters.get('period') in PERIODS else 'month'
        if period == 'today':
            start = end = last
        elif period == 'yesterday':
            start = end = last - timedelta(days=1)
        elif period == 'week':
            start, end = complete - timedelta(days=6), complete
        elif period == 'last_month':
            end = last.replace(day=1) - timedelta(days=1)
            start = end.replace(day=1)
        elif period == 'custom' and filters.get('date_from') and filters.get('date_to'):
            try:
                start, end = sorted((date.fromisoformat(filters['date_from']),
                                     date.fromisoformat(filters['date_to'])))
            except (TypeError, ValueError):
                raise UserError(_("Choose a valid first and last day for the period.")) from None
            end = min(end, last)
            start = min(start, end)
        else:
            # The month of the last sales day, up to its last complete day. On the 1st, before a day
            # of it is whole, its days so far, still being sold: the last complete day's month was
            # last month, under the button that says this one.
            start = last.replace(day=1)
            end = complete if complete >= start else last
        prev_start, prev_end = self._compared_days(start, end, period)
        return {
            'period': period, 'start': start, 'end': end, 'last': last, 'complete': complete,
            'prev_start': prev_start, 'prev_end': prev_end,
            'days': (end - start).days + 1, 'partial': end > complete,
        }

    @staticmethod
    def _compared_days(start, end, period=None):
        """(prev_start, prev_end): the days start..end are compared with. `_period` takes them from
        here for every page, the printed reports and the noon send, and `_drill_period` for the drills,
        so a card and the list behind it set the same days against each other.

        A single day: the same weekday a week before: a Sunday against the Friday
        a month back read the weekend as growth. The week, the last 7 whole days: the 7 days just
        before it. A whole
        calendar month, whichever button chose it -- last month, the month to date on its last day, a
        custom range or the printed «previous month», so one month never reads two ways: the whole
        month before it, 1-30 September against 1-31 August, however long each is; as many days a month back set it against 1-30 August, the 31st left out. Anything
        else, the month to date and a custom range: as many days, ending a calendar month before
        (owner, D3), 1-11 October against 1-11 September; a range longer than a month would overlap
        that window, so it is compared with as many days just before it."""
        days = (end - start).days + 1
        if days == 1:
            return end - timedelta(days=7), end - timedelta(days=7)
        if period == 'week':
            return start - timedelta(days=days), start - timedelta(days=1)
        if _whole_month(start, end):
            prev_end = start - timedelta(days=1)
            return prev_end.replace(day=1), prev_end
        prev_end = end - relativedelta(months=1)
        if prev_end >= start:
            prev_end = start - timedelta(days=1)
        return prev_end - timedelta(days=days - 1), prev_end

    def _drill_period(self, cur, params, start, end):
        """A drill's start..end as `_period` gives a page: the days its page compared them with
        (`_compared_days`; the week by the 'period' its page's drills carry, `_carry_period`), 'last',
        'complete' and 'partial'. A drill that shows a growth leaves it out on a day still being sold
        and counts only the branches already selling when the compared days began, as the pages do:
        the item and the branch drills set their days against the same days a month before whatever
        the page did, a half day against a whole one, and a branch opened since as growth
. A link from before the period was carried has no 'period', and reads its days
        as a custom range of them does."""
        last, complete = self._last_days(cur)
        period = params.get('period') if params.get('period') in PERIODS else None
        prev_start, prev_end = self._compared_days(start, end, period)
        return {'period': period, 'start': start, 'end': end, 'last': last, 'complete': complete,
                'prev_start': prev_start, 'prev_end': prev_end, 'days': (end - start).days + 1,
                'partial': bool(complete) and end > complete}

    @staticmethod
    def _carry_period(data, period, start, end):
        """Give every drill in `data` opened on the days start..end the `period` they were chosen as,
        when their dates alone do not say what they are compared with (PERIOD_CARRIED), for the drill
        to compare what its page did (`_drill_period`). Every drill, not only those that compare: a
        list opened from a list of the same days carries it on (`drill`)."""
        if period not in PERIOD_CARRIED or not start or not end:
            return
        days = (str(start), str(end))

        def walk(node):
            if isinstance(node, dict) and set(node) == {'kind', 'params'} and isinstance(node['params'], dict):
                if (node['params'].get('start'), node['params'].get('end')) == days:
                    node['params'].setdefault('period', period)
            elif isinstance(node, dict):
                for value in node.values():
                    walk(value)
            elif isinstance(node, (list, tuple)):
                for value in node:
                    walk(value)

        walk(data)

    def _compared(self, p):
        """What the days `p` is compared with are called, from their dates (`_compared_days`): a day
        against the same weekday a week before, a whole month against the whole month before, the week
        against the 7 days just before, a period against the same days a month before, and a longer one
        against the days just before it.
        {'title': a column's heading, 'noun': inside a sentence, 'vs': a figure's «against ...»}."""
        _ = self.env._

        def day(value):
            return value if isinstance(value, date) or value is None else date.fromisoformat(str(value)[:10])

        start, end = day(p.get('start')), day(p.get('end'))
        prev_start, prev_end = day(p.get('prev_start')), day(p.get('prev_end'))
        if p.get('days') == 1 or (end and start == end):
            return {'title': _("The same day last week"), 'noun': _("the same day last week"),
                    'vs': _("vs the same day last week")}
        if start and end and prev_end and prev_end == start - timedelta(days=1):
            if _whole_month(start, end) and (not prev_start or _whole_month(prev_start, prev_end)):
                return {'title': _("The whole month before"), 'noun': _("the whole month before"),
                        'vs': _("vs the whole month before")}
            if (end - start).days + 1 == 7:
                return {'title': _("The 7 days just before"), 'noun': _("the 7 days just before"),
                        'vs': _("vs the 7 days just before")}
        if end and prev_end and prev_end == end - relativedelta(months=1):
            return {'title': _("The same days last month"), 'noun': _("the same days last month"),
                    'vs': _("vs the same days last month")}
        return {'title': _("The days just before"), 'noun': _("the days just before"),
                'vs': _("vs the days just before")}

    def _page_scope(self, cur, page, p):
        """{'scope', 'scope_note', 'partial'} of a page: which days its figures really read
        (PAGE_SCOPE), that window as a sentence, and whether the period runs into a day still being
        sold. get_page adds them to every page before the advisor reads it; the screen and the
        printed report show the note in place of the period on a page that does not read it."""
        _ = self.env._
        scope = PAGE_SCOPE.get(page, 'period')
        if scope == 'snapshot':
            note = _("Stock as True5 had it on %(day)s", day=self._stock_day(cur) or p['last'])
        elif scope == 'recent':
            note = _("Sales speed over the %(days)s days from %(start)s to %(end)s, against the stock of "
                     "%(stock)s", days=SPEED_DAYS, start=p['complete'] - timedelta(days=SPEED_DAYS - 1),
                     end=p['complete'], stock=self._stock_day(cur) or p['last'])
        elif scope == 'sync':
            note = _("The newest backup, and the newest day it wrote: %(day)s", day=p['last'])
        elif scope == 'none':
            note = _("Definitions: the same whatever period or branch is chosen")
        elif scope == 'month':
            note = _("The month from %(start)s to %(end)s, the last whole day", start=p['complete'].replace(day=1),
                     end=p['complete'])
        elif p['partial']:
            note = _("From %(start)s to %(end)s; %(day)s is not over: shifts are still open",
                     start=p['start'], end=p['end'], day=p['last'])
        else:
            note = _("From %(start)s to %(end)s, compared with %(compared)s: %(prev_start)s to %(prev_end)s",
                     start=p['start'], end=p['end'], compared=self._compared(p)['noun'],
                     prev_start=p['prev_start'], prev_end=p['prev_end'])
        compared = self._compared(p)
        return {'scope': scope, 'scope_note': note, 'partial': p['partial'], 'vs_compared': compared['vs'],
                'compared': compared['noun']}

    def _freshness(self, cur, upto=None):
        """How fresh the figures are. With `upto`, for a page of that sync shown while the new
        sync's pages are worked out (get_page): read when that sync was, and no last sale -- the
        mirror's newest sale is the new sync's, which that page's figures do not have yet."""
        if upto:
            cur.execute(FRESH + "SELECT finished_at, status, source, checks FROM sync_run WHERE status = 'ok' "
                        "AND run_id <= %s ORDER BY run_id DESC LIMIT 1", (upto,))  # nosec B608 # SQL constants only; values are %(name)s params
        else:
            cur.execute(FRESH + "SELECT finished_at, status, source, checks FROM sync_run WHERE status = 'ok' "
                        "ORDER BY run_id DESC LIMIT 1")  # nosec B608 # SQL constants only; values are %(name)s params
        row = cur.fetchone()
        if upto:
            last_sale = None
        else:
            cur.execute("SELECT max(sold_at) FROM invoice")
            last_sale = cur.fetchone()[0]
        stuck = self._stuck_shifts(cur)
        cur.execute("SELECT count(*) FROM shift WHERE status = %s", (SHIFT_OPEN,))
        open_shifts = cur.fetchone()[0] - len(stuck)
        cur.execute("SELECT max(snap_day) FROM stock_day_store")
        stock_day = cur.fetchone()[0]
        synced = row[0].astimezone(CAIRO).replace(tzinfo=None) if row and row[0] else None
        return {
            'synced_at': self._egyptian_time(synced),
            # How long ago True5 was last read, said on the band: minutes rather than a time, as the
            # screen counts them on from here without asking again.
            'synced_minutes': int((datetime.now(timezone.utc) - row[0]).total_seconds() // 60)
            if row and row[0] else None,
            # sold_at is the till's own clock, already Cairo's.
            'last_sale': self._egyptian_time(last_sale),
            'open_shifts': open_shifts,
            # Shown on its own chip: never ' · ', which splits the freshness line into chips.
            'stuck_note': self.env._(
                "%(count)s shifts never closed in True5, their sales filed under the day each started: %(list)s",
                count=len(stuck), list=_comma(self.env).join(f"{name} {day:%d/%m}" for name, day in stuck[:6])
                + ('…' if len(stuck) > 6 else '')) if stuck else None,
            'held_note': self._held_note(cur, row[3] if row else None),
            'stock_day': stock_day.strftime('%d/%m/%Y') if stock_day else None,
            # Whether today's and yesterday's figures are whole, for Zaki and the period buttons.
            # A page of the sync before is not what the mirror holds now: nothing is said of it.
            'trust': None if upto else self._trust(cur),
        }

    @api.model
    def _egyptian_time(self, moment):
        """A moment as it is read in Egypt: day first
        and a 12-hour clock with ص/م, rather than 21:30."""
        if not moment:
            return None
        hour = moment.hour % 12 or 12
        mark = "ص" if moment.hour < 12 else "م"
        return "%s %d:%02d %s" % (moment.strftime('%d/%m/%Y'), hour, moment.minute, mark)

    @api.model
    def _egyptian_hour(self, hour, short=False):
        """An hour of the day on the same 12-hour clock: 21 reads «9 م», 0 «12 ص». `short` drops the space, for the
        charts' 24 narrow columns."""
        if hour is None:
            return None
        hour = int(hour)
        mark = "ص" if hour % 24 < 12 else "م"
        return "%d%s%s" % (hour % 12 or 12, '' if short else ' ', mark)

    # ------------------------------------------------------------------ entry points

    @api.model
    def get_options(self):
        self._check_reader()
        Store = self.env['retail.sales.store'].sudo()
        branches = Store.search([('department_id', '!=', False)]).mapped('department_id').sorted('name')
        # The company switcher picks the branches the page opens on: narrowed to branch companies,
        # their branches; with the head office or no branch company in it, the whole chain. It is
        # where the page starts, never a limit: «All branches» is one click.
        chosen = branches.filtered(lambda b: b.branch_company_id in self.env.companies)
        companies_of_branches = branches.mapped('branch_company_id')
        whole = any(c not in companies_of_branches for c in self.env.companies)
        return {
            'branches': [{'id': b.id, 'name': b.name} for b in branches],
            'default_branch_ids': [] if whole else chosen.ids,
            'unlinked': Store.search_count([('department_id', '=', False), ('kind', '=', 'branch')]),
            'configured': bool(self._dsn()),
            'printing': self._printing_options(),
            'pages': self._allowed_pages(),
            'reader_name': self.env['res.users']._retail_zaki_name(),
        }

    @api.model
    def _printing_options(self):
        """The Reports app prints these figures when it is installed; this module never needs it."""
        return None

    @api.model
    def get_page(self, page, filters=None, part=None):
        """The page `page`; with `part`, that part of it alone, as it was a page of its own before
        the merge: the printed reports read a part, so the paper keeps its cards and notes."""
        _ = self.env._
        if page not in PAGES:
            raise UserError(_("Unknown page %s.", page))
        self._check_page_access(page)
        if part and (part not in [name for name, _c, _s in parts_of(page)] or not self._may_open_part(part)):
            raise UserError(_("Unknown page %s.", part))
        filters = filters or {}
        stores = self._stores_for(filters.get('branch_ids'))
        with self._cursor() as cur:
            p = self._period(cur, filters)
            # The printed report asks for every row of a page's long list (the negatives page's).
            if filters.get('every'):
                p = dict(p, every=True)
            # The competitor page's department and competitor (features/market.py), part of the
            # page's key like the period.
            if page == 'market':
                p = dict(p, **self._market_choice(filters))
            names = self._store_names(cur)
            sync = self._finished_sync(cur)
            self.env.cr.cache[SYNC_READ] = sync and sync[0]
            shown_sync = None
            if sync and page not in LIVE:
                Kept = self.env['retail.smart.sales.page.cache'].sudo()
                parts_of_key = self._page_key(sync, page, part, filters, p, names, cur)
                key = Kept._key_of(parts_of_key)
                base_key = Kept._key_of(self._base_of_key(parts_of_key))
                data = Kept._read_kept(key)
                if data is not None:
                    Kept._note_asked(key)
                elif self._shows_previous(part, filters, cur):
                    previous = Kept._read_previous(base_key, sync[0])
                    if previous:
                        data, shown_sync = previous
                        Kept._note_asked(base_key, shown_sync)
                if data is None:
                    self.env.cr.cache.pop(UNFINISHED, None)
                    with self._parts_kept():
                        data = self._built_page(page, part, cur, p, stores, names)
                    # A page whose advisor lost a page to the timeout is not kept: the next one reads
                    # it again (advice/engine.py).
                    if not self.env.cr.cache.pop(UNFINISHED, None):
                        data = Kept._keep(key, sync[0], data, base_key, self._asked_again(page, part, filters))
            else:
                data = None
                if page not in LIVE:
                    # The agent is writing the mirror: the page kept for the newest sync before it,
                    # whose figures are whole. Worked out here it read half a sync, was never kept,
                    # and took as long as the mirror is big -- the owner's page 103 s, opened during
                    # the 14:02 sync, ten minutes every four hours.
                    Kept = self.env['retail.smart.sales.page.cache'].sudo()
                    previous = Kept._read_previous(Kept._key_of(self._base_of_key(
                        self._page_key((), page, part, filters, p, names, cur))))
                    if previous:
                        data, shown_sync = previous
                if data is None:
                    with self._parts_kept():
                        data = self._built_page(page, part, cur, p, stores, names)
            # Read after the kept page and stripped for its reader: the open shifts are a cash drill.
            data['freshness'] = self._for_viewer(self._freshness(
                cur, upto=shown_sync if shown_sync and (not sync or shown_sync < sync[0]) else None))
        return data

    def _base_of_key(self, parts):
        """`_page_key` without the True5 sync, which comes every four hours: the same page under
        the previous sync has the same base, and is what a reader is shown while the warm-up works
        out the new one (`_shows_previous`). Everything else stays in it -- the competitor prices
        (a price file uploaded by hand is looked for at once), a merge, a family, a link, a fee, a
        target, an excluded item: whoever changed one sees its effect, not the page before it.

        The days the period resolves to are the sync's too (`_base_period`): they moved with the first
        sync after a day closed, the base with them, and nobody found the previous page. Measured on
        a mirror of production's size: the owner's month page 0.5 s after a sync of the
        same day, 61 s after one that closed a day."""
        return [None, *(self._base_period(part) if isinstance(part, dict) else part for part in parts[1:])]

    @staticmethod
    def _base_period(p):
        """The period of a page as its button names it, without the days that move with each sync. The
        first day stays: «this month» on the 1st is never last month's page, nor «today» yesterday's.
        The last 7 days move every day, and the page itself says which days it shows."""
        moving = {'end', 'last', 'complete', 'prev_start', 'prev_end', 'days', 'partial'}
        if p['period'] == 'week':
            moving.add('start')
        return {k: v for k, v in p.items() if k not in moving}

    def _shows_previous(self, part, filters, cur):
        """Whether a page not kept for this sync yet is answered with the previous sync's: only
        while the warm-up has not finished this sync, and never for the warm-up itself. Only a page of
        an earlier sync is ever found (`_read_previous`): after a decision, the page is worked out.
        A printed part and a whole list (`every`) are always this sync's.

        After each sync the warm-up takes 12 to 16 minutes, and the first page it kept dropped every
        page of the sync before: anybody opening the screen in that window waited for theirs to be
        worked out, six windows a day, three of them in working hours. Shown the previous sync's page,
        they wait for nothing, and the band says how old it is (`_freshness` upto). A branch's page and
        chosen days too: the warm-up works out the ones people opened (cache.py `_asked_steps`)."""
        from .cache import WARMED_SYNC, WARMING
        if self.env.context.get(WARMING) or part or filters.get('every'):
            return False
        stamp = self._warm_stamp(cur)
        return bool(stamp) and self.env['ir.config_parameter'].sudo().get_param(WARMED_SYNC) != stamp

    def _asked_again(self, page, part, filters):
        """What the warm-up needs to work this page out after the next sync, for a page a person
        opened that is none of its own (cache.py `_cron_warm`): a branch's, or chosen days'. None for
        its own pages, a printed part, a whole list, and the competitor page narrowed by hand."""
        from .cache import WARM_PERIODS
        period = filters.get('period') or 'month'
        branch_ids = sorted(filters.get('branch_ids') or [])
        if part or filters.get('every') or (not branch_ids and period in WARM_PERIODS) \
                or any(filters.get(k) for k in ('market_dept', 'market_rival', 'market_search')):
            return None
        asked = {'period': period, 'branch_ids': branch_ids}
        if period == 'custom':
            asked.update(date_from=filters.get('date_from'), date_to=filters.get('date_to'))
        return {'page': page, 'filters': asked, 'uid': self.env.uid, 'lang': self.env.lang}

    def _page_key(self, sync, page, part, filters, p, names, cur):
        """Everything a page's figures and labels depend on (core/cache.py): the same key is the
        same page, for whoever asks and whichever worker answers. Beside the True5 sync and the
        page's own filters, what was decided (`_decisions`)."""
        custom = filters.get('period') == 'custom'
        # The sync first: `_base_of_key` is this list without it.
        return [
            list(sync), *self._decisions(cur),
            page, part or '', filters.get('period') or 'month',
            filters.get('date_from') if custom else None, filters.get('date_to') if custom else None,
            sorted(filters.get('branch_ids') or []), p, self.env.lang,
            [part_name for part_name in PART_NAMES if self._may_open_part(part_name)], self._sees_cost(),
            sorted(names.items()),
        ]

    def _decisions(self, cur):
        """What every page depends on beside the sync: the competitor prices, which their own
        collector writes on its own runs, the merges, name families and price links an
        administrator approved, the payment fees, targets and excluded items typed in, the stores'
        kinds and the brands. One of them changed, every page is another page, and the warm-up
        works them out again (core/cache.py `_cron_warm`)."""
        return [
            self._newest_market_run(cur),
            self.env['retail.sales.market.price']._fingerprint(),
            self.env['retail.sales.family']._fingerprint(),
            sorted(self.env['retail.sales.merge']._merge_map().items()),
            sorted((list(link) for link in self.env['retail.sales.market.link']._approved_links()), key=str),
            sorted(self.env['retail.sales.store'].sudo().search([]).mapped(lambda s: (s.sto_id, s.kind))),
            [(b['id'], b['name'], list(b['keywords'])) for b in self.env['retail.sales.brand'].active_brands()],
            self.env['retail.sales.payment.fee']._fingerprint(), self.env['retail.sales.target']._fingerprint(),
            self.env['retail.sales.excluded.item']._fingerprint(),
        ]

    def _finished_sync(self, cur):
        """The newest sync run, or None while the agent is still writing the mirror: a page kept
        then would freeze a half-written day."""
        cur.execute(FRESH + "SELECT run_id, status, finished_at FROM sync_run ORDER BY run_id DESC LIMIT 1")  # nosec B608 # SQL constants only; values are %(name)s params
        sync = cur.fetchone()
        return tuple(sync) if sync and sync[1] != 'running' else None

    def _newest_market_run(self, cur):
        """The newest run of the competitor prices' collector (market_agent) that has finished, or
        None before its first. A run that failed counts: it fails when one source of several did, and
        the others' prices are in. One still running does not: its prices are coming in."""
        if not self._mirror_has(cur, 'market_run'):
            return None
        cur.execute(FRESH + "SELECT max(run_id) FROM market_run WHERE status <> 'running'")  # nosec B608 # SQL constants only; values are %(name)s params
        return cur.fetchone()[0]

    @contextlib.contextmanager
    def _parts_kept(self):
        """Keep the parts of pages worked out inside this block (`_part`): one page, whose owner's
        part reads every other part for Zaki's notes, or one pass of the warm-up, which opens them all
        as pages of their own. Outside such a
        block every part is worked out afresh: a decision taken in the same transaction -- a family
        approved, a link, a merge -- changes it. The outermost block clears them."""
        cache = self.env.cr.cache
        if PARTS_KEPT in cache:
            yield
            return
        cache[PARTS_KEPT] = OrderedDict()
        try:
            yield
        finally:
            cache.pop(PARTS_KEPT, None)

    def _part(self, name, cur, p, stores, names, **extra):
        """The part `name` of a page (`_page_<name>`), worked out once inside `_parts_kept` for the
        same figures and reader. Kept as a copy and handed out as a copy: a page adds its scope to
        what it is given. A part that reads the owner's figures (`extra`) is worked out each time.

        Kept by what a part reads of its reader, not by who the reader is: whether they see cost
        (features/own.py), nothing else -- which parts a reader may open is `_compose`'s choice, made
        before a part is asked for, and what they may not see is taken out afterwards
        (`_for_viewer`). Kept by user, the warm-up worked every part out again for each kind of
        reader it keeps pages for (cache.py `_retail_warm_readers`). A part that comes to read
        more of its reader adds it here."""
        build = getattr(self, '_page_' + name)
        kept = self.env.cr.cache.get(PARTS_KEPT)
        if extra or kept is None:
            return build(cur, p, stores, names, **extra)
        key = json.dumps([name, self.env.cr.cache.get(SYNC_READ), p, stores, sorted(names.items()),
                          self.env.lang, self._sees_cost()], default=str)
        if key in kept:
            kept.move_to_end(key)
            return copy.deepcopy(kept[key])
        data = build(cur, p, stores, names)
        kept[key] = copy.deepcopy(data)
        while len(kept) > PARTS_KEPT_MAX:
            kept.popitem(last=False)
        return data

    def _built_page(self, page, part, cur, p, stores, names):
        data = self._compose(page, cur, p, stores, names, part=part)
        data['headline'] = self._headline(data)
        data['period'] = {k: (v.isoformat() if isinstance(v, date) else v) for k, v in p.items()}
        self._carry_period(data, p['period'], p['start'], p['end'])
        return data

    @api.model
    def drill(self, kind, params, offset=0):
        _ = self.env._
        if kind not in DRILLS:
            raise UserError(_("Unknown drill %s.", kind))
        self._check_drill_access(kind, params)
        offset = max(self._number_param({'offset': offset}, 'offset', int) or 0, 0)
        params = params or {}
        # A list past the statement timeout is said in words by the cursor (core/db.py).
        with self._cursor() as cur:
            names = self._store_names(cur)
            data = getattr(self, '_drill_' + kind)(cur, params, names, offset)
            # A list opened from a list of the week's days compares as the week does.
            self._carry_period(data, params.get('period'), params.get('start'), params.get('end'))
            return self._for_viewer(data)

    @api.model
    def search_items(self, term, filters=None):
        """Find items by name, code (barcode) or invoice number. Returns grouped results the
        frontend can render: {title, groups: [{kind, label, rows: [{name, code, extra, drill}]}]}.

        An item opens over the page's period, its last SEARCH_DAYS days at most, and branches
        (`filters`, as get_page takes them): the item drill reads its sales between two days, and a
        result sent without them raised KeyError 'start' on the click."""
        _ = self.env._
        # Whoever opens a page may search (marketing too: the item and the invoice are its drills),
        # and gets the results as its pages, without what it may not see.
        self._check_reader()
        term = (term or '').strip()
        if not term:
            return {'title': '', 'groups': []}
        filters = filters or {}
        stores = self._stores_for(filters.get('branch_ids'))
        with self._cursor() as cur:
            p = self._period(cur, filters)
            # It runs on every key pressed: the sales that order the names and fill the cards are read
            # over the period's last SEARCH_DAYS days at most, never a whole custom year, and an item
            # found opens over the same days, so its card and its drill say the same.
            window = {'start': max(p['start'], p['end'] - timedelta(days=SEARCH_DAYS - 1)), 'end': p['end']}
            scope = {**window, 'stores': stores}
            groups = []
            # By item code (barcode): prefix match.
            if self._mirror_has(cur, 'item_code'):
                cur.execute("""
                    SELECT DISTINCT i.item_id, i.name, ic.code FROM item_code ic
                    JOIN item i ON i.item_id = ic.item_id
                    WHERE ic.code LIKE %s ORDER BY ic.code LIMIT 10""", (term + '%',))
                rows = [{'item_id': item_id, 'name': (name or '').strip(), 'code': code,
                         'drill': _drill('item', item_id=item_id, **scope)}
                        for item_id, name, code in cur.fetchall()]
                if rows:
                    groups.append({'kind': 'code', 'label': _("By item code"), 'rows': rows})
            # By item name: every word of the term, in any order, the best sellers of the period
            # first.
            seen = {r['item_id'] for g in groups for r in g['rows']}
            words = term.split()
            # Only the items of that name are added up, not every item sold in the days.
            cur.execute(f"""
                WITH found AS (SELECT item_id, name FROM item
                               WHERE {' AND '.join(['name ILIKE %%(w%d)s' % n for n in range(len(words))])})
                SELECT f.item_id, f.name FROM found f
                LEFT JOIN (SELECT item_id, sum(sales_value - return_value) AS net FROM sales_day_item
                           WHERE business_day BETWEEN %(start)s AND %(end)s
                                 AND item_id IN (SELECT item_id FROM found) {self._where_store(stores)}
                           GROUP BY 1) s ON s.item_id = f.item_id
                ORDER BY s.net DESC NULLS LAST, f.item_id LIMIT 12""",  # nosec B608 # SQL constants only; values are %(name)s params
                        {**window, 'stores': stores, **{f'w{n}': f'%{word}%' for n, word in enumerate(words)}})
            rows = [{'item_id': item_id, 'name': (name or '').strip(),
                     'drill': _drill('item', item_id=item_id, **scope)}
                    for item_id, name in cur.fetchall() if item_id not in seen]
            if rows:
                groups.append({'kind': 'name', 'label': _("By item name"), 'rows': rows})
            for group in groups:
                group['rows'] = self._merged_rows(group['rows'])
            self._search_cards(cur, [r for g in groups for r in g['rows']], window['start'], window['end'], stores)
            # By invoice number, for a term of digits alone (Arabic ones too, from an Arabic keyboard):
            # a name was looked for through the whole invoice table on every key pressed. The prefix
            # is read on invoice_doc_no (pos_sync_agent/schema.sql), over the mirror's last
            # SEARCH_INVOICE_DAYS days whatever the page's period: a receipt is looked up by its
            # number, not its day.
            if term.isdecimal():
                number = ''.join(str(int(digit)) for digit in term)
                cur.execute("""
                    SELECT DISTINCT ON (doc_no) month, sth_id, doc_no, business_day
                    FROM invoice WHERE doc_no LIKE %s AND business_day > %s
                    ORDER BY doc_no, business_day DESC LIMIT 10""",
                            (number + '%', p['last'] - timedelta(days=SEARCH_INVOICE_DAYS)))
                rows = [{'name': doc_no, 'extra': day.isoformat(),
                         'drill': _drill('invoice', month=month, sth_id=sth_id)}
                        for month, sth_id, doc_no, day in cur.fetchall()]
                if rows:
                    groups.append({'kind': 'invoice', 'label': _("Invoices"), 'rows': rows})
            total = sum(len(g['rows']) for g in groups)
            # An item found on the week opens on the week's days, compared as the week is.
            self._carry_period(groups, p['period'], p['start'], p['end'])
            return self._for_viewer({'title': _("%(count)s results", count=total), 'groups': groups})

    def _merge_group(self, item):
        """[the item a merge shows them as, then the others] for an item in an approved merge
        (review/merges.py), else [item]: the items True5 holds twice under one name, counted as one
        here and never in True5."""
        shown = self.env['retail.sales.merge']._merge_map()
        main = shown.get(item, item)
        return [main] + sorted(i for i, m in shown.items() if m == main and i != main)

    def _merged_rows(self, rows):
        """`rows` ({'item_id', ...}) with the items of an approved merge kept once, as the item the
        merge shows them as: the search finds each of them and shows the product once."""
        shown = self.env['retail.sales.merge']._merge_map()
        out, seen = [], set()
        for row in rows:
            main = shown.get(row['item_id'], row['item_id'])
            if main in seen:
                continue
            seen.add(main)
            out.append(row if main == row['item_id'] else {**row, 'item_id': main})
        return out

    def _search_cards(self, cur, rows, start, end, stores):
        """What an item found by the search shows on its card before it is opened:
        its department, today's price of the unit it sells most in, the period's sales, and whether
        the branches charge two prices for that unit today -- the same item at two prices is the
        first thing an owner asks about."""
        ids = [r['item_id'] for r in rows]
        if not ids:
            return
        # A merged item's sales are its items' together (review/merges.py).
        shown = self.env['retail.sales.merge']._merge_map()
        every = ids + [i for i, m in shown.items() if m in ids and i not in ids]
        cur.execute(f"""
            SELECT item_id, unit_id, sum(sold_qty - returned_qty), sum(sales_value - return_value)
            FROM sales_day_item
            WHERE item_id = ANY(%(ids)s) AND business_day BETWEEN %(start)s AND %(end)s {self._where_store(stores)}
            GROUP BY 1, 2 ORDER BY 1, 3 DESC""", {'ids': every, 'start': start, 'end': end, 'stores': stores})  # nosec B608 # SQL constants only; values are %(name)s params
        sold, main = {}, {}
        for item, unit, qty, net in cur.fetchall():
            item = shown.get(item, item)
            sold[item] = sold.get(item, 0) + float(net or 0)
            main.setdefault(item, unit)
        prices = self._prices_today(cur, ids)
        info = self._items_info(cur, ids)
        units = self._units(cur)
        for row in rows:
            item = row['item_id']
            unit = main.get(item)
            if unit is None:
                unit = min((key[1] for key in prices if key[0] == item and len(key) == 2), default=None)
            today = {round(float(price), 2) for key, (price, _at) in prices.items()
                     if key[0] == item and key[1] == unit and price is not None}
            chain = prices.get((item, unit))
            row.update({
                'merged': sum(1 for m in shown.values() if m == item) or None,
                'dept': info.get(item, {}).get('dept') or '',
                'unit': units.get(unit, '') if unit is not None else '',
                'price': _num(chain[0]) if chain and chain[0] is not None else (min(today) if today else None),
                'price_low': min(today) if len(today) > 1 else None,
                'price_high': max(today) if len(today) > 1 else None,
                'sales': _num(sold.get(item), 0),
            })

    # ------------------------------------------------------------------ shared sums

    def _store_totals(self, cur, start, end, stores):
        cur.execute(f"""
            SELECT sto_id, sum(net_sales), sum(sales_count), sum(return_value), sum(sales_value),
                   sum(card_value), sum(cash_value), sum(return_count), sum(other_value)
            FROM sales_day_store
            WHERE business_day BETWEEN %(start)s AND %(end)s {self._where_store(stores)}
            GROUP BY sto_id""", {'start': start, 'end': end, 'stores': stores})  # nosec B608 # SQL constants only; values are %(name)s params
        # 'other': paid neither in cash nor by card, a payment type True5 may add.
        keys = ('net', 'invoices', 'returns', 'gross', 'card', 'cash', 'return_count', 'other')
        return {row[0]: dict(zip(keys, row[1:])) for row in cur.fetchall()}

    def _sales_parts(self, cur, start, end, stores, totals, by_day=False):
        """{sto_id, or (sto_id, day) with `by_day`: how its net sales of `totals` (`_store_totals`
        or a day's row of sales_day_store, with 'gross' and 'returns') are made}, so a figure can be
        checked by hand: 'list_ex' the sale lines at their price before tax,
        less 'discount' (on the line and on the receipt, before tax), plus 'vat', is what was sold;
        less 'returns' with their VAT, it is the net. 'rounding' is what True5's receipt totals,
        which its shift totals and these figures read, differ from their lines by -- piastres --
        so the parts add up to the net exactly. 'net_ex' is the net before tax."""
        key = "l.sto_id, l.business_day" if by_day else "l.sto_id"
        cur.execute(f"""
            SELECT {key},
                   coalesce(sum(l.price * l.qty) FILTER (WHERE l.doc_type = {SALE}), 0),
                   coalesce(sum(coalesce(l.disc_value, 0) + coalesce(l.head_disc, 0)) FILTER (WHERE l.doc_type = {SALE}), 0),
                   coalesce(sum(coalesce(l.tax_value, 0) + coalesce(l.head_tax, 0)) FILTER (WHERE l.doc_type = {SALE}), 0),
                   coalesce(sum({EX_TAX}) FILTER (WHERE l.doc_type = {SALE}), 0)
                       - coalesce(sum({EX_TAX}) FILTER (WHERE l.doc_type = {RETURN}), 0)
            FROM invoice_line l
            WHERE l.business_day BETWEEN %(start)s AND %(end)s AND l.doc_type IN ({SALE}, {RETURN})
                  {self._where_store(stores, 'l.sto_id')}
            GROUP BY {key}""", {'start': start, 'end': end, 'stores': stores})  # nosec B608 # SQL constants only; values are %(name)s params
        parts = {}
        for *group, list_ex, discount, vat, net_ex in cur.fetchall():
            k = tuple(group) if by_day else group[0]
            t = totals.get(k) or {}
            sold = list_ex - discount + vat
            parts[k] = {'list_ex': list_ex, 'discount': discount, 'vat': vat, 'returns': t.get('returns') or 0,
                        'rounding': (t.get('gross') or 0) - sold, 'net': t.get('net') or 0, 'net_ex': net_ex}
        return parts

    @staticmethod
    def _sum(by_store, key, only=None):
        return sum((v[key] or 0) for s, v in by_store.items() if only is None or s in only)

    def _margins(self, cur, start, end, stores, group='l.sto_id', join='', item_ids=None, where='', args=None):
        """The margin before tax of every group, from the sale lines less the returned ones: each
        line's sales before tax less its own cost (True5's cost column without VAT, sql.COST, × the
        line's quantity), a return taking off what its sale brought. Never the stock's average cost
        nor a purchase price: the profit is what each line made.

        A line whose cost is missing -- none, or a pack's cost on a line that sold one (sql.BAD_COST,
        see the cost page) -- gets no guessed cost: its sales before tax are
        'cost_missing' and its count 'bad', and it stays out of 'ex_tax', 'cost' and 'margin', so the
        margin % is read on the lines with a real cost. A line sold below a cost that can be right is
        one of them, and takes its loss off the margin. A line of no quantity or
        one below zero is never money here; the odd values page lists it. 'lines' and 'bad' count the sale lines.
        'sales_vat' and 'cost_vat' are the same lines' sales and cost with VAT, as True5 keeps them;
        'sold_ex' and 'returned_ex' their sales and returns before tax, 'ex_tax' being the one less the
        other.
        `where` narrows the lines, with its own `args`. Every page and drill that shows a margin reads
        it here, and adds it up and reads its % with `_margin_total` and `_margin_pct`."""
        items = "AND l.item_id = ANY(%(items)s)" if item_ids is not None else ''
        sign = f"CASE WHEN l.doc_type = {RETURN} THEN -1 ELSE 1 END"
        cur.execute(f"""
            SELECT {group}, coalesce(sum({sign} * {EX_TAX}) FILTER (WHERE {REAL_COST}), 0),
                   coalesce(sum({sign} * l.qty * {COST}) FILTER (WHERE {REAL_COST}), 0),
                   coalesce(sum({sign} * {EX_TAX}) FILTER (WHERE {BAD_COST}), 0),
                   count(*) FILTER (WHERE l.doc_type = {SALE}),
                   count(*) FILTER (WHERE l.doc_type = {SALE} AND {BAD_COST}),
                   coalesce(sum({sign} * l.net_value) FILTER (WHERE {REAL_COST}), 0),
                   coalesce(sum({sign} * l.qty * {COST_VAT}) FILTER (WHERE {REAL_COST}), 0),
                   coalesce(sum({EX_TAX}) FILTER (WHERE {REAL_COST} AND l.doc_type = {SALE}), 0),
                   coalesce(sum({EX_TAX}) FILTER (WHERE {REAL_COST} AND l.doc_type = {RETURN}), 0)
            FROM invoice_line l {vat_join('l')} {join}
            WHERE l.business_day BETWEEN %(start)s AND %(end)s AND l.doc_type IN ({SALE}, {RETURN}) AND l.qty > 0
                  {self._where_store(stores, 'l.sto_id')} {items} {where}
            GROUP BY 1""", {'start': start, 'end': end, 'stores': stores, 'items': list(item_ids or []),  # nosec B608 # SQL constants only; values are %(name)s params
                            **(args or {})})
        return {row[0]: {'ex_tax': row[1], 'cost': row[2], 'margin': row[1] - row[2], 'cost_missing': row[3],
                         'lines': row[4], 'bad': row[5], 'sales_vat': row[6], 'cost_vat': row[7],
                         'sold_ex': row[8], 'returned_ex': row[9]}
                for row in cur.fetchall()}

    MARGIN_KEYS = ('ex_tax', 'cost', 'margin', 'cost_missing', 'lines', 'bad', 'sales_vat', 'cost_vat', 'sold_ex',
                   'returned_ex')

    @classmethod
    def _margin_total(cls, margins):
        """`_margins` groups added into one."""
        return {key: sum(m[key] for m in margins.values()) for key in cls.MARGIN_KEYS}

    @staticmethod
    def _margin_pct(m):
        """A `_margins` group's margin % of its sales before tax, both on the lines with a real cost."""
        return _share(m['margin'], m['ex_tax']) if m else None

    def _day_priced(self, stores, extra='', any_qty=False, points=False, returns=False):
        """CTEs `weighed_item`, `weighed_unit` (sql.paid_at) and `priced`: every sale line with the
        price it was sold under (sql.day_price) and what was really paid a unit after the discounts,
        both before tax (`paid`, the same as `paid_ex_tax`), so a taxed item's VAT never reads as a
        price above its day's; `paid_vat` is the same with VAT. `ex_tax` is the line's own sales
        before tax, as `_margins` counts it, `cost` its unit cost without VAT (sql.COST), `cost_vat`
        as True5 keeps it, `vat_rate` the rate taken off, and `sign` -1 on a returned line.
        `any_qty` keeps the lines of zero or negative quantity, which the checks of odd values count
        and the price comparisons cannot divide by. `returns` adds the returned lines, which a
        margin takes off; it never goes with `points`.

        `points` adds the one offer test of owner decision D2, for every page and drill that tells
        an offer from a cashier's discount (the discounts page, our products, their drills); the
        query then needs %(tol)s. `points` is every price under the day's price, per item, unit, day
        and price point (sql.paid_at), with the `cashiers` and `branches` that rang it up
        and `offer`: OFFER_CASHIERS cashiers or more, or OFFER_BRANCHES branches or more. Under
        that, it is a cashier's discount. `classified` is every `priced` line with that `offer`,
        NULL on a line not under the price. The test always counts the whole chain: a branch filter
        must not turn an offer run in every branch into one cashier's discount. And it counts the
        sales at that price within OFFER_DAYS of the line's day, read on either side of the period
        shown, so a day alone and the month it is in call a line the same.
        Those sales are first brought down to one row a day, price point, cashier and branch: all the
        test counts, and the join over the days stays small on a month of a busy item."""
        qty = '' if any_qty else 'AND l.qty > 0'
        # With `points`, `priced` is `around`'s own lines inside the period: the offer test reads the
        # sales OFFER_DAYS either side, and every line of the period is among them. Its price is looked
        # up once a line, in `around`, not again for `priced`: the discounts page spent 5 of its 10
        # seconds in the classified block looking the same 200,000 lines up twice. `returns` never goes
        # with `points`, so `around` holds every line `priced` would.
        priced = (f"SELECT * FROM around WHERE business_day BETWEEN %(start)s AND %(end)s "
                  f"{self._where_store(stores)}" if points
                  else self._priced_lines(stores, extra, qty, returns=returns))
        offers = f"""
            around AS MATERIALIZED ({self._priced_lines(None, extra, qty, around=OFFER_DAYS)}),
            priced AS ({priced}),
            under AS MATERIALIZED (
                SELECT DISTINCT item_id, unit_id, business_day, {paid_at()} AS paid_at, cashier_id, sto_id
                FROM around WHERE {BELOW_PRICE}),
            points AS (
                SELECT a.item_id, a.unit_id, a.business_day, a.paid_at,
                       count(DISTINCT b.cashier_id) AS cashiers, count(DISTINCT b.sto_id) AS branches,
                       count(DISTINCT b.cashier_id) >= {OFFER_CASHIERS}
                           OR count(DISTINCT b.sto_id) >= {OFFER_BRANCHES} AS offer
                FROM (SELECT DISTINCT item_id, unit_id, business_day, paid_at FROM under
                      WHERE business_day BETWEEN %(start)s AND %(end)s) a
                JOIN under b ON b.item_id = a.item_id AND b.unit_id = a.unit_id AND b.paid_at = a.paid_at
                     AND b.business_day BETWEEN a.business_day - {OFFER_DAYS} AND a.business_day + {OFFER_DAYS}
                GROUP BY 1, 2, 3, 4),
            classified AS (
                -- The point's cashiers and branches ride along: a statement joining `points` again
                -- works the whole block out again (core/db.py `_shared`).
                SELECT priced.*, points.offer, points.branches AS point_branches, points.cashiers AS point_cashiers
                FROM priced
                LEFT JOIN points ON points.item_id = priced.item_id AND points.unit_id = priced.unit_id
                     AND points.business_day = priced.business_day AND points.paid_at = {paid_at('priced')}
                     AND {BELOW_PRICE})""" if points else ''
        ctes = f"""
            weighed_item AS MATERIALIZED ({weighed_items()}),
            weighed_unit AS MATERIALIZED ({weighed_units()}),{offers or f" priced AS ({priced})"}"""
        # The whole chain's classified lines, the same block in every page that tells offers from
        # cashiers' discounts -- the discounts, control, items, our products and Zaki's watch --
        # worked out once a connection, not once a statement (core/db.py `_SalesCursor._shared`).
        # The owner's page read it nine times: 41 of its 145 seconds.
        if points and stores is None and not extra and not any_qty and not returns:
            return f"{SHARED_BEGIN}{ctes}{SHARED_END}"
        return ctes

    def _priced_lines(self, stores, extra, qty, returns=False, around=0):
        """The body of `_day_priced`'s `priced`: sale lines of the period with their day's price, the
        price of the item each line really is (sql.own_item_rows), while `item_id` stays the item a
        merge shows it as, for the grouping, the offer test and the screen. `around` reads that many
        days more on either side of the period (the offer test's window). `weighed`: the item is sold
        by weight (sql.paid_at)."""
        doc_types = f"IN ({SALE}, {RETURN})" if returns else f"= {SALE}"
        period = (f"CAST(%(start)s AS date) - {int(around)} AND CAST(%(end)s AS date) + {int(around)}" if around
                  else "%(start)s AND %(end)s")
        return f"""
                SELECT l.month, l.sth_id, l.line_no, l.business_day, l.sto_id, l.item_id, l.unit_id, l.qty,
                       l.net_value, l.price, {COST} AS cost, {COST_VAT} AS cost_vat, {line_vat()} AS vat_rate,
                       coalesce(l.disc_value, 0) + coalesce(l.head_disc, 0) AS disc,
                       i.cashier_id, i.doc_no, i.sold_at, {EX_TAX} / nullif(l.qty, 0) AS paid,
                       l.net_value / nullif(l.qty, 0) AS paid_vat, {EX_TAX} AS ex_tax,
                       {EX_TAX} / nullif(l.qty, 0) AS paid_ex_tax, day_price.price AS list_price,
                       CASE WHEN l.doc_type = {RETURN} THEN -1 ELSE 1 END AS sign,
                       (l.own_item_id IN (SELECT item_id FROM weighed_item)
                        OR l.unit_id IN (SELECT unit_id FROM weighed_unit)) AS weighed
                FROM {own_item_rows('invoice_line')} l
                JOIN invoice i ON i.month = l.month AND i.sth_id = l.sth_id
                {vat_join('l')}
                {day_price('l', 'i')}
                WHERE l.business_day BETWEEN {period} AND l.doc_type {doc_types} {qty}
                      {self._where_store(stores, 'l.sto_id')} {extra}"""

    def _cost_a_day(self, cur, p, stores):
        """{sto_id: the cost of a day's sales} over the last COVER_DAYS complete days, each store's
        cost divided by the days it really sold in them: a branch open for ten of those days is not
        spread over thirty, and a partial 'today' is never one of them. The owner card's «days of
        sales» and the stock page's both divide the stock by it, so the card and the page it opens
        show one number. Only the lines with a real cost, without VAT, as the margin reads them: a
        carton's cost on a piece would make the stock read fewer days than it holds."""
        cur.execute(f"""
            SELECT l.sto_id, coalesce(sum(l.qty * {COST}) FILTER (WHERE {REAL_COST}), 0)
                       / count(DISTINCT l.business_day)
            FROM invoice_line l {vat_join('l')}
            WHERE l.business_day BETWEEN %(a)s AND %(b)s AND l.doc_type = {SALE} AND l.qty > 0
                  {self._where_store(stores, 'l.sto_id')}
            GROUP BY 1""", {'stores': stores, 'a': p['complete'] - timedelta(days=COVER_DAYS - 1),  # nosec B608 # SQL constants only; values are %(name)s params
                            'b': p['complete']})
        return {sto: cost or 0 for sto, cost in cur.fetchall()}

    def _comparable(self, cur, before):
        """Stores that were already selling on the first day of the compared period.

        A store that opened halfway through it -- دار السعادة started on 10 September -- would
        otherwise compare a whole month with ten days and read as +300%.
        """
        cur.execute("SELECT sto_id FROM sales_day_store GROUP BY sto_id HAVING min(business_day) <= %s",
                    (before,))
        return {row[0] for row in cur.fetchall()}

    def _items_info(self, cur, ids):
        if not ids:
            return {}
        id_list = list(ids)
        has_codes = self._mirror_has(cur, 'item_code')
        if has_codes:
            cur.execute("""
                SELECT i.item_id, i.name, c.name, ic.code FROM item i
                LEFT JOIN item_class c ON c.level = 'dept' AND c.class_id = i.dept_id
                LEFT JOIN item_code ic ON ic.item_id = i.item_id AND ic.code_type = 0
                WHERE i.item_id = ANY(%s)""", (id_list,))
            return {i: {'name': (n or '').strip() or str(i), 'dept': (d or '').strip(),
                        'code': (cd or '').strip() or None}
                    for i, n, d, cd in cur.fetchall()}
        cur.execute("""
            SELECT i.item_id, i.name, c.name FROM item i
            LEFT JOIN item_class c ON c.level = 'dept' AND c.class_id = i.dept_id
            WHERE i.item_id = ANY(%s)""", (id_list,))
        return {i: {'name': (n or '').strip() or str(i), 'dept': (d or '').strip(), 'code': None}
                for i, n, d in cur.fetchall()}

    def _vat_rates(self, cur, ids):
        """{item_id: VAT rate of its True5 tax class, None without one} (sql.ITEM_VAT)."""
        if not ids:
            return {}
        cur.execute(f"SELECT vat_item, vat_rate FROM ({ITEM_VAT}) v WHERE vat_item = ANY(%s)", (list(ids),))  # nosec B608 # SQL constants only; values are %(name)s params
        return {item: (float(rate) if rate is not None else None) for item, rate in cur.fetchall()}

    def _number_param(self, params, key, kind=float, required=False):
        """A drill parameter the client sent, as a number: None when absent and not `required`, and
        a UserError, never a server error, when it is not a number."""
        _ = self.env._
        value = params.get(key)
        if value is None or value == '':
            if required:
                raise UserError(_("This list needs %s.", key))
            return None
        try:
            return kind(value)
        except (TypeError, ValueError):
            raise UserError(_("This list needs %s.", key)) from None

    def _ids_param(self, params, key):
        """A list of ids the client sent, as numbers: None when absent, and a UserError, never a
        server error, when one of them is not a number."""
        value = params.get(key)
        if value is None:
            return None
        if isinstance(value, (str, bytes)):
            value = [value]
        try:
            return [int(i) for i in value]
        except (TypeError, ValueError):
            raise UserError(self.env._("This list needs %s.", key)) from None

    @staticmethod
    def _flag_param(params, key):
        """A yes/no drill parameter: JSON sends a boolean, and a text 'false' or '0' is a no."""
        value = params.get(key)
        if isinstance(value, str):
            return value.strip().lower() not in ('', '0', 'false', 'no', 'none')
        return bool(value)

    def _units(self, cur):
        cur.execute("SELECT unit_id, name FROM unit")
        return {u: (n or '').strip() for u, n in cur.fetchall()}

    def _class_names(self, cur, level):
        cur.execute("SELECT class_id, name FROM item_class WHERE level = %s", (level,))
        return {c: (n or '').strip() for c, n in cur.fetchall()}

    def _cashier_names(self, cur):
        cur.execute("SELECT user_id, name FROM cashier")
        return {u: (n or '').strip() or str(u) for u, n in cur.fetchall()}

    def _supplier_names(self, cur):
        cur.execute("SELECT supp_id, name FROM supplier")
        return {s: (n or '').strip() or str(s) for s, n in cur.fetchall()}

    def _prices_today(self, cur, ids):
        """What True5 charges today for every unit of each item: (item, unit) the chain's newest
        price, and (item, unit, sto_id) a store's own when it is newer than the chain's, as
        sql.day_price reads the price a line was sold under."""
        return self._prices_today_in(cur, ids, 'item_price')

    def _own_prices_today(self, cur, ids):
        """`_prices_today` of each True5 item `ids` names before any merge, from public.item_price:
        two merged items keep their own prices (sql.py, THE ITEM A ROW REALLY IS), and the merged
        timeline's newest price is whichever of them was saved last."""
        return self._prices_today_in(cur, ids, 'public.item_price')

    def _prices_today_in(self, cur, ids, table):
        if not ids:
            return {}
        cur.execute(f"""
            SELECT DISTINCT ON (item_id, unit_id) item_id, unit_id, price, price_date
            FROM {table} WHERE item_id = ANY(%s) AND (sto_id IS NULL OR sto_id = 0)
            ORDER BY item_id, unit_id, price_date DESC NULLS LAST, cip_id DESC""", (list(ids),))  # nosec B608 # SQL constants only; values are %(name)s params
        prices = {(i, u): (price, at) for i, u, price, at in cur.fetchall()}
        cur.execute(f"""
            SELECT DISTINCT ON (item_id, unit_id, sto_id) item_id, unit_id, sto_id, price, price_date
            FROM {table} WHERE item_id = ANY(%s) AND sto_id > 0 AND price_date IS NOT NULL
            ORDER BY item_id, unit_id, sto_id, price_date DESC, cip_id DESC""", (list(ids),))  # nosec B608 # SQL constants only; values are %(name)s params
        for i, u, sto, price, at in cur.fetchall():
            chain = prices.get((i, u))
            if not chain or chain[1] is None or at >= chain[1]:
                prices[(i, u, sto)] = (price, at)
        return prices

    def _shelf_prices_today(self, cur, ids):
        """`_prices_today` as the shelf shows them, VAT in: True5 keeps a price before tax, and a
        customer pays 1.14 of it on a 14% item. What a competitor's shelf price is set against. An item whose tax class names no rate keeps
        its price as it is."""
        prices = self._prices_today(cur, ids)
        if not prices:
            return prices
        rates = self._vat_rates(cur, ids)
        return {key: (None if price is None else round(float(price) * (1 + (rates.get(key[0]) or 0)), 2), at)
                for key, (price, at) in prices.items()}

    def _stock_day(self, cur):
        cur.execute("SELECT max(snap_day) FROM stock_day_store")
        return cur.fetchone()[0]

    @staticmethod
    def _mirror_has(cur, table):
        """Whether the mirror holds `table` yet. A table the agent added later is only there once an agent that knows it has synced, and Odoo can be
        deployed before that: a page reading it must still open, without that figure."""
        cur.execute("SELECT to_regclass(%s) IS NOT NULL", (table,))
        return cur.fetchone()[0]

    def _item_families(self, cur):
        """Product families that count: the families the administrator approved, as he left them, and
        every barcode family not yet on the list (core/families.py, review/families.py). What the
        stagnant page, its drills and the item drill read."""
        Families = self.env['retail.sales.family']
        out = Families._counted()
        taken = {m['item_id'] for members in out.values() for m in members}
        decided, by_hand = Families._set_keys()
        for fid, members in self._all_item_families(cur).items():
            key = family_key(members)
            if (members[0]['match'] == 'barcode' and key not in decided and key not in by_hand
                    and not taken & {m['item_id'] for m in members}):
                out[fid] = members
        return out

    def _all_item_families(self, cur):
        """Product families as worked out, decided or not: items that are the same product in
        different pack sizes.

        Only available when the agent has synced item_code. Cached per sync run: families
        change only when items change."""
        if not self._mirror_has(cur, 'item_code'):
            return {}
        sync = self._finished_sync(cur)
        if sync:
            # The merged items are read merged here too (core/db.py): an approval is a new key.
            merges = tuple(sorted(self.env['retail.sales.merge']._merge_map().items()))
            return self._families_until_next_sync(sync, merges)
        return self._build_families(cur)

    @tools.ormcache('sync', 'merges')
    def _families_until_next_sync(self, sync, merges):
        """Families as worked out, until the mirror or the approved merges change."""
        with self._cursor() as cur:
            return build_families(cur)

    @staticmethod
    def _build_families(cur):
        return build_families(cur)

    def _item_family_map(self, cur):
        """Inverted index: {item_id: family_id}."""
        return item_to_family(self._item_families(cur))

    def _family_of(self, cur, item_id):
        """The family a single item belongs to, or None."""
        families = self._item_families(cur)
        for fid, members in families.items():
            if any(m['item_id'] == item_id for m in members):
                return fid, members
        return None, []

    def _doc_types(self):
        _ = self.env._
        return {
            PURCHASE: _("Purchase"), 6: _("Purchase return"), 16: _("Purchase return"),
            TRANSFER_OUT: _("Transfer out"), TRANSFER_IN: _("Transfer in"),
            TRANSFER_STORE: _("Store to store"), STOCK_IN: _("Stock-in note"),
            STOCK_OUT: _("Stock-out note"), COUNT_SETTLEMENT: _("Count settlement"),
            VALUE_SETTLEMENT: _("Value settlement"),
        }
