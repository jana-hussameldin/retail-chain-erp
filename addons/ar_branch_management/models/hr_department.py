"""Give every branch its own company, and keep the branch as the thing that owns it.

WHAT THIS CHANGES ABOUT THE PROJECT
Until now this was one company with branches under one commercial registration, recorded as a
confirmed decision. That was reversed deliberately: each branch is now its own res.company, under
RETAIL as the parent, so a user can be allowed one branch, another, or both, and sees exactly
the data of the branches they hold.

WHAT IT DOES NOT CHANGE
The branch is still an hr.department. Seventeen models carry department_id, every attendance
record rule filters on it, and the branch policies, rosters, work locations, terminals and the
L-32 letters all hang off it. Introducing a separate branch model would have made a second
registry that can disagree with the first, and the reading that is wrong is the one somebody acts
on. hr.department already carries company_id; what was missing was the companies.

WHY THE COMPANIES ARE CREATED BY A FUNCTION AND NOT SEEDED IN XML
Branches keep being added -- two of the nine have not opened yet, and the count is expected to
grow. A <record> per branch would freeze the list at today's nine and a tenth branch would need a
code change, which is the failure this project already fixed once for work locations and again
for branch policies.
"""
import logging

from odoo import _, api, fields, models
from odoo.exceptions import UserError

_logger = logging.getLogger(__name__)

# That branch is called شبرا after its district, in every name the system shows. Only names change;
# its street address still names the street it is on.
RENAMED_BRANCH = ("شارع التحرير", "شبرا")
HEAD_OFFICE_COMPANY_NAME = ("Administration", "الإدارة")


class HrDepartment(models.Model):
    _inherit = 'hr.department'

    branch_company_id = fields.Many2one(
        'res.company',
        string="Branch Company",
        readonly=True,
        copy=False,
        help="The company this branch operates as. Created from the branch itself, so the branch "
             "stays the thing that is named and the company follows it.",
    )

    branch_company_owner_id = fields.Many2one(
        'res.company',
        string="Owning Branch Company",
        compute='_compute_branch_company_owner_id',
        store=True, index=True, readonly=True, recursive=True,
        help="The branch company a record sitting in this department belongs to: this branch, or "
             "the branch above it for a section inside one. Derived, never typed.",
    )

    # Stored, and this is the whole point of it. branch_company_id is set on the branch itself and
    # on head office, and on nothing else -- a section inside a branch (التشغيل, الكاشير)
    # deliberately has none. The walk up the tree that turns that into an answer was available only
    # in Python, so the record rules had to ask the raw field instead, and for every record filed
    # under a section that field is empty. The rules read the empty answer as "this branch has no
    # company yet, show it to everybody", which is the arm written for a branch created this morning
    # -- and so a sub-department's lateness, attendance and punches were shown under every branch at
    # once, while the rule, the branch companies and the user's allowed branches were all
    # individually correct. Every real employee sits in a section. The branch selector was therefore
    # inert on exactly the records people read, and looked like it was working on the handful filed
    # directly on a branch department. `recursive=True` because the compute reads the same field on
    # the parent, the way complete_name already does on this model. Odoo recomputes the whole
    # subtree when a department is re-parented or a branch is finally given its company.
    @api.depends('branch_company_id', 'parent_id.branch_company_owner_id')
    def _compute_branch_company_owner_id(self):
        for department in self:
            department.branch_company_owner_id = (
                department.branch_company_id or department.parent_id.branch_company_owner_id)

    @api.model_create_multi
    def create(self, vals_list):
        # A section created inside a branch's company with no parent landed outside every branch. It
        # goes under the branch whose company it was made in.
        for values in vals_list:
            if values.get('parent_id') or not values.get('company_id'):
                continue
            branch = self.sudo().search([('branch_company_id', '=', values['company_id'])], limit=1)
            if branch:
                values['parent_id'] = branch.id
        return super().create(vals_list)

    def _retail_bring_people_into_company(self):
        """Everybody already at these branches, into the company just created for them.

        A branch given its company after its people were on file left every one of them in the
        company they had, outside the branch's lists and rules. The same
        placement a new hire or a transfer gets, run once for the people who were there first.
        Active people only: a leaver's archived record keeps the company it was closed under.
        """
        people = self.env['hr.employee'].sudo().with_context(active_test=True).search(
            [('department_id', 'child_of', self.ids)])
        people._retail_place_in_branch_company()
        people._retail_place_at_branch_location()
        people._retail_place_work_contact_in_company()
        people._retail_grant_own_branch_company()

    def _retail_owning_branch_company(self):
        """The company a record sitting in this department belongs to.

        Reads the stored derivation above rather than walking the tree again here: one definition
        of "which branch owns this", used by the Python that aligns records and by the record
        rules that hide them, so the two cannot answer differently.

        Only the branch itself and head office own a company. A sub-department (التشغيل, الكاشير)
        deliberately has none, and asking it directly answers "no company" for somebody who
        plainly works at a branch -- an answer worse than an error, because it puts a real
        employee on the parent company where the branch rules cannot see them.
        """
        self.ensure_one()
        return self.branch_company_owner_id

    def _retail_company_scope(self):
        """The departments that get a company of their own: the branches, plus head office.

        Head office is not a branch -- it sits outside the "الفروع" tree -- but it is a place with
        its own staff, its own terminal and its own attendance, so it is a company here for the
        same reason the branches are. Everything else (the "الفروع" parent, any sub-department of
        a branch) inherits its company from where it sits, and must NOT get one of its own: a
        sub-department with its own company would split a branch's own staff across two companies.
        """
        head_office = self.env.ref('hr.dep_administration', raise_if_not_found=False)
        return self.filtered(
            lambda d: d._retail_is_branch() or (head_office and d.id == head_office.id))

    def action_create_branch_company(self):
        """Create the company for these branches. Idempotent: one already linked is left alone."""
        created = self.env['res.company']
        given = self.browse()
        main = self.env.ref('base.main_company')
        for department in self._retail_company_scope():
            if department.branch_company_id:
                continue
            company = self.env['res.company'].create({
                # name, not display_name. display_name carries the parent path, so the company
                # came out called "الفروع / فرع الجيزة" -- and a company name is what lands on
                # documents, not a breadcrumb.
                'name': department.name,
                'parent_id': main.id,
                # A company with no country is shown none of the contract types, which are all
                # Egypt's (hr's record rule): the branch's Employment Types were empty.
                'country_id': (main.country_id or self.env.ref('base.eg')).id,
                # Deliberately copied, not related: the company is a legal-ish record that
                # somebody may correct without meaning to rename the department, and the reverse.
                'phone': department.branch_phone_1 or False,
                'street': department.branch_address or False,
            })
            department.branch_company_id = company
            department.company_id = company
            created |= company
            given |= department
            _logger.info("retail: branch %s now operates as company %s (id %s)",
                         department.display_name, company.name, company.id)
        if created:
            given._retail_bring_people_into_company()
            # HR, the Operations Manager, and the CEO reach a branch the moment it exists, not the
            # day somebody remembers their form needs another tick.
            self.env['res.users'].sudo().search(
                [('share', '=', False)])._retail_widen_to_every_branch()
        return created

    @api.model
    def _retail_correct_branch_company_names(self):
        """Rename a branch company that was created with the department's full path.

        Only touches one still carrying the exact breadcrumb it was created with, so a name
        somebody has since corrected by hand is left alone -- the same guard used for the seeded
        branch names and the branch letters.
        """
        renamed = 0
        for department in self.with_context(active_test=False).search(
                [('branch_company_id', '!=', False)]):
            company = department.branch_company_id
            if company.name == department.display_name and company.name != department.name:
                company.name = department.name
                renamed += 1
        if renamed:
            _logger.info("retail: %d branch company name(s) shortened from the department "
                         "path to the branch name", renamed)
        return renamed

    @api.model
    def _retail_rename_branch_everywhere(self, old=RENAMED_BRANCH[0], new=RENAMED_BRANCH[1]):
        """Replace `old` with `new` in every name the branch is shown by: the department in each
        language it carries, its company, its work location and that location's address, and
        its terminals.

        Runs on every upgrade and touches only a value that still contains `old`, so a second run
        changes nothing and a name HR has since set to something else is left alone. Department
        names are translated, so each language is read off the stored value and written in its
        own language rather than through whichever one the upgrade happens to run in.
        """
        renamed = 0
        self.env.cr.execute(
            "SELECT id, name FROM hr_department WHERE name::text LIKE %s", ['%' + old + '%'])
        departments = self.with_context(active_test=False)
        for department_id, names in self.env.cr.fetchall():
            department = departments.browse(department_id)
            for lang, value in names.items():
                if value and old in value:
                    department.with_context(lang=lang).name = value.replace(old, new)
                    renamed += 1

        branches = departments.search([('name', 'like', new)])
        locations = branches.work_location_id
        targets = [
            (self.env['res.company'].sudo().search([('name', 'like', old)]), 'name'),
            (locations, 'name'),
            (locations.address_id, 'name'),
            (self.env['retail.biometric.device'].sudo().with_context(active_test=False)
             .search([('name', 'like', old)]), 'name'),
        ]
        for records, field in targets:
            for record in records.sudo():
                if record[field] and old in record[field]:
                    record[field] = record[field].replace(old, new)
                    renamed += 1
        if renamed:
            _logger.info("retail: %d name(s) changed from %s to %s", renamed, old, new)
        return renamed

    @api.model
    def _retail_name_head_office_company(self):
        """Call head office's company الإدارة, as the company switcher shows it.

        It was created from the department's English name, and a company name has no translation
        to fall back on. Only while it is still exactly that name, so a name HR chose stays.
        """
        head_office = self.env.ref('hr.dep_administration', raise_if_not_found=False)
        company = head_office.branch_company_id if head_office else None
        if company and company.name == HEAD_OFFICE_COMPANY_NAME[0]:
            company.name = HEAD_OFFICE_COMPANY_NAME[1]
            return True
        return False

    @api.model
    def _retail_setup_branch_companies(self):
        """Create every missing branch company, on install and on upgrade alike.

        Called from a <function> so a branch added after this module was installed is covered by
        the same line of code rather than by somebody remembering. Guarded on the link being
        empty, which is the ordinary pattern here and safe for a many2one: empty can only mean
        no company has been made yet.
        """
        candidates = self.with_context(active_test=False).search([])._retail_company_scope()
        missing = candidates.filtered(lambda d: not d.branch_company_id)
        if not missing:
            return self.env['res.company']
        _logger.info("retail: creating companies for %d branch(es): %s",
                     len(missing), ', '.join(missing.mapped('display_name')))
        return missing.action_create_branch_company()

    def action_open_branch_company(self):
        self.ensure_one()
        if not self.branch_company_id:
            raise UserError(_("No company has been created for %s yet.", self.display_name))
        return {
            'type': 'ir.actions.act_window',
            'name': _("Branch Company"),
            'res_model': 'res.company',
            'view_mode': 'form',
            'res_id': self.branch_company_id.id,
        }
