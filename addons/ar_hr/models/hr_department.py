import re

from odoo import _, api, fields, models
from odoo.exceptions import UserError, ValidationError

# What the seven original branches were first seeded with, against what HR actually calls them and
# where they actually are. The XML carries the corrected values for a fresh install, but those
# records sit in a noupdate block an upgrade never revisits, so an already-installed database needs
# this to catch up -- see _retail_correct_seeded_branches. Each entry is (old_value, new_value), or
# (old_values, new_value) with a tuple for a name that changed more than once, so every earlier seed
# lands on the latest. The old values are kept precisely so the correction can be skipped for
# anything HR has already edited themselves.
SEEDED_BRANCH_CORRECTIONS = {
    'branch_dept_1': {
        'name': ("فرع 1 - فيصل", "فرع المعادي"),
        'branch_address': (
            "٢ شارع الزهور - المعادي ",
            "٢. شارع الزهور - المعادي الرئيسي",
        ),
    },
    'branch_dept_2': {
        'name': ("فرع 2 - القاهرة", "فرع مدينة نصر"),
        'branch_address': (
            "٢١ شارع مكرم عبيد، مدينة نصر، القاهرة",
            "٢١. شارع مكرم عبيد مدينة نصر القاهرة",
        ),
    },
    'branch_dept_3': {
        'name': (("فرع 3 - شبرا", "فرع شارع التحرير"), "فرع شبرا"),
        'branch_address': (
            "١٥ شارع التحرير، برج النيل بجوار المترو، شبرا",
            "١٥. شارع التحرير برج النيل بجوار المترو شبرا",
        ),
    },
    'branch_dept_4': {
        'name': ("فرع 4 - زايد الجديدة", "فرع زايد الجديدة"),
        'branch_address': (
            "٢١ شارع النصر، زايد الجديدة",
            "٣١ شارع النصر - زايد الجديدة",
        ),
    },
    'branch_dept_5': {
        'name': ("فرع 5 - الكوربة", "فرع الكوربة"),
        'branch_address': (
            "٥٢ شارع الكوربة، الميدان بجوار المسجد",
            "٥٢. شارع الكوربة - الميدان بجوار المسجد",
        ),
    },
    'branch_dept_6': {
        'name': ("فرع 6 - الجيزة", "فرع الجيزة"),
        'branch_address': (
            "٩ شارع الثورة، الجيزة - الجيزة",
            "٩. شارع الثورة، منطقة الجيزة - الجيزة",
        ),
    },
    'branch_dept_7': {
        'name': ("فرع 7 - الدقي", "فرع الدقي"),
        'branch_address': (
            "١٥ شارع المساحة، الدقي",
            "١٥. شارع المساحة - الدقي",
        ),
    },
}

# The short letter each site is known by on a punch, keyed by external ID rather than by name. By
# name would have been the obvious choice and would already be broken: all seven branches were
# renamed once (see SEEDED_BRANCH_CORRECTIONS above) and HR may rename them again, while an external
# ID is the one handle that does not move. Administration is in here even though it is not a branch
# -- the parent company office is where the only connected terminal currently stands, and every one
# of the 5183 punches on record came off it. The letters are collision-free on purpose: two sites
# sharing one would make "D-1" ambiguous, which is the entire thing this field exists to prevent.
SEEDED_BRANCH_CODES = {
    'hr.dep_administration': 'L',       # Administration / الإدارة
    'ar_hr.branch_dept_1': 'M',         # فرع المعادي Maadi
    'ar_hr.branch_dept_2': 'N',         # فرع مدينة نصر Nasr City
    'ar_hr.branch_dept_3': 'S',         # فرع شبرا Shubra
    'ar_hr.branch_dept_4': 'NZ',        # فرع زايد الجديدة New Zayed (N taken by Nasr City)
    'ar_hr.branch_dept_5': 'K',         # فرع الكوربة Korba
    'ar_hr.branch_dept_6': 'G',         # فرع الجيزة Giza
    'ar_hr.branch_dept_7': 'D',         # فرع الدقي Dokki
    'ar_hr.branch_dept_8': 'SH',        # فرع شيراتون Sheraton (S taken by Shubra)
    'ar_hr.branch_dept_9': 'DS',        # فرع دار السعادة Dar Es-Saada (D taken by Dokki)
}

# Up to five characters: the two-letter set (L, M, NZ) was outgrown by labels like LM1, and
# the label is now what the employee number is built from, so it has to hold what the company
# actually calls each site rather than the shortest thing that fitted.
BRANCH_CODE_PATTERN = re.compile(r'^[A-Z0-9]{1,5}$')

# The digit the company's own numbering puts in front of an employee's file number. HR's September
# roster carries a five-digit "الكود الجديد" for all 92 people across six branches, and it is this
# digit followed by the file number padded to four: file 11 at Dokki is 30011, file 1003 at Nasr
# City is 41003. That held for 92 rows out of 92 and no digit was shared by two branches. It lives
# here rather than being read off the codes because a scheme nobody wrote down is a scheme that gets
# broken: Dokki was already half on this numbering and half on the identity codes issued, inside one
# branch, and nothing in the database could say which was right. The six branches HR's sheet
# covered, and three the owner numbered after the numbers already in their Arabic names. The xmlid
# suffix of the last two is the reverse of their number. Administration is left without one on
# purpose -- nobody has decided it, and an invented number is indistinguishable from a decided one
# the moment an employee code is built from it.
SEEDED_BRANCH_NUMBERS = {
    'ar_hr.branch_dept_1': '1',         # فرع المعادي Maadi
    'ar_hr.branch_dept_9': '8',         # فرع دار السعادة Dar Es-Saada
    'ar_hr.branch_dept_8': '9',         # فرع شيراتون Sheraton
    'ar_hr.branch_dept_3': '2',         # فرع شبرا Shubra
    'ar_hr.branch_dept_7': '3',         # فرع الدقي Dokki
    'ar_hr.branch_dept_2': '4',         # فرع مدينة نصر Nasr City
    'ar_hr.branch_dept_5': '5',         # فرع الكوربة Korba
    'ar_hr.branch_dept_4': '6',         # فرع زايد الجديدة New Zayed
    'ar_hr.branch_dept_6': '7',         # فرع الجيزة Giza
}

# Two digits, not one. Six branches use a single digit today and the chain keeps opening branches;
# the width of the file number is what must not move, not the width of the prefix.
BRANCH_NUMBER_PATTERN = re.compile(r'^[0-9]{1,2}$')

# Every file number in HR's sheet is padded to this width, including 1003 and 3402, so the code is
# a fixed length and sorts the way it reads.
FILE_NUMBER_WIDTH = 4

# The head office, where every candidate is interviewed. Seeded only while the Administration
# department has none, so HR's own later correction stays.
HEAD_OFFICE_ADDRESS = ("10 شارع النصر - المعادي، الدور الخامس")
HEAD_OFFICE_LOCATION = "https://maps.example.com/head-office"

# Writing any of these is what makes a branch's work location stale.
WORK_LOCATION_TRIGGER_FIELDS = {'name', 'parent_id', 'branch_address', 'branch_phone_1'}


class HrDepartment(models.Model):
    _inherit = 'hr.department'

    # Only meaningful for a department that represents a physical supermarket branch (children of
    # the "الفروع" department seeded in retail_branch_data.xml); left empty on every other
    # department (e.g. Administration, HR).
    branch_address = fields.Text(string="Branch Address")
    branch_phone_1 = fields.Char(string="Branch Phone 1")
    branch_phone_2 = fields.Char(string="Branch Phone 2")
    branch_location_url = fields.Char(
        string="Location link", help="The place on Google Maps, sent to candidates with the address.")

    # The letter this site is known by when a device number is shown to a person: "L-32" rather than
    # "32". Deliberately NOT derived from the name -- names are translatable, they have been
    # corrected once already, and two branches can easily start with the same letter. Left empty
    # rather than defaulted. A site whose letter nobody has chosen yet shows no label at all and is
    # listed by a filter, because an invented letter is indistinguishable from a decided one the
    # moment somebody reads it off a screen -- the same reason the ten imported employees were left
    # with blank national IDs instead of plausible fake ones.
    branch_code = fields.Char(
        string="Branch Label",
        # No size= on purpose. Odoo's size TRUNCATES rather than refusing: a label typed as
        # ZZTOOLONG was stored as ZZTOO and then passed the pattern below, so employee numbers
        # would have been issued under a label nobody chose. The constraint sees the real value
        # and says no, which is the difference between a rejection and a silent edit.
        # Caught by a test asserting the refusal; the field looked correct without it.
        index=True,
        help="The label this site is known by, e.g. LM1. It prefixes the device code shown on a "
             "punch (LM1-32) and the employee numbers issued at this branch (LM1-0001). The "
             "raw device number is never changed.",
    )

    _branch_code_uniq = models.Constraint(
        'unique (branch_code)',
        "Two departments cannot share the same branch letter -- it would make a label like "
        "'D-1' mean two different people.",
    )

    # The letter above is what a person reads; this is what the company's own employee numbering is
    # built from. Kept apart because they answer to different owners: HR may relabel a branch on a
    # screen, but renumbering it would rewrite every employee code issued there.
    branch_number = fields.Char(
        string="Branch Number",
        index=True,
        help="The digit the company's employee codes put in front of the file number at this "
             "branch: file 11 at branch 3 is 30011. Left empty at a site nobody has numbered.",
    )

    _branch_number_uniq = models.Constraint(
        'unique (branch_number)',
        "Two departments cannot share the same branch number -- every employee code issued at "
        "either one would then name two different people.",
    )

    # An explicit link, rather than matching a work location by name later. Department names are
    # translatable and HR renames branches (all seven were renamed once already), so name matching
    # silently produces a second location for the same branch the first time either happens.
    work_location_id = fields.Many2one(
        'hr.work.location',
        string="Branch Work Location",
        copy=False,
        readonly=True,
        help="Created and kept up to date automatically for every branch. Employees are posted to "
             "it so attendance can tell which branch they physically work at.",
    )

    @api.model
    def _retail_branches_domain(self):
        """Every real branch, plus Administration -- nothing that sits underneath one.

        The same "what counts as a branch" the dashboard and the analytics app already use
, given a home here so a THIRD place needing it does not reimplement it a
        third time. Written for the weekly roster wizard: its own branch picker had
        no domain at all, so it offered every department in the company -- a branch's own
        sections (تشغيل، كاشير، ...) included, which is exactly what looked like "job titles"
        where branch names were expected.
        """
        root = self.env.ref('ar_hr.branches_department', raise_if_not_found=False)
        head_office = self.env.ref('hr.dep_administration', raise_if_not_found=False)
        if not root:
            return [('id', '=', head_office.id)] if head_office else [('id', '=', False)]
        domain = ['&', ('parent_id', '=', root.id), ('work_location_id', '!=', False)]
        return ['|'] + domain + [('id', '=', head_office.id)] if head_office else domain

    def _retail_subtree(self):
        """These departments and everything under them, flattened.

        Sixteen places were writing search([('id', 'child_of', <something>)]) by hand, and the
        hand-written form carries a trap every time: child_of on an EMPTY list is not a
        guaranteed non-match, and child_of [0] RAISES, because Odoo resolves hierarchy through
        parent_path and department 0 has none. Some call sites guarded for it, most did not, and
        the ones that did each invented their own guard.

        Empty in, empty out -- which is the answer the callers actually want, since "everything
        under nobody" is nobody.
        """
        if not self:
            return self.browse()
        return self.search([('id', 'child_of', self.ids)])

    def _retail_is_branch(self):
        """A branch is a department sitting directly under "الفروع".

        Keyed off the parent rather than off branch_address being filled: a branch that has been
        agreed but not opened yet has no address to give, and it still needs its work location the
        moment HR starts assigning staff to it.
        """
        self.ensure_one()
        # The id alone, from Odoo's cached xmlid table: env.ref also asks the database whether the
        # record still exists, and this runs for every department of every person on the home
        # screens and the payroll run -- some 300 queries per screen.
        root_id = self.env['ir.model.data']._xmlid_to_res_id('ar_hr.branches_department')
        return bool(root_id) and self.parent_id.id == root_id

    def _retail_branch(self):
        """The branch this department is, or sits under. Empty for head office and anything else.

        Climbs the tree. The people of a branch sit in its sections (the tills, the delivery team),
        and sections nest, so asking a department "are you a branch?" answers no for nearly all of
        them -- which is how every cashier was once treated as if they did not work at a branch.
        """
        self.ensure_one()
        department, seen = self, set()
        while department and department.id not in seen:
            if department._retail_is_branch():
                return department
            seen.add(department.id)
            department = department.parent_id
        return self.browse()

    @api.depends_context('hierarchical_naming', 'retail_with_branch')
    def _compute_display_name(self):
        """With `retail_with_branch`, a section reads with the branch it belongs to --
 -- and a branch with its name alone. Every branch has its own الاستلامات and الأمن, so the pickers that print the
        name alone listed الاستلامات six times and nothing to tell them apart, and the report
        header then named a section with no branch."""
        if not self.env.context.get('retail_with_branch'):
            return super()._compute_display_name()
        for department in self:
            site = department._retail_branch()
            if not site:
                # Head office, or anything outside the branches: the top of its own tree.
                site = department
                while site.parent_id:
                    site = site.parent_id
            department.display_name = department.name if site == department \
                else "%s — %s" % (department.name, site.name)

    def _retail_has_own_work_location(self):
        """A department that stands as a place of work in its own right: a branch, or head office.

        Head office is not a branch -- it sits outside the "الفروع" tree, and `_retail_is_branch`
        rightly says so for the rules that must treat it separately. But it is still a site with
        its own staff and its own address, so its employees need a work location to be posted to
        just as a branch's do. Without one they were left reading "RETAIL", the group, as the
        place they physically work. This is the one place the two are treated alike.
        """
        self.ensure_one()
        head_office = self.env.ref('hr.dep_administration', raise_if_not_found=False)
        return self._retail_is_branch() or bool(head_office and self.id == head_office.id)

    def _retail_owning_work_location(self):
        """The work location a person sitting in this department is posted to.

        Walks UP the tree, exactly like the branch company does and for the same reason: staff sit
        in a section (الكاشير, التشغيل, المالية) that has no location of its own, and the location
        lives on the branch above it. Asking the section directly would answer "nowhere" for every
        real member of staff.
        """
        self.ensure_one()
        department = self
        while department:
            if department.work_location_id:
                return department.work_location_id
            department = department.parent_id
        return self.env['hr.work.location']

    def _retail_sync_work_location(self):
        """Create or refresh the work location of every branch (and head office) in ``self``.

        sudo throughout: an HR officer may legitimately open a new branch without holding create
        rights on res.partner or hr.work.location, and the records this writes are derived data,
        never anything the user chose.
        """
        for department in self:
            if not department._retail_has_own_work_location():
                continue

            address_values = {
                'name': department.name,
                'street': department.branch_address or False,
                'phone': department.branch_phone_1 or False,
            }
            if department.work_location_id:
                department.work_location_id.sudo().write({'name': department.name})
                department.work_location_id.address_id.sudo().write(address_values)
                continue

            company = department.company_id or self.env.company
            address = self.env['res.partner'].sudo().create({
                **address_values,
                'type': 'other',
                'company_id': company.id,
            })
            location = self.env['hr.work.location'].sudo().create({
                'name': department.name,
                'address_id': address.id,
                'location_type': 'office',
                'company_id': company.id,
            })
            # Not in WORK_LOCATION_TRIGGER_FIELDS, so this write cannot recurse back into here.
            department.work_location_id = location

    @api.model
    def _retail_normalise_branch_code(self, vals):
        """Upper-case the letter, and turn a blank one into NULL rather than ''.

        The unique index is what stops two sites sharing a letter, and Postgres treats NULLs as
        distinct while treating '' as a value -- so a second department saved with an empty box
        would collide with the first one on a constraint that was never meant to apply to it. Same
        reason employee_code does this, recorded there.
        """
        if 'branch_code' not in vals:
            return vals
        code = (vals['branch_code'] or '').strip().upper()
        vals['branch_code'] = code or None
        return vals

    @api.model
    def _retail_normalise_branch_number(self, vals):
        """Blank number to NULL, for the same reason the letter does it.

        Postgres treats NULLs as distinct and '' as a value, so two branches saved with an empty
        box would collide on a unique index that was never meant to apply to either of them.
        """
        if 'branch_number' not in vals:
            return vals
        number = (vals['branch_number'] or '').strip()
        vals['branch_number'] = number or None
        return vals

    @api.constrains('branch_number')
    def _check_branch_number_shape(self):
        for department in self:
            number = department.branch_number
            if number and not BRANCH_NUMBER_PATTERN.match(number):
                raise ValidationError(_(
                    "The branch number for %(department)s must be one or two digits. "
                    "%(number)r is not.",
                    department=department.display_name, number=number,
                ))

    def retail_employee_code(self, file_number):
        """The company's employee code for a file number at this branch, e.g. 11 at 3 -> '30011'.

        Raises rather than returning something usable when the branch has no number, because a
        code built without one would look exactly like a real code and belong to nobody.
        """
        self.ensure_one()
        if not self.branch_number:
            raise UserError(_(
                "%(department)s has no branch number, so no employee code can be built for it. "
                "Set one on the branch first.",
                department=self.display_name,
            ))
        digits = str(file_number).strip()
        if not digits.isdigit():
            raise UserError(_(
                "A file number must be digits. %(value)r is not.", value=file_number,
            ))
        return '%s%s' % (self.branch_number, digits.zfill(FILE_NUMBER_WIDTH))

    @api.constrains('branch_code')
    def _check_branch_code_shape(self):
        for department in self:
            code = department.branch_code
            if code and not BRANCH_CODE_PATTERN.match(code):
                raise ValidationError(_(
                    "The branch label for %(department)s must be one to five letters or digits "
                    "(A-Z, 0-9). %(code)r is not.",
                    department=department.display_name, code=code,
                ))

    @api.model_create_multi
    def create(self, vals_list):
        for vals in vals_list:
            self._retail_normalise_branch_code(vals)
            self._retail_normalise_branch_number(vals)
        departments = super().create(vals_list)
        departments._retail_sync_work_location()
        return departments

    def write(self, vals):
        self._retail_normalise_branch_code(vals)
        self._retail_normalise_branch_number(vals)
        result = super().write(vals)
        if WORK_LOCATION_TRIGGER_FIELDS & vals.keys():
            self._retail_sync_work_location()
        return result

    @api.model
    def _retail_seed_branch_codes(self):
        """Give the sites that already exist their letter, on install and on upgrade alike.

        Called from a <function> outside the noupdate block, like the branch managers and the work
        locations, because the department records themselves sit inside one and an upgrade never
        revisits them.

        Guarded on the field still being empty, which is the ordinary pattern here and is safe for
        this field specifically: branch_code is text, so "empty" can only mean nobody has chosen a
        letter yet. (The Boolean version of this guard is the one that needs a run-once marker
        instead, because False cannot be told apart from a decision -- see the overtime
        entitlement backfill.) A letter HR changes afterwards is therefore never overwritten.
        """
        for xml_id, code in SEEDED_BRANCH_CODES.items():
            department = self.env.ref(xml_id, raise_if_not_found=False)
            if department and not department.branch_code:
                department.branch_code = code

    @api.model
    def _retail_seed_branch_numbers(self):
        """Give every numbered branch its number, on install and on upgrade alike.

        Same shape and the same guard as the letters above: called from a <function> outside the
        noupdate block because the departments sit inside one, and it writes only where the field
        is still empty, so a number changed afterwards is never overwritten.
        """
        for xml_id, number in SEEDED_BRANCH_NUMBERS.items():
            department = self.env.ref(xml_id, raise_if_not_found=False)
            if department and not department.branch_number:
                department.branch_number = number

    @api.model
    def _retail_seed_head_office_contact(self):
        head_office = self.env.ref('hr.dep_administration', raise_if_not_found=False)
        if not head_office:
            return
        values = {}
        if not head_office.branch_address:
            values['branch_address'] = HEAD_OFFICE_ADDRESS
        if not head_office.branch_location_url:
            values['branch_location_url'] = HEAD_OFFICE_LOCATION
        if values:
            head_office.sudo().write(values)

    @api.model
    def _retail_correct_seeded_branches(self):
        """Apply the branch names and addresses HR gave us to databases seeded with the earlier ones.

        The <record> entries carry the corrected values for a fresh install, but they sit in a
        noupdate block, so an already-installed database keeps whatever it was first given. Each
        field is written only while it still holds the exact value it was seeded with, which leaves
        anything HR has since edited from the interface untouched -- including a branch they have
        renamed themselves.
        """
        for xml_id, corrections in SEEDED_BRANCH_CORRECTIONS.items():
            department = self.env.ref(f'ar_hr.{xml_id}', raise_if_not_found=False)
            if not department:
                continue
            stale = {
                field: new_value
                for field, (old_values, new_value) in corrections.items()
                if department[field] in (
                    old_values if isinstance(old_values, tuple) else (old_values,))
            }
            if stale:
                department.write(stale)

    @api.model
    def _retail_create_branch_work_locations(self):
        """Bring every branch's work location into being, on install and on upgrade alike.

        Two jobs, in order. First adopt any location created before work_location_id existed --
        matched by name, which is safe exactly once, here, before the rename above can make the
        names diverge. Then sync every branch, which creates whatever is still missing: the two
        branches opening shortly, and any branch HR adds from the interface on a database that
        was upgraded rather than installed fresh.
        """
        root = self.env.ref('ar_hr.branches_department', raise_if_not_found=False)
        if not root:
            return
        sites = self.search([('parent_id', '=', root.id)])
        # Head office earns a work location on the same footing as a branch: it is a place with
        # its own staff, and without one its employees read "RETAIL" as where they work.
        head_office = self.env.ref('hr.dep_administration', raise_if_not_found=False)
        if head_office:
            sites |= head_office

        orphaned = sites.filtered(lambda department: not department.work_location_id)
        if orphaned:
            work_locations = self.env['hr.work.location'].sudo().with_context(active_test=False)
            for department in orphaned:
                existing = work_locations.search([('name', '=', department.name)], limit=1)
                if existing:
                    department.work_location_id = existing

        sites._retail_sync_work_location()

    @api.model
    def _retail_assign_seeded_branch_managers(self):
        """Backfill manager_id on the seeded branch departments.

        The department and its manager are two halves of a circular reference (department needs
        the employee's xml_id, the employee needs the department's xml_id), so this can't be set
        inline on either <record>. The natural fix -- a second <record> with the same id, just
        setting manager_id -- is silently skipped on a plain `-u` upgrade of an already-installed
        database: odoo/tools/convert.py's _tag_record only re-applies a noupdate record when
        mode == 'init' (a fresh install), which a routine upgrade never is. That's what left every
        branch's manager_id empty the first time this was tried on retail_dev.

        Called instead from a plain (non-noupdate) <function> in retail_branch_data.xml, which
        runs on every load, install or upgrade alike. Guarded by "only if currently unset" so it
        never undoes HR replacing a placeholder manager with a real hire on a later upgrade.

        Only the seven branches that opened with the system have placeholder managers; the two
        opening shortly have no staff yet, so there is nobody to assign.
        """
        for number in range(1, 8):
            department = self.env.ref(f'ar_hr.branch_dept_{number}', raise_if_not_found=False)
            manager = self.env.ref(f'ar_hr.branch_manager_{number}', raise_if_not_found=False)
            if department and manager and not department.manager_id:
                department.manager_id = manager
