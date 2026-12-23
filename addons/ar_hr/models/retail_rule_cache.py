"""The record rules that read who manages what are cached per user, and nothing here told the cache
when the answer changed.

Odoo keeps each user's evaluated rule domain (ir.rule._compute_domain) until a rule or a group
changes. The branch accountant's rules evaluate the scope of his own employee record, so after a
move he went on reading his old branch until the next restart. Clearing on the fields that answer
comes from keeps rule 10 true the moment HR makes the change.
"""
from odoo import api, models

DEPARTMENT_FIELDS = {'manager_id', 'parent_id', 'active', 'company_id'}
EMPLOYEE_FIELDS = {'user_id', 'department_id', 'parent_id', 'active', 'company_id'}


class HrDepartmentRuleCache(models.Model):
    _inherit = 'hr.department'

    @api.model_create_multi
    def create(self, vals_list):
        departments = super().create(vals_list)
        if any(DEPARTMENT_FIELDS & set(values) for values in vals_list):
            self.env.registry.clear_cache()
        return departments

    def write(self, vals):
        result = super().write(vals)
        if DEPARTMENT_FIELDS & set(vals):
            self.env.registry.clear_cache()
        return result


class HrEmployeeRuleCache(models.Model):
    _inherit = 'hr.employee'

    @api.model_create_multi
    def create(self, vals_list):
        employees = super().create(vals_list)
        if any(values.get('user_id') for values in vals_list):
            self.env.registry.clear_cache()
        return employees

    def write(self, vals):
        result = super().write(vals)
        if EMPLOYEE_FIELDS & set(vals):
            self.env.registry.clear_cache()
        return result
