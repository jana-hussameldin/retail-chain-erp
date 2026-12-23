import re

from odoo import _, api, fields, models
from odoo.exceptions import ValidationError

NATIONAL_ID_PATTERN = re.compile(r'^\d{14}$')

CEO_GROUP = 'ar_hr.group_ceo'
EXECUTIVE_VIEWER_GROUP = 'ar_hr.group_executive_viewer'
FINANCE_MANAGER_GROUP = 'ar_hr.group_finance_manager'
# The two fields the security matrix approves for Finance Manager, plus version_id: hr.employee
# reaches wage/contract_wage through the _inherits delegation to hr.version, via that link field,
# and version_id itself is gated to hr.group_hr_user on hr.employee -- without widening it too,
# resolving the delegated wage value raises an AccessError before the wage grant is ever
# consulted. hr.version has no field of its own named version_id, so this entry is a no-op there.
# Everything else (national ID, private address, grade, ...) stays behind
# hr.group_hr_user/hr.group_hr_manager exactly as before.
FINANCIAL_FIELD_NAMES = ('wage', 'contract_wage', 'version_id')


def _widen_field_groups(model, group, field_names=None):
    """Add `group` to the read access of the given fields, without ever granting write access.

    hr.group_hr_user/hr.group_hr_manager gate dozens of fields across hr.employee and hr.version
    (wage, national ID, private address, ...). Making a role a member of either group would also
    grant its own ir.model.access row -- which includes write and unlink -- and the security
    matrix explicitly forbids that for CEO and Finance Manager alike. Widening each field's
    `groups` instead leaves the role's own ir.model.access rows (read-only) as the only thing
    deciding write access: write checks the model-level ACL before any field is inspected
    (BaseModel.write calls check_access('write') first), so this can only ever add visibility,
    never edit rights.

    `field_names=None` widens every group-gated field (the CEO's full-dashboard grant); a tuple
    restricts the widening to just those fields (the Finance Manager's salary-only grant).
    """
    for name, field in model._fields.items():
        if field_names is not None and name not in field_names:
            continue
        if not field.groups or field.groups == fields.NO_ACCESS:
            continue
        allowed = field.groups.split(',')
        if group not in allowed:
            field.groups = ','.join(allowed + [group])


def grant_ceo_read_access(model):
    """Let the CEO group read every group-gated field. See `_widen_field_groups` for how this
    stays read-only. It also covers fields hr adds in future upgrades without this needing to
    be revisited.
    """
    _widen_field_groups(model, CEO_GROUP)
    # Senior management reads everything the General Manager reads; it is the approvals, not the
    # reading, that stay the GM's.
    _widen_field_groups(model, EXECUTIVE_VIEWER_GROUP)


OPERATIONS_MANAGER_GROUP = 'ar_hr.group_operations_manager'
# The employee's file as the Operations Manager reads it: HR officer's fields without these. A field
# gated to the HR manager, a payroll or a finance group is pay by its groups and stays out on its
# own: hr gates the wage and the contract dates to its manager, and ar_payroll moves them to the
# payroll groups only after this has run. These are the ones gated to the HR officer that are an
# identity document, the bank, the grade or the terminal PIN.
OPERATIONS_HIDDEN_FIELDS = frozenset({
    'identification_id', 'id_card', 'ssnid', 'passport_id', 'passport_expiration_date',
    'national_id_reminder_activity_id', 'permit_no', 'visa_no', 'visa_expire',
    'work_permit_expiration_date', 'work_permit_name', 'has_work_permit', 'foreign_document_ids',
    'bank_account_ids', 'primary_bank_account_id', 'has_multiple_bank_accounts',
    'is_trusted_bank_account', 'salary_distribution', 'grade_id', 'contract_template_id',
    'retail_payroll_gaps', 'retail_payroll_ready',
    'pin', 'barcode',
})
# Read despite their pay groups: version_id is gated with the finance group only so the Finance
# Manager can reach the wage, and is the link every field hr.employee takes from hr.version goes
# through; the contract's dates and type sit with the pay in hr, and the owner gave them to the
# Operations Manager on their own.
OPERATIONS_LINK_FIELDS = ('version_id', 'contract_date_start', 'contract_date_end', 'trial_date_end',
                          'contract_type_id')
PAY_GROUP_WORDS = ('payroll', 'finance', 'hr.group_hr_manager')


def grant_operations_read_access(model):
    """Let the Operations Manager read the employee's file but for its pay, identity documents and
    bank. Read-only for the same reason as the CEO's grant (`_widen_field_groups`). Runs before the
    CEO's grant adds its groups, so the pay test reads the field's own groups."""
    for name, field in model._fields.items():
        if name in OPERATIONS_HIDDEN_FIELDS or not field.groups or field.groups == fields.NO_ACCESS:
            continue
        pay = any(word in group for group in field.groups.split(',') for word in PAY_GROUP_WORDS)
        if pay and name not in OPERATIONS_LINK_FIELDS:
            continue
        _widen_field_groups(model, OPERATIONS_MANAGER_GROUP, (name,))


def grant_finance_manager_wage_access(model):
    """Let the Finance Manager group read `wage`/`contract_wage`, and nothing else.

    ir.model.access.csv already gives the group perm_read=1/perm_write=0 on hr.employee and
    hr.version, so before this the group could technically query both models but every field on
    them was still gated to hr.group_hr_user/hr.group_hr_manager -- the role could see no data at
    all, financial or otherwise. See `_widen_field_groups` for why this can only ever add read
    access to the two named fields, never write access and never any other field.
    """
    _widen_field_groups(model, FINANCE_MANAGER_GROUP, FINANCIAL_FIELD_NAMES)


class HrVersion(models.Model):
    _inherit = 'hr.version'

    def _register_hook(self):
        super()._register_hook()
        grant_operations_read_access(self)
        grant_ceo_read_access(self)
        grant_finance_manager_wage_access(self)

    identification_id = fields.Char(
        string="National ID",
        help="Egyptian national ID. Exactly 14 digits. "
             "Leave empty for foreign workers, who are identified by passport and work permit instead.",
    )
    # Odoo calls this "SSN No" / "Social Security Number", which is American. The Egyptian
    # equivalent is issued by التأمينات الاجتماعية -- social *insurance*, not social security -- and
    # that is what HR and the employees themselves call it. Renamed here in Python rather than
    # translated in the .po alone, and that is deliberate: the field belongs to hr, so a translation
    # of hr's own string would have to live under an hr xml_id that this module's .pot never
    # contains, and PoFileReader would drop it (see the translation notes in docs/ENGINEERING.md).
    # Re-declaring the string gives the field a ar_hr xml_id, which the .pot then exports and the
    # .po can translate.
    ssnid = fields.Char(string="Social Insurance Number")

    # Deliberately stored here next to identification_id rather than on hr.employee: creating an
    # employee writes the version first, while its employee_id is still unset, so a flag living on
    # hr.employee would be invisible to the constraint below at exactly the moment it runs.
    # hr.employee delegates to hr.version, so the field still reads and writes as employee.is_foreign_worker.
    is_foreign_worker = fields.Boolean(
        string="Foreign Worker",
        groups="hr.group_hr_user",
        tracking=True,
        help="Exempts the employee from the 14-digit Egyptian national ID check.",
    )

    # Lives on the version so that a promotion leaves a trace: the grade an employee held during
    # any past period stays readable on that period's version, which payroll and appraisal will
    # both need. Set by hand by HR -- never derived from hr.job or from the reporting hierarchy.
    grade_id = fields.Many2one(
        'retail.grade',
        string="Grade",
        groups="hr.group_hr_user",
        tracking=True,
        help="Assigned manually by HR. Independent from the job position: two employees doing the "
             "same job may hold different grades.",
    )

    # The private address is an Egyptian one. HR records المحافظة (governorate), not a "State"
    # chosen from a global list that opened on Aveiro, Adana and Amazonas. So the field is
    # relabelled and its choices restricted to Egypt's governorates, and a new employee's country
    # defaults to Egypt, which is what makes that list the right one from the first click. Only the
    # attributes that change are given here; the rest, hr.group_hr_user included, come from hr's own
    # definition. The postal code is dropped from the form in the view. On hr.version and not on
    # hr.employee: the employee reaches these through _inherits and takes the label, the domain, the
    # groups and the default from here. Declaring them on hr.employee made two new stored columns
    # there with no groups, and any user without HR rights who opened Time Off's overview got an
    # AccessError for fields nobody had asked for.
    private_state_id = fields.Many2one(
        'res.country.state',
        string="Governorate",
        domain="[('country_id.code', '=', 'EG')]",
    )
    private_country_id = fields.Many2one(
        'res.country',
        default=lambda self: self.env.ref('base.eg', raise_if_not_found=False),
    )

    # Gender is male or female here, without Odoo's third "Other". HR records the sex on the
    # national ID, which carries only the two, so the third option was an answer no form in this
    # company would ever file. A method rather than a list: Odoo warns on every load about a list
    # that replaces the inherited one, and selection_add can only add. No stored record used
    # 'other', so nothing is left pointing at a value the field no longer offers.
    sex = fields.Selection(selection='_retail_sex_selection')

    @api.model
    def _retail_sex_selection(self):
        return [('male', self.env._("Male")), ('female', self.env._("Female"))]

    @api.model_create_multi
    def create(self, vals_list):
        # Normalized here (not just read stripped in the constraints below) so the uniqueness
        # check can compare stored values with a plain '=': without this, "298...567" and
        # " 298...567 " would both pass the format check yet be treated as different strings,
        # letting a duplicate slip past the check right below.
        probation = self.env.ref('ar_hr.contract_type_probation', raise_if_not_found=False)
        for vals in vals_list:
            if vals.get('identification_id'):
                vals['identification_id'] = vals['identification_id'].strip()
            # Everybody starts on probation, from any screen -- HR form, recruitment, an import. The
            # daily check turns it annual three months after the hire date, and at once for a hire
            # date already further back.
            if probation and not vals.get('contract_type_id'):
                vals['contract_type_id'] = probation.id
        return super().create(vals_list)

    def write(self, vals):
        if vals.get('identification_id'):
            vals['identification_id'] = vals['identification_id'].strip()
        return super().write(vals)

    @api.constrains('identification_id', 'is_foreign_worker')
    def _check_national_id_is_present(self):
        """Deliberately no longer refuses a blank card number.

        This used to raise, and it closed a legitimate route: staff imported from a biometric
        terminal are known by name and badge long before anyone has collected their card numbers,
        and a model that refuses them means the punches they have already made cannot be attached
        to anybody. That is the same trade that was made for `private_phone`, and the same answer:

        The guarantee moved rather than went.

        * The **form** still marks the field required for anyone who is not a foreign worker, so
          HR filling an employee in by hand cannot skip it.
        * The **format** check below still rejects anything that is not fourteen digits, so a
          wrong number is still impossible -- only an absent one is allowed.
        * The **uniqueness** check below still holds.
        * `hr.employee._sync_missing_national_id_reminders` keeps an open reminder against
          everyone missing one, so a blank is visible unfinished work rather than a silent hole.

        Kept as a method rather than deleted so the reasoning stays attached to the field, and so
        anything that calls it does not break.
        """
        return

    @api.constrains('identification_id', 'is_foreign_worker')
    def _check_identification_id_is_egyptian_national_id(self):
        for version in self:
            national_id = (version.identification_id or '').strip()
            # Emptiness is the other constraint's business; foreign workers have no Egyptian
            # national ID at all, so the 14-digit shape does not apply to them.
            if not national_id or version.is_foreign_worker:
                continue
            if not NATIONAL_ID_PATTERN.match(national_id):
                raise ValidationError(_(
                    "The national ID must be exactly 14 digits, but %(value)r has %(length)s "
                    "character(s). Tick \"Foreign Worker\" if this employee has no Egyptian national ID.",
                    value=national_id,
                    length=len(national_id),
                ))

    @api.constrains('identification_id')
    def _check_identification_id_is_unique(self):
        """One national ID, one employee -- enforced as a Python constraint rather than a SQL
        unique index, because identification_id lives on hr.version and one employee legitimately
        owns several version rows over time: create_version (called on every promotion) copies
        the field forward onto the new row via copy_data, so a raw `unique(identification_id)`
        index would reject an employee's own second version the moment they got promoted. Scoping
        the check to "no *other* employee holds this ID" gets the real guarantee instead, and
        @api.constrains runs inside create/write themselves, so it applies the same way
        whether the record comes from the UI, an import, or a direct ORM/API call -- unlike an
        onchange, which only ever fires in the form view.
        """
        for version in self:
            national_id = version.identification_id
            if not national_id:
                continue
            # employee_id is still unset on `version` while hr.employee.create is mid-flight:
            # hr.version is created first, and only then does hr.employee link back to it. That same
            # ordering is why is_foreign_worker has to live on this model rather than on hr.employee
            # (see its own comment above). An unset employee_id never equals a real employee's id,
            # so the record being validated always excludes itself correctly, both on first creation
            # and on every later edit.
            duplicate = self.env['hr.version'].sudo().search([
                ('identification_id', '=', national_id),
                ('employee_id', '!=', version.employee_id.id),
            ], limit=1)
            if duplicate:
                raise ValidationError(_(
                    "The national ID %(value)s is already assigned to %(other)s. Each employee "
                    "must have a unique national ID.",
                    value=national_id,
                    other=duplicate.employee_id.name,
                ))
