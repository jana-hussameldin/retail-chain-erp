# -*- coding: utf-8 -*-
"""The public employment application form: the company's paper form, not hr_recruitment's own
six-field default. That default is website_hr_recruitment's generic form-builder submission
(/website/form/<model>), and it stays generic on purpose -- its one2many support is a picker over
EXISTING records (comma-separated ids), not a way to create several new rows with fields of their
own. Relatives, references, experience and training all need exactly that, so this form posts its
own JSON to its own route instead of stretching the generic one past what it is for.
"""
import base64
import binascii
import json
import logging
import math

import psycopg2

from odoo import fields, http
from odoo.exceptions import UserError, ValidationError
from odoo.http import request
from odoo.tools import consteq, escape_psql
from odoo.tools.image import binary_to_image
from odoo.tools.misc import hmac

from odoo.addons.ar_hr.models.retail_national_id import GOVERNORATE_NAMES
from odoo.addons.ar_recruitment.models.hr_applicant import CandidateError, western_digits
from odoo.addons.website.controllers.form import WebsiteForm
from odoo.addons.website.controllers.main import Website
from odoo.addons.website_hr_recruitment.controllers.main import WebsiteHrRecruitment


# Per image. A phone photo is a few megabytes; the form is public and unauthenticated, so anything
# much larger is somebody filling the attachment store rather than applying for a job.
MAX_IMAGE_BYTES = 5 * 1024 * 1024
# The whole request: the photo and the signature at their cap, inflated by base64, plus the text.
MAX_SUBMISSION_BYTES = 16 * 1024 * 1024
# What a phone camera, a scanner or the signature canvas produces.
ALLOWED_IMAGE_FORMATS = ('JPEG', 'PNG', 'WEBP')
# Signs the thank-you link, so it opens for the submission just made and for no other id.
THANK_YOU_SCOPE = 'retail-apply-thanks'
MAX_INTEGER = 2 ** 31 - 1

_logger = logging.getLogger(__name__)


class _BadImage(ValueError):
    pass


class _BadValue(ValueError):
    pass


def _thank_you_token(applicant_id):
    return hmac(request.env(su=True), THANK_YOU_SCOPE, applicant_id)


def _clean_value(model, name, value, allowed_ids=()):
    """`value` from the client as `model`'s field `name` stores it.

    Raises _BadValue for anything the field cannot take: the form is public, so a number where
    a date belongs, or an option or a record the page never offered, is refused here rather
    than left to the database.
    """
    field = model._fields[name]
    if field.type in ('char', 'text'):
        if not isinstance(value, str):
            raise _BadValue(name)
        return value.strip()
    if field.type == 'boolean':
        if not isinstance(value, bool):
            raise _BadValue(name)
        return value
    if field.type == 'integer':
        # The digits the national ID takes, Western or Eastern, and no others: str.isdigit passed
        # '²', which int refuses.
        if isinstance(value, str):
            digits = western_digits(value.strip())
            if digits.isascii() and digits.isdecimal():
                value = int(digits)
        if isinstance(value, bool) or not isinstance(value, int) \
                or not 0 <= value <= MAX_INTEGER:
            raise _BadValue(name)
        return value
    if field.type == 'date':
        if not isinstance(value, str):
            raise _BadValue(name)
        try:
            return fields.Date.to_date(value.strip())
        except ValueError:
            raise _BadValue(name) from None
    if field.type == 'selection':
        if not isinstance(value, str) or value not in field.get_values(model.env):
            raise _BadValue(name)
        return value
    if field.type == 'many2one':
        if isinstance(value, bool) or not isinstance(value, (int, str)):
            raise _BadValue(name)
        try:
            record_id = int(value)
        except ValueError:
            raise _BadValue(name) from None
        if record_id not in allowed_ids:
            raise _BadValue(name)
        return record_id
    raise _BadValue(name)


def _bad_request(names=()):
    """The answer to a submission the form itself never sends, or one the system refused."""
    return request.make_json_response({
        'error': 'bad_request', 'fields': list(names),
        'message': request.env._("Some of the answers could not be saved. Check them and try "
                                 "again."),
    }, status=400)


def _b64_image(value):
    """A data URL ("data:image/png;base64,...") or plain base64, from a <canvas> or file input,
    as the bytes a Binary field accepts. False when nothing was sent.

    Raises _BadImage for anything that was sent and is not a real image within the cap. The
    content is decoded and opened as an image, because a file only claiming to be one is exactly
    what a public form is sent.
    """
    if not value:
        return False
    if not isinstance(value, str):
        raise _BadImage()
    if ',' in value and value.strip().startswith('data:'):
        value = value.split(',', 1)[1]
    # Measured before decoding, so an oversized upload costs no memory beyond what was received.
    if len(value) * 3 // 4 > MAX_IMAGE_BYTES:
        raise _BadImage()
    try:
        raw = base64.b64decode(value, validate=True)
    except (binascii.Error, ValueError):
        raise _BadImage() from None
    if not raw or len(raw) > MAX_IMAGE_BYTES:
        raise _BadImage()
    try:
        image = binary_to_image(raw)
        if image.format not in ALLOWED_IMAGE_FORMATS:
            raise _BadImage()
        image.verify()
    except _BadImage:
        raise
    except Exception:  # noqa: BLE001 -- PIL raises a dozen kinds for a damaged or hostile file
        raise _BadImage() from None
    return value


class RetailJobApplication(WebsiteHrRecruitment):

    def _retail_branches(self):
        root = request.env.ref('ar_hr.branches_department', raise_if_not_found=False)
        if not root:
            return request.env['hr.department']
        return root.sudo()._retail_subtree()

    def _retail_job_branches(self, job):
        """The branches a candidate may apply to for this job; empty means it takes nobody."""
        # sudo: a candidate is the public user, and the requests behind a job are HR's records.
        job = job.sudo()
        if not job.is_published:
            return request.env['hr.department']
        return job._retail_offered_branches()

    @http.route('''/jobs/<model("hr.job"):job>''', type='http', auth='public', website=True,
               sitemap=True)
    def job(self, job, **kwargs):
        if not self._retail_job_branches(job):
            return request.redirect('/jobs')
        return super().job(job, **kwargs)

    @http.route('''/jobs/apply/<model("hr.job"):job>''', type='http', auth='public',
               website=True, sitemap=True)
    def jobs_apply(self, job, **kwargs):
        # A job off the website takes no application, even from a link kept from before.
        opening_branches = self._retail_job_branches(job)
        if not opening_branches:
            return request.redirect('/jobs')
        error = {}
        default = {}
        if 'website_hr_recruitment_error' in request.session:
            error = request.session.pop('website_hr_recruitment_error')
            default = request.session.pop('website_hr_recruitment_default')
        branches = self._retail_branches()
        return request.render('ar_recruitment.jobs_apply_form', {
            'job': job,
            'error': error,
            'default': default,
            'branches': branches,
            'opening_branches': opening_branches,
            # (code, name) for the governorate list; the code lets the page offer the one the
            # national ID was born in.
            'governorates': [(code, name) for code, name in GOVERNORATE_NAMES.items()
                             if code != '88'],
        })

    # ------------------------------------------------------------------ submission

    _REQUIRED = ('partner_name', 'mobile_1', 'declarant_name')

    def _retail_table_commands(self, rows, model, allowed_fields, branch_ids):
        """[{...}, {...}] from the client into [(0, 0, {...}), ...], keeping only real fields
        and dropping a row that is entirely blank (the client always sends one empty starter row
        per table). Raises _BadValue for a value its field cannot take."""
        if rows in (None, ''):
            return []
        if not isinstance(rows, list):
            raise _BadValue(model._name)
        commands = []
        for row in rows:
            if not isinstance(row, dict):
                continue
            values = {k: _clean_value(model, k, v, branch_ids) for k, v in row.items()
                      if k in allowed_fields and v not in (None, '')}
            if values:
                commands.append((0, 0, values))
        return commands

    @http.route('''/jobs/apply/submit/<model("hr.job"):job>''', type='http', auth='public',
               website=True, csrf=False, methods=['POST'],
               max_content_length=MAX_SUBMISSION_BYTES)
    def jobs_apply_submit(self, job, **kwargs):
        try:
            payload = json.loads(request.httprequest.get_data(as_text=True) or '{}')
        except ValueError:
            return request.make_json_response({'error': 'bad_request'}, status=400)
        if not isinstance(payload, dict):
            return request.make_json_response({'error': 'bad_request'}, status=400)

        if any(not isinstance(payload.get(name) or '', str)
               for name in self._REQUIRED + ('source_name', 'nationality_name')):
            return _bad_request()
        missing = [name for name in self._REQUIRED if not (payload.get(name) or '').strip()]
        if not payload.get('declaration_agreed'):
            missing.append('declaration_agreed')
        if missing:
            return request.make_json_response({'error': 'missing_fields', 'fields': missing})

        opening_branches = self._retail_job_branches(job)
        if not opening_branches:
            return request.make_json_response({'error': 'closed'})
        try:
            branch = opening_branches.filtered(
                lambda b: b.id == int(payload.get('opening_branch_id') or 0))
        except (TypeError, ValueError):
            branch = opening_branches.browse()
        if not branch:
            return request.make_json_response(
                {'error': 'missing_fields', 'fields': ['opening_branch_id']})

        images = {}
        for name in ('photo', 'declaration_signature'):
            try:
                image = _b64_image(payload.get(name))
            except _BadImage:
                return request.make_json_response({
                    'error': 'bad_image', 'fields': [name],
                    'message': request.env._(
                        "The photo must be a JPEG, PNG or WEBP image of at most %(size)s MB.",
                        size=MAX_IMAGE_BYTES // (1024 * 1024)),
                }, status=400)
            if image:
                images[name] = image

        Applicant = request.env['hr.applicant'].sudo()
        # An existing source only: a visitor's free text never becomes a record of its own.
        source_id = False
        source_name = (payload.get('source_name') or '').strip()
        if source_name:
            source_id = request.env['utm.source'].sudo().search(
                [('name', '=ilike', escape_psql(source_name))], limit=1).id

        nationality_id = False
        nationality_name = (payload.get('nationality_name') or '').strip()
        if nationality_name:
            nationality_id = request.env['res.country'].sudo().search(
                [('name', '=ilike', escape_psql(nationality_name))], limit=1).id

        vals = {
            'job_id': job.id,
            'department_id': branch.id,
            'company_id': job.company_id.id,
            'source_id': source_id,
            'nationality_id': nationality_id,
            **images,
        }
        branch_ids = set(self._retail_branches().ids)
        # No email_from: the form never asks for one, and Odoo links an applicant's email to
        # whichever contact already holds it -- a staff member's included, whom HR's next edit of
        # the phone or name then renamed, and hiring made the new employee's work contact. A visitor
        # typing the GM's address reached all of that.
        for name in (
            'partner_name', 'partner_phone', 'linkedin_profile',
            'birth_date', 'birth_place', 'religion',
            'id_card_address', 'id_card_governorate', 'current_address', 'current_governorate',
            'id_card_number', 'id_issue_place', 'id_issue_date',
            'mobile_1', 'mobile_2', 'whatsapp_number',
            'marital_status', 'children_count',
            'has_social_insurance', 'insurance_number',
            'military_status', 'military_service_date_from', 'military_service_date_to',
            'military_exemption_reason', 'military_postponement_reason',
            'military_medical_reason',
            'has_relatives_at_company', 'worked_before', 'previous_job_title',
            'previous_branch_id', 'previous_leave_date', 'previous_leave_reason',
            'qualification', 'school_university', 'graduation_year', 'specialization',
            'has_health_issue', 'health_details',
            'availability_start_date', 'parent_name', 'parent_job', 'parent_mobile',
            'current_salary', 'expected_salary', 'declarant_name',
        ):
            if name in payload and payload[name] not in (None, ''):
                try:
                    vals[name] = _clean_value(Applicant, name, payload[name], branch_ids)
                except _BadValue:
                    return _bad_request([name])

        # Odoo's own phone field is what the applicant's card and list show; the form asks for
        # the mobile under its own name, so the card said nothing.
        vals.setdefault('partner_phone', vals.get('mobile_1'))
        vals['declaration_agreed'] = bool(payload.get('declaration_agreed'))

        tables = (
            ('relative_ids', 'relatives', 'retail.applicant.relative',
             {'name', 'job_title', 'branch_id', 'relation'}),
            ('reference_ids', 'references', 'retail.applicant.reference', {'name', 'mobile'}),
            ('experience_ids', 'experience', 'retail.applicant.experience',
             {'company_name', 'job_title', 'date_from', 'date_to', 'salary', 'leave_reason'}),
            ('training_ids', 'training', 'retail.applicant.training',
             {'course_name', 'institute', 'course_date'}),
        )
        for name, key, model, allowed_fields in tables:
            try:
                vals[name] = self._retail_table_commands(
                    payload.get(key), request.env[model].sudo(), allowed_fields, branch_ids)
            except _BadValue:
                return _bad_request([key])

        try:
            with request.env.cr.savepoint():
                # No interview is booked here: HR reviews the application first, and approving it
                # books the next free slot.
                applicant = Applicant.create(vals)
        except CandidateError as error:
            # Written for the candidate, about their own answers.
            return request.make_json_response(
                {'error': 'validation', 'message': error.args[0]}, status=400)
        except (UserError, ValidationError, ValueError, TypeError, psycopg2.Error) as error:
            # Anything else may name the system's own records and rules: logged, not shown.
            _logger.info("Application to job %s refused: %s", job.id, error)
            return _bad_request()

        return request.make_json_response({
            'id': applicant.id, 'reference': 'GH-%d' % applicant.id,
            'token': _thank_you_token(applicant.id)})

    @http.route('''/jobs/apply/thank-you/<int:applicant_id>''', type='http', auth='public',
               website=True, sitemap=False)
    def jobs_apply_thank_you(self, applicant_id, token='', **kwargs):
        # Opened with the token the submission answered with: any other id, or none, is not
        # found, so the page cannot be walked to learn which numbers are applications. Nothing
        # of the application is shown beyond its reference, the job and whether a day was booked.
        # Bytes: compared as str, a non-ASCII token raised instead of being a wrong one.
        if not isinstance(token, str) or not consteq(
                token.encode(), _thank_you_token(applicant_id).encode()):
            raise request.not_found()
        applicant = request.env['hr.applicant'].sudo().with_context(
            active_test=False).browse(applicant_id)
        if not applicant.exists():
            raise request.not_found()
        return request.render('ar_recruitment.jobs_apply_thank_you', {
            'reference': 'GH-%d' % applicant_id,
            'job_name': applicant.job_id.name or '',
            # Whether a day was booked, not which: the day is behind the national ID. Always False
            # since HR approves before booking.
            'interview_booked': bool(applicant.retail_interview_at),
            'head_office_address': request.env['website']._retail_head_office_address(),
            'head_office_location': request.env['website']._retail_head_office_location(),
        })


    @http.route()
    def check_recent_application(self, field, value, job_id):
        """Odoo's own check, open to anybody: from a name or a phone number it said whether that
        person had applied, for which job, whether they were refused, and the recruiter's
        contact. The form here never asks it."""
        return {'message': None}

    @http.route('/jobs/status', type='http', auth='public', website=True, sitemap=False,
                methods=['GET', 'POST'])
    def jobs_status(self, national_id='', mobile_end='', **kwargs):
        """Every application made with a national ID and where it stands, once the last four
        digits of the mobile given on it match. Asked by POST only, so neither
        sits in a link or a server log; the mobile is never written back into the page."""
        values = {'national_id': '', 'statuses': [], 'not_found': False}
        if request.httprequest.method == 'POST':
            values['national_id'] = national_id
            values['statuses'] = request.env['hr.applicant']._retail_public_statuses(
                national_id, mobile_end)
            values['not_found'] = not values['statuses']
        return request.render('ar_recruitment.jobs_status', values)


class RetailClosedGenericApplicantForm(WebsiteForm):
    """website_hr_recruitment opens the generic form builder to hr.applicant, and its data file sets
    that again on every upgrade. Applications come through /jobs/apply/submit/ only: the generic
    route took files of any type and size, against any job, published or not, outside the rate
    limit nginx puts on the real form."""

    @http.route()
    def website_form(self, model_name, **kwargs):
        if model_name == 'hr.applicant':
            raise request.not_found()
        return super().website_form(model_name, **kwargs)


class RetailSeoSuggestFromEgypt(Website):
    """The keywords the SEO dialog suggests are Egypt's. The site's Arabic is ar_001, Arabic of no
    country, and Odoo passed that on to Google: the suggestions came from Riyadh and Kuwait. The
    language stays the editor's; the country is always Egypt."""

    @http.route()
    def seo_suggest(self, keywords=None, lang=None):
        language = (lang or 'ar').split('_')[0].split('@')[0] or 'ar'
        return super().seo_suggest(keywords=keywords, lang='%s_EG' % language)
