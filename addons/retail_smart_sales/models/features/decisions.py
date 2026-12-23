"""Everything waiting on the administrator, in one place: the review board's cards, the families matched by name, the items of one name to merge and
the competitor products to link. Each card opens its own list, each row its own decision. Read from
this database, not the mirror, and never kept: a decision taken must leave the page at once.
"""
from odoo import models

from ..core.sections import _column, _kpi, _num, _table

WAITING_ROWS = 40


def _form(model, record):
    return {'type': 'ir.actions.act_window', 'res_model': model, 'res_id': record.id,
            'views': [[False, 'form']], 'target': 'current'}


class RetailSmartSalesDecisions(models.AbstractModel):
    _inherit = 'retail.smart.sales'

    def _page_decisions(self, cur, p, stores, names):
        _ = self.env._
        Review = self.env['retail.sales.review'].sudo()
        kinds = (
            ('families', 'retail.sales.family', _("Product families"), 'retail_smart_sales.action_retail_sales_family',
             lambda r: r.name),
            ('merges', 'retail.sales.merge', _("Items of one name to merge"), 'retail_smart_sales.action_retail_sales_merge',
             lambda r: r.name),
            ('links', 'retail.sales.market.link', _("Competitor links"),
             'retail_smart_sales.action_retail_sales_market_link',
             lambda r: f"{r.our_name} ↔ {r.their_name} ({r.competitor_name})"),
        )
        kpis = [_kpi('review', _("Cards to review"), Review.search_count([('state', '=', 'todo')]), kind='int',
                     sub=_("the review board: control and reorder"))]
        kpis[0]['action'] = 'retail_smart_sales.action_retail_sales_review'
        rows = []
        for key, model, label, action, title in kinds:
            waiting = self.env[model].sudo().search([('state', '=', 'pending'), ('still_found', '=', True)])
            kpi = _kpi(key, label, len(waiting), kind='int', tone='warn' if waiting else 'good',
                       sub=_("waiting for approve or reject"))
            kpi['action'] = action
            kpis.append(kpi)
            rows += [{'kind': label, 'name': title(r), 'sales': _num(r.sales, 0), 'action': _form(model, r)}
                     for r in waiting]
        rows.sort(key=lambda r: -(r['sales'] or 0))
        return {'kpis': kpis, 'sections': [_table('waiting', _("Waiting for you, the most sold first"), [
            _column('kind', _("Decision"), 'badge'), _column('name', _("What"), 'text'),
            _column('sales', _("Sales in the last 30 days"), 'amount'),
        ], rows[:WAITING_ROWS], sub=_("a row opens it: approve, reject, or put it back to waiting"),
            empty=_("Nothing is waiting for you."))]}
