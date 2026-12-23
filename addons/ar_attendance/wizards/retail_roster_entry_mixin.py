"""What the two roster entry screens share: who is asking, which branch, which week, and whose
order the rows record.

"Enter a Week" (HR's day-by-day grid) and "Assign Shifts" (by groups) write the same rows through
the same writer, so the answers to "may this person enter this branch", "whose people are offered"
and "whose order is it" must be the same on both. HR and the operations
manager enter every branch's roster; a branch has no login and enters nothing.

WHOSE ORDER IT IS
Whoever is signed in, and nobody is chosen: a list to pick from put one HR officer's name on what
another one entered. The rows carry the employee of that account; an account with no employee of its
own leaves the row's order empty rather than somebody else's, and the row's own author tells who.
"""
from datetime import timedelta

from odoo import _, api, fields, models
from odoo.exceptions import UserError

from odoo.addons.ar_hr.models.hr_employee import watch_only_employee_ids, without_watch_only


class RetailRosterEntryMixin(models.AbstractModel):
    _name = 'retail.roster.entry.mixin'
    _description = "Roster Entry: Who Asks and Whose Order"

    department_id = fields.Many2one(
        'hr.department', string="Branch", required=True,
        domain=lambda self: self._branch_domain(),
        default=lambda self: self._default_department(),
        help="Employees are offered from this branch and everything under it.")
    week_start = fields.Date(
        string="Week", required=True, default=lambda self: self._default_week_start(),
        help="Any date inside the week. It is snapped back to the Saturday, because the Grand "
             "Hyper working week runs Saturday to Thursday.")
    repeat_until = fields.Date(
        string="Repeat until",
        help="Leave empty to write this one week only. Set it and the same entry repeats week "
             "after week up to and including that date.")
    week_label = fields.Char(compute='_compute_week_label')
    overwrite = fields.Boolean(
        string="Replace existing entries", default=True,
        help="On, a day already rostered is updated. Off, it is left exactly as it is and only "
             "empty days are filled.")
    lock_override_reason = fields.Char(
        string="Reason (started week)",
        help="Only needed when this week's roster deadline has passed, 24 hours before the week "
             "begins: whoever changes it afterwards says why.")
    week_locked = fields.Boolean(
        compute='_compute_week_locked',
        help="The week's roster deadline has passed, so a change needs a reason.")

    ordered_by_user_id = fields.Many2one(
        'res.users', string="Ordered by", compute='_compute_ordered_by_user_id',
        help="Whose order this is: the account signed in.")
    branch_employee_ids = fields.Many2many(
        'hr.employee', compute='_compute_branch_employee_ids',
        help="Whom the screen may draw from.")

    # ------------------------------------------------------------------ who is asking

    @api.model
    def _may_enter_rosters(self):
        """HR or the operations manager, who enter every branch's roster. Read from the roster's
        own list so these screens and the lock they write through agree."""
        return any(self.env.user.has_group(g)
                   for g in self.env['retail.shift.roster']._override_groups)

    @api.model
    def _my_employee(self):
        return self.env.user._retail_own_employee()

    @api.model
    def _branch_domain(self):
        """Every real branch that works from a weekly roster, for whoever enters rosters.

        Used to stop short at "a child of الفروع", which offered a branch's own sections
        (تشغيل، كاشير، ...) alongside real branches to anyone who WAS HR. The shared definition
 is the one thing this and the dashboard's branch filter must agree on.
        Administration was on it too, and is not any more: a department on a fixed shift has no
        week to enter, and what was entered for it overrode its 9 to 5.
        """
        Department = self.env['hr.department']
        if not self._may_enter_rosters():
            return [('id', '=', False)]
        rostered = Department.sudo().search(
            Department._retail_branches_domain())._retail_weekly_roster()
        return [('id', 'in', rostered.ids)]

    @api.model
    def _default_department(self):
        branches = self.env['hr.department'].search(self._branch_domain())
        return branches if len(branches) == 1 else self.env['hr.department']

    @api.model
    def _default_week_start(self):
        """The first week whose roster is still open: the one being planned."""
        Roster = self.env['retail.shift.roster']
        week = Roster._snap_to_saturday(fields.Date.context_today(self))
        while Roster._retail_week_closed(week):
            week += timedelta(days=7)
        return week

    def _may_assign(self, department):
        # Seen by the view-only role as HR sees it, and changed by nobody holding it.
        if self.env.user.has_group('ar_view_only.group_view_only'):
            return False
        return bool(department) and self._may_enter_rosters()

    @api.constrains('department_id')
    def _check_may_enter(self):
        """Whoever enters no roster is told so in words rather than by the access error the
        roster rule would raise underneath."""
        if not self._may_enter_rosters():
            raise UserError(_("Shifts are assigned by HR or the operations manager."))

    @api.depends('week_start')
    def _compute_week_locked(self):
        Roster = self.env['retail.shift.roster']
        for wizard in self:
            wizard.week_locked = bool(wizard.week_start) and Roster._retail_week_closed(
                wizard.week_start)

    @api.depends('week_start', 'repeat_until')
    def _compute_week_label(self):
        Roster = self.env['retail.shift.roster']
        for wizard in self:
            if not wizard.week_start:
                wizard.week_label = ''
                continue
            start = Roster._snap_to_saturday(wizard.week_start)
            end = start + timedelta(days=6)
            if wizard.repeat_until and wizard.repeat_until > end:
                end = wizard.repeat_until
            wizard.week_label = _("%(start)s to %(end)s",
                                  start=start.strftime('%Y-%m-%d'),
                                  end=end.strftime('%Y-%m-%d'))

    # ------------------------------------------------------------------ whose people

    def _branch_employees(self, department):
        # sudo: an employee's department is HR's field, and the operations manager asks too. So
        # who is asking is checked first: the field's domain only filters the picker.
        Employee = self.env['hr.employee'].sudo()
        if not self._may_assign(department):
            return Employee.browse()
        return Employee.search(without_watch_only(
            self.env, [('department_id', 'child_of', department.id)]))

    @api.depends('department_id')
    def _compute_branch_employee_ids(self):
        for wizard in self:
            wizard.branch_employee_ids = wizard._branch_employees(wizard.department_id)

    # ------------------------------------------------------------------ whose order

    def _compute_ordered_by_user_id(self):
        self.ordered_by_user_id = self.env.user

    @api.model
    def _my_order(self):
        """The employee the rows record: the signed-in account's own, or nobody."""
        me = self._my_employee()
        return me.browse() if me.id in watch_only_employee_ids(self.env) else me
