from odoo import _, api, fields, models
from odoo.exceptions import UserError

# The roles this project defines, in the order somebody filling them would work through. A plain
# table rather than anything discovered dynamically: Odoo carries hundreds of groups, and the whole
# point of this screen is the ten that are OURS and that a person must be appointed to. Roles whose
# module is not installed on a given database are skipped rather than erroring -- they are still
# real roles, just not here yet. The payroll roles are not in this table: ar_payroll adds them
# through _retail_roles, because only it knows which of its groups is the real one.
RETAIL_ROLES = [
    ('hr.group_hr_manager', "HR Manager",
     "Everything in HR. First approval level for an advance above the cap."),
    ('hr.group_hr_user', "HR Officer",
     "Employee records and all attendance. Where payroll is installed, also runs payroll and "
     "reads wages."),
    ('ar_hr.group_finance_manager', "Finance Manager",
     "Reads wages company-wide. Second approval level for an advance above the cap."),
    ('ar_hr.group_ceo', "General Manager",
     "Reads everything including wages, writes nothing. Third and final approval level."),
    ('ar_hr.group_executive_viewer', "Senior Management Viewer",
     "Reads every detail the General Manager reads, payroll included. Approves nothing."),
    ('ar_hr.group_team_leader', "Team Leader",
     "Own direct reports, basic data only."),
    ('ar_hr.group_operations_manager', "Operations Manager",
     "Decides overtime, including the exceptions for branch managers, and approves travel "
     "between branches. One role: it was two groups until the duplication was removed."),
    ('ar_attendance.group_device_administrator', "Attendance Device Administrator",
     "Registers and maintains the fingerprint terminals. No employee data."),
]


class RetailRoleAssignWizard(models.TransientModel):
    """Appoint somebody to one of this system's roles, without going through Settings.

    WHY THIS EXISTS
    ---------------
    The roles are being filled one person at a time as HR supplies names, head office first. Doing
    that through Settings > Users means finding the user, opening the technical groups list, and
    picking one entry out of several hundred Odoo groups. It is slow, and it is wrong in a way
    nobody notices: appointing the wrong group means an approval silently never happens, and the
    request just sits there.

    This screen is the same list a person actually thinks in -- the ten roles Retail Chain has,
    what each one does, and whether anybody is in it yet.

    NOTHING IS STORED. The overview is rebuilt from the groups on every open, so it can never
    drift from the real membership; there is no second copy of the truth to keep in step.
    """
    _name = 'retail.role.assign.wizard'
    _description = 'Appoint Somebody to a Role'

    role = fields.Selection(
        selection='_role_selection', required=True,
        help="The role to appoint somebody to.")
    user_id = fields.Many2one(
        'res.users', string="Person", required=True,
        domain="[('share', '=', False)]",
        help="The internal user to appoint. If they have no Retail login yet, create the user "
             "first -- a role is held by a login, not by an employee record.")
    action = fields.Selection(
        [('add', "Appoint to this role"), ('remove', "Remove from this role")],
        required=True, default='add')

    role_description = fields.Char(compute='_compute_role_detail')
    role_holders = fields.Char(compute='_compute_role_detail', string="Currently held by")
    overview = fields.Text(compute='_compute_overview', string="All roles")

    @api.model
    def _retail_roles(self):
        """[(group xmlid, name, description)] in the order the screen lists them.

        Extended by the modules that own a role, so the screen offers the group that really
        carries it rather than a guess made from here.
        """
        return list(RETAIL_ROLES)

    @api.model
    def _role_selection(self):
        options = []
        for xmlid, name, _description in self._retail_roles():
            if self.env.ref(xmlid, raise_if_not_found=False):
                options.append((xmlid, name))
        return options

    @api.model
    def _role_holders(self, group):
        """Real people only.

        The base administrator and __system__ belong to almost everything by construction, so
        counting them would report a role as filled when nobody has actually been appointed --
        which is exactly the false reassurance this screen exists to prevent.
        """
        if not group:
            return self.env['res.users'].browse()
        return group.sudo().user_ids.filtered(
            lambda u: u.active and not u._is_system() and u.login != 'admin')

    @api.depends('role')
    def _compute_role_detail(self):
        descriptions = {x: d for x, _n, d in self._retail_roles()}
        for wizard in self:
            wizard.role_description = descriptions.get(wizard.role, '')
            group = self.env.ref(wizard.role, raise_if_not_found=False) if wizard.role else None
            people = self._role_holders(group)
            wizard.role_holders = ", ".join(people.mapped('name')) or _("nobody yet")

    @api.depends_context('lang')
    def _compute_overview(self):
        lines = []
        for xmlid, name, _description in self._retail_roles():
            group = self.env.ref(xmlid, raise_if_not_found=False)
            if not group:
                lines.append("  %-34s %s" % (name, _("(module not installed here)")))
                continue
            people = self._role_holders(group)
            lines.append("  %-34s %s" % (
                name, ", ".join(people.mapped('name')) or _("*** NOBODY APPOINTED ***")))
        text = "\n".join(lines)
        for wizard in self:
            wizard.overview = text

    def action_apply(self):
        self.ensure_one()
        if not self.env.user.has_group('base.group_system'):
            raise UserError(_(
                "Appointing somebody to a role changes what they can see and approve, so it is "
                "limited to an administrator."))

        group = self.env.ref(self.role, raise_if_not_found=False)
        if not group:
            raise UserError(_("That role does not exist on this database."))

        if self.action == 'add':
            if self.user_id in group.sudo().user_ids:
                raise UserError(_(
                    "%(who)s already holds that role.", who=self.user_id.name))
            # Through the user, not the group: res.users.write is where a role that spans every
            # branch is given every branch company, and a write on the group never reaches it.
            self.user_id.sudo().write({'group_ids': [(4, group.id)]})
            body = _("%(who)s appointed as %(role)s by %(by)s.",
                     who=self.user_id.name, role=dict(self._role_selection()).get(self.role),
                     by=self.env.user.name)
        else:
            if self.user_id not in group.sudo().user_ids:
                raise UserError(_(
                    "%(who)s does not hold that role.", who=self.user_id.name))
            self.user_id.sudo().write({'group_ids': [(3, group.id)]})
            body = _("%(who)s removed from %(role)s by %(by)s.",
                     who=self.user_id.name, role=dict(self._role_selection()).get(self.role),
                     by=self.env.user.name)

        # Logged on the partner rather than nowhere: "who gave this person the right to approve
        # salary advances, and when" has to be answerable later. res.users itself carries no
        # chatter in Odoo 19 -- only res.partner does -- so the log lives there.
        self.user_id.partner_id.sudo().message_post(body=body)

        return {
            'type': 'ir.actions.act_window',
            'name': _('Roles'),
            'res_model': 'retail.role.assign.wizard',
            'view_mode': 'form',
            'target': 'new',
            'context': {'default_role': self.role},
        }
