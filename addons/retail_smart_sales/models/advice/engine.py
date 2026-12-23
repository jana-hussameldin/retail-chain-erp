"""Zaki, the advisor: on top of every page, sentences about that page's own figures; on the advisor
page and the summary, all of them together, the most urgent and costliest first.

THE ADVISOR IS RULES, NOT A MODEL
Every note is a fixed sentence filled from a figure its page already shows, and it opens that figure
(its drill) or that page. The rules read the page's own result and never query again, so a note can
never disagree with the screen it sits on. One page's rules are `_advise_<page>(data)`, next to that
page in features/<group>.py; a page without them shows no advisor. A note that sums many rows opens a
drill that adds up to it, or the page that lists them, never the first of them. A sum of money says
EGP: a bare number reads as a count.

A DAY NOT OVER IS NOT COMPARED
When the period runs into a day whose shifts are still open (`partial`), the pages leave their
growth out and the rules say nothing about it: a half day set against a whole one reads as a loss.

The advisor page runs every advised page, which is most of a second each on a month of sales, so
its list is kept until the mirror changes: the newest sync run is part of the key, with the period,
the branches, the language, the branch names and the brands. While the agent is still writing the
mirror, or when a page ran out of time, the list is worked out afresh on the next request.

This file gathers the notes and keeps the thresholds several pages' rules share; a threshold one
rule reads sits next to that rule.
"""
import psycopg2

from odoo import models, tools

from ..core.model import HOST
from ..core.sections import _notes
from ..core.sql import FRESH, UNFINISHED

# Which pages the advisor page reads, in the order their notes are gathered.
ADVISED = ('owner', 'best', 'departments', 'hours', 'items', 'spread', 'basket', 'market', 'offers', 'own', 'receipts',
           'suppliers', 'profit', 'cost', 'stock', 'reorder', 'stagnant', 'negatives', 'returns', 'discounts', 'odd',
           'loss', 'forecast', 'loyalty', 'match')
# How many of a page's notes the strip under its header repeats: the most urgent and costliest, the
# rest stay in the advisor's section below.
HEADLINE = 2
TONE_ORDER = {'bad': 0, 'warn': 1, 'good': 2, 'info': 3}
GOOD_BRANCH = 10.0         # a branch, sector or brand this far above them is worth saying
WARN_BAD_COST = 1.0        # percent of sale lines with a cost that cannot be right


def _kpi_of(page, key):
    return next((k for k in page['kpis'] if k['key'] == key), None)


def _rows_of(page, key):
    section = next((s for s in page['sections'] if s['key'] == key), None)
    return section['rows'] if section else []


def _note(tone, area, text, impact=0, drill=None, page=None):
    """`impact` is what the note is worth in pounds, as best the page can say: it orders notes of
    the same tone, the costliest first."""
    return {'tone': tone, 'area': area, 'text': text, 'impact': float(abs(impact or 0)), 'drill': drill,
            'page': page}


def _ordered(notes):
    return sorted(notes, key=lambda n: (TONE_ORDER.get(n['tone'], 9), -n['impact']))


class _Unfinished(Exception):
    """The notes of a sweep that left a page out. Raised through the cache, which keeps no value
    for a call that raises, so the next request tries that page again."""

    def __init__(self, notes):
        super().__init__()
        self.notes = notes


class RetailSmartSalesAdvice(models.AbstractModel):
    _inherit = 'retail.smart.sales'

    # ------------------------------------------------------------------ the entry points

    def _page_advice(self, page, data):
        """The notes for one page, from its own result; [] for a page with no rules."""
        rules = getattr(self, '_advise_' + page, None)
        return _ordered(rules(data)) if rules else []

    def _ordered_notes(self, notes):
        return _ordered(notes)

    def _with_advice(self, page, data):
        """The page with its advisor on top, when it has anything to say: the notes of its parts,
        which core/compose.py gathered in data['notes']. A page that lists the most urgent notes of
        every page (the owner's has them there already."""
        _ = self.env._
        notes = data.pop('notes', [])
        if any(s['kind'] == 'notes' and s['key'] == 'top' for s in data['sections']):
            return data
        # On its own page, a note pointing at that page has nothing more to open.
        notes = [n if HOST.get(n['page'], n['page']) != page else {**n, 'page': None} for n in notes]
        # One area for every note says nothing a badge on each needs to repeat.
        if len({n['area'] for n in notes}) == 1:
            notes = [{**n, 'area': None} for n in notes]
        if notes:
            clickable = any(n['drill'] or n['page'] for n in notes)
            data['sections'].insert(0, _notes('advice', _("Zaki, the smart advisor"), notes, sub=(
                _("fixed rules over this page's own figures; click a note") if clickable
                else _("fixed rules over this page's own figures"))))
        return data

    def _headline(self, data):
        """The page's first HEADLINE notes, in the engine's own order, for the strip at the top; []
        when the page has no advisor. Read from the advisor's section as sent (or the owner's eight
        things), so it never shows a note the section does not."""
        section = next((s for s in data['sections'] if s['kind'] == 'notes' and s['key'] in ('advice', 'top')),
                       None)
        return section['items'][:HEADLINE] if section else []

    def _advice(self, cur, p, stores, names, owner=None):
        """Every advised page's notes, the most urgent and costliest first."""
        cur.execute(FRESH + "SELECT run_id, status, finished_at FROM sync_run ORDER BY run_id DESC LIMIT 1")  # nosec B608 # SQL constants only; values are %(name)s params
        sync = cur.fetchone()
        if not sync or sync[1] == 'running':
            # The agent writes a day at a time: a list kept now would freeze a half-written mirror.
            return self._advised(cur, p, stores, names, owner)[0]
        brands = tuple((b['id'], b['name'], tuple(b['keywords']))
                       for b in self.env['retail.sales.brand'].active_brands())
        # What the pages read besides the mirror, as the page cache's key has it (core/model.py
        # _page_key): a store marked a warehouse leaves the stagnant notes, a merge joins two items,
        # and a bag excluded leaves the items and basket notes.
        kinds = tuple(sorted(self.env['retail.sales.store'].sudo().search([]).mapped(
            lambda s: (s.sto_id, s.kind or ''))))
        merges = tuple(sorted(self.env['retail.sales.merge']._merge_map().items()))
        excluded = tuple(self.env['retail.sales.excluded.item']._fingerprint())
        try:
            return self._advice_until_next_sync(
                sync, p['start'], p['end'], tuple(stores) if stores is not None else None, self.env.lang,
                tuple(sorted(names.items())), brands, (kinds, merges, excluded),
                (p.get('prev_start'), p.get('prev_end')), cur, p, stores, names, owner)
        except _Unfinished as unfinished:
            # The page these notes go on must not be kept either (core/cache.py).
            self.env.cr.cache[UNFINISHED] = True
            return unfinished.notes

    # The days compared are a key of their own: the week and a custom range of the same 7 days are
    # set against other days (_compared_days), and their notes quote them.
    @tools.ormcache('sync', 'start', 'end', 'store_key', 'lang', 'name_key', 'brand_key', 'setup_key',
                    'compared_key')
    def _advice_until_next_sync(self, sync, start, end, store_key, lang, name_key, brand_key, setup_key, compared_key,
                                cur, p, stores, names, owner):
        notes, whole = self._advised(cur, p, stores, names, owner)
        if not whole:
            raise _Unfinished(notes)
        return notes

    def _advised(self, cur, p, stores, names, owner):
        """(every advised page's notes in order, whether every page was read). A page past the
        statement timeout loses its own notes, not the others': each runs inside a savepoint, which
        a read-only transaction allows, and a cancelled statement rolls back to it."""
        notes, whole = [], True
        for page in ADVISED:
            cur.execute("SAVEPOINT advised_page")
            try:
                data = owner if page == 'owner' and owner else self._part(page, cur, p, stores, names)
            except psycopg2.errors.QueryCanceled:
                cur.execute("ROLLBACK TO SAVEPOINT advised_page")
                whole = False
                continue
            cur.execute("RELEASE SAVEPOINT advised_page")
            # Run here, the pages have not been through get_page, which tells them the day is not over.
            compared = self._compared(p)
            for note in self._page_advice(page, {**data, 'partial': p['partial'], 'vs_compared': compared['vs'],
                                                 'compared': compared['noun']}):
                # Away from its page, a note with nothing to open opens the page it came from.
                # Where it was read, for the advisor page's «why I say this».
                note = {**note, 'source': HOST.get(page, page)}
                notes.append(note if note['drill'] or note['page'] else {**note, 'page': page})
        return _ordered(notes), whole
