"""A page of the screen from its parts.

A part is what used to be a page: `_page_<part>` and its advisor rules (`_advise_<part>`). Each part
is built and advised on its own, as before, so a rule still reads the figures it was written for,
and the page then takes each part's cards and sections as PARTS in core/model.py lists them. A card
two parts both send under one key and with different figures keeps both, the later one under the
part's name; the same card twice is shown once.

The parts a user may not open (core/access.py) are left out of the page, not hidden by the client:
marketing opens the discounts page and sees its offers only.
"""
from odoo import models

from .model import HOST, TABS, parts_of
from .sections import _notes

# The parts that read the owner part's figures, built once for the page.
READS_OWNER = ('summary', 'scorecard')
# A page's drawings show the figures of this part of it: a user who may not open the part does not
# get them (marketing on the items page sees the movers, not the best sellers' podium).
CHARTED = {'items': 'items'}


class RetailSmartSalesCompose(models.AbstractModel):
    _inherit = 'retail.smart.sales'

    def _tab_labels(self):
        _ = self.env._
        return {'offers': _("Offers"), 'cashiers': _("Cashiers' discounts"),
                'points': _("Every price under the price of the day"),
                'items': _("Products"), 'depts': _("Departments"), 'branches': _("Branches ranked"),
                'own': _("Our products"), 'compare': _("The comparison"), 'links': _("Their products and ours"),
                'market_offers': _("Competitors' offers"), 'details': _("The tables")}

    def _compose(self, page, cur, p, stores, names, part=None):
        """The page `page` as the screen draws it: its parts' cards and sections, Zaki's notes on
        all of them, and its tabs. With `part`, that part whole and alone."""
        scope = self._page_scope(cur, page, p)
        built, notes = {}, []
        parts = ((part, None, None),) if part else parts_of(page)
        for name, cards, sections in parts:
            if not self._may_open_part(name):
                continue
            extra = {'owner': built['owner'][0]} if name in READS_OWNER and 'owner' in built else {}
            data = self._part(name, cur, p, stores, names, **extra)
            data.update(scope)
            # Stripped before the advisor reads it as well as after: a rule never speaks about a
            # figure this user may not see.
            data = self._for_viewer(data)
            built[name] = (data, cards, sections)
            notes += self._page_advice(name, data)
        merge = getattr(self, '_merge_' + page, None) if len(built) > 1 else None
        page_data = merge(built) if merge else self._merged(built)
        page_data.update(scope)
        page_data['notes'] = self._ordered_notes(notes)
        page_data = self._hosted(self._with_advice(page, page_data))
        # The drawings (features/charts.py) are the screen's: the paper and the advisor's sweep read
        # the parts alone, and never wait for them.
        charts = getattr(self, '_charts_' + page, None)
        if charts and not part and self._may_open_part(CHARTED.get(page, page)):
            page_data = charts(cur, p, stores, names, page_data)
        page_data['tabs'] = self._tabs(page, page_data)
        return self._for_viewer(page_data)

    def _merged(self, built):
        kpis, sections, keys = [], [], set()
        for part, (data, cards, wanted) in built.items():
            for kpi in data['kpis']:
                if cards is not None and kpi['key'] not in cards:
                    continue
                same = next((k for k in kpis if k['key'] == kpi['key']), None)
                if same and {k: v for k, v in same.items() if k != 'part'} == kpi:
                    continue
                kpis.append({**kpi, 'key': f"{part}_{kpi['key']}", 'part': part} if same else {**kpi, 'part': part})
            for section in data['sections']:
                if (wanted is not None and section['key'] not in wanted) or section['key'] in keys:
                    continue
                keys.add(section['key'])
                sections.append({**section, 'part': part})
        rest = {k: v for data, _c, _s in built.values() for k, v in data.items() if k not in ('kpis', 'sections')}
        return {**rest, 'kpis': kpis, 'sections': sections}

    def _tabs(self, page, data):
        """[{'id', 'label'}], and each section and card marked with its tab; [] on a page without."""
        if page not in TABS:
            return []
        labels = self._tab_labels()
        tab_of = {key: tab for tab, keys in TABS[page] for key in keys}
        by_part = {}
        for section in data['sections']:
            section['tab'] = tab_of.get(section['key'])
            by_part.setdefault(section.get('part'), set()).add(section['tab'])
        for kpi in data['kpis']:
            tabs = by_part.get(kpi.get('part'), {None})
            # A card its page put under a tab stays there.
            kpi['tab'] = kpi.get('tab') or (next(iter(tabs)) if len(tabs) == 1 else None)
        shown = {s['tab'] for s in data['sections']}
        return [{'id': tab, 'label': labels[tab]} for tab, _keys in TABS[page] if tab in shown]

    def _hosted(self, value):
        """`value` with every link to a part turned into a link to the page that shows it."""
        if isinstance(value, dict):
            return {k: (HOST.get(v, v) if k == 'page' and isinstance(v, str) else self._hosted(v))
                    for k, v in value.items()}
        if isinstance(value, list):
            return [self._hosted(v) for v in value]
        return value
