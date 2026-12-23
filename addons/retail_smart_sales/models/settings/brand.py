"""Our own brands: an item is ours when its True5 name carries one of the brand's words.

True5 has no brand column, and the company keeps adding products under the same names, so the
word in the name is what stays true as the range grows. A brand or a product line is one record
here, never a code change.
"""
from odoo import api, fields, models


class RetailSalesBrand(models.Model):
    _name = 'retail.sales.brand'
    _description = "Own brand"
    _order = 'sequence, id'

    name = fields.Char(required=True, translate=True)
    keywords = fields.Char(required=True,
                           help="Words in the True5 item name, separated by commas. Any one of them "
                                "makes the item part of this brand.")
    sequence = fields.Integer(default=10)
    active = fields.Boolean(default=True)

    def keyword_list(self):
        self.ensure_one()
        return [word.strip() for word in (self.keywords or '').split(',') if word.strip()]

    @api.model
    def active_brands(self):
        return [{'id': b.id, 'name': b.name, 'keywords': b.keyword_list()} for b in self.search([])
                if b.keyword_list()]
