"""An employee's own login is allowed their own branch.

WHY THIS EXISTS, AND WHAT IT PREVENTS
Splitting the branches into companies puts a second gate in front of every record. The existing
department rules were the first gate and still are: a role is held to the
branches it answers for. The company is now the second, and a user who holds neither their branch's
company nor any other sees NOTHING AT ALL -- not an error, not a warning, an empty list.

That failure was found the way it would have been found in production: eight tests that had
proved branch isolation for weeks went red together, all saying the same thing, that a real
login linked to a real branch employee could see zero of their own staff. The rule was
intact; the company was missing.

So linking an employee to a login grants that login the branch the employee actually works at.
It only ever ADDS, and only the one branch the person belongs to: it cannot hand somebody another
branch, and it cannot take one away. Anything wider than "your own branch" stays a deliberate
choice on the user form, which is the field this whole feature is about.
"""
import logging

from odoo import api, models

_logger = logging.getLogger(__name__)


class HrEmployee(models.Model):
    _inherit = 'hr.employee'

    def _retail_place_in_branch_company(self):
        """An employee belongs to the company of the branch they work at.

        Odoo defaults a new employee to the ACTIVE company, which for anyone administering the
        system is the parent. That is how a new hire at فرع مدينة نصر ends up on RETAIL: created
        correctly, in the right department, and invisible to their own branch, because every
        branch rule filters on company. Nothing raises and nothing warns -- the person is simply
        not in the list.

        The department is the source of truth for which branch somebody works at, so this aligns
        the company to it rather than trusting whatever the session happened to be pointing at.
        A department outside the branch tree keeps whatever it was given.
        """
        for employee in self:
            if not employee.department_id:
                continue
            company = employee.department_id._retail_owning_branch_company()
            if company and employee.company_id != company:
                # Written on the employee, not the version: hr.employee delegates to hr.version,
                # so the version travels with it and the two cannot drift apart.
                employee.sudo().company_id = company
                _logger.info("retail: %s placed in %s, the branch they work at",
                             employee.name, company.name)

    def _retail_place_at_branch_location(self):
        """Post an employee to the address and work location of the branch they belong to.

        Two things, from two sources that always agree because both are the branch:

        * The WORK ADDRESS follows the company -- `company_id.partner_id`, the branch as a legal
          entity, carrying its name and street. The company is what the multi-company selector at
          the top of the screen sets, so an employee created while فرع الجيزة is selected takes
          فرع الجيزة's address with nothing typed, even in the quick-create that has no
          department field. It was coming out as RETAIL, the group, which is the muddle the
          branch address is meant to end. The field is read-only on the form: it is an answer, not
          a choice, and the dropdown it replaced offered two partners per branch and every login
          besides.

        * The WORK LOCATION follows the department, the branch as a place, walking up from the
          section the person sits in -- the same source attendance reads, so the two never
          disagree about which branch this is. A department outside every branch keeps what it has.

        Both are related to hr.version, so writing them on the employee writes through to the
        version and the two cannot drift apart, the same care the company placement takes. Only
        written when they differ, so this cannot loop back through write.
        """
        for employee in self:
            values = {}
            company = employee.company_id
            if company and company.partner_id and employee.address_id != company.partner_id:
                values['address_id'] = company.partner_id.id
            if employee.department_id:
                location = employee.department_id._retail_owning_work_location()
                if location and employee.work_location_id != location:
                    values['work_location_id'] = location.id
            if values:
                employee.sudo().write(values)

    def _retail_place_work_contact_in_company(self):
        """Move each employee's work contact into the company the employee sits in.

        Odoo files a new contact under the company the employee had at that moment, which for a
        hire made from head office is the group company, the parent of every branch, so every
        branch could read every other branch's staff contacts: name, work email, work phone. A
        contact that is somebody's login, or that several employees share, stays where it is: a
        login's contact is visible to every internal user by design, and moving a shared one would
        take it away from the others.
        """
        moved = 0
        for employee in self.sudo().with_context(active_test=False):
            contact = employee.work_contact_id
            company = employee.company_id
            if not contact or not company or contact.company_id == company:
                continue
            if contact.user_ids or len(contact.employee_ids) > 1:
                continue
            contact.company_id = company
            moved += 1
        return moved

    def _retail_grant_own_branch_company(self, transferred=False):
        """Allow each linked user the company of the branch they work at.

        `transferred` is a move to another branch. For a login whose roles are all about one
        branch (house rule 10), the branch they left is then taken away as well, and they are
        moved out of it if they were standing in it: a team leader moved from A to B kept A,
        opened on A, and A's company-scoped rules went on showing him its staff and punches
. Only branches they no longer work for are taken:
        every company that is not a branch stays.
        Anyone whose role spans the branches is only ever added to, as before.
        """
        branch_companies = self.env['hr.department'].sudo().search(
            [('branch_company_id', '!=', False)]).mapped('branch_company_id')
        for employee in self:
            user = employee.user_id
            department = employee.department_id
            if not user or not department:
                continue
            # Walked, not read directly: a manager whose employee record sits in a section of
            # a branch works at that branch, and asking the section alone answers "no company".
            company = department._retail_owning_branch_company()
            # A department outside the branch tree, or a branch whose company nobody has created
            # yet, grants nothing. Silence here is right: there is no company to allow.
            if not company:
                continue

            values = {}
            commands = []
            if company not in user.company_ids:
                commands.append((4, company.id))
            left = self.env['res.company']
            if transferred and user._retail_holds_only_one_branch():
                left = (user.company_ids & branch_companies) \
                    - user._retail_own_branch_companies() - company
                commands += [(3, other.id) for other in left]
            if commands:
                values['company_ids'] = commands

            # Being ALLOWED a branch is not the same as STANDING in it, and the rules read the
            # second one: Odoo resolves company_ids in a domain against the active company, not
            # against everything the user may reach. So a manager allowed their branch but still
            # standing in the parent company sees an empty list, which is the whole failure this is
            # here to prevent, one step further along. Only moved when they are standing outside
            # every branch, which means they are on the default and have not chosen anything.
            # Somebody already looking at a branch is left where they put themselves -- unless the
            # branch they are looking at is the one just taken away from them.
            if user.company_id not in branch_companies or user.company_id in left:
                values['company_id'] = company.id

            if values:
                user.sudo().write(values)
                _logger.info("retail: %s now stands in %s, the branch they work at",
                             user.login, company.name)

    @api.model_create_multi
    def create(self, vals_list):
        employees = super().create(vals_list)
        employees._retail_place_in_branch_company()
        employees._retail_place_at_branch_location()
        employees._retail_place_work_contact_in_company()
        employees._retail_grant_own_branch_company()
        return employees

    def write(self, vals):
        result = super().write(vals)
        # Both fields matter: being given a login, and being moved to another branch. A transfer
        # that left the person unable to see their new branch would look exactly like the failure
        # this method exists to stop.
        if 'department_id' in vals:
            # A transfer moves the person to the new branch's company. Without this the record
            # keeps the old branch's company and disappears from both: the old branch's rule no
            # longer matches the department, the new branch's no longer matches the company.
            self._retail_place_in_branch_company()
        if {'department_id', 'company_id'} & vals.keys():
            # And to the new branch's door and address. company_id is here as well as
            # department_id because the work address follows the company, so setting the company
            # directly -- or the placement above doing it -- must refresh the address too. The
            # method only writes when a value differs, so the company_id it may itself have just
            # set does not loop back into here.
            self._retail_place_at_branch_location()
        if {'department_id', 'company_id', 'work_contact_id'} & vals.keys():
            self._retail_place_work_contact_in_company()
        if {'user_id', 'department_id'} & vals.keys():
            self._retail_grant_own_branch_company(transferred='department_id' in vals)
        return result
