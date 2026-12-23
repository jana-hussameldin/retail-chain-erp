from odoo import fields, models
from odoo.exceptions import UserError
from odoo.tools.translate import _


class HrJob(models.Model):
    """The job positions, plus a way to ask which of them are actually held by anybody.

    The jobs all live on the parent company, so left alone every branch is offered the whole
    group's list -- CCO, HR, IT and داتا انتري next to كاشير and جزار -- and a position nobody
    holds is a filter that can only ever return nothing.

    The question has to be answered on the server. A searchpanel filter domain is evaluated in the
    browser against an evaluation context that is `{}` plus **the panel's own category fields**
    (`web/static/src/search/search_model.js`, `_fetchFilter`): `company_id` is available there
    because the panel has a company category, and nothing else is -- naming `allowed_company_ids`
    threw and took the whole employee view down with an Owl error. So the view passes the one name
    it has and this field does the rest.
    """

    _inherit = 'hr.job'

    # Not a Many2one on purpose: this is a search handle, not a value any record has. It carries a
    # res.company id, and reading it always gives 0 -- the panel only ever searches on it. Keeping
    # it an Integer also keeps `= False` (the panel's "no branch picked" state) arriving at the
    # search method as written, instead of being rewritten the way a relational leaf can be.
    held_by_employees_of = fields.Integer(
        string="Held by employees of",
        compute='_compute_held_by_employees_of',
        search='_search_held_by_employees_of',
        help="Search handle: the company whose staff hold this position. Searching it for a company"
             " gives that branch's positions; searching it for nothing gives the positions held"
             " anywhere the reader can see.",
    )

    def _compute_held_by_employees_of(self):
        self.held_by_employees_of = 0

    def _search_held_by_employees_of(self, operator, value):
        if operator not in ('=', 'in'):
            raise UserError(_("This field can only be searched for a company."))
        # Odoo 19 rewrites `('field', '=', 5)` into `in` over an OrderedSet before the search
        # method sees it, so the value arrives as a collection that is neither a list nor a tuple.
        # Testing for one shape and treating everything else as a single id put that set inside a
        # domain and blew up with "unhashable type: 'OrderedSet'". Check bool before int: True is
        # an int in Python, and the panel's "nothing picked" value is False.
        if isinstance(value, bool) or value is None:
            company_ids = []
        elif isinstance(value, int):
            company_ids = [value]
        else:
            company_ids = [v for v in value if v]
        if not company_ids:
            # No branch picked in the panel: fall back to everything the reader has selected, so
            # the list is still "positions somebody holds" rather than every position on file.
            company_ids = self.env.companies.ids
        # `employee_ids` is active-filtered, so a position whose staff have all been archived stops
        # being offered too.
        return [('employee_ids.company_id', 'in', company_ids)]
