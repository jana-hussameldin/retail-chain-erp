"""Who may open which page and which drill: the one place that says it.

ADMIN AND THE OWNERS SEE EVERYTHING, MARKETING THREE PARTS
The administrator, the owner, the General Manager and the CCO (FULL) open every page and every
drill. The marketing group opens «منتجاتنا»
(own), «كل خصم وعمل إيه» (offers) and «الطالع والنازل» (movers), and nothing about profit, cost,
margin, stock or control, not even as a column inside those three. Since the pages were merged
(core/compose.py) the three are parts: marketing opens the discounts page with its offers only, and
the items page with its movers only. The figures are taken out
on the server (`_for_viewer`), not hidden by the client: a hidden column is still in the JSON.

A drill is allowed by its kind (DRILL_GROUPS) and, for the sale lines, by what they list
(MARKETING_LINE_KINDS): a lines drill of kind 'margin' or 'bad_cost' is the profit page's. Whatever
an allowed drill returns goes through the same stripping, so the invoice a discount opens shows its
lines without their cost.

Nobody is put in the marketing group by code: the owner assigns it (house rule 4).
"""
from odoo import models
from odoo.exceptions import AccessError

from .model import DRILLS, FULL, HOST, PAGES, PART_NAMES, parts_of

ADMIN = 'base.group_system'
MARKETING = 'retail_smart_sales.group_marketing'

MARKETING_PARTS = ('own', 'offers', 'movers')
PART_GROUPS = {part: FULL + (MARKETING,) if part in MARKETING_PARTS else FULL for part in PART_NAMES}
# The decisions are the administrator's: the lists they open are (security/ir.model.access.csv).
PART_GROUPS['decisions'] = (ADMIN,)

# What the three pages open, and what those rows open in turn, down to the invoice.
MARKETING_DRILLS = ('item', 'item_prices', 'item_points', 'dept_items', 'category_items', 'lines',
                    'offer_lines', 'invoices', 'invoice')
DRILL_GROUPS = {kind: FULL + (MARKETING,) if kind in MARKETING_DRILLS else FULL for kind in DRILLS}
MARKETING_LINE_KINDS = ('below_price', 'discounted')

# Taken out of everything a viewer without cost access receives: a dict field of that name, a
# column of that key, and a card, section or column whose 'key' it is. Stock is in it with cost: a
# balance at cost is the cost. What is owed to suppliers too, should it ever reach a page they open.
HIDDEN = frozenset({
    'cost', 'avg_cost', 'margin', 'margin_pct', 'ex_tax', 'bad', 'balance', 'last_purchase',
    'idle', 'running_out', 'chain_margin', 'chain_bad', 'owed', 'cost_missing', 'stock_value',
    'cost_vat', 'sales_vat', 'margin_vat', 'vat_classes', 'no_vat_class',
})


def user_groups(user, groups):
    return any(user.has_group(group) for group in groups)


def _is_drill(value):
    return isinstance(value, dict) and set(value) == {'kind', 'params'}


def _is_note(value):
    return isinstance(value, dict) and 'text' in value and 'tone' in value


class RetailSmartSalesAccess(models.AbstractModel):
    _inherit = 'retail.smart.sales'

    def _refuse(self):
        raise AccessError(self.env._("This part of Smart Sales is open to the administrator and the senior management only."))

    def _sees_cost(self):
        return user_groups(self.env.user, FULL)

    def _may_open_part(self, part):
        return user_groups(self.env.user, PART_GROUPS[part])

    def _allowed_pages(self):
        """The pages with at least one part this user may open."""
        return [page for page in PAGES if any(self._may_open_part(part) for part, _c, _s in parts_of(page))]

    def _check_reader(self):
        """Anybody who may open at least one page: get_options."""
        if not self._allowed_pages():
            self._refuse()

    def _check_page_access(self, page):
        if page not in self._allowed_pages():
            self._refuse()

    def _drill_allowed(self, kind, params):
        if kind not in DRILL_GROUPS or not user_groups(self.env.user, DRILL_GROUPS[kind]):
            return False
        if kind == 'lines' and not self._sees_cost():
            return (params or {}).get('kind', 'all') in MARKETING_LINE_KINDS
        return True

    def _check_drill_access(self, kind, params):
        if kind in DRILL_GROUPS and not self._drill_allowed(kind, params):
            self._refuse()

    def _for_viewer(self, data):
        """`data` as this user may receive it: unchanged for the administrator; for anybody else
        without the HIDDEN figures, with a drill or a page link they may not open set to None, and
        a note that would open one left out (its sentence is about that figure)."""
        if self._sees_cost():
            return data
        return self._strip(data, set(self._allowed_pages()))

    def _strip(self, value, pages):
        if _is_drill(value):
            return value if self._drill_allowed(value['kind'], value['params']) else None
        if isinstance(value, dict):
            out = {}
            for key, item in value.items():
                if key in HIDDEN:
                    continue
                if key == 'page' and isinstance(item, str) and HOST.get(item, item) not in pages:
                    item = None
                out[key] = self._strip(item, pages)
            return out
        if isinstance(value, (list, tuple)):
            out = []
            for item in value:
                # A column is (key, label, kind); a card, a section or a heat column carries 'key'.
                if isinstance(item, (list, tuple)) and len(item) == 3 and item[0] in HIDDEN:
                    continue
                if isinstance(item, dict) and item.get('key') in HIDDEN:
                    continue
                if _is_note(item) and self._note_blocked(item, pages):
                    continue
                out.append(self._strip(item, pages))
            return out
        return value

    def _note_blocked(self, note, pages):
        drill = note.get('drill')
        if drill and not self._drill_allowed(drill['kind'], drill['params']):
            return True
        return bool(note.get('page')) and HOST.get(note['page'], note['page']) not in pages
