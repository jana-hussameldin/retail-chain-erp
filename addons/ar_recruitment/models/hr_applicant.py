# -*- coding: utf-8 -*-
import re

from odoo import _, api, fields, models, tools
from odoo.exceptions import ValidationError

from odoo.addons.ar_hr.models.retail_national_id import national_id_facts

# Western digits only: Python's \d takes any script's, and an ID stored in Eastern digits had no
# birth date and was never found by the status page.
NATIONAL_ID_RE = re.compile(r'^[0-9]{14}$')
# Arabic-Indic and Persian digits typed on a phone keyboard, as the Western ones they stand for.
EASTERN_DIGITS = str.maketrans('٠١٢٣٤٥٦٧٨٩۰۱۲۳۴۵۶۷۸۹', '01234567890123456789')


def western_digits(value):
    return value.translate(EASTERN_DIGITS) if isinstance(value, str) else value


# An Arabic phone keyboard types ٠-٩; hiring checks the phone in Western digits, and WhatsApp
# links and the status page compare them too.
WESTERN_DIGIT_FIELDS = ('id_card_number', 'mobile_1', 'mobile_2', 'whatsapp_number',
                        'partner_phone')


class CandidateError(ValidationError):
    """A refusal written for the candidate about their own answers: the public application form
    shows it as it is, and answers every other error with a generic message."""


class HrApplicant(models.Model):
    _inherit = 'hr.applicant'

    # ------------------------------------------------------------------ Personal Information
    photo = fields.Binary(string='Personal Photo', attachment=True)
    application_date = fields.Date(string='Application Date', default=fields.Date.context_today)
    birth_date = fields.Date(string='Date of Birth')
    birth_place = fields.Char(string='Place of Birth')
    nationality_id = fields.Many2one('res.country', string='Nationality')
    # Sensitive under Law 151/2020 (personal data protection): visible to HR only, not to
    # everyone who can merely open the Recruitment app, and excluded from exports/reports for
    # anyone else by the same `groups` kwarg (not a view-level attribute, which only hides a
    # field in one arch and leaves it reachable through generic export).
    religion = fields.Selection(
        selection=[
            ('muslim', 'Muslim'),
            ('christian', 'Christian'),
            ('other', 'Other'),
        ],
        string='Religion',
        groups='hr.group_hr_user,hr.group_hr_manager',
    )

    # ------------------------------------------------------------------ Address & Identification
    id_card_address = fields.Char(string='Address on the National ID')
    id_card_governorate = fields.Char(string='Governorate (National ID)')
    current_address = fields.Char(string='Current Address')
    current_governorate = fields.Char(string='Governorate (Current Address)')
    id_card_number = fields.Char(string='National ID Number')
    id_issue_place = fields.Char(string='ID Issue Place')
    id_issue_date = fields.Date(string='ID Issue Date')
    mobile_1 = fields.Char(string='Mobile Number 1')
    mobile_2 = fields.Char(string='Mobile Number 2')
    whatsapp_number = fields.Char(string='WhatsApp Number')

    @api.constrains('id_card_number')
    def _check_id_card_number(self):
        for applicant in self:
            if applicant.id_card_number and not NATIONAL_ID_RE.match(applicant.id_card_number):
                raise CandidateError(_("The National ID number must be exactly 14 digits."))

    # ------------------------------------------------------------------ Social Status & Family
    marital_status = fields.Selection(
        selection=[
            ('single', 'Single'),
            ('married', 'Married'),
            ('married_with_dependents', 'Married, With Dependents'),
            ('divorced', 'Divorced'),
            ('widowed', 'Widowed'),
        ],
        string='Marital Status',
    )
    children_count = fields.Integer(string='Number of Children')

    has_social_insurance = fields.Boolean(string='Previously Enrolled in Social Insurance?')
    insurance_number = fields.Char(string='Social Insurance Number')

    # ------------------------------------------------------------------ Military Service
    military_status = fields.Selection(
        selection=[
            ('served', 'Completed the Service'),
            ('exempted', 'Permanently Exempted'),
            ('postponed', 'Postponed'),
            ('underage', 'Underage'),
            ('medical', 'Medically Exempted'),
        ],
        string='Military Service Status',
    )
    military_service_date_from = fields.Date(string='Military Service From')
    military_service_date_to = fields.Date(string='Military Service To')
    military_exemption_reason = fields.Char(string='Exemption Reason')
    military_postponement_reason = fields.Char(string='Postponement Reason')
    military_medical_reason = fields.Char(string='Medical Exemption Reason')

    @api.constrains('military_status', 'military_service_date_from', 'military_service_date_to')
    def _check_military_service_dates(self):
        for applicant in self:
            if (applicant.military_status == 'served' and applicant.military_service_date_from
                    and applicant.military_service_date_to
                    and applicant.military_service_date_to
                    < applicant.military_service_date_from):
                raise CandidateError(
                    _("Military service end date cannot come before its start date."))

    # ------------------------------------------------------------------ Relatives at the Company
    has_relatives_at_company = fields.Boolean(string='Do You Have Relatives at the Company?')
    relative_ids = fields.One2many(
        'retail.applicant.relative', 'applicant_id', string='Relatives at the Company',
    )

    # ------------------------------------------------------------------ Previous Employment
    worked_before = fields.Boolean(string='Have You Worked at the Company Before?')
    previous_job_title = fields.Char(string='Previous Job Title')
    # The branches and head office only, as the website offers them: the bare field offered every
    # section of every branch (الاستلامات، الأمن...) by its full path.
    previous_branch_id = fields.Many2one(
        'hr.department', string='Previous Branch',
        domain=lambda self: self.env['hr.department']._retail_branches_domain())
    previous_leave_date = fields.Date(string='Date Left')
    previous_leave_reason = fields.Char(string='Reason for Leaving')

    # ------------------------------------------------------------------ Education
    qualification = fields.Char(string='Educational Qualification')
    school_university = fields.Char(string='School / University Name')
    graduation_year = fields.Char(string='Graduation Year')
    specialization = fields.Char(string='Specialization')

    # ------------------------------------------------------------------ Experience & Training
    experience_ids = fields.One2many(
        'retail.applicant.experience', 'applicant_id', string='Previous Work Experience',
    )
    training_ids = fields.One2many(
        'retail.applicant.training', 'applicant_id', string='Training Courses',
    )

    # ------------------------------------------------------------------ Health Declaration
    # Sensitive under Law 151/2020, same reasoning and same mechanism as `religion` above.
    has_health_issue = fields.Boolean(
        string='Any Illness, Disability, or Prior Surgery?',
        groups='hr.group_hr_user,hr.group_hr_manager',
    )
    health_details = fields.Text(
        string='Health Details',
        groups='hr.group_hr_user,hr.group_hr_manager',
    )

    # ------------------------------------------------------------------ Availability, Referral,
    # References & Salary
    availability_start_date = fields.Date(string='Available to Start On')
    # Referral source reuses hr.applicant's own `source_id` (utm.source, already on the standard
    # form): a second, parallel Char field here would just be a second answer to the same
    # question, with no rule saying which one is real.
    reference_ids = fields.One2many(
        'retail.applicant.reference', 'applicant_id', string='References',
    )
    parent_name = fields.Char(string="Parent's Name")
    parent_job = fields.Char(string="Parent's Job")
    parent_mobile = fields.Char(string="Parent's Mobile Number")
    current_salary = fields.Char(string='Current Salary')
    expected_salary = fields.Char(string='Expected Salary')

    # ------------------------------------------------------------------ Declaration & Signatures
    declaration_agreed = fields.Boolean(string='I Confirm the Declaration Above')
    declarant_name = fields.Char(string='Declarant Name')
    declaration_signature = fields.Binary(string='Declarant Signature', attachment=True)
    declaration_date = fields.Date(string='Declaration Date')

    # ------------------------------------------------------------------ Internal Review -
    # Department Head
    department_recommendation = fields.Text(string='Department Head Recommendation')
    department_head_name = fields.Char(string='Department Head Name')
    department_head_signature = fields.Binary(string='Department Head Signature', attachment=True)

    # ------------------------------------------------------------------ Internal Review - HR
    # Department Not a parallel opinion of its own: reading it looks at the applicant's real
    # pipeline state (active / refused, and whether the stage reached is the one marked "hired"),
    # and writing it moves exactly those same fields. "Accepted" without a specific hired stage in
    # mind would be a guess this model has no business making, so it lands on whichever stage the
    # structure already marks `hired_stage=True` -- the one meaning already fixed elsewhere in the
    # pipeline.
    hr_decision = fields.Selection(
        selection=[
            ('accepted', 'Accepted'),
            ('rejected', 'Rejected'),
            ('under_review', 'Under Review'),
        ],
        string='HR Decision', compute='_compute_hr_decision', inverse='_inverse_hr_decision',
        store=False,
    )
    hr_officer_name = fields.Char(string='HR Officer Name')
    hr_officer_signature = fields.Binary(string='HR Officer Signature', attachment=True)
    hr_decision_date = fields.Date(string='HR Decision Date')
    recommended_job_id = fields.Many2one('hr.job', string='Recommended For Job')
    proposed_salary = fields.Char(string='Proposed Salary')
    general_manager_name = fields.Char(string='General Manager Name')
    general_manager_signature = fields.Binary(string='General Manager Signature',
                                              attachment=True)
    general_manager_date = fields.Date(string='General Manager Approval Date')

    @api.depends('active', 'stage_id', 'stage_id.hired_stage')
    def _compute_hr_decision(self):
        for applicant in self:
            if not applicant.active:
                applicant.hr_decision = 'rejected'
            elif applicant.stage_id.hired_stage:
                applicant.hr_decision = 'accepted'
            else:
                applicant.hr_decision = 'under_review'

    def _inverse_hr_decision(self):
        hired_stage = self.env['hr.recruitment.stage'].search([('hired_stage', '=', True)],
                                                               limit=1)
        for applicant in self:
            if applicant.hr_decision == 'rejected':
                applicant.active = False
            elif applicant.hr_decision == 'accepted':
                applicant.active = True
                if hired_stage:
                    applicant.stage_id = hired_stage
            elif applicant.hr_decision == 'under_review':
                applicant.active = True

    # The date of birth the national ID already says, filled only where it is empty -- what the
    # applicant or HR typed stays, as on the employee.
    @api.onchange('id_card_number')
    def _onchange_retail_birth_date_from_id(self):
        born, _sex = national_id_facts(western_digits(self.id_card_number))
        if born and not self.birth_date:
            self.birth_date = born

    @api.model_create_multi
    def create(self, vals_list):
        for vals in vals_list:
            for name in WESTERN_DIGIT_FIELDS:
                if vals.get(name):
                    vals[name] = western_digits(vals[name])
            if not vals.get('birth_date'):
                born, _sex = national_id_facts(vals.get('id_card_number'))
                if born:
                    vals['birth_date'] = born
        return super().create(vals_list)

    def write(self, vals):
        vals = dict(vals, **{name: western_digits(vals[name])
                             for name in WESTERN_DIGIT_FIELDS if vals.get(name)})
        result = super().write(vals)
        if vals.get('id_card_number'):
            for applicant in self.filtered(lambda a: not a.birth_date):
                born, _sex = national_id_facts(applicant.id_card_number)
                if born:
                    applicant.birth_date = born
        return result

    def _inverse_partner_email(self):
        """Odoo links an applicant with no contact to any contact already holding the email,
        preferring a staff member's; HR's next edit of the applicant's name or phone was then
        written onto that person's contact, renaming their user, and hiring made it the new
        employee's work contact. An applicant is linked to an outside
        contact only -- another application's, say -- and otherwise gets one of their own."""
        for applicant in self:
            email_normalized = tools.email_normalize(applicant.email_from or '')
            if applicant.partner_id or not email_normalized or not applicant.partner_name:
                continue
            applicant.partner_id = applicant._partner_find_from_emails_single(
                [applicant.email_from], no_create=False,
                filter_found=lambda partner: partner.partner_share
                and not partner.sudo().user_ids and not partner.sudo().employee_ids,
                additional_values={
                    email_normalized: {
                        'lang': self.env.lang,
                        'name': applicant.partner_name,
                        'phone': applicant.partner_phone,
                    },
                },
            )
        return super()._inverse_partner_email()

    @api.onchange('has_social_insurance')
    def _onchange_has_social_insurance(self):
        if not self.has_social_insurance:
            self.insurance_number = False

    @api.onchange('has_relatives_at_company')
    def _onchange_has_relatives_at_company(self):
        if not self.has_relatives_at_company:
            self.relative_ids = [(5, 0, 0)]

    @api.onchange('worked_before')
    def _onchange_worked_before(self):
        if not self.worked_before:
            self.previous_job_title = False
            self.previous_branch_id = False
            self.previous_leave_date = False
            self.previous_leave_reason = False

    @api.onchange('has_health_issue')
    def _onchange_has_health_issue(self):
        if not self.has_health_issue:
            self.health_details = False


MARITAL_TO_EMPLOYEE = {'single': 'single', 'married': 'married',
                       'married_with_dependents': 'married', 'divorced': 'divorced',
                       'widowed': 'widower'}


class HrApplicantBranch(models.Model):
    _inherit = 'hr.applicant'

    @api.depends('job_id', 'job_id.department_id')
    def _compute_department(self):
        """An applicant keeps the branch they applied to; only one without a branch takes the job's.
        A job is shared by every branch and has no department of its own, and Odoo recomputes the
        applicants of a job whenever its department is set or worked out again: that emptied the branch of every applicant to the job."""
        kept = self.filtered('department_id')
        for applicant in kept:
            applicant.department_id = applicant.department_id
        super(HrApplicantBranch, self - kept)._compute_department()


class HrApplicantInsurance(models.Model):
    _inherit = 'hr.applicant'

    # Chosen at hiring and carried into the employee: nobody is insured yet, and the day the company
    # starts insuring, HR decides it per person here. The payslip calculates insurance from the
    # month the employee's status says "insured", and only then.
    insurance_on_hire = fields.Selection(
        [('uninsured', 'Not insured'), ('insured', 'Insured')],
        string="Social insurance on hiring", default='uninsured')


class HrApplicantHire(models.Model):
    """The application follows the person into their employee file.

    Everything the candidate typed on the website -- photo, birth date and place, nationality,
    national ID, family, insurance number, address, phones, education, the parent to call -- is
    written into the new employee when they are hired, instead of HR typing it a second time.
    Only filled fields are carried, so nothing Odoo would have set is overwritten with blanks."""
    _inherit = 'hr.applicant'

    def _get_employee_create_vals(self):
        values = super()._get_employee_create_vals()
        carried = {
            'image_1920': self.photo,
            'birthday': self.birth_date,
            'place_of_birth': self.birth_place,
            'country_id': self.nationality_id.id,
            'identification_id': self.id_card_number,
            'marital': MARITAL_TO_EMPLOYEE.get(self.marital_status),
            'children': self.children_count,
            'ssnid': self.insurance_number,
            'private_street': self.current_address or self.id_card_address,
            'private_city': self.current_governorate or self.id_card_governorate,
            'private_phone': self.partner_phone or self.whatsapp_number,
            'study_field': self.specialization or self.qualification,
            'study_school': self.school_university,
            'emergency_contact': self.parent_name,
            'emergency_phone': self.parent_mobile,
            'retail_insurance_status': self.insurance_on_hire or 'uninsured',
        }
        values.update({key: value for key, value in carried.items() if value})
        # The probation end, its review and the employment window all start from it; left empty,
        # someone hired here had no probation at all.
        values.setdefault('hire_date', fields.Date.context_today(self, self.date_closed or None))
        return values
