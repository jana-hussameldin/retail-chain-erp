"""Every branch in the «الفروع» side panels, with 0 beside the ones that have nothing yet.

Odoo lists a panel's values from the records under the current filter: a branch with no payslip
yet this month was simply not there, and the rest came as the department tree -- «الفروع», then the
branches, then their sections. A model names its branch fields in _retail_branch_panel_fields,
and their panel lists the branches and head office instead, head office first and then by number,
each counting the records of its sections as well, the way clicking it filters them (child_of).

Read with the reader's own rights: a branch whose company is not ticked is not listed.
"""
from odoo import api, models
from odoo.fields import Domain


class Base(models.AbstractModel):
    _inherit = 'base'

    # The many2one fields to hr.department whose side panel lists the branches.
    _retail_branch_panel_fields = ()

    @api.model
    def search_panel_select_range(self, field_name, **kwargs):
        if field_name not in self._retail_branch_panel_fields:
            return super().search_panel_select_range(field_name, **kwargs)
        return self._retail_branch_panel_range(field_name, **kwargs)

    @api.model
    def _retail_branch_panel_range(self, field_name, **kwargs):
        branches = self.env['hr.department']._retail_panel_branches()
        values = [{'id': branch.id, 'display_name': branch.display_name, 'parent_id': False}
                  for branch in branches]
        if kwargs.get('enable_counters'):
            domain = Domain.AND([Domain(kwargs.get('search_domain') or []),
                                 Domain(kwargs.get('category_domain') or []),
                                 Domain(kwargs.get('filter_domain') or [])])
            counts = dict.fromkeys(branches.ids, 0)
            for department, count in self._read_group(domain, [field_name], ['__count']):
                if not department:
                    continue
                # The branch a section sits under: its own row, or the nearest one above it.
                for ancestor in reversed(department.sudo().parent_path.split('/')[:-1]):
                    if int(ancestor) in counts:
                        counts[int(ancestor)] += count
                        break
            for value in values:
                value['__count'] = counts[value['id']]
        # A parent field, so that picking a branch keeps filtering child_of; every row at the top.
        return {'parent_field': 'parent_id', 'values': values}


class HrDepartment(models.Model):
    _inherit = 'hr.department'

    @api.model
    def _retail_panel_branches(self):
        """The branches and head office a side panel lists for this reader, head office first."""
        Department = self.with_context(hierarchical_naming=False)
        branches = Department.search(self._retail_branches_domain())
        head_office = self.env.ref('hr.dep_administration', raise_if_not_found=False)

        def key(branch):
            number = branch.branch_number or ''
            return (branch != head_office, not number.isdecimal(),
                    int(number) if number.isdecimal() else 0, branch.name or '')
        return branches.sorted(key)
