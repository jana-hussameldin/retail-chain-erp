"""Which branch each True5 store belongs to.

True5 has no column saying a store is a selling branch, the head-office warehouse or the transfer
buffer, and the agent does not guess. The link lives here, in Odoo, next to the branch registry it
points at (hr.department, whose branch_company_id is the branch's company): a store the screens have
never seen shows up as "not linked" and is still counted in every total, so the chain figure always
equals True5's, and linking a new branch is one line here rather than a code change.
"""
import re

from odoo import api, fields, models

# True5 says "مخزن زايد" and "مخزن شيراتون" where HR says
# "فرع زايد الجديدة" and "فرع شيراتون": the words that name the place are
# compared, spelled one way. Whole words, so "مخزن جديد" does not land on
# "فرع زايد الجديدة".
_LETTERS = str.maketrans({'ى': 'ي', 'أ': 'ا', 'إ': 'ا', 'آ': 'ا', 'ة': 'ه'})
_PREFIX = re.compile(r'^(فرع|مخزن)\s+')


def _place(name):
    return set(_PREFIX.sub('', ' '.join((name or '').translate(_LETTERS).split())).split())


class RetailSalesStore(models.Model):
    _name = 'retail.sales.store'
    _description = "True5 store"
    _order = 'sto_id'

    sto_id = fields.Integer(string="True5 store", required=True, readonly=True)
    name = fields.Char(string="Name in True5", readonly=True)
    department_id = fields.Many2one('hr.department', string="Branch", ondelete='restrict',
                                    help="The branch this store sells for. Empty: shown as not linked.")
    company_id = fields.Many2one(related='department_id.branch_company_id', string="Company", store=True)
    kind = fields.Selection([('branch', "Selling branch"), ('warehouse', "Warehouse"), ('other', "Other")],
                            required=True, default='other')
    kind_by_hand = fields.Boolean(string="Set by hand", readonly=True,
                                  help="Somebody chose the kind or the branch here: the refresh from True5 leaves "
                                       "the store as it is.")

    _sto_unique = models.Constraint('UNIQUE(sto_id)', "A True5 store is listed once.")

    def write(self, vals):
        # The refresh tells its own choices apart from the administrator's: a store it called
        # 'other' before the branch opened is looked at again, one he called 'other' is not.
        if ('kind' in vals or 'department_id' in vals) and not self.env.context.get('from_mirror'):
            vals = {**vals, 'kind_by_hand': True}
        return super().write(vals)

    @api.depends('name', 'department_id')
    def _compute_display_name(self):
        for store in self:
            # Sudo: the branch belongs to its branch company, which the switcher may not show.
            store.display_name = store.department_id.sudo().name or store.name or str(store.sto_id)

    # Not @api.model: the list's header button sends the ticked rows (none) as the records, and
    # Odoo 19 refuses them to a model method. The rows are not read, every store is.
    def action_refresh_from_mirror(self):
        """List every store the mirror knows and link each new or unlinked store to the one branch
        of its place. A store that sells, or matches a branch, is a selling branch: one that matches
        none is listed unlinked, so the screens warn about it until somebody links it. A store this
        button called 'other' (it neither sold nor matched yet) is looked at again on every press.
        A store whose kind or branch was set by hand is left alone."""
        _ = self.env._
        # Before the mirror is opened: any logged-in user can call this, and a failed connection
        # would show them the database server's address and role.
        self.env['retail.smart.sales']._check_smart_sales_access()
        with self.env['retail.smart.sales']._cursor() as cur:
            cur.execute("SELECT sto_id, name FROM store ORDER BY sto_id")
            rows = cur.fetchall()
            cur.execute("SELECT DISTINCT sto_id FROM sales_day_store")
            selling = {r[0] for r in cur.fetchall()}
        branches = self.env['retail.smart.sales']._branch_departments()
        stores = self.browse().with_context(from_mirror=True)
        known = {s.sto_id: s for s in stores.search([])}
        for sto_id, name in rows:
            name = (name or '').strip()
            store = known.get(sto_id)
            if store and store.name != name:
                store.name = name
            # Only a person sets 'warehouse', also on a store listed before kind_by_hand was kept.
            if store and (store.department_id or store.kind_by_hand or store.kind == 'warehouse'):
                continue
            place = _place(name)
            match = branches.filtered(lambda d: place and _place(d.name)
                                      and (place <= _place(d.name) or _place(d.name) <= place))
            match = match if len(match) == 1 else branches.browse()
            vals = {'department_id': match.id}
            if match or sto_id in selling:
                vals['kind'] = 'branch'
            if store:
                store.write(vals)
            else:
                stores.create({'sto_id': sto_id, 'name': name, 'kind': 'other', **vals})
        return {
            'type': 'ir.actions.client', 'tag': 'display_notification',
            'params': {'type': 'success', 'message': _("%s stores in the sales mirror.", len(rows)),
                       'next': {'type': 'ir.actions.act_window_close'}},
        }
