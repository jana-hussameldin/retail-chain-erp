"""The items left out of what customers ask for. A
bag, a delivery fee or a service is rung up on most invoices: it topped the items most asked for,
paired with everything in the basket and added a line to every invoice. True5 says nothing of what
is goods and what is not, so the list is the administrator's, here, any item True5 holds; «Suggest
from the names» adds the items whose names say bag, delivery or service, and he takes off any that
should stay. Left out of those three figures only (features/items.py): what they sold is still in the
net sales and in every money figure."""
from odoo import api, fields, models

from ..core.db import SalesDataUnreachable
from .store import _LETTERS

# The words of a bag, a delivery fee or a service in True5's item names, compared as store.py
# compares a store's place: أ and ة written either way, one space between words.
SUGGEST_WORDS = ('كيس', 'شنطة', 'أكياس', 'رسوم توصيل', 'خدمة')


class RetailSalesExcludedItem(models.Model):
    _name = 'retail.sales.excluded.item'
    _description = "Smart Sales excluded item"
    _order = 'name, item_id'

    item_id = fields.Integer(string="True5 item", required=True,
                             help="The item's number in True5; its name is filled in from the sales data.")
    name = fields.Char(string="Name in True5")
    note = fields.Char()
    active = fields.Boolean(default=True,
                            help="Archived: counted again, and never suggested again.")

    _item_unique = models.Constraint('UNIQUE(item_id)', "An item is listed once.")

    @api.depends('name', 'item_id')
    def _compute_display_name(self):
        for item in self:
            item.display_name = item.name or str(item.item_id or '')

    @api.onchange('item_id')
    def _onchange_item_id(self):
        # The name True5 gives it, for the administrator to see he typed the right number. The list
        # is saved as typed when the sales data cannot be read.
        if self.item_id:
            self.name = self._names_in_mirror([self.item_id]).get(self.item_id) or self.name

    @api.model
    def _names_in_mirror(self, ids):
        """{True5 item: its name} of `ids`, {} when the sales data cannot be read. From public.item:
        a merge's view lists only the item it shows them as (core/db.py)."""
        Sales = self.env['retail.smart.sales']
        Sales._check_smart_sales_access()
        try:
            with Sales._cursor() as cur:
                cur.execute("SELECT item_id, name FROM public.item WHERE item_id = ANY(%s)", (list(ids),))
                return {item: (name or '').strip() for item, name in cur.fetchall()}
        except SalesDataUnreachable:
            return {}

    # Not @api.model: the list's header button sends the ticked rows (none) as the records, and
    # Odoo 19 refuses them to a model method (settings/store.py).
    def action_suggest_from_names(self):
        """Add every True5 item whose name holds one of SUGGEST_WORDS and is not on the list yet,
        archived ones included: an item the administrator archived stays counted. Only a suggestion:
        the list decides."""
        _ = self.env._
        # Before the mirror is opened, as the store refresh: a failed connection names the server.
        Sales = self.env['retail.smart.sales']
        Sales._check_smart_sales_access()
        letters = ''.join(chr(c) for c in _LETTERS)
        spelled = ''.join(_LETTERS[c] for c in _LETTERS)
        with Sales._cursor() as cur:
            cur.execute(r"""
                SELECT item_id, name FROM public.item
                WHERE translate(regexp_replace(name, '\s+', ' ', 'g'), %(letters)s, %(spelled)s) LIKE ANY(%(words)s)
                ORDER BY item_id""",
                        {'letters': letters, 'spelled': spelled,
                         'words': [f"%{word.translate(_LETTERS)}%" for word in SUGGEST_WORDS]})
            found = cur.fetchall()
        listed = set(self.with_context(active_test=False).search([]).mapped('item_id'))
        new = [{'item_id': item, 'name': (name or '').strip()} for item, name in found if item not in listed]
        self.create(new)
        return {
            'type': 'ir.actions.client', 'tag': 'display_notification',
            'params': {'type': 'success',
                       'message': _("%(added)s items added; %(found)s items in True5 have these words in their "
                                    "names. Take off any that should still count.", added=len(new), found=len(found)),
                       'next': {'type': 'ir.actions.client', 'tag': 'soft_reload'}},
        }

    @api.model
    def _item_ids(self):
        """The True5 items listed, archived ones left out. Sudo: every page reads it for whoever
        opens it."""
        return sorted(self.sudo().search([]).mapped('item_id'))

    @api.model
    def _fingerprint(self):
        """For the pages' cache key: another item left out is another page."""
        return self._item_ids()
