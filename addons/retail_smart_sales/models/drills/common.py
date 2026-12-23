"""What every drill shares. A drill is what a figure opens: it returns {'title', 'columns', 'rows',
'total', 'offset', 'page'} and its rows add up to the figure that opened it -- the tests take every
level apart."""
from datetime import date

from odoo import fields, models
from odoo.exceptions import UserError

from ..core.sections import _comma, _iso


def _money(value):
    # To the piastre, so a drill's title can be checked against the figure that opened it.
    return _iso(f'{float(value or 0):,.2f}')


class RetailSmartSalesDrills(models.AbstractModel):
    _inherit = 'retail.smart.sales'

    def _since(self, params, required=False):
        """A drill's `since` day, or None: a malformed one is the caller's mistake, said as one."""
        value = params.get('since')
        if not value and not required:
            return None
        try:
            return date.fromisoformat(value)
        except (TypeError, ValueError):
            raise UserError(self.env._("This list needs %s.", 'since')) from None

    def _day_param(self, params, key):
        """A day the client sent, or None when absent: a malformed one is the caller's mistake, said
        as one."""
        value = params.get(key)
        if not value:
            return None
        try:
            return fields.Date.to_date(value)
        except (TypeError, ValueError):
            raise UserError(self.env._("This list needs %s.", key)) from None

    def _dates(self, params):
        """The drill's period, from the client: a missing or malformed date is the caller's
        mistake, said as one, not a server error."""
        try:
            return date.fromisoformat(params['start']), date.fromisoformat(params['end'])
        except (KeyError, TypeError, ValueError):
            raise UserError(self.env._("This figure was opened without a valid period. Reload "
                                       "the page and open it again.")) from None

    def _where_label(self, stores, names):
        _ = self.env._
        return _comma(self.env).join(str(names.get(s, s)) for s in stores) if stores else _("every branch")

    @staticmethod
    def _cashier_condition(params, column):
        """The cashier a drill was opened for, or None. A row of the cashier-less lines carries
        None, and opens those lines, not every line."""
        if 'cashier_id' not in params:
            return None
        return f"{column} = %(cashier)s" if params['cashier_id'] is not None else f"{column} IS NULL"
