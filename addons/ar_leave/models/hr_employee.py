"""Who approves a leave request, routed the way an attendance permission already is.

hr_holidays' own leave_manager_id only ever looks at parent_id, which is right for head office and
wrong for a branch: nobody in a branch has a login, so a branch's leave is HR's, and its manager's
own is the General Manager's. hr.employee._retail_request_decider (ar_hr) is that routing,
already used for attendance permissions; this file only points hr_holidays' field at it.
"""
import logging

from odoo import api, models

_logger = logging.getLogger(__name__)


class HrEmployee(models.Model):
    _inherit = 'hr.employee'

    def _retail_leave_decider(self):
        """(user, to_hr): the one user who decides this person's leave, or HR in general.

        HR in general for whoever's requests go to HR, and also when the one person above them
        only watches: the General Manager reports to the CCO and the CCO to
        the owner, and neither of them approves anything or is asked to.
        """
        self.ensure_one()
        Users = self.env['res.users']
        me = self.sudo()
        general_managers = Users._retail_general_managers()
        # The GM's own leave is HR's whoever is recorded above him: nobody who approves sits there,
        # and the chain above him may be empty or not yet entered.
        if me.user_id and me.user_id in general_managers:
            return Users, True
        # A branch manager's own leave is the GM's, asked first so the requests-to-HR flag cannot
        # send it elsewhere, and by user so a GM with no employee record of his own is still the one
        # named.
        if self._retail_is_own_branch_manager() and general_managers:
            return general_managers.sorted('id')[:1], False
        if self._retail_requests_go_to_hr():
            return Users, True
        decider = self._retail_request_decider()
        user = decider.sudo().user_id if decider else Users
        if user and user._retail_is_watch_only():
            return Users, True
        return user, False

    def _retail_leave_goes_to_hr(self):
        return self._retail_leave_decider()[1]

    @api.model
    def _retail_reroute_leave(self):
        """Recompute every active employee's leave approver, on every upgrade.

        The field is stored and recomputes only when its own dependencies change, so a change to
        WHO decides or to who
        holds a role never reached the people already routed: a branch manager's leave kept going
        to his old manager and never reached the GM. Called from a data file outside noupdate.
        """
        employees = self.sudo().search([('active', '=', True)])
        if employees:
            employees._compute_leave_manager()
        responsible = self.env.ref(
            'hr_holidays.group_hr_holidays_responsible', raise_if_not_found=False)
        watch = self.env.ref('retail_dashboard.group_watch_only', raise_if_not_found=False)
        if responsible and watch:
            # Given the group back when they were somebody's approver; they are nobody's now.
            idle = responsible.sudo().user_ids.filtered(
                lambda u: u._retail_is_watch_only()) - employees.leave_manager_id
            if idle:
                idle.sudo().write({'group_ids': [(3, responsible.id)]})
        _logger.info("ar_leave: rerouted %s employee(s) to their leave approver", len(employees))
        return True

    # user_id: the GM's own leave is HR's by his login, so linking it after he was appointed has to
    # reroute it.
    @api.depends('department_id', 'parent_id', 'retail_requests_to_hr', 'user_id')
    def _compute_leave_manager(self):
        """Overrides hr_holidays' own compute rather than extending it: that one only reads
        parent_id, and branch staff's leave is HR's. See the module docstring.

        Whoever this names is also given hr_holidays' own "Time Off Approver" group, the way
        hr_holidays' write does when a person sets the field by hand -- assigning inside a
        compute does not go through write, so without this a newly named approver
        would be named here and still be refused by the record rule that reads that group.
        """
        responsible = self.env.ref(
            'hr_holidays.group_hr_holidays_responsible', raise_if_not_found=False)
        newly_responsible = self.env['res.users']
        for employee in self:
            user = employee._retail_leave_decider()[0]
            employee.leave_manager_id = user
            if user:
                newly_responsible |= user
        if responsible and newly_responsible:
            newly_responsible.sudo().write({'group_ids': [(4, responsible.id)]})


class ResUsers(models.Model):
    _inherit = 'res.users'

    @api.model
    def _retail_assign_general_manager(self):
        # A branch manager's leave is the GM's: appointing him changes the approver of people
        # whose own records did not change, so nothing stored would follow on its own.
        Param = self.env['ir.config_parameter'].sudo()
        before = Param.get_param(self.GENERAL_MANAGER_DONE)
        result = super()._retail_assign_general_manager()
        if not before and Param.get_param(self.GENERAL_MANAGER_DONE):
            self.env['hr.employee']._retail_reroute_leave()
        return result

    @api.model_create_multi
    def create(self, vals_list):
        users = super().create(vals_list)
        if users & self._retail_general_managers():
            self.env['hr.employee']._retail_reroute_leave()
        return users

    def write(self, vals):
        # Branch managers' leave_manager_id names the GM and is stored, and nothing on their own
        # records moves when somebody is appointed GM or stops being one -- so their leave kept
        # waiting on the old GM, or on nobody.
        if not {'group_ids', 'active'} & set(vals):
            return super().write(vals)
        before = self._retail_general_managers()
        result = super().write(vals)
        if self._retail_general_managers() != before:
            self.env['hr.employee']._retail_reroute_leave()
        return result


class ResGroups(models.Model):
    _inherit = 'res.groups'

    def write(self, vals):
        # The same appointment made from the group's side (ResUsers.write).
        if 'user_ids' not in vals:
            return super().write(vals)
        Users = self.env['res.users']
        before = Users._retail_general_managers()
        result = super().write(vals)
        if Users._retail_general_managers() != before:
            self.env['hr.employee']._retail_reroute_leave()
        return result
