"""Items True5 holds twice under the same name, merged into one in Smart Sales.

True5 can hold the same product as two or three items: typed in again in another branch, or again
after a change of barcode. Each then sells a part of what the product sells, and none of them shows
as the best seller it is. A merge counts them as one, here and in the reports printed from here.

NEVER IN TRUE5
Nothing is written to True5 or
to the mirror: an approved merge is a row here, read by the screen (`_merge_map`), and undone by
rejecting it. Its items keep their own ids in True5 and in every drill down to the invoice.

WHICH ITEMS ARE OFFERED
The same name once spaces, case and an alef or a ta marbuta typed either way are set aside, in the
same unit size: the same name in two pack sizes is a family (core/families.py), not a duplicate.
Offered, never applied, until the administrator approves; the row is keyed like a family by its
items' ids (`family_key`), so a group that gains or loses an item waits again. A group whose names
are the same word for word, in one department, is a 100% match and approved at once; one an alef or a ta marbuta apart («حلوه» and «حلوة»), or in two
departments, still waits for him.

WHAT IS MERGED
Everything: every page, drill and report reads
them as one item, the one that sold most, through the session's merged views (core/db.py). This list
itself reads them unmerged, or an approved merge would no longer be found.
"""
import logging
from datetime import timedelta

from markupsafe import Markup

from odoo import Command, api, fields, models
from odoo.exceptions import UserError

from ..core.db import sales_cursor
from ..core.families import family_key

_logger = logging.getLogger(__name__)

SALES_DAYS = 30


# «الأسرة» and «الاسرة», «جبنة» and «جبنه» are one name as the cashiers type it.
_LETTERS = str.maketrans({'أ': 'ا', 'إ': 'ا', 'آ': 'ا', 'ة': 'ه', 'ى': 'ي'})


def _same_name(name):
    return ' '.join((name or '').translate(_LETTERS).split()).casefold()


def _words_of(name):
    """The name as typed, a space more or less aside: what compares."""
    return ' '.join((name or '').split())


class RetailSalesMerge(models.Model):
    _name = 'retail.sales.merge'
    _inherit = ['mail.thread', 'retail.sales.decision']
    _description = "Smart Sales items merged under one name"
    _order = 'state_rank, still_found desc, sales desc, id desc'
    _rec_names_search = ['name', 'dept', 'member_ids.code']

    key = fields.Char(required=True, readonly=True,
                      help="The items' True5 ids, sorted: the same group is found again by them.")
    name = fields.Char(string="Item", readonly=True)
    dept = fields.Char(string="Department", readonly=True)
    main_item_id = fields.Integer(string="Shown as True5 item", readonly=True,
                                  help="The True5 item that sold most: the merged items show under it.")
    member_ids = fields.One2many('retail.sales.merge.member', 'merge_id', string="Items", readonly=True)
    sales = fields.Float(string="Sales in the last 30 days", digits=(16, 0), readonly=True)
    still_found = fields.Boolean(string="Still found", default=True, readonly=True)
    last_seen = fields.Date(readonly=True)
    codes = fields.Html(string="Codes and what each sold", compute='_compute_codes', store=True, sanitize=False)
    main_code = fields.Char(string="Shown as", compute='_compute_codes', store=True,
                            help="The code of the item that sold most: the merged items show under it.")

    _key_unique = models.Constraint("UNIQUE (key)", "These items are already on the list.")

    @api.model
    def _merge_map(self):
        """{True5 item id: the item it is shown as} for every approved merge. Sudo: every page
        reads it for whoever opens it.

        Two approved merges can name the same item: A and B merged, then True5
        gains a C of the same name, and the administrator approves A, B and C under C. The old row
        is no longer found but stays approved, with its main never refreshed, and it was read last
        and won: C stayed apart although the approval said otherwise. So an item takes the merge
        that is still found first, then the one decided last; a merge no longer found still counts
        for the items no other approved merge names, as it did. A main that is itself merged into
        another is followed to the end, so no item is shown as one hidden from the item list."""
        out = {}
        approved = self.sudo().search([('state', '=', 'approved')],
                                      order='still_found desc, decided_on desc nulls last, id desc')
        for merge in approved:
            for member in merge.member_ids:
                out.setdefault(member.item_id, merge.main_item_id)
        for item in out:
            main, seen = out[item], {item}
            while out.get(main, main) != main and main not in seen:
                seen.add(main)
                main = out[main]
            out[item] = main
        return out

    @api.depends('member_ids.code', 'member_ids.sales', 'main_item_id')
    def _compute_codes(self):
        for merge in self:
            merge.codes = Markup('').join(
                Markup('<span class="o_gss_pack"><code>%s</code> %s</span>') % (m.code or m.item_id, f'{m.sales:,.0f}')
                for m in merge.member_ids)
            main = merge.member_ids.filtered(lambda m: m.item_id == merge.main_item_id)[:1]
            merge.main_code = main.code or (str(merge.main_item_id) if merge.main_item_id else False)

    # Not @api.model: the list's header button sends the ticked rows (none) as the records.
    def action_refresh_merges(self):
        self._check_admin()
        return self._refreshed(self.browse()._retail_sync_merges())

    @api.model
    def _cron_retail_sync_merges(self):
        """Daily, after the families: the items held twice under one name, on the list."""
        if not self.env['retail.smart.sales']._dsn():
            return
        try:
            self._retail_sync_merges()
        except UserError as error:
            _logger.warning("retail: the merges were not refreshed: %s", error.args[0])

    @api.model
    def _retail_sync_merges(self):
        """Every group of items of one name and one unit size, a new one waiting. Returns the counts
        {'new', 'refreshed', 'gone'}, or None while the agent is still writing the mirror."""
        Sales = self.env['retail.smart.sales']
        # The items as True5 holds them: read merged, an approved merge would no longer be found.
        with sales_cursor(Sales._dsn(), self.env) as cur:
            if not Sales._finished_sync(cur):
                return None
            groups = self._duplicates(cur)
            ids = [i for group in groups for i in group]
            info = Sales._items_info(cur, ids)
            snap = Sales._stock_day(cur)
            sold = {}
            if ids and snap:
                cur.execute("""
                    SELECT item_id, sum(sales_value - return_value) FROM sales_day_item
                    WHERE item_id = ANY(%s) AND business_day > %s AND business_day <= %s GROUP BY 1""",
                            (ids, snap - timedelta(days=SALES_DAYS), snap))
                sold = {i: float(v or 0) for i, v in cur.fetchall()}
        rows = self.sudo().with_context(mail_create_nolog=True, mail_notrack=True)
        found = {m.key: m for m in rows.search([])}
        counts = {'new': 0, 'refreshed': 0, 'gone': 0}
        new, seen, one_dept = [], set(), set()
        for group in groups:
            key = family_key([{'item_id': i} for i in group])
            seen.add(key)
            if len({info.get(i, {}).get('dept') for i in group}) == 1:
                one_dept.add(key)
            group = sorted(group, key=lambda i: (-sold.get(i, 0), i))
            lines = [{'item_id': i, 'name': info.get(i, {}).get('name'), 'code': info.get(i, {}).get('code'),
                      'sales': sold.get(i, 0)} for i in group]
            vals = {'name': info.get(group[0], {}).get('name'), 'dept': info.get(group[0], {}).get('dept') or '',
                    'main_item_id': group[0], 'sales': sum(line['sales'] for line in lines),
                    'still_found': True, 'last_seen': snap}
            merge = found.get(key)
            if merge:
                by_item = {line.item_id: line for line in merge.member_ids}
                merge.write({**vals, 'member_ids': [Command.update(by_item[line['item_id']].id, line)
                                                    for line in lines if line['item_id'] in by_item]})
                counts['refreshed'] += 1
            else:
                new.append({**vals, 'key': key, 'member_ids': [Command.create(line) for line in lines]})
        counts['gone'] = self._set_aside(rows.browse([m.id for key, m in found.items() if key not in seen and m.still_found]))
        rows.create(new)
        counts['new'] = len(new)
        # The same name word for word in one department: the same name in two departments may be two
        # things the buyers named alike, and a merge would move one's sales into the other's
        # department. It waits for the administrator.
        sure = rows.search([('state', '=', 'pending'), ('still_found', '=', True), ('key', 'in', list(one_dept))]).filtered(
            lambda m: len(m.member_ids) > 1 and all(m.member_ids.mapped('name'))
            and len({_words_of(n) for n in m.member_ids.mapped('name')}) == 1)
        counts['approved'] = sure._approve_sure(self.env._("Approved at once: the same name word for word."))
        return counts

    @api.model
    def _duplicates(self, cur):
        """[[item_id, ...]] of every name True5 holds as two items or more in the same unit size."""
        cur.execute("""
            SELECT i.item_id, i.name, coalesce(max(ic.unit_factor), 1) FROM item i
            LEFT JOIN item_code ic ON ic.item_id = i.item_id
            GROUP BY 1, 2""" if self.env['retail.smart.sales']._mirror_has(cur, 'item_code') else
                    "SELECT item_id, name, 1 FROM item")
        by_name = {}
        for item, name, factor in cur.fetchall():
            if _same_name(name):
                by_name.setdefault((_same_name(name), float(factor or 1)), []).append(item)
        return [sorted(ids) for ids in by_name.values() if len(ids) > 1]


class RetailSalesMergeMember(models.Model):
    _name = 'retail.sales.merge.member'
    _description = "Smart Sales merged item"
    _order = 'merge_id, sales desc, item_id'

    merge_id = fields.Many2one('retail.sales.merge', required=True, ondelete='cascade', index=True)
    item_id = fields.Integer(string="True5 item", required=True, readonly=True)
    name = fields.Char(string="Item", readonly=True)
    code = fields.Char(string="Code", readonly=True)
    sales = fields.Float(string="Sales in the last 30 days", digits=(16, 0), readonly=True)
