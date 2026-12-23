"""The pages as they were worked out, kept until the next sync, for every worker to read.

A page's figures change only when the agent writes the mirror (a sync), so a page asked for again
with the same filters by somebody who sees the same parts is the same page. It was worked out every
time -- the owner's page, the one everybody lands on, read 200 statements and took 9 seconds on a
year of sales -- and only that page was kept, in the one
worker that had worked it out. Here every page is kept in the HR database, so each worker finds
what another worked out, and the pages everybody opens on are worked out once right after a sync,
before anybody asks (_cron_warm).

The key is everything a page depends on: the sync, the page and part, the filters and the days
they resolve to, the language, what this person may open and whether they see cost, the branch
names and kinds, and the brands. A new sync is a new key; rows of older syncs are dropped as the
next ones are kept.
"""
import hashlib
import json
import logging
import time
from collections import OrderedDict

from odoo import api, fields, models
from odoo.tools.json import json_default

from .sql import PARTS_KEPT, READS_KEPT

_logger = logging.getLogger(__name__)
# The periods of the screen's buttons (static/src/smart_sales.js), worked out after each sync, the
# one it opens on first. Last month and the week too: from the 1st, last month is the one opened,
# and it was worked out while the owner waited.
WARM_PERIODS = ('month', 'today', 'yesterday', 'last_month', 'week')
# Seconds one run of the warm-up works pages out before it lets the other crons have the server's
# one cron worker (_cron_warm), at the end of the period it is on.
WARM_BUDGET = 240
# The stamp (`_warm_stamp`) whose pages are all worked out, and where a run that had its time
# stopped ("stamp:step", a step of its own pages). Of the pages people open, which may be others by the
# next run, the ones tried are noted themselves, a page that failed too: none is skipped or tried twice.
WARMED_SYNC, WARM_STOPPED = 'retail_smart_sales.warmed_sync', 'retail_smart_sales.warm_stopped'
WARM_TRIED = 'retail_smart_sales.warm_tried'
# The context key of the warm-up's own get_page: it works a page out, where a reader asking for
# one the warm-up has not reached yet is shown the previous sync's (model.py `get_page`).
WARMING = 'retail_smart_sales_warming'
# The context key of the hour a person last opened the page the warm-up works out again (`_keep`).
ASKED_AT = 'retail_smart_sales_asked_at'
# The pages of a branch or of chosen days the warm-up works out after its own: the ones opened in the
# last ASKED_DAYS days, the newest ASKED_KEPT of them (`_asked_steps`). A page still being opened is
# noted once in ASKED_NOTE_MINUTES, not at every click.
ASKED_DAYS, ASKED_KEPT, ASKED_NOTE_MINUTES = 3, 40, 60


class RetailSmartSalesPageCache(models.Model):
    _name = 'retail.smart.sales.page.cache'
    _description = "Smart Sales page kept until the next sync"
    _log_access = False

    key = fields.Char(required=True, index=True)
    # The same page under any sync (model.py `_base_of_key`): what `_read_previous` finds while
    # the warm-up works out the new sync's pages.
    base_key = fields.Char(index=True)
    sync_run = fields.Integer(required=True, index=True)
    data = fields.Text(required=True)
    kept_at = fields.Datetime(default=fields.Datetime.now)
    # A page somebody opened that the warm-up would not make on its own (model.py `_asked_again`):
    # what to ask for, and when a person last did.
    asked = fields.Text()
    asked_at = fields.Datetime()

    _key_unique = models.Constraint('UNIQUE(key)', "A page is kept once.")

    @api.model
    def _read_kept(self, key):
        self.env.cr.execute("SELECT data FROM retail_smart_sales_page_cache WHERE key = %s", (key,))
        row = self.env.cr.fetchone()
        return json.loads(row[0]) if row else None

    @api.model
    def _read_previous(self, base_key, sync_run=None):
        """(data, sync_run) of the same page kept under the newest sync before `sync_run` -- under
        any sync without it, while the agent writes the next (model.py `get_page`) -- or None."""
        self.env.cr.execute("""
            SELECT data, sync_run FROM retail_smart_sales_page_cache
             WHERE base_key = %s AND (%s IS NULL OR sync_run < %s) ORDER BY sync_run DESC LIMIT 1""",
            (base_key, sync_run, sync_run))
        row = self.env.cr.fetchone()
        return (json.loads(row[0]), row[1]) if row else None

    @api.model
    def _keep(self, key, sync_run, data, base_key=None, asked=None):
        """Kept as the client receives it (Odoo's own JSON encoding), so a page read back is the
        page that would have been sent. Two workers keeping the same page at once: the first wins.

        The previous sync's pages stay until the warm-up has worked out all of this one's
        (`_drop_before`): they are what a reader is shown in the meantime (model.py `get_page`).
        Older syncs than that go now.

        `asked`: the page is one a person opened (model.py `_asked_again`). Worked out again by the
        warm-up it keeps the hour the person opened it, so a page nobody opens any more is let go."""
        text = json.dumps(data, default=json_default)
        self.env.cr.execute("""
            INSERT INTO retail_smart_sales_page_cache (key, base_key, sync_run, data, kept_at, asked, asked_at)
            VALUES (%s, %s, %s, %s, now() at time zone 'UTC', %s, coalesce(%s, now() at time zone 'UTC'))
            ON CONFLICT (key) DO NOTHING""",
            (key, base_key, sync_run, text, json.dumps(asked) if asked else None, self.env.context.get(ASKED_AT)))
        self.env.cr.execute("""
            DELETE FROM retail_smart_sales_page_cache
             WHERE sync_run < (SELECT max(sync_run) FROM retail_smart_sales_page_cache
                                WHERE sync_run < %s)""", (sync_run,))
        return json.loads(text)

    @api.model
    def _note_asked(self, key, sync_run=None):
        """Somebody opened the kept page `key` (with `sync_run`, the base key of that sync's page):
        the warm-up goes on working it out. The warm-up's own reading is nobody's. A row another
        reader is noting is left to them: the note is never worth a wait."""
        if self.env.context.get(WARMING):
            return
        self.env.cr.execute(f"""
            UPDATE retail_smart_sales_page_cache SET asked_at = now() at time zone 'UTC'
             WHERE id IN (SELECT id FROM retail_smart_sales_page_cache
                           WHERE {'key = %s' if sync_run is None else 'base_key = %s AND sync_run = %s'}
                             AND asked IS NOT NULL
                             AND asked_at < now() at time zone 'UTC' - %s * interval '1 minute'
                             FOR UPDATE SKIP LOCKED)""",  # nosec B608 # constants only; values are params
            (key, *([] if sync_run is None else [sync_run]), ASKED_NOTE_MINUTES))

    @api.model
    def _asked_pages(self):
        """[(what was asked, when)] of the pages people opened in the last ASKED_DAYS days, each once,
        the newest ASKED_KEPT; those of one period and branches side by side, as they read the same."""
        self.env.cr.execute("""
            SELECT asked, max(asked_at) FROM retail_smart_sales_page_cache
             WHERE asked IS NOT NULL AND asked_at > now() at time zone 'UTC' - %s * interval '1 day'
             GROUP BY asked ORDER BY 2 DESC, 1 LIMIT %s""", (ASKED_DAYS, ASKED_KEPT))
        rows = [(json.loads(asked), at) for asked, at in self.env.cr.fetchall()]
        return sorted(rows, key=lambda row: (json.dumps(row[0]['filters'], sort_keys=True), row[0]['page'],
                                             row[0]['uid'], row[0]['lang'] or ''))

    @api.model
    def _drop_before(self, sync_run):
        """The pages of syncs before `sync_run`, once its own are all worked out."""
        self.env.cr.execute("DELETE FROM retail_smart_sales_page_cache WHERE sync_run < %s", (sync_run,))

    @staticmethod
    def _key_of(parts):
        return hashlib.sha256(json.dumps(parts, sort_keys=True, default=str).encode()).hexdigest()


class RetailSmartSalesWarm(models.AbstractModel):
    _inherit = 'retail.smart.sales'

    @api.model
    def _cron_warm(self):
        """Work out, once a sync has finished, the pages everybody opens on (every page, the whole
        chain, WARM_PERIODS), so the first person to open one after a sync does not wait for it.
        As the superuser, who sees every part, as the owners and the administrator do. A page that
        fails is logged and left to be worked out when asked: one page must not stop the rest.

        Page by page, each in every language somebody reads in, the mirror read once for all of
        them (core/db.py `_SalesCursor`): a page's figures are the same in every language, only its
        words differ. And WARM_BUDGET seconds at a time: the server has one cron worker, and a sync's
        pages held it past its 20 minutes, killed twice before they were done and the attendance
        crons waiting behind them. A run that has had its time notes the
        step it stopped at and calls itself again; Odoo runs the crons waiting first, and the next
        run takes it up from there. It stops between periods only: what a period's pages read is
        kept for the run, and every page of it shares it (the owner's page reads what the others are
        made of). Stopped between pages, each run read the period again, and a sync's pages took 45
        minutes; a whole period in one run is 4 minutes for the month and 2 for yesterday
. And it stops as soon as the agent starts writing the mirror again:
        what it read then would be half a sync, and the next sync's run works the pages out.

        Once a sync and what was decided (`_warm_stamp`): an approval -- a merge, a family, a price
        link -- makes every page another page, and they are worked out again on the next run, not
        left to the next sync: merges and links were approved one morning, and every page opened
        after was worked out on the spot, the owner's page in three and a half minutes
. A run stops when one is approved under it: the parts it kept
        were made before it.

        Then the pages of a branch or of chosen days that people opened lately (`_asked_steps`),
        each set of filters a period of its own: after every sync the first to open one waited, 5 to
        46 seconds on a mirror of production's size."""
        if not self._dsn():
            return
        with self._cursor() as cur:
            stamp = self._warm_stamp(cur)
        if not stamp:
            return
        Param = self.env['ir.config_parameter'].sudo()
        if Param.get_param(WARMED_SYNC) == stamp:
            return
        from .model import LIVE, PAGES
        # In every language somebody reads them in: a kept page is kept under its language, and the
        # cron runs as __system__, in English. Warmed in English alone, every page missed for the
        # Arabic readers -- 30 of 74 page loads over a day took 6 to 22 seconds. The readers'
        # languages first, Arabic before the rest, and the cron's own last; the owner's page first:
        # everybody lands on it, and working it out reads every part the other pages are made of,
        # kept for them.
        first = ('owner',)
        pages = list(first) + [p for p in PAGES if p not in LIVE and p not in first]
        readers = self._retail_warm_readers()
        own = [({'period': period, 'branch_ids': []}, page, Sales)
               for period in WARM_PERIODS for page in pages for Sales in readers
               if page in Sales._allowed_pages()]
        stopped, _sep, stopped_at = (Param.get_param(WARM_STOPPED) or '').rpartition(':')
        begin = int(stopped_at) if stopped == stamp and stopped_at.isdigit() else 0
        tried = json.loads(Param.get_param(WARM_TRIED) or '[]') if stopped == stamp else []
        own_left = own[begin:]
        steps = own_left + [step for step in self._asked_steps() if self._step_note(step) not in tried]
        started = time.monotonic()
        cache = self.env.cr.cache
        # What the run keeps for its pages: what the period read (core/db.py `_SalesCursor`) and the
        # parts the pages are made of (model.py `_parts_kept`). Held here and handed to each page
        # again: Odoo empties cr.cache at every commit (Transaction.clear), the run commits each
        # page, and only a period's first page had them -- every page and language read the mirror
        # again, the month alone past the worker's 20 minutes.
        reads, parts = {}, OrderedDict()
        try:
            for step, (filters, page, Sales) in enumerate(steps):
                if step:
                    with self._cursor() as cur:
                        if self._warm_stamp(cur) != stamp:
                            _logger.info("Smart Sales: a sync started or an approval changed the "
                                         "pages; the next run works them out")
                            return
                if step and steps[step - 1][0] != filters \
                        and time.monotonic() - started > WARM_BUDGET:
                    Param.set_param(WARM_STOPPED, f'{stamp}:{begin + min(step, len(own_left))}')
                    Param.set_param(WARM_TRIED, json.dumps(
                        tried + [self._step_note(done) for done in steps[len(own_left):step]]))
                    self.env.ref('retail_smart_sales.cron_warm_pages').sudo()._trigger()
                    self.env.cr.commit()
                    _logger.info("Smart Sales: %s of %s pages worked out ahead; the rest once the "
                                 "crons waiting have run", step, len(steps))
                    return
                # Another period or branch reads other rows: what the one before read is let go.
                if step and filters != steps[step - 1][0]:
                    reads = {}
                cache[READS_KEPT], cache[PARTS_KEPT] = reads, parts
                try:
                    with self.env.cr.savepoint():
                        # Worked out, never answered with the previous sync's page (WARMING).
                        Sales.with_context(**{WARMING: True}).get_page(page, filters)
                except Exception:  # noqa: BLE001 -- logged, and asked for again when opened
                    _logger.exception("Smart Sales: page %s (%s, %s) could not be worked out "
                                      "ahead", page, filters, Sales.env.lang)
                self.env.cr.commit()
        finally:
            cache.pop(READS_KEPT, None)
            cache.pop(PARTS_KEPT, None)
        Param.set_param(WARMED_SYNC, stamp)
        Param.set_param(WARM_STOPPED, '')
        Param.set_param(WARM_TRIED, '')
        # Every page of this sync is kept: the previous sync's, shown meanwhile, can go.
        self.env['retail.smart.sales.page.cache']._drop_before(int(stamp.split(':', 1)[0]))

    @staticmethod
    def _step_note(step):
        """A step of the warm-up as WARM_TRIED notes it."""
        filters, page, Sales = step
        return [filters, page, Sales.env.uid, Sales.env.lang]

    def _asked_steps(self):
        """[(filters, page, the model as its reader)] of the pages people opened that are not among
        the warm-up's own (`_asked_pages`), for those who may still open them."""
        steps = []
        for asked, at in self.env['retail.smart.sales.page.cache']._asked_pages():
            user = self.env['res.users'].sudo().browse(asked['uid']).exists()
            if not user.active:
                continue
            Sales = self.with_user(user).with_context(**{'lang': asked['lang'], ASKED_AT: at})
            if asked['page'] in Sales._allowed_pages():
                steps.append((asked['filters'], asked['page'], Sales))
        return steps

    def _warm_stamp(self, cur):
        """The finished sync and what was decided (model.py `_decisions`), or None while the agent
        writes the mirror: a page worked out under one stamp is another page under the next."""
        sync = self._finished_sync(cur)
        Kept = self.env['retail.smart.sales.page.cache']
        return sync and f'{sync[0]}:{Kept._key_of(self._decisions(cur))}'

    @api.model
    def _retail_warm_readers(self):
        """One reader per kind of reader the pages are kept for, in each language its people read
        in: a kept page's key holds the parts its reader may open and whether they see cost
        (model.py `_page_key`), so a page kept for one kind is never another kind's.

        Kept for the superuser alone, every page was the administrator's: he alone opens the
        decisions part, so the owner, the General Manager and the senior management viewers --
        everybody who opens the screen but the administrator -- missed on every page, every day,
        and each waited for theirs to be worked out: 143 and 157 seconds.

        The kinds come from the active internal users who may open a page; the superuser's kind
        comes last, in the cron's language if nobody of his kind reads in another. The kind with
        the most people first, so the owner's pages are kept before the administrator's. The parts
        are worked out once for every kind (model.py `_part`), so another kind costs little."""
        from .model import PART_NAMES
        kinds = {}
        users = self.env['res.users'].sudo().search([('share', '=', False)])
        installed = set(self.env['res.lang'].search([]).mapped('code'))
        for user in users:
            Sales = self.with_user(user)
            if not Sales._allowed_pages():
                continue
            kind = (tuple(Sales._may_open_part(part) for part in PART_NAMES), Sales._sees_cost())
            entry = kinds.setdefault(kind, {'user': user, 'people': 0, 'languages': set()})
            entry['people'] += 1
            if user.lang in installed:
                entry['languages'].add(user.lang)
        mine = (tuple(self._may_open_part(part) for part in PART_NAMES), self._sees_cost())
        kinds.setdefault(mine, {'user': self.env.user, 'people': 0, 'languages': set()})
        kinds[mine]['languages'].add(self.env.lang)
        readers = []
        for kind, entry in sorted(kinds.items(), key=lambda item: -item[1]['people']):
            Sales = self.with_user(entry['user'])
            languages = sorted(entry['languages'] or {self.env.lang},
                               key=lambda lang: (not (lang or '').startswith('ar'), lang or ''))
            readers += [Sales.with_context(lang=lang) for lang in languages]
        return readers
