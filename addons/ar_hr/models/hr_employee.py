import re

import logging

from odoo import _, api, fields, models
from odoo.exceptions import UserError, ValidationError

_logger = logging.getLogger(__name__)

from .retail_job_descriptions import job_level
from .hr_version import (grant_ceo_read_access, grant_finance_manager_wage_access,
                         grant_operations_read_access)

# Egyptian mobile numbers are 11 digits and always start with 01 (010, 011, 012 and 015 are the
# operator prefixes in use). Only the leading 01 is enforced, so a future operator prefix will not
# need a code change. Landlines are shorter even with their area code, which is why the secondary
# number is allowed a smaller range.
PRIMARY_PHONE_PATTERN = re.compile(r'^01\d{9}$')
SECONDARY_PHONE_PATTERN = re.compile(r'^\d{7,11}$')
PHONE_SEPARATORS = re.compile(r'[\s\-()]')

EMPLOYEE_CODE_SEQUENCE = 'retail.employee.code'
# Enough to step over a block of codes carried in from an older system, small enough that a
# misconfigured sequence fails loudly instead of spinning.
MAX_EMPLOYEE_CODE_ATTEMPTS = 50

# What makes an employee a branch's manager: being made one, moved to another branch, or brought
# back from the archive. See _retail_take_branch_manager_seat.
BRANCH_MANAGER_FIELDS = frozenset({'job_id', 'job_title', 'department_id', 'active'})


def readable_field_names(records, field_names):
    """The names among `field_names` that the current user may read on `records`' model.

    Odoo's avatar card asks for a fixed list that includes the work email and phone. One field the
    reader may not read refuses the whole card, so the card is served what may be read and simply
    shows less to somebody outside HR.
    """
    return [
        name for name in field_names
        if name in records._fields and records._has_field_access(records._fields[name], 'read')
    ]


def watch_only_employee_ids(env):
    """Employees of the users who only watch (the owner and the CCO).

    they are never somebody to pick -- for a roster, an order, an advance or
    anything else -- so every employee dropdown leaves them out. Their records stay, as their
    accounts need them.
    """
    watch = env.ref('retail_dashboard.group_watch_only', raise_if_not_found=False)
    if not watch:
        return []
    users = watch.sudo().all_user_ids
    return env['hr.employee'].sudo().with_context(active_test=False).search(
        [('user_id', 'in', users.ids)]).ids


def without_watch_only(env, domain):
    hidden = watch_only_employee_ids(env)
    return list(domain or []) + [('id', 'not in', hidden)] if hidden else domain


class HrEmployee(models.Model):
    _inherit = 'hr.employee'

    # Fields carrying `groups` follow the convention documented on hr.employee: anything that lives
    # only on hr.employee (and not on hr.employee.public) must be restricted, otherwise it gets
    # prefetched for users who have no access to the model. Lives on hr.employee rather than
    # hr.version because it identifies the person, not a period of their employment: a promotion
    # creates a new version but must never change the code printed on their contract and payslips.
    # Left writable so codes carried over from an earlier system can be typed in; the sequence only
    # fills the blank ones. Deliberately the one field here without `groups`: a staff number is no
    # more sensitive than a name, and everyone from a team leader to the payroll clerk needs to
    # quote it. Leaving it ungated is only safe because it is mirrored onto hr.employee.public in
    # hr_employee_public.py -- the convention on this model is that an hr.employee-only field must
    # be restricted, or it gets prefetched for users with no access to the model at all.
    employee_code = fields.Char(
        string="Employee Code",
        copy=False,
        index=True,
        tracking=True,
        # readonly so nobody can type one by hand: a code entered manually ahead of the sequence
        # (GH-0025 while the counter is still at 22) sits there as a landmine until the counter
        # reaches it, and then every save fails on the unique index with a raw database error.
        # An import or a migration script can still set it, since readonly is a UI-level guard.
        readonly=True,
        help="Retail Chain staff number, assigned automatically as GH-0001, GH-0002, ...",
    )
    # Senior management: the owner, the CCO and the GM run the company rather than work in it, so
    # they are left out of every employee list, every headcount and the payroll run. Ungated and
    # mirrored onto hr.employee.public, like employee_code, because the lists every role opens
    # filter on it. Set by res.users._retail_mark_executives, never typed.
    retail_is_executive = fields.Boolean(
        string="Senior Management", index=True, readonly=True, copy=False,
        help="Left out of employee lists, headcounts and the payroll run.")
    # Their order on the Senior Management list: the owner, then res.users.EXECUTIVE_NAMES in order.
    # Set with the flag, never typed. HR's: a field on hr.employee that hr.employee.public lacks
    # refuses every other reader (the time-off overview read the employee and failed for a branch
    # account).
    retail_executive_rank = fields.Integer(string="Senior Management Order", readonly=True,
                                               copy=False, groups='hr.group_hr_user')
    hire_date = fields.Date(
        string="Hire Date",
        groups="hr.group_hr_user",
        tracking=True,
        help="Date the employee first joined the company. Distinct from the contract start date, "
             "which changes with every new contract version.",
    )
    previous_experience = fields.Text(
        string="Previous Experience",
        groups="hr.group_hr_user",
    )
    # is_foreign_worker is defined on hr.version and reaches this model through _inherits.
    # The documents hang off the employee rather than the version: a residence permit belongs to
    # the person and outlives any single contract version.
    foreign_document_ids = fields.One2many(
        'retail.foreign.document',
        'employee_id',
        string="Foreign Worker Documents",
        groups="hr.group_hr_user",
    )

    # House rule 10: outside HR nobody reads a colleague's phone or email. Odoo leaves these three
    # open to whoever may read the employee, and here team leaders read their own people on
    # hr.employee itself. A person still sees their own through My Profile, which res.users serves
    # whatever the field's groups.
    work_email = fields.Char(groups="hr.group_hr_user")
    work_phone = fields.Char(groups="hr.group_hr_user")
    mobile_phone = fields.Char(groups="hr.group_hr_user")
    # private_phone carries the rule rather than work_phone/mobile_phone: those two are rewritten
    # into international format by hr's own onchange as soon as the company has a country
    # (hr_employee.py `_onchange_phone_validation_employee`), which would turn 01012345678 into +20
    # 10 1234 5678 and break a fixed-length check. private_phone is left untouched by Odoo. Not
    # required=True, and that is a reversal worth explaining. It used to be, backed by a constraint
    # and a create override, and between them they made an employee without a phone impossible
    # through any channel. That also made Odoo's own "Create Employee" button on a user impossible
    # to press: it writes the employee first and leaves you to fill in the details, which is a
    # legitimate way to work and not something to design against. The guarantee has moved rather
    # than gone. The form still marks it required, so HR filling an employee in cannot skip it; the
    # constraint below still rejects a malformed number; and _sync_missing_phone_reminders keeps an
    # open reminder against anyone who slipped through, so a blank is a visible piece of unfinished
    # work rather than a silent hole.
    private_phone = fields.Char()

    # Held so the reminder can be withdrawn the moment the number arrives. A plain boolean, as
    # used for document expiry, would say a reminder exists without saying which one.
    phone_reminder_activity_id = fields.Many2one(
        'mail.activity',
        string="Missing Phone Reminder",
        groups="hr.group_hr_user",
        copy=False,
        ondelete='set null',
    )
    # Same arrangement as the phone reminder above, for the same reason: the card number is
    # mandatory in the form but not in the model, because an employee can legitimately reach this
    # database before anyone has collected it -- an import off a biometric terminal, for one.
    national_id_reminder_activity_id = fields.Many2one(
        'mail.activity',
        string="Missing National ID Reminder",
        groups="hr.group_hr_user",
        copy=False,
        ondelete='set null',
    )
    secondary_phone = fields.Char(
        string="Secondary Phone",
        groups="hr.group_hr_user",
        help="Optional second number, typically a landline, so it may be shorter than a mobile.",
    )

    # Added while importing branch staff carried over from the pre-Odoo HR sheet, which tracks two
    # numbers per person: this one is the SHORT, per-branch number the sheet calls "رقم وظيفي" (e.g.
    # 40, 3402); the other -- the same sheet's "الكود الجديد" -- is a globally unique number in the
    # same shape employee_code already covers, so it is written straight into employee_code on
    # import rather than duplicated in a second field. Lives on hr.employee, not hr.version, for the
    # same reason employee_code does: it identifies the person carried over from the old system, not
    # a period of their employment.
    retail_legacy_job_number = fields.Char(
        string="Legacy Job Number",
        groups="hr.group_hr_user",
        help="The short per-branch staff number from the pre-Retail HR sheet (رقم وظيفي). Kept for "
             "reference only -- employee_code is the number now printed on contracts and payslips.",
    )
    # A status HR tracks independently of whether a number has been captured: "غير مؤمن" describes
    # policy, not a blank field. Kept separate from ssnid (the number itself, on hr.version)
    # because an employee can be enrolled with the number not yet on file, or the reverse.
    retail_insurance_status = fields.Selection(
        selection=[('insured', "Insured"), ('uninsured', "Not Insured")],
        string="Social Insurance Status",
        groups="hr.group_hr_user",
        tracking=True,
    )
    # Some head-office staff -- the office manager, the quality controller -- only ever ask, and
    # what they ask for is HR's to decide, not one named manager's. A flag on the person rather than
    # a rule by department, because the IT staff sitting beside them still go to their own direct
    # manager.
    retail_requests_to_hr = fields.Boolean(
        string="Requests Go to HR",
        groups="hr.group_hr_user",
        tracking=True,
        help="This person's permissions, leave and official errands are decided by HR -- any HR "
             "officer -- instead of their direct manager. Every HR officer "
             "sees them in My Tasks and is told when one is submitted.",
    )

    # ------------------------------------------------------------------ who decides for this person
    # One rule, asked by more than one module: attendance permissions first, and now Time Off. A
    # branch has no login, so nothing waits on its manager: what its staff ask for is HR's. Head
    # office keeps the plain rule, the person's own direct manager, unless HR's flag on the person
    # says HR.

    def _retail_is_own_branch_manager(self):
        """Whether this person runs the branch they work in: their own requests are the General
        Manager's."""
        self.ensure_one()
        me = self.sudo()
        branch = me.department_id._retail_branch() if me.department_id else me.department_id
        return bool(branch) and branch.manager_id == me

    def _retail_requests_go_to_hr(self):
        """True when HR in general, not one named manager, decides this person's requests.

        sudo: the flag is HR's field, and it is asked on behalf of whoever is submitting or
        deciding -- the employee himself included -- who may not be able to read it.
        """
        self.ensure_one()
        me = self.sudo()
        if me.retail_requests_to_hr:
            return True
        in_branch = bool(me.department_id) and bool(me.department_id._retail_branch())
        return in_branch and not self._retail_is_own_branch_manager()

    def _retail_decided_by_the_general_manager(self):
        """Whether this person is an HR officer, whose own requests nobody in a branch decides.

        They went to the General Manager; another HR officer
        decides them (_retail_other_hr_decider), and the General Manager only when there is
        no other. Not the General Manager himself, who cannot decide his own, and not the
        administrator.
        """
        self.ensure_one()
        user = self.sudo().user_id
        if not user or user._is_system():
            return False
        return (user.has_group('hr.group_hr_user')
                and not user._retail_is_gm_approver()
                and not user._retail_is_watch_only())

    def _retail_other_hr_decider(self):
        """Another HR officer who decides HR's work, as an employee record: the one who decides
        an HR officer's own permission, errand or leave. Never the officer, nor anybody who only watches; the first by login, so
        every request of the same person goes to the same colleague. Empty when there is none."""
        self.ensure_one()
        me = self.sudo().user_id
        for user in self.env['retail.task.board']._retail_hr_officers().sorted('id'):
            if user == me or not user._retail_decides_hr_work():
                continue
            employee = user._retail_own_employee()
            if employee and employee != self.sudo():
                return employee
        return self.env['hr.employee']

    def _retail_request_decider(self):
        """Who is entitled to decide a request of this employee's, as an employee record.

        Empty means nobody is set up to decide yet -- no manager at all -- and callers say what
        that means for them rather than this method guessing. It is also empty for somebody whose
        requests go to HR (_retail_requests_go_to_hr): no one person decides for them, so a
        caller that needs to know HR is the answer asks that first.
        """
        self.ensure_one()
        Users = self.env['res.users']
        # An HR officer's own permission, errand or leave went to the General Manager. HR finishes
        # its own work, so another HR officer who decides HR's work decides it -- never the officer
        # -- and the General Manager only when there is no other. The General Manager's own still
        # goes to HR, below.
        if self._retail_decided_by_the_general_manager():
            other = self._retail_other_hr_decider()
            if other:
                return other
            gm = Users._retail_general_managers().sorted('id')[:1]
            if gm:
                return gm._retail_own_employee()
        if self._retail_requests_go_to_hr():
            return self.env['hr.employee']
        if self._retail_is_own_branch_manager():
            gm = Users._retail_general_managers().sorted('id')[:1]
            if gm:
                return gm._retail_own_employee()
        return self.parent_id

    # A plain SQL unique index is enough here, unlike identification_id: that one lives on
    # hr.version, where one employee legitimately owns several rows over time, so it needs the
    # Python constraint in hr_version.py instead. employee_code lives on hr.employee -- one row per
    # person -- so the database can enforce it directly. Postgres allows repeated NULLs, which is
    # what lets an employee exist briefly without a code before the backfill reaches them.
    _employee_code_uniq = models.Constraint(
        'unique (employee_code)',
        "This employee code is already assigned to another employee.",
    )

    def _register_hook(self):
        super()._register_hook()
        grant_operations_read_access(self)
        grant_ceo_read_access(self)
        grant_finance_manager_wage_access(self)

    def get_avatar_card_data(self, fields):
        return super().get_avatar_card_data(readable_field_names(self, fields))

    @api.model
    def _get_certificate_selection(self):
        """Replace Odoo's certificate ladder with the Egyptian one.

        hr ships Graduate / Bachelor / Master / Doctor / Other, which misses the qualification most
        of the workforce actually holds -- a دبلوم (vocational diploma) -- and has no way to record
        an employee with no certificate at all. "Graduate" and "Other" are dropped rather than
        translated: neither maps onto a rung of the Egyptian ladder, and leaving them in gives HR
        two plausible choices for the same person.

        doctor/master/bachelor keep hr's own keys so any value already stored survives; only the
        three new rungs introduce keys of their own. Ordered most senior first, which is how the
        ladder is quoted locally.
        """
        return [
            ('doctor', self.env._("Doctorate")),
            ('master', self.env._("Master's Degree")),
            ('bachelor', self.env._("Bachelor's Degree")),
            ('diploma', self.env._("Diploma")),
            ('high_school', self.env._("High School")),
            ('none', self.env._("No Certificate")),
        ]

    @api.model
    def _next_employee_code(self):
        """Next code from the sequence, or False if the sequence has not been loaded yet.

        next_by_code returns False rather than raising when the sequence is missing, which happens
        during the module's own installation: hr.employee records seeded by other data files may be
        created before this module's sequence exists. Those employees simply keep an empty code
        until _retail_backfill_employee_codes fills it in at the end of the load.

        Codes already in use are skipped rather than handed out again. The field is readonly, so
        HR cannot type a clashing code from the interface, but an import or a migration from an
        older system can seat one anywhere in the range -- and the counter walking into it later
        would surface as a raw unique-index error on an unrelated employee's save, at whatever
        moment the counter happened to reach it.
        """
        sequence = self.env['ir.sequence'].sudo()
        employees = self.sudo().with_context(active_test=False)
        for _attempt in range(MAX_EMPLOYEE_CODE_ATTEMPTS):
            code = sequence.next_by_code(EMPLOYEE_CODE_SEQUENCE)
            if not code:
                return False
            if not employees.search_count([('employee_code', '=', code)]):
                return code
        raise UserError(_(
            "Could not allocate an employee code: the last %(attempts)s numbers the sequence "
            "produced are all in use. Ask an administrator to move the Employee Code sequence "
            "past the codes already taken.",
            attempts=MAX_EMPLOYEE_CODE_ATTEMPTS,
        ))

    @api.model
    def _retail_refresh_team_leader_rules(self):
        """Push the current supervision domains onto an already-installed database.

        The rules are seeded inside a noupdate block, so editing the XML alone reaches a fresh
        install and nothing else. Restating them here is deliberate for security records: a
        narrowed or widened boundary has to travel to every database, and a rule an administrator
        has hand-edited is exactly the situation this should overwrite rather than preserve.

        The team leader pair used `= user.employee_id.id`, which reads as `= False` for a user who
        holds the group without being linked to an employee, and that matches every employee who
        has no manager rather than none. `in ...ids` cannot express that mistake.
        """
        domains = {
            'ar_hr.hr_employee_rule_team_leader':
                "[('parent_id', 'in', user.employee_id.ids)]",
            'ar_hr.hr_version_rule_team_leader':
                "[('employee_id.parent_id', 'in', user.employee_id.ids)]",
        }
        for xml_id, domain in domains.items():
            rule = self.env.ref(xml_id, raise_if_not_found=False)
            if rule and rule.domain_force != domain:
                rule.domain_force = domain

    # The xmlids of the seeded placeholder staff. Named here rather than matched on the Arabic
    # name, because a name is something HR may legitimately edit and an xmlid is not.
    _RETAIL_PLACEHOLDER_PREFIXES = ('branch_manager_', 'branch_staff_')
    _RETAIL_PLACEHOLDERS_DISMISSED = 'ar_hr.branch_placeholders_removed'

    @api.model
    def _retail_clean_orphan_versions(self):
        """Drop hr.version rows whose employee is gone.

        Deleting an employee does NOT take their versions with them -- the foreign key nulls the
        link instead -- so the rows survive holding the national IDs and phone numbers of people
        who no longer exist. Nothing can see them, and they are not harmless: the national ID
        uniqueness check counts them, so the seed could not be reloaded and reported the ID as
        "already assigned to False". A row nobody can reach that still refuses a value to somebody
        who can is the worst shape a leftover takes.
        """
        orphans = self.env['hr.version'].sudo().with_context(active_test=False).search(
            [('employee_id', '=', False)])
        if orphans:
            _logger.info("retail: removing %d version row(s) whose employee no longer exists",
                         len(orphans))
            orphans.unlink()
        return len(orphans)

    @api.model
    def _retail_forget_dismissed_placeholders(self):
        """Do not resurrect placeholder staff somebody deliberately deleted.

        The placeholders live in a noupdate block, which protects them only while they EXIST:
        deleting one takes its ir_model_data row with it, so the next upgrade sees no xmlid and
        creates the record again from scratch. The twenty-one placeholders removed
        would have come back on the next -u, quietly, into a database that had just been cleaned.

        A marker is the only thing that can tell the two cases apart, because the absence of a
        record looks identical whether it was never installed or was thrown away on purpose. The
        same reason the overtime eligibility backfill needed one.
        """
        parameter = self.env['ir.config_parameter'].sudo()
        if parameter.get_param(self._RETAIL_PLACEHOLDERS_DISMISSED) != '1':
            return 0
        data = self.env['ir.model.data'].sudo().search([
            ('module', '=', 'ar_hr'), ('model', '=', 'hr.employee')])
        recreated = self.browse([
            row.res_id for row in data
            if row.name.startswith(self._RETAIL_PLACEHOLDER_PREFIXES)
        ]).exists()
        if not recreated:
            return 0
        _logger.info("retail: %d placeholder employee(s) were recreated by the upgrade and "
                     "have been removed again", len(recreated))
        for employee in recreated:
            try:
                employee.unlink()
            except Exception:                                           # noqa: BLE001
                # Something real now points at it. Archiving keeps that pointer valid while still
                # taking the placeholder out of every default search.
                employee.write({'active': False})
        self._retail_clean_orphan_versions()
        return len(recreated)

    @api.model
    def _retail_backfill_seeded_national_ids(self):
        """Give the seeded placeholder employees a national ID.

        The ID only became mandatory after these records were already seeded, and their <record>
        entries sit inside a noupdate block, so a plain upgrade never revisits them -- HR would hit
        the new constraint the first time they opened one of them to edit. Derives the same value
        the XML now writes on a fresh install, so both paths agree.

        Placeholder by construction: governorate code 88 does not exist, so these can never collide
        with a real Egyptian card number. They disappear with the rest of the demo data.
        """
        xml_ids = []
        for branch in range(1, 8):
            xml_ids.append(f'ar_hr.branch_manager_{branch}')
            xml_ids.extend(f'ar_hr.branch_staff_{branch}_{n}' for n in (1, 2))

        for xml_id in xml_ids:
            employee = self.env.ref(xml_id, raise_if_not_found=False)
            if not employee or employee.identification_id:
                continue
            # Derived from the seeded phone number, which is what the XML keys these off too, so
            # a fresh install and an upgraded database end up with identical values.
            serial = int((employee.private_phone or '0')[-4:])
            employee.identification_id = f'2900101880{serial:04d}'

    @api.model
    def _retail_backfill_employee_codes(self):
        """Give a code to every employee that has none.

        Runs on install and on every upgrade (see retail_employee_code_data.xml). active_test
        is switched off deliberately: an archived employee with no code would otherwise be skipped
        here and then collide with the unique index the day HR unarchives them.
        """
        employees = self.sudo().with_context(active_test=False).search(
            [('employee_code', '=', False)], order='id',
        )
        for employee in employees:
            code = self._next_employee_code()
            if not code:
                break
            employee.employee_code = code

    @api.model
    def _retail_branch_for_vals(self, vals):
        """The labelled branch implied by a set of create values, before the record exists.

        Walks up from the department in the values, so somebody hired into a sub-department of a
        branch still gets that branch's series. Returns an empty recordset when there is no
        department or nothing on the way up is labelled.
        """
        department_id = vals.get('department_id')
        if not department_id:
            return self.env['hr.department']
        department = self.env['hr.department'].browse(department_id)
        seen = set()
        while department and department.id not in seen:
            seen.add(department.id)
            if department.branch_code:
                return department
            department = department.parent_id
        return self.env['hr.department']

    @api.model
    def name_search(self, name='', domain=None, operator='ilike', limit=100):
        return super().name_search(name, without_watch_only(self.env, domain), operator, limit)

    def name_create(self, name):
        """Refused, on purpose.

        A quick-create from a dropdown carries nothing but a name -- no department, so no branch,
        so the employee code falls all the way back to the old company-wide GH- series instead of
        the branch's own numbering. That is exactly how the GH- employees already on file were
        made, and every one of them had to be renumbered by hand later. The full New Employee form
        (retail.attendance.punch.action_create_employee opens it pre-filled with the terminal's
        branch) is the only way in now, so the branch is always known before a code is issued.
        """
        raise UserError(_(
            "An employee cannot be created by typing a name here -- the branch has to be known "
            "first, or the employee code cannot be assigned correctly. Open the full New Employee "
            "form instead."))

    @api.model_create_multi
    def create(self, vals_list):
        reserved = set()
        for vals in vals_list:
            # `or None` so an explicitly blank string is treated as "assign me one" rather than
            # being stored as '', which the unique index would treat as a real, repeatable value.
            if not vals.get('employee_code') and vals.get('department_id'):
                numbered = self._retail_numbered_branch(
                    self.env['hr.department'].browse(vals['department_id']))
                if numbered:
                    file_number, code = self._retail_numbered_branch_code(
                        numbered, vals.get('retail_legacy_job_number'), reserved)
                    vals.update(retail_legacy_job_number=file_number, employee_code=code)
                    reserved.add(code)
                    continue
            if not vals.get('employee_code'):
                # A labelled branch issues its own numbers (LM1-0001) so that each site counts
                # from one; anything else falls back to the company-wide GH- series rather than
                # inventing a prefix. See employee_code_sequence.py.
                branch = self._retail_branch_for_vals(vals)
                vals['employee_code'] = (
                    self._retail_next_branch_code(branch) if branch else False
                ) or self._next_employee_code() or None
        employees = super().create(vals_list)
        employees._sync_missing_phone_reminders()
        employees._sync_missing_national_id_reminders()
        employees._retail_take_branch_manager_seat()
        employees._retail_contract_starts_on_hire()
        return employees

    def write(self, vals):
        # Read before the move: afterwards the department already names the new branch, and the
        # seat the person is leaving can no longer be told from the one they are taking.
        left_seats = self._retail_seats_held() if 'department_id' in vals else {}
        result = super().write(vals)
        if 'hire_date' in vals:
            self._retail_contract_starts_on_hire()
        if BRANCH_MANAGER_FIELDS & vals.keys():
            self._retail_take_branch_manager_seat(
                reactivated=not (BRANCH_MANAGER_FIELDS - {'active'}) & vals.keys())
        if left_seats:
            self._retail_leave_branch_manager_seats(left_seats)
        if 'private_phone' in vals:
            self._sync_missing_phone_reminders()
        # is_foreign_worker matters as much as the number itself: ticking it removes the
        # requirement, and unticking it creates one.
        if 'identification_id' in vals or 'is_foreign_worker' in vals:
            self._sync_missing_national_id_reminders()
        # Archiving is how a leaver leaves; their to-dos go with them, and come back on a restore.
        if 'active' in vals:
            self._sync_missing_phone_reminders()
            self._sync_missing_national_id_reminders()
        return result

    def _retail_contract_starts_on_hire(self):
        """A first contract with no start begins on the hire date. Only ever
        fills an empty start on somebody's one contract; a later contract has its own date."""
        for employee in self.sudo():
            if employee.hire_date and not employee.contract_date_start                     and len(employee.version_ids) == 1:
                employee.version_id.contract_date_start = employee.hire_date

    def _retail_take_branch_manager_seat(self, reactivated=False):
        """Whoever HR makes a branch manager becomes the manager of that branch.

        "Branch manager" is job_level's answer, the one the second interview and the request
        routing already use, so the deputy stays a deputy. The branch is the one the employee's
        department sits in, climbing out of its sections. Odoo then moves to the new manager the
        people filed under the branch department itself who reported to the old one -- not those
        in its sections, whose manager is their section's.

        Only ever fills or takes the seat, never empties it: an employee whose title changes away
        from branch manager leaves the seat as it is, because a branch with no manager has nobody
        its permissions and leaves go to, and that is HR's to decide, not a side effect of a typo.

        Taking the seat from somebody still working there is said on the branch's chatter, so the
        manager it was taken from is never displaced without a trace. And a
        former manager brought back from the archive (`reactivated`) does not take it from an
        active manager the branch has had since: he is seated only when the seat is empty or its
        holder has left, and otherwise HR is told on the branch to decide.
        """
        for employee in self.sudo():
            if not employee.active or not employee.department_id:
                continue
            titles = (employee.job_id.name, employee.job_title)
            if not any(job_level(title or '') == 'gm' for title in titles):
                continue
            branch = employee.department_id._retail_branch()
            if not branch or branch.manager_id == employee:
                continue
            holder = branch.manager_id
            if reactivated and holder.active:
                branch.message_post(body=_(
                    "%(employee)s, a branch manager, was brought back from the archive. "
                    "%(holder)s still manages this branch, so the seat was left with them; "
                    "change the branch's manager if %(employee)s is to take it.",
                    employee=employee.name, holder=holder.name))
                continue
            _logger.info("retail: %s becomes manager of %s (was %s)", employee.name,
                         branch.name, holder.name or 'nobody')
            branch.manager_id = employee
            if holder.active:
                branch.message_post(body=_(
                    "%(employee)s is now the manager of this branch, in place of %(holder)s.",
                    employee=employee.name, holder=holder.name))

    def _retail_seats_held(self):
        """The branch each of these employees manages today, by employee id."""
        seats = {}
        for employee in self.sudo().filtered('department_id'):
            branch = employee.department_id._retail_branch()
            if branch and branch.manager_id == employee:
                seats[employee.id] = branch
        return seats

    def _retail_leave_branch_manager_seats(self, seats):
        """Empty the seat a branch manager leaves by moving to another branch.

        The seat used to stay his, so he went on managing the branch he left as well as the one
        he moved to: its staff in the department-manager rules, its leave and permission requests
        through the branch decider -- house rule 10 says a one-branch role sees one branch. The
        branch he left is told on its chatter that it needs a manager, because who that is stays
        HR's decision. A move between sections of the same branch keeps the seat.
        """
        for employee in self.sudo():
            branch = seats.get(employee.id)
            if not branch or branch.manager_id != employee:
                continue
            if employee.department_id and employee.department_id._retail_branch() == branch:
                continue
            _logger.info("retail: %s left %s, whose manager seat is now empty",
                         employee.name, branch.name)
            branch.manager_id = False
            branch.message_post(body=_(
                "%(employee)s has moved to %(department)s, so this branch has no manager now. "
                "Set its manager on this form.",
                employee=employee.name,
                department=employee.department_id.display_name or _("no department")))

    def _sync_missing_national_id_reminders(self):
        """Keep exactly one open reminder against every employee with no card number.

        Deliberately mirrors _sync_missing_phone_reminders, including being idempotent in both
        directions: it runs from create, from a write that touches either field, and from a
        nightly sweep, and any of the three can see the same employee.

        A foreign worker is not missing anything -- they have no Egyptian card to give -- so they
        never earn a reminder, and one already raised is withdrawn if the tick arrives later.
        """
        for employee in self:
            # The owner and the senior management are not chased for their file.
            satisfied = (
                not employee.active
                or employee.is_foreign_worker
                or employee.retail_is_executive
                or bool((employee.identification_id or '').strip())
            )

            if satisfied:
                if employee.national_id_reminder_activity_id:
                    employee.national_id_reminder_activity_id.sudo().unlink()
                continue

            if employee.national_id_reminder_activity_id:
                continue

            activity = employee.sudo().activity_schedule(
                'mail.mail_activity_data_todo',
                summary=_("%(employee)s has no card number", employee=employee.name),
                note=_(
                    "Every Egyptian employee needs their 14-digit card number on file. Open their "
                    "form and fill it in, or tick \"Foreign Worker\" if they have no Egyptian "
                    "national ID; this reminder closes itself either way."
                ),
                user_id=employee.hr_responsible_id.id or self.env.uid,
            )
            employee.national_id_reminder_activity_id = activity

    @api.model
    def _cron_remind_missing_national_ids(self):
        """Nightly sweep, so an import or an API call is caught even though it never touched a form."""
        self.with_context(active_test=False).search([])._sync_missing_national_id_reminders()

    def _sync_missing_phone_reminders(self):
        """Keep exactly one open reminder against every employee with no phone number.

        Idempotent in both directions, because it runs from three places that can each see the
        same employee: create, a write that touches the number, and the nightly job that sweeps
        everyone (which is what catches an import, or a record created while this module was at an
        older version). Adding a second reminder to someone already flagged would train HR to
        ignore them.
        """
        for employee in self:
            has_phone = bool(PHONE_SEPARATORS.sub('', employee.private_phone or ''))

            # A leaver (archived) has no file left to complete.
            if has_phone or employee.retail_is_executive or not employee.active:
                if employee.phone_reminder_activity_id:
                    # The number arrived. Leaving the reminder behind would make the list of
                    # outstanding work permanently wrong.
                    employee.phone_reminder_activity_id.sudo().unlink()
                continue

            if employee.phone_reminder_activity_id:
                continue

            activity = employee.sudo().activity_schedule(
                'mail.mail_activity_data_todo',
                summary=_("%(employee)s has no phone number", employee=employee.name),
                note=_(
                    "Every employee needs a mobile number on file. Open their form and fill in "
                    "the phone field; this reminder closes itself once it is saved."
                ),
                user_id=employee.hr_responsible_id.id or self.env.uid,
            )
            employee.phone_reminder_activity_id = activity

    @api.model
    def _cron_remind_missing_phone_numbers(self):
        """Nightly sweep, so a blank number cannot sit unnoticed however it got there."""
        self.with_context(active_test=False).search([])._sync_missing_phone_reminders()

    @api.constrains('private_phone', 'secondary_phone')
    def _check_egyptian_phone_numbers(self):
        for employee in self:
            primary = PHONE_SEPARATORS.sub('', employee.private_phone or '')
            # Absence is handled by the reminder above, not by refusing the record. A number that
            # *is* given still has to be a real one -- a malformed phone is a typo to catch now,
            # not unfinished data to chase later. That holds for each number on its own: a blank
            # primary is no reason to let a malformed secondary through.
            if primary and not PRIMARY_PHONE_PATTERN.match(primary):
                raise ValidationError(_(
                    "The phone number must be an 11-digit Egyptian mobile starting with 01, "
                    "for example 01012345678. %(value)r has %(length)s character(s) once spaces "
                    "and dashes are removed.",
                    value=employee.private_phone,
                    length=len(primary),
                ))
            secondary = PHONE_SEPARATORS.sub('', employee.secondary_phone or '')
            if secondary and not SECONDARY_PHONE_PATTERN.match(secondary):
                raise ValidationError(_(
                    "The secondary phone number must be between 7 and 11 digits. "
                    "%(value)r has %(length)s character(s) once spaces and dashes are removed.",
                    value=employee.secondary_phone,
                    length=len(secondary),
                ))
