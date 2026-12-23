"""Which branches a user is allowed, chosen as branches rather than as companies.

WHY THIS IS COMPUTED FROM company_ids AND NOT STORED BESIDE IT
Odoo already decides what a user may see from res.users.company_ids, and every multi-company
record rule in the system reads that field. A second stored list of branches would be a second
answer to "what is this person allowed", and the two would drift the first time anybody edited
the wrong one -- which is the same reason there is no ar.branch model beside hr.department.

So company_ids stays the single source of truth and this is a window onto it: reading it maps
companies back to their branches, writing it maps branches to their companies. There is nothing
to keep in sync because there is only one thing.

WHAT THE USER ASKED FOR, AND WHY IT IS NOT A BOOLEAN
The request said a boolean, then described picking head office, or another branch, or BOTH. A
boolean has two states and the requirement has three, so it is a multi-select. That is also what
makes "both" mean what it should: two branches allowed, and the data of both visible together.
"""
from odoo import _, api, fields, models
from odoo.exceptions import ValidationError
from odoo.http import request


# Owner's rule: HR, the Operations Manager, and the CEO (Retail Chain's general manager) see every
# branch, always -- the role itself carries that, not a box ticked on their form. HR means every HR
# officer: hr.group_hr_manager holds nobody but admin here, and a new officer given only
# hr.group_hr_user saw no branch at all.
RETAIL_SEES_EVERY_BRANCH_GROUPS = (
    'hr.group_hr_user',
    'ar_hr.group_operations_manager',
    'ar_hr.group_ceo',
    'ar_hr.group_executive_viewer',
)

# House rule 10: these roles are about one branch, and whoever holds one sees nothing of any other.
# Named by xmlid because ar_payroll is not a dependency of this module.
RETAIL_ONE_BRANCH_GROUPS = (
    'ar_hr.group_team_leader',
    'ar_payroll.group_branch_accountant',
)

# Roles whose work spans the branches although they are not among the three above. Somebody who
# holds one keeps every branch they were given, whatever branch role they hold beside it.
RETAIL_SPANS_BRANCHES_GROUPS = RETAIL_SEES_EVERY_BRANCH_GROUPS + (
    'ar_hr.group_finance_manager',
    'ar_attendance.group_device_administrator',
    'base.group_erp_manager',
)


class ResUsers(models.Model):
    _inherit = 'res.users'

    branch_ids = fields.Many2many(
        'hr.department',
        string="Allowed Branches",
        compute='_compute_branch_ids',
        # An administrator with one branch ticked in the switcher may not read the other branches'
        # departments, and opening or saving a user allowed several was refused.
        compute_sudo=True,
        inverse='_inverse_branch_ids',
        # Not searchable and not stored on purpose: the stored truth is company_ids, and a search
        # here would invite a domain that reads this instead of the field the rules actually use.
        help="The branches this user may see. Choosing one shows that branch's data only; "
             "choosing several shows all of them together. This sets the user's allowed "
             "companies, which is what every access rule reads.",
    )
    branch_company_count = fields.Integer(
        string="Allowed Branches Count", compute='_compute_branch_ids', compute_sudo=True)

    @api.depends('company_ids')
    def _compute_branch_ids(self):
        departments = self.env['hr.department'].sudo().search(
            [('branch_company_id', '!=', False)])
        by_company = {d.branch_company_id.id: d.id for d in departments}
        for user in self:
            branch_ids = [by_company[c.id] for c in user.company_ids if c.id in by_company]
            user.branch_ids = [(6, 0, branch_ids)]
            user.branch_company_count = len(branch_ids)

    def _inverse_branch_ids(self):
        for user in self:
            companies = user.sudo().branch_ids.mapped('branch_company_id')
            if not companies:
                raise ValidationError(_(
                    "%(user)s must be allowed at least one branch. A user with none allowed can "
                    "see nothing at all, which reads as a broken account rather than as a "
                    "restricted one.", user=user.display_name))
            # Companies the user holds that are not branch companies -- the parent company, for
            # instance -- are kept. This field speaks about branches and must not silently drop
            # an access it does not describe.
            branch_companies = self.env['hr.department'].sudo().search(
                [('branch_company_id', '!=', False)]).mapped('branch_company_id')
            keep = user.company_ids - branch_companies
            allowed = companies | keep

            # Both fields in ONE write. Odoo checks that the active company is among the allowed
            # ones as part of writing company_ids, so setting the list first and fixing
            # company_id on the next line never gets that far: taking away the branch somebody
            # is currently standing in raised before the fix could run, with a message that does
            # not mention branches at all. One write means the constraint sees the final state.
            values = {'company_ids': [(6, 0, allowed.ids)]}
            if user.company_id not in allowed:
                values['company_id'] = companies[0].id
            user.sudo().write(values)

    def _retail_on_every_allowed_branch(self):
        """These users as an administrator handles them: a login's branches are read and saved
        whole, whichever branch the administrator has ticked in the switcher. Never wider than the branches the administrator is allowed."""
        if not self.env.user.has_group('base.group_erp_manager'):
            return self
        return self.with_context(allowed_company_ids=(
            self.env.company | self.env.user.company_ids).ids)

    def web_read(self, specification):
        return super(ResUsers, self._retail_on_every_allowed_branch()).web_read(specification)

    def web_save(self, vals, specification, next_id=None):
        return super(ResUsers, self._retail_on_every_allowed_branch()).web_save(
            vals, specification, next_id=next_id)

    # ------------------------------------------------------------------ the three roles that see everything

    def _on_webclient_bootstrap(self):
        """Open with every branch ticked for whoever sees every branch.

        The ticked companies live in the browser's `cids` cookie, and Odoo starts a browser with
        only the user's own company ticked: the owner opened his board on head office alone, with
        no branch chips and zeros everywhere, though all eleven were his. Set once per login: the
        switcher reloads the web client, and widening on every load undid a single branch picked
        there."""
        super()._on_webclient_bootstrap()
        if not request or not self._retail_sees_every_branch():
            return
        if request.session.get('retail_branches_widened'):
            return
        request.session['retail_branches_widened'] = True
        if '-' in (request.httprequest.cookies.get('cids') or ''):
            return
        others = (self.company_ids - self.company_id).sorted('id')
        if not others:
            return
        request.future_response.set_cookie(
            'cids', '-'.join(str(company.id) for company in self.company_id | others),
            max_age=365 * 24 * 60 * 60)

    def _retail_sees_every_branch(self):
        self.ensure_one()
        return any(self.has_group(xmlid) for xmlid in RETAIL_SEES_EVERY_BRANCH_GROUPS)

    def _retail_branch_rule_companies(self, active_ids):
        """The branch companies whose punches, days, terminals and rosters this user reads, for
        the record rules in branch_company_rules.xml: the ones ticked in the company switcher
        (`active_ids`, the rules' own company_ids), for everybody.

        and «خطأ في الوصول» on
        days of the month map. From an HR officer read every branch he was allowed
        whatever was ticked, on these models only: the map then listed a branch left unticked,
        and its day failed to open on the employee, whom Odoo's own rule reads through the
        ticked companies. One rule for every screen: what is ticked is what is read. HR still
        opens with every branch ticked (_on_webclient_bootstrap).
        """
        self.ensure_one()
        return active_ids

    def _retail_holds_only_one_branch(self):
        """Whether this login's roles are all about a single branch (house rule 10)."""
        self.ensure_one()
        return (any(self.has_group(xmlid) for xmlid in RETAIL_ONE_BRANCH_GROUPS)
                and not any(self.has_group(xmlid) for xmlid in RETAIL_SPANS_BRANCHES_GROUPS))

    def _retail_own_branch_companies(self):
        """The branch companies this login works for: the branch its employee record
        sits in. Empty when nothing on file says which."""
        self.ensure_one()
        companies = self.env['res.company']
        # Searched, not read off employee_ids: that field only lists the employees of the company
        # the session stands in, and a branch employee's record sits in their branch's company.
        employees = self.env['hr.employee'].sudo().search([('user_id', '=', self.id)])
        for department in employees.department_id:
            companies |= department._retail_owning_branch_company()
        return companies

    def _retail_widen_to_every_branch(self):
        """Whoever here holds one of the three roles is granted every branch company that exists.

        Run from two directions, deliberately, rather than assigned once: write below reaches a
        person the moment they are promoted into the role, and hr.department's own
        action_create_branch_company calls this again for everybody so a branch born afterwards
        still reaches somebody promoted before it existed. Same shape as _widen_existing_users,
        which this does not replace -- that one is the one-time move onto branch companies in the
        first place, this is the standing rule for who is never narrowed by growth.
        """
        branch_companies = self.env['hr.department'].sudo().search(
            [('branch_company_id', '!=', False)]).mapped('branch_company_id')
        if not branch_companies:
            return
        for user in self:
            if not user._retail_sees_every_branch():
                continue
            missing = branch_companies - user.sudo().company_ids
            if missing:
                user.sudo().write({'company_ids': [(4, company.id) for company in missing]})

    @api.model_create_multi
    def create(self, vals_list):
        users = super().create(vals_list)
        users._retail_widen_to_every_branch()
        return users

    def write(self, vals):
        # Only when the roles themselves could have changed -- checking on every write (a login
        # timestamp, a password) would search hr.department on every request for no reason.
        if 'group_ids' not in vals:
            return super().write(vals)
        # Only somebody who has just GAINED such a role. Narrowing an HR officer to one branch
        # writes company_ids, Odoo answers by writing group_ids itself (the multi-company group),
        # and widening on every group write undid the narrowing in the same breath.
        before = {user.id: user._retail_sees_every_branch() for user in self}
        result = super().write(vals)
        self.filtered(lambda user: not before[user.id])._retail_widen_to_every_branch()
        return result
