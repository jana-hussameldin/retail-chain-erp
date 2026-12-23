"""A counter in the transaction's cache that every change the late-roster answer reads moves on,
so hr.department._retail_late_roster_weeks can keep its answer for the rest of the transaction
and still never serve one from before a write.

Plain overrides on the three models rather than a shared mixin: an abstract model put into
hr.employee's _inherit is reflected for every model built on hr.employee, which is far more than a
cache counter is worth."""
from odoo import api, models

from .hr_department import ROSTER_VERSION_KEY


def _bump(env):
    env.cr.cache[ROSTER_VERSION_KEY] = env.cr.cache.get(ROSTER_VERSION_KEY, 0) + 1


class RetailShiftRosterVersion(models.Model):
    _inherit = 'retail.shift.roster'

    @api.model_create_multi
    def create(self, vals_list):
        _bump(self.env)
        return super().create(vals_list)

    def write(self, vals):
        _bump(self.env)
        return super().write(vals)

    def unlink(self):
        _bump(self.env)
        return super().unlink()


class HrEmployeeRosterVersion(models.Model):
    _inherit = 'hr.employee'

    @api.model_create_multi
    def create(self, vals_list):
        _bump(self.env)
        return super().create(vals_list)

    def write(self, vals):
        _bump(self.env)
        return super().write(vals)

    def unlink(self):
        _bump(self.env)
        return super().unlink()


class HrDepartmentRosterVersion(models.Model):
    _inherit = 'hr.department'

    @api.model_create_multi
    def create(self, vals_list):
        _bump(self.env)
        return super().create(vals_list)

    def write(self, vals):
        _bump(self.env)
        return super().write(vals)

    def unlink(self):
        _bump(self.env)
        return super().unlink()
