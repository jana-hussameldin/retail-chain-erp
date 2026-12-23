from odoo import api, models


class HrDepartment(models.Model):
    """Let a transfer name the branch it is going to, which is never the branch you are in.

    hr.department carries Odoo's standard multi-company rule, `company_id in company_ids`, and
    every branch here is its own company with its own department. So the moment somebody picks a
    branch in the company switcher, the department list holds exactly one entry: theirs. That is
    right for "From Branch" and it is the whole problem for "To Branch" -- a transfer is by
    definition to somewhere else, and the destination list came up with nowhere to go.

    The rule cannot be relaxed to fix it: it is a global rule, so it ANDs with anything added
    beside it, and it belongs to hr rather than to us. What is done instead is narrower than the
    rule: one field, on one form, asks for the list of branches by name, and gets back nothing
    else about them.
    """
    _inherit = 'hr.department'

    @api.model
    def web_name_search(self, name, specification, domain=None, operator='ilike', limit=100):
        """The destination dropdown, answered across companies, as names and nothing else.

        web_name_search does two things -- name_search for the ids, then a read of display_name --
        and both are refused for another company's department, so the elevation has to cover the
        call rather than half of it.

        The specification is replaced rather than passed through: whatever the client asked for,
        what comes back is the id and the name. That is what a dropdown needs, and it means this
        cannot become a way to read a branch's other fields by asking nicely.

        Everything else about the field is unchanged. Saving the choice and displaying it later
        already work without any of this: Odoo evaluates a many2one's display_name as superuser by
        design, because the visibility of the value follows the record you are reading and not the
        record it points at.
        """
        if not self.env.context.get('retail_travel_destination'):
            return super().web_name_search(name, specification, domain, operator, limit)

        # Of the caller's domain only conditions on the id itself are kept -- the form's. Anything
        # else, searched as superuser, is an oracle: any logged-in user could ask and read the
        # answer from whether a name comes back.
        kept = [term for term in (domain or [])
                if isinstance(term, (list, tuple)) and len(term) == 3 and term[0] == 'id']
        branches = self.env['hr.department']._retail_branches_domain()
        return super(HrDepartment, self.sudo()).web_name_search(
            name, {'display_name': {}}, branches + kept, operator, limit)
