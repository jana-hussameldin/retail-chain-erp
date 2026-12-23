"""Each branch's net sales target for a month (owner's design,. The administrator types it here, one row a True5 selling store and month; the
owner's page sets the month's net sales so far against it, and against how much of the month is
gone."""
from odoo import api, fields, models
from odoo.exceptions import ValidationError


class RetailSalesTarget(models.Model):
    _name = 'retail.sales.target'
    _description = "Smart Sales monthly target"
    _order = 'month desc, store_id'
    _rec_name = 'store_id'

    store_id = fields.Many2one('retail.sales.store', string="Branch", required=True, ondelete='cascade',
                               domain=[('kind', '=', 'branch')])
    month = fields.Date(required=True, default=lambda self: fields.Date.context_today(self).replace(day=1),
                        help="Any day of the month: it is kept as the month's first day.")
    amount = fields.Float(string="Net sales target", digits=(16, 0), required=True,
                          help="The branch's net sales for the whole month, after returns, in EGP.")

    _store_month_unique = models.Constraint('UNIQUE(store_id, month)', "One target a branch and month.")

    @api.model_create_multi
    def create(self, vals_list):
        return super().create([self._first_day(vals) for vals in vals_list])

    def write(self, vals):
        return super().write(self._first_day(vals))

    @staticmethod
    def _first_day(vals):
        if vals.get('month'):
            vals = {**vals, 'month': fields.Date.to_date(vals['month']).replace(day=1)}
        return vals

    @api.constrains('amount')
    def _check_amount(self):
        for target in self:
            if target.amount <= 0:
                raise ValidationError(self.env._("A target is an amount of sales above zero."))

    @api.model
    def _of_month(self, month):
        """{sto_id: target} of the month starting on `month`."""
        return {t.store_id.sto_id: t.amount for t in self.sudo().search([('month', '=', month)])}

    @api.model
    def _fingerprint(self):
        """For the pages' cache key: another target is another page."""
        return [[t.store_id.sto_id, t.month.isoformat(), t.amount]
                for t in self.sudo().search([], order='month, store_id')]
