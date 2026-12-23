import logging

from odoo import api, fields, models
from odoo.addons.ar_hr import org_chart

_logger = logging.getLogger(__name__)


class ResUsers(models.Model):
    """Odoo's onboarding tour, off for everybody.

    web_tour switches it on for any administrator of a database without demo data -- which is
    exactly this production database -- and it then draws a guided tour over the first screen of
    Recruitment, Time Off and Discuss. The owner took the Recruitment one for the app refusing to
    open. Nobody here is being onboarded to Odoo itself, so there is nothing for it to teach.
    """
    _inherit = 'res.users'

    def _compute_tour_enabled(self):
        for user in self:
            user.tour_enabled = False

    # The badge is the number on the fingerprint terminals, and the PIN unlocks a kiosk. Odoo lets
    # everybody write both on their own preferences, and a badge written there enrols the writer on
    # the terminal that number scans on: any employee could take over another person's scans. Only
    # HR gives out a terminal number.
    @property
    def SELF_WRITEABLE_FIELDS(self):
        return [name for name in super().SELF_WRITEABLE_FIELDS if name not in ('barcode', 'pin')]

    # What Zaki calls the reader on the Smart Sales and HR pages.
    retail_zaki_name = fields.Char(
        string="Zaki calls them",
        help="How Zaki greets this user on the Smart Sales and HR pages, title included (for "
             "example \"Mr. Amr\"). Empty: \"Mr.\" and the first name.")

    @api.model
    def _retail_zaki_name(self):
        """What Zaki calls the current user: the name set on the user, or Mr. and the first name."""
        user = self.env.user.sudo()
        if user.retail_zaki_name:
            return user.retail_zaki_name.strip()
        first = (user.name or "").split()
        return self.env._("Mr. %(name)s", name=first[0]) if first else ""

    # Every account reads Cairo time: a time on screen is shown in the account's own timezone, and
    # one left empty read three hours off -- a scan at 6:40 pm showed as 3:40. A new account starts
    # on Cairo; one somebody sets otherwise keeps their choice.
    CAIRO = 'Africa/Cairo'

    @api.model_create_multi
    def create(self, vals_list):
        for vals in vals_list:
            if not vals.get('tz'):
                vals['tz'] = self.CAIRO
        return super().create(vals_list)

    @api.model
    def _retail_set_cairo_time(self):
        """Every account that exists on Cairo time, once (marker): an account changed later
        keeps the change on upgrade."""
        marker = 'ar_hr.cairo_time_set'
        params = self.env['ir.config_parameter'].sudo()
        if params.get_param(marker):
            return
        users = self.sudo().with_context(active_test=False).search([('tz', '!=', self.CAIRO)])
        users.write({'tz': self.CAIRO})
        _logger.info("ar_hr: %s account(s) set to Cairo time", len(users))
        params.set_param(marker, '1')

    @api.model
    def _retail_close_password_reset(self):
        """Switch off "forgot your password", once.

        The page answered "no account for this login" to a wrong guess, so anybody could find
        out which logins exist, and could send every member of staff reset emails without end.
        HR sets a password by hand when somebody forgets one. Once: if the owner switches it back
        on later, an upgrade leaves it on."""
        marker = 'ar_hr.password_reset_closed'
        params = self.env['ir.config_parameter'].sudo()
        if params.get_param(marker):
            return
        params.set_param('auth_signup.reset_password', 'False')
        params.set_param('auth_signup.invitation_scope', 'b2b')
        params.set_param(marker, '1')

    @api.model
    def _retail_drop_oca_payroll_user(self):
        """Take OCA's "Payroll: Officer" off every HR officer but the administrator, once.

        One officer held it by hand, and it implies hr.group_hr_manager: she
        could delete employees and edit grades, which none of the other four could. Every HR
        officer already runs payroll through ar_payroll.group_payroll_officer, so the five end up
        identical and nobody loses the payroll screens."""
        marker = 'ar_hr.oca_payroll_user_dropped'
        params = self.env['ir.config_parameter'].sudo()
        if params.get_param(marker):
            return
        oca = self.env.ref('payroll.group_payroll_user', raise_if_not_found=False)
        hr = self.env.ref('hr.group_hr_user')
        if oca:
            for user in oca.sudo().user_ids.filtered(
                    lambda u: not u._is_system() and hr in u.all_group_ids):
                user.sudo().write({'group_ids': [(3, oca.id)]})
        params.set_param(marker, '1')

    @api.model
    def _retail_grant_admin_full_access(self):
        """The Administrator holds every umbrella business group.

        Admin's own Settings role does not imply HR Manager, CEO, Finance Manager or Operations
        Manager, so the dashboard cards silently read "no access" and half the menus disappear
        for the very user who is meant to see everything. Fixed by adding admin to those groups
        by name here rather than leaving each installer to remember to do it by hand.

        The BRANCH-SCOPED groups (branch accountant, team leader) are left
        OUT on purpose: their record rules narrow reads to one branch, and adding admin to any of
        them would silently take away the very access this file grants.
        """
        admin = self.env.ref('base.user_admin', raise_if_not_found=False)
        if not admin:
            return
        groups = []
        for xmlid in (
            'hr.group_hr_manager',
            'ar_hr.group_ceo',
            'ar_hr.group_finance_manager',
            'ar_hr.group_operations_manager',
            'payroll.group_payroll_manager',
            # Recruitment umbrella -- installed alongside ar_recruitment on this project.
            'hr_recruitment.group_hr_recruitment_manager',
            # Discuss and Tasks are opened to this group alone (retail_chat.py), and the
            # administrator saw neither.
            'ar_hr.group_chat',
            # For admin. The terminals' secrets, payroll officer, both expense signatures, and
            # Odoo's own Time Off and Attendance managers. Each looked up by xmlid, so a module
            # installed later is picked up by the next upgrade. Watch-only and the executive viewer
            # stay out: the first refuses every approval, and the second adds nothing the groups
            # above do not.
            'ar_attendance.group_device_administrator',
            'ar_payroll.group_payroll_officer',
            'ar_expense_approval.group_expense_approver',
            'ar_expense_approval.group_expense_approver_gm',
            'hr_holidays.group_hr_holidays_manager',
            'hr_attendance.group_hr_attendance_manager',
        ):
            group = self.env.ref(xmlid, raise_if_not_found=False)
            if group:
                groups.append(group.id)
        if groups:
            admin.sudo().write({'group_ids': [(4, gid) for gid in groups]})
        # The branch-scoped roles narrow whoever holds them to one branch. Given to admin by hand on
        # production, they were taken off at the owner's word -- once, so a role he gives his own
        # account again afterwards stays his decision.
        marker = 'ar_hr.admin_scoped_roles_removed'
        parameters = self.env['ir.config_parameter'].sudo()
        if not parameters.get_param(marker):
            scoped = [self.env.ref(xmlid, raise_if_not_found=False) for xmlid in (
                'ar_payroll.group_branch_accountant', 'ar_hr.group_team_leader')]
            admin.sudo().write({'group_ids': [(3, group.id) for group in scoped if group]})
            parameters.set_param(marker, '1')

    # HR officers who had been put in the General Manager group -- that group approves payslips,
    # penalties and wage changes.
    HR_NOT_MANAGEMENT_LOGINS = org_chart.HR_NOT_MANAGEMENT_LOGINS

    @api.model
    def _retail_settle_admin_rights(self):
        """The system's administrator rights are the administrator's alone, on the admin login he tests and
        creates the accounts with; and an HR officer is not management.

        Once, by marker: whoever the administrator makes administrator afterwards is his own decision and an
        upgrade must not take it back."""
        marker = 'ar_hr.admin_rights_settled'
        parameters = self.env['ir.config_parameter'].sudo()
        if parameters.get_param(marker):
            return
        admin = self.env.ref('base.user_admin', raise_if_not_found=False)
        Users = self.sudo().with_context(active_test=False)
        internal = self.env.ref('base.group_user')
        for xmlid in ('base.group_system', 'base.group_erp_manager'):
            group = self.env.ref(xmlid, raise_if_not_found=False)
            if not group:
                continue
            others = group.sudo().user_ids.filtered(
                lambda user: user != admin and not user._is_superuser() and not user.share)
            # Internal user kept explicitly: an account that was internal only through the
            # Settings role turned into a portal user when the role went.
            others.write({'group_ids': [(3, group.id), (4, internal.id)]})
        ceo = self.env.ref('ar_hr.group_ceo', raise_if_not_found=False)
        hr = self.env.ref('hr.group_hr_user', raise_if_not_found=False)
        if ceo and hr:
            Users.search([('login', 'in', self.HR_NOT_MANAGEMENT_LOGINS)]).write(
                {'group_ids': [(3, ceo.id), (4, hr.id)]})
        parameters.set_param(marker, fields.Date.context_today(self).isoformat())

    @api.model
    def _retail_turn_off_onboarding_tour(self):
        # tour_enabled is stored, so the compute above only reaches users created from now on.
        self.sudo().with_context(active_test=False).search(
            [('tour_enabled', '=', True)]).write({'tour_enabled': False})

    # The owner, at the top of the organisation chart. Created without an e-mail or a password, so
    # nobody can sign in as him until those are set. Every login the owner's account has had:
    # renamed to the company's form, the old one no longer matched, and the next upgrade created him
    # a second account and employee.
    OWNER_LOGINS = (org_chart.OWNER_LOGIN,) + org_chart.OWNER_LEGACY_LOGINS
    OWNER_LOGIN = org_chart.OWNER_LOGIN
    OWNER_NAME = org_chart.OWNER_NAME
    OWNER_TITLE = org_chart.OWNER_TITLE
    OWNER_REPORTS = org_chart.CCO   # the chart's top until now, who reports to the owner from here on

    @api.model
    def _retail_create_owner_account(self):
        Users = self.sudo().with_context(active_test=False, no_reset_password=True)
        marker = 'ar_hr.owner_account_created'
        parameters = self.env['ir.config_parameter'].sudo()
        user = Users.search([('login', 'in', self.OWNER_LOGINS)], order='id', limit=1)
        if not user and parameters.get_param(marker):
            # Made once already: a missing account now is somebody's decision, not a gap to fill.
            return
        user = user or Users.create({
            'login': self.OWNER_LOGIN, 'name': self.OWNER_NAME,
            'group_ids': [(6, 0, [self.env.ref('base.group_user').id,
                                  self.env.ref('ar_hr.group_ceo').id])]})
        Employee = self.env['hr.employee'].sudo().with_context(active_test=False)
        owner = Employee.search([('user_id', '=', user.id)], limit=1)
        reports = Employee.search([('name', '=', self.OWNER_REPORTS)], limit=1)
        if not owner:
            owner = Employee.create({
                'name': self.OWNER_NAME, 'job_title': self.OWNER_TITLE, 'user_id': user.id,
                'department_id': reports.department_id.id,
                'company_id': (reports.company_id or self.env.ref('base.main_company')).id})
        if reports and not reports.parent_id:
            reports.parent_id = owner
        parameters.set_param(marker, '1')

    # The people the lists and counts leave out. The owner is found by his login; the other two by
    # name, as HR spells them. In the order the Senior Management list shows them, after the owner.
    EXECUTIVE_NAMES = org_chart.EXECUTIVES

    EXECUTIVES_MARKED = 'ar_hr.executives_marked'
    # The names that have already found their person, kept apart from who is flagged today: HR
    # correcting a flagged person's spelling must not send that name looking for somebody new.
    EXECUTIVES_FOUND = 'ar_hr.executives_found'

    @api.model
    def _retail_mark_executives(self):
        """Flag senior management on their employee records, on each upgrade until every name has
        found its one person, then never again. A name that matches nobody or more than one
        person is logged and left alone."""
        parameters = self.env['ir.config_parameter'].sudo()
        if parameters.get_param(self.EXECUTIVES_MARKED):
            return
        Employee = self.env['hr.employee'].sudo().with_context(active_test=False)
        # Done on an earlier upgrade once every name has its flagged person. Stop there for good:
        # the people already flagged drop out of the unflagged search below, so the same name on a
        # new hire would be its only match -- and the flag takes a person off the lists, the counts
        # and payroll.
        flagged = {self._retail_name_key(e.name)
                   for e in Employee.search([('retail_is_executive', '=', True)])}
        done = flagged | set(filter(None, (parameters.get_param(self.EXECUTIVES_FOUND) or '')
                                    .split('|')))
        if {self._retail_name_key(n) for n in self.EXECUTIVE_NAMES} <= done:
            parameters.set_param(self.EXECUTIVES_MARKED, '1')
            return
        owner_user = self.sudo().with_context(active_test=False).search(
            [('login', 'in', self.OWNER_LOGINS)], order='id', limit=1)
        found = Employee.search([('user_id', '=', owner_user.id)], limit=1) if owner_user \
            else Employee
        # A name that has its person is never searched again, whether or not the other one ever
        # resolves: its only unflagged match would be a new hire of the same name.
        keys = {self._retail_name_key(name): name for name in self.EXECUTIVE_NAMES
                if self._retail_name_key(name) not in done}
        matches = {}
        for employee in Employee.search([('retail_is_executive', '=', False)]):
            name = keys.get(self._retail_name_key(employee.name))
            if name:
                matches.setdefault(name, Employee)
                matches[name] |= employee
        for name, people in matches.items():
            if len(people) == 1:
                found |= people
                done.add(self._retail_name_key(name))
            else:
                _logger.warning("Senior management: %s matches %d employees; skipped.",
                                name, len(people))
        found.filtered(lambda e: not e.retail_is_executive).write(
            {'retail_is_executive': True})
        self._retail_rank_executives()
        parameters.set_param(self.EXECUTIVES_FOUND, '|'.join(sorted(
            key for key in done if key in {self._retail_name_key(n)
                                           for n in self.EXECUTIVE_NAMES})))

    @api.model
    def _retail_rank_executives(self):
        """The owner first, then EXECUTIVE_NAMES in order; anybody else flagged after them."""
        Employee = self.env['hr.employee'].sudo().with_context(active_test=False)
        owner_users = self.sudo().with_context(active_test=False).search(
            [('login', 'in', self.OWNER_LOGINS)])
        ranks = {self._retail_name_key(name): rank
                 for rank, name in enumerate(self.EXECUTIVE_NAMES, start=1)}
        for employee in Employee.search([('retail_is_executive', '=', True)]):
            rank = 0 if employee.user_id in owner_users else ranks.get(
                self._retail_name_key(employee.name), len(ranks) + 1)
            if employee.retail_executive_rank != rank:
                employee.retail_executive_rank = rank

    # The chain under the owner: each name reports to the one before it, and HR reports to the last.
    # These are the people who may book a violation to a shift supervisor.
    MANAGEMENT_CHAIN = org_chart.MANAGEMENT_CHAIN
    MANAGEMENT_CHAIN_DONE = 'ar_hr.management_chain_wired'

    @staticmethod
    def _retail_name_key(name):
        # The same person is spelled with ى or ي, أ or ا, ة or ه across HR's sheets.
        table = str.maketrans({'ى': 'ي', 'أ': 'ا', 'إ': 'ا', 'آ': 'ا', 'ة': 'ه', 'ئ': 'ي'})
        return ' '.join((name or '').translate(table).split())

    @api.model
    def _retail_wire_management_chain(self):
        """Owner -> هشام نبيل -> هاني فؤاد -> وائل منير -> HR, once.

        Once, behind a marker, because a later change of manager by HR is a decision this must
        not undo on the next upgrade. A name that matches nobody, or more than one person, is
        skipped and logged rather than guessed; the marker is only set once every link is made.
        """
        Param = self.env['ir.config_parameter'].sudo()
        if Param.get_param(self.MANAGEMENT_CHAIN_DONE):
            return
        Employee = self.env['hr.employee'].sudo().with_context(active_test=False)
        everyone = Employee.search([])
        by_key = {}
        for employee in everyone:
            by_key.setdefault(self._retail_name_key(employee.name), []).append(employee)
        owner_user = self.sudo().with_context(active_test=False).search(
            [('login', 'in', self.OWNER_LOGINS)], order='id', limit=1)
        chain = [Employee.search([('user_id', '=', owner_user.id)], limit=1)] if owner_user \
            else [Employee.browse()]
        complete = bool(chain[0])
        for name in self.MANAGEMENT_CHAIN:
            found = by_key.get(self._retail_name_key(name), [])
            if len(found) != 1:
                _logger.warning("Management chain: %s matches %d employees; link skipped.",
                                name, len(found))
                complete = False
                chain.append(Employee.browse())
                continue
            chain.append(found[0])
        for boss, employee in zip(chain, chain[1:]):
            if boss and employee:
                employee.parent_id = boss
        wael = chain[-1]
        if wael:
            hr_group = self.env.ref('hr.group_hr_user')
            hr_people = everyone.filtered(
                lambda e: e.user_id and hr_group in e.user_id.all_group_ids
                and not e.user_id._is_system() and e not in chain)
            hr_people.write({'parent_id': wael.id})
        if complete:
            Param.set_param(self.MANAGEMENT_CHAIN_DONE, '1')

    # ------------------------------------------------------------------ who this account is

    def _retail_own_employee(self):
        """The employee record for logging in as this person specifically, found the safe way.

        A plain res.users.employee_id is scoped to the user's currently active company, and a
        branch manager's own employee record lives in their branch's own company -- not
        necessarily the one active at the moment this is asked. An explicit, company-unscoped
        search is what every caller here actually means by "who is this".
        """
        self.ensure_one()
        return self.env['hr.employee'].sudo().search([('user_id', '=', self.id)], limit=1)
