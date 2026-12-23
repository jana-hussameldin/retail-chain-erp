"""The public employment application form: a full submission creates a real applicant with its
sub-tables, an incomplete one is refused, and the page itself renders. Website controllers only
exist at runtime through http.route, so nothing here is exercised except by an HttpCase actually
issuing the request -- a plain TransactionCase creating an hr.applicant by hand would prove the
model works and nothing about whether the form in front of it does.
"""
import base64
import io
import json
import re
from unittest.mock import patch

from PIL import Image

from odoo.exceptions import UserError
from odoo.tests import HttpCase, TransactionCase, new_test_user, tagged

from odoo.addons.ar_recruitment.controllers.main import MAX_IMAGE_BYTES, MAX_SUBMISSION_BYTES


@tagged('post_install', '-at_install')
class TestJobsApplyController(HttpCase):
    """Class-level fixtures, not per-test: HttpCase issues real HTTP requests, which commit --
    unlike a plain TransactionCase's rollback-per-test, a branch created in setUp here is still
    there for the next test method, and department_id under branches_root auto-assigns a unique
    branch_code, so creating a fresh one per test collided with the one the previous test left
    behind."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.branches_root = cls.env.ref('ar_hr.branches_department')
        cls.branch = cls.env['hr.department'].create(
            {'name': "Apply Controller Branch", 'parent_id': cls.branches_root.id})
        cls.job = cls.env['hr.job'].create({
            'name': "Cashier - Apply Controller Test",
            'department_id': cls.branch.id,
        })
        # The job is open at this branch only: the form takes applications to it and nowhere else.
        cls.env['retail.staffing.request'].create({
            'department_id': cls.branch.id, 'job_id': cls.job.id, 'quantity': 2,
            'reason': 'expansion', 'state': 'approved'})
        cls.job._retail_sync_openings()
        cls.other_branch = cls.env['hr.department'].create(
            {'name': "Apply Controller Closed Branch", 'parent_id': cls.branches_root.id})
        # Closed means off the website. It used to mean "published with no opening", forced in
        # through SQL because the ORM refused it; that is simply a job HR put up, and it is open at
        # every branch (the fixture below).
        cls.closed_job = cls.env['hr.job'].create({'name': "Closed Job - Apply Controller Test"})
        cls.hr_job = cls.env['hr.job'].create({'name': "HR Published - Apply Controller Test",
                                               'is_published': True})

    def _submit(self, payload):
        return self.url_open(
            '/jobs/apply/submit/%d' % self.job.id,
            data=json.dumps(payload),
            headers={'Content-Type': 'application/json'},
            timeout=30,
        )

    def _full_payload(self):
        return {
            'partner_name': "Test Applicant",
            'mobile_1': "01012345678",
            'declarant_name': "Test Applicant",
            'declaration_agreed': True,
            'opening_branch_id': self.branch.id,
            'id_card_number': "29901019876543",
            'marital_status': "married_with_dependents",
            'children_count': "2",
            'has_relatives_at_company': True,
            'relatives': [
                {'name': "Cousin", 'job_title': "Cashier", 'branch_id': self.branch.id,
                 'relation': "Cousin"},
            ],
            'experience': [
                {'company_name': "Previous Co", 'job_title': "Cashier",
                 'date_from': '2020-01-01', 'date_to': '2021-01-01'},
            ],
            'training': [{'course_name': "First Aid"}],
            'references': [{'name': "A Reference", 'mobile': "01000000000"}],
            'source_name': "Facebook",
        }

    # ---------------------------------------------------------------- the page itself

    def test_the_apply_page_renders(self):
        response = self.url_open('/jobs/apply/%d' % self.job.id)

        self.assertEqual(response.status_code, 200)
        self.assertIn(b'rc_apply_form', response.content)

    # ---------------------------------------------------------------- a full submission

    def test_a_full_submission_creates_the_applicant_with_its_subtables(self):
        response = self._submit(self._full_payload())

        self.assertEqual(response.status_code, 200)
        result = response.json()
        self.assertNotIn('error', result, result.get('message'))
        applicant = self.env['hr.applicant'].sudo().browse(result['id'])
        self.assertEqual(applicant.partner_name, "Test Applicant")
        self.assertEqual(applicant.job_id, self.job)
        self.assertEqual(applicant.department_id, self.branch)
        self.assertEqual(applicant.id_card_number, "29901019876543")
        self.assertEqual(len(applicant.relative_ids), 1)
        self.assertEqual(applicant.relative_ids.branch_id, self.branch)
        self.assertEqual(len(applicant.experience_ids), 1)
        self.assertEqual(len(applicant.training_ids), 1)
        self.assertEqual(len(applicant.reference_ids), 1)
        self.assertEqual(applicant.source_id.name, "Facebook")
        self.assertTrue(applicant.declaration_agreed)
        # Applying books nothing; HR reviews the application first.
        self.assertFalse(applicant.retail_interview_at)
        self.assertEqual(applicant.retail_approval_state, 'waiting')

    def test_the_thank_you_page_is_reachable_after_submitting(self):
        result = self._submit(self._full_payload()).json()

        response = self.url_open('/jobs/apply/thank-you/%d?token=%s'
                                 % (result['id'], result['token']))

        self.assertEqual(response.status_code, 200)
        self.assertIn(('GH-%d' % result['id']).encode(), response.content)
        self.assertIn("الموارد البشرية تراجع طلبك", response.text, "what comes next: HR's review")
        self.assertIn("ستجد موعد المقابلة والعنوان والموقع في «تابع طلبك»", response.text)

    def test_the_thank_you_page_cannot_be_walked_by_id(self):
        first = self._submit(self._full_payload()).json()
        second = self._submit(self._full_payload()).json()

        for path in ('/jobs/apply/thank-you/%d' % second['id'],
                     '/jobs/apply/thank-you/%d?token=' % second['id'],
                     '/jobs/apply/thank-you/%d?token=%s' % (second['id'], first['token'])):
            with self.subTest(path=path):
                self.assertEqual(self.url_open(path).status_code, 404)

    def test_a_non_ascii_token_is_not_found_not_a_server_error(self):
        """Review the comparison raised on a non-ASCII str, a 500 at will."""
        result = self._submit(self._full_payload()).json()

        response = self.url_open('/jobs/apply/thank-you/%d?token=%%C3%%A9' % result['id'])

        self.assertEqual(response.status_code, 404)

    # ---------------------------------------------------------------- an incomplete submission

    def test_a_submission_missing_the_name_is_refused(self):
        payload = self._full_payload()
        del payload['partner_name']

        result = self._submit(payload).json()

        self.assertEqual(result.get('error'), 'missing_fields')
        self.assertIn('partner_name', result.get('fields', []))

    def test_a_submission_without_the_declaration_checkbox_is_refused(self):
        payload = self._full_payload()
        payload['declaration_agreed'] = False

        result = self._submit(payload).json()

        self.assertEqual(result.get('error'), 'missing_fields')
        self.assertIn('declaration_agreed', result.get('fields', []))

    def test_a_bad_national_id_is_refused_server_side(self):
        """The client validates too, but this is a public unauthenticated endpoint -- the server
        is the one that actually has to refuse it."""
        payload = self._full_payload()
        payload['id_card_number'] = "123"

        result = self._submit(payload).json()

        self.assertEqual(result.get('error'), 'validation')

    # ---------------------------------------------------------------- what the form never sends

    def _refused_as_bad(self, payload, fields=None):
        before = self.env['hr.applicant'].sudo().search_count([])
        response = self._submit(payload)
        self.assertEqual(response.status_code, 400, response.text[:400])
        result = response.json()
        self.assertEqual(result['error'], 'bad_request')
        if fields:
            self.assertEqual(result['fields'], fields)
        self.assertEqual(self.env['hr.applicant'].sudo().search_count([]), before)
        return result

    def test_a_value_of_the_wrong_kind_is_refused_not_a_server_error(self):
        for name, value in (('partner_name', ['Test']), ('mobile_1', 1012345678),
                            ('source_name', {'name': 'x'})):
            with self.subTest(name=name):
                self._refused_as_bad(dict(self._full_payload(), **{name: value}))
        for name, value in (('birth_date', '2026-13-45'), ('birth_date', 20260101),
                            ('marital_status', 'polygamous'), ('children_count', 'many'),
                            # A digit to str.isdigit that int refuses.
                            ('children_count', '²'),
                            ('children_count', 10 ** 12), ('has_social_insurance', 'yes'),
                            ('previous_branch_id', 999999999), ('linkedin_profile', 42)):
            with self.subTest(name=name, value=value):
                self._refused_as_bad(dict(self._full_payload(), **{name: value}), [name])

    def test_an_email_sent_with_the_form_never_links_a_staff_contact(self):
        """the form asks for no email, but the server took one, and Odoo
        linked the applicant to whichever contact held it -- a staff member's, whom HR's next edit
        of the applicant then renamed and hiring made the new employee's work contact."""
        staff = new_test_user(self.env, login='rc_apply_staff', name="Staff Member",
                              email='gh.apply.staff@example.com', groups='base.group_user')
        result = self._submit(dict(self._full_payload(),
                                   email_from='gh.apply.staff@example.com')).json()
        self.assertNotIn('error', result, result.get('message'))

        applicant = self.env['hr.applicant'].sudo().browse(result['id'])
        self.assertFalse(applicant.email_from, "the form asks for no email")
        self.assertNotEqual(applicant.partner_id, staff.partner_id)
        applicant.write({'partner_phone': '01099990000'})
        self.assertEqual(staff.partner_id.name, "Staff Member")

    def test_a_table_the_form_never_sends_is_refused(self):
        for value in ({'company_name': 'Co'}, [{'company_name': 'Co', 'date_from': 'soon'}]):
            with self.subTest(value=value):
                self._refused_as_bad(dict(self._full_payload(), experience=value),
                                     ['experience'])
        self._refused_as_bad(dict(self._full_payload(), relatives=[
            {'name': "Cousin", 'branch_id': 999999999}]), ['relatives'])

    def test_numbers_typed_in_eastern_arabic_digits_are_kept_as_numbers(self):
        """A phone keyboard in Arabic types ٠-٩; the ID is stored in the digits it is searched by."""
        result = self._submit(dict(self._full_payload(), children_count='٣',
                                   id_card_number='٢٩٩٠١٠١٠١١٢٣٤٥',
                                   mobile_1='٠١٠١٢٣٤٥٦٧٨', whatsapp_number='٠١١١٢٣٤٥٦٧٨')).json()

        self.assertNotIn('error', result, result.get('message'))
        applicant = self.env['hr.applicant'].sudo().browse(result['id'])
        self.assertEqual(applicant.children_count, 3)
        self.assertEqual(applicant.id_card_number, '29901010112345')
        self.assertEqual(str(applicant.birth_date), '1999-01-01')
        # The mobiles too: hiring checks the phone in Western digits.
        self.assertEqual(applicant.mobile_1, '01012345678')
        self.assertEqual(applicant.partner_phone, '01012345678')
        self.assertEqual(applicant.whatsapp_number, '01112345678')

    def test_a_visitor_creates_no_source_of_their_own(self):
        sources = self.env['utm.source'].sudo().search_count([])

        result = self._submit(dict(self._full_payload(),
                                   source_name="A Source Nobody Made %")).json()

        self.assertNotIn('error', result, result.get('message'))
        self.assertFalse(self.env['hr.applicant'].sudo().browse(result['id']).source_id)
        self.assertEqual(self.env['utm.source'].sudo().search_count([]), sources)

    def test_the_systems_own_refusals_are_not_shown_to_the_visitor(self):
        Applicant = type(self.env['hr.applicant'])
        with patch.object(Applicant, 'create',
                          side_effect=UserError("Internal rule about record 4242")):
            response = self._submit(self._full_payload())

        self.assertEqual(response.status_code, 400)
        self.assertEqual(response.json()['error'], 'bad_request')
        self.assertNotIn('4242', response.text)

    # ---------------------------------------------------------------- a minimal submission
    # (every optional section left out) still succeeds

    def test_a_minimal_submission_with_only_the_required_fields_succeeds(self):
        result = self._submit({
            'partner_name': "Minimal Applicant",
            'mobile_1': "01099999999",
            'declarant_name': "Minimal Applicant",
            'declaration_agreed': True,
            'opening_branch_id': self.branch.id,
        }).json()

        self.assertNotIn('error', result, result.get('message'))
        applicant = self.env['hr.applicant'].sudo().browse(result['id'])
        self.assertFalse(applicant.relative_ids)
        self.assertFalse(applicant.experience_ids)

    # ---------------------------------------------------------------- only what is open

    def test_a_job_off_the_website_takes_no_application(self):
        # Off the website, a visitor may not read the job at all, so Odoo itself answers 404
        # before this module's code is reached; a job published once and taken off would reach it
        # and be sent back to the list. Either way the form is not served, which is the point.
        response = self.url_open('/jobs/apply/%d' % self.closed_job.id, allow_redirects=False)
        self.assertIn(response.status_code, (301, 302, 303, 404))

        before = self.env['hr.applicant'].sudo().search_count([('job_id', '=', self.closed_job.id)])
        response = self.url_open(
            '/jobs/apply/submit/%d' % self.closed_job.id,
            data=json.dumps(dict(self._full_payload(), opening_branch_id=self.branch.id)),
            headers={'Content-Type': 'application/json'}, timeout=30)
        if response.status_code == 200:
            self.assertEqual(response.json().get('error'), 'closed')
        else:
            self.assertEqual(response.status_code, 404, response.text[:400])
        self.assertEqual(
            self.env['hr.applicant'].sudo().search_count([('job_id', '=', self.closed_job.id)]),
            before, "no application was recorded")

    def test_an_application_to_a_branch_the_job_is_not_open_at_is_refused(self):
        payload = dict(self._full_payload(), opening_branch_id=self.other_branch.id)

        result = self._submit(payload).json()

        self.assertEqual(result.get('error'), 'missing_fields')
        self.assertIn('opening_branch_id', result.get('fields', []))

    def test_a_job_hr_put_up_is_open_at_every_branch(self):
        """no branch has to ask for a job HR publishes. The candidate is
        offered every branch and says which one."""
        self.assertIn("HR Published - Apply Controller Test", self.url_open('/jobs').text)
        # Redirects followed: Odoo answers a bare id with a 301 to the job's slugged address.
        form = self.url_open('/jobs/apply/%d' % self.hr_job.id)
        self.assertEqual(form.status_code, 200)
        # The applying-to list alone: the same page carries a second branch list, for where the
        # candidate worked before, which shows every branch whatever this job is open at.
        start = form.text.index('data-field="opening_branch_id"')
        applying_to = form.text[start:form.text.index('</select>', start)]
        for branch in (self.branch, self.other_branch):
            self.assertIn('value="%d"' % branch.id, applying_to, branch.name)
        self.assertNotIn('value="%d"' % self.branches_root.id, applying_to,
                         "the node every branch hangs under is not a branch")

        result = self.url_open(
            '/jobs/apply/submit/%d' % self.hr_job.id,
            data=json.dumps(dict(self._full_payload(), opening_branch_id=self.other_branch.id)),
            headers={'Content-Type': 'application/json'}, timeout=30).json()

        self.assertNotIn('error', result, result.get('message'))
        applicant = self.env['hr.applicant'].sudo().browse(result['id'])
        self.assertEqual(applicant.job_id, self.hr_job)

    def test_the_jobs_page_lists_the_open_job_with_its_branch_and_not_the_closed_one(self):
        page = self.url_open('/jobs').content.decode()

        self.assertIn("Cashier - Apply Controller Test", page)
        self.assertIn("Apply Controller Branch", page)
        self.assertNotIn("Closed Job - Apply Controller Test", page)

    # ---------------------------------------------------------------- what the form will store

    @staticmethod
    def _png():
        buffer = io.BytesIO()
        Image.new('RGB', (4, 4), (200, 30, 30)).save(buffer, format='PNG')
        return 'data:image/png;base64,' + base64.b64encode(buffer.getvalue()).decode()

    def _refused_with(self, photo):
        before = self.env['hr.applicant'].sudo().search_count([])
        sources = self.env['utm.source'].sudo().search_count([])
        response = self._submit(dict(self._full_payload(), photo=photo,
                                     source_name="Refused Image Source"))
        self.assertEqual(response.status_code, 400)
        self.assertEqual(response.json()['error'], 'bad_image')
        self.assertEqual(self.env['hr.applicant'].sudo().search_count([]), before)
        self.assertEqual(self.env['utm.source'].sudo().search_count([]), sources,
                         "a refused submission wrote something anyway")

    def test_a_real_photo_is_kept(self):
        result = self._submit(dict(self._full_payload(), photo=self._png())).json()

        self.assertNotIn('error', result, result.get('message'))
        self.assertTrue(self.env['hr.applicant'].sudo().browse(result['id']).photo)

    def test_a_photo_over_the_cap_is_refused(self):
        oversized = base64.b64encode(b'\0' * (MAX_IMAGE_BYTES + 3)).decode()
        self._refused_with('data:image/png;base64,' + oversized)

    def test_something_that_is_not_an_image_is_refused(self):
        self._refused_with(base64.b64encode(b'%PDF-1.4 not a picture at all').decode())

    def test_an_image_format_the_form_never_produces_is_refused(self):
        # GIF, not TIFF: Odoo only pre-loads Pillow's core plugins, so whether TIFF can even be
        # written depends on what else was imported first (passed locally, KeyError on CI).
        buffer = io.BytesIO()
        Image.new('RGB', (4, 4)).save(buffer, format='GIF')
        self._refused_with(base64.b64encode(buffer.getvalue()).decode())

    # ---------------------------------------------------------------- nothing but the jobs

    def test_a_candidate_finds_hr_s_number_on_every_page(self):
        """HR's number on the jobs website, dialled by a tap on a phone."""
        for path in ('/jobs', '/jobs/apply/%d' % self.job.id):
            page = self.url_open(path).text
            with self.subTest(path=path):
                self.assertIn('href="tel:+201000000001"', page)
                self.assertIn('01000000001', page)
                # At the top as well as in the footer.
                self.assertLess(page.index('rc-site-topbar'), page.index('<main'))
                self.assertEqual(page.count('href="tel:+201000000001"'), 2)

    def test_the_candidates_bar_stays_off_the_sign_in_page(self):
        """the top bar and the footer are the candidates', and they extend
        website.layout, which is every page's layout -- so /web/login offered the staff a number
        to ring and a link to follow an application."""
        page = self.url_open('/web/login').text

        self.assertNotIn('rc-site-topbar', page)
        self.assertNotIn('rc-site-footer', page)
        self.assertNotIn('/jobs/status', page)
        self.assertNotIn('tel:+201000000001', page)

    def test_a_visitor_opens_the_jobs(self):
        response = self.url_open('/jobs', allow_redirects=False)
        self.assertEqual(response.status_code, 200)

    def test_every_other_page_sends_a_visitor_to_the_jobs(self):
        for path in ('/contactus', '/shop', '/aboutus', '/website/info'):
            response = self.url_open(path, allow_redirects=False)
            self.assertIn(response.status_code, (301, 302, 303), path)
            self.assertTrue(response.headers['Location'].endswith('/jobs'), path)

    def test_staff_still_reach_the_sign_in_they_type(self):
        self.assertEqual(self.url_open('/web/login', allow_redirects=False).status_code, 200)

    def test_the_sign_in_page_gets_its_translations_not_the_jobs(self):
        """The sign-in page shows its form once these load; sent to the jobs, it stayed blank."""
        response = self.url_open('/website/translations', allow_redirects=False)
        self.assertNotIn(response.status_code, (301, 302, 303))

    def test_the_jobs_pages_link_nowhere_else_in_the_system(self):
        # A tel: link was a leak while the only one could be the made-up number Odoo's template
        # footer carries. Since the owner put HR's own number on the site, so that one is allowed by
        # name, and any other phone appearing (the template's coming back with an Odoo update) still
        # fails here.
        hr_phone = 'tel:+201000000001'
        for path in ('/jobs', '/jobs/apply/%d' % self.job.id):
            page = self.url_open(path).text
            links = re.findall(r'<a\b[^>]*\bhref="([^"]*)"', page)
            leaks = [link for link in links
                     if re.match(r'(https?://[^/]*)?/(web|odoo|shop|contactus)\b', link)
                     or 'odoo.com' in link
                     or (link.startswith('tel:') and link != hr_phone)]
            self.assertFalse(leaks, "%s links out of the jobs: %s" % (path, leaks))

    def test_the_bare_domain_opens_the_system_for_staff_and_visitors(self):
        """the domain is the way into the system; the jobs keep /jobs."""
        response = self.url_open('/', allow_redirects=False)
        self.assertEqual(response.status_code, 303)
        self.assertTrue(response.headers['Location'].endswith('/odoo'))
        self.authenticate('admin', 'admin')
        response = self.url_open('/', allow_redirects=False)
        self.assertTrue(response.headers['Location'].endswith('/odoo'))
        self.assertEqual(self.url_open('/jobs', allow_redirects=False).status_code, 200)

    def test_the_website_app_shows_the_site_not_the_system(self):
        """The Website app opens '/' in a frame; sent to /odoo there, its editor failed with
        "Cannot read properties of null (reading 'body')"."""
        self.authenticate('admin', 'admin')
        response = self.url_open('/', allow_redirects=False, headers={'Sec-Fetch-Dest': 'iframe'})
        self.assertNotIn('/odoo', response.headers.get('Location', ''))
        self.assertIn(response.status_code, (200, 301, 302, 303))

    def test_a_body_over_the_route_cap_is_refused(self):
        response = self.url_open(
            '/jobs/apply/submit/%d' % self.job.id, data=b'x' * (MAX_SUBMISSION_BYTES + 1),
            headers={'Content-Type': 'application/json'}, timeout=60)
        self.assertEqual(response.status_code, 413)

    def test_the_generic_form_builder_takes_no_application(self):
        """Applications come through /jobs/apply/submit/ only: the generic route took any file, for
        any job, outside the rate limit. A visitor is already sent to the
        jobs before reaching it; a signed-in account is refused by the route itself."""
        before = self.env['hr.applicant'].search_count([])
        form = {'partner_name': "Form Builder", 'email_from': 'fb@example.com',
                'job_id': self.job.id}
        response = self.url_open('/website/form/hr.applicant', data=form, allow_redirects=False)
        self.assertEqual(response.status_code, 303)
        self.assertTrue(response.headers.get('Location', '').endswith('/jobs'))

        user = new_test_user(self.env, login='rc_form_builder', password='rc_form_builder_pw',
                             groups='base.group_user')
        self.authenticate(user.login, 'rc_form_builder_pw')
        response = self.url_open('/website/form/hr.applicant', data=form, allow_redirects=False)
        self.assertEqual(response.status_code, 404)
        self.assertEqual(self.env['hr.applicant'].search_count([]), before)


@tagged('post_install', '-at_install')
class TestApplicantContact(TransactionCase):
    """An applicant's email links them to an outside contact only: Odoo
    preferred a staff member's contact, and HR's next edit of the applicant renamed that person."""

    def test_a_staff_members_email_gets_the_applicant_a_contact_of_their_own(self):
        staff = new_test_user(self.env, login='rc_contact_staff', name="Staff Contact",
                              email='gh.contact.staff@example.com', groups='base.group_user')
        employee_contact = self.env['res.partner'].create(
            {'name': "Employee Contact", 'email': 'gh.contact.employee@example.com'})
        self.env['hr.employee'].create({'name': "Employee Contact",
                                        'work_contact_id': employee_contact.id})
        Applicant = self.env['hr.applicant']

        for email, contact in (('gh.contact.staff@example.com', staff.partner_id),
                               ('gh.contact.employee@example.com', employee_contact)):
            with self.subTest(email=email):
                applicant = Applicant.create({'partner_name': "Outsider", 'email_from': email})
                self.assertTrue(applicant.partner_id)
                self.assertNotEqual(applicant.partner_id, contact)
                self.assertEqual(applicant.partner_id.email_normalized, email)
                applicant.write({'partner_name': "Outsider Renamed", 'partner_phone': '0100000'})
                self.assertNotEqual(contact.name, "Outsider Renamed")

    def test_an_outside_contact_is_still_found(self):
        outside = self.env['res.partner'].create(
            {'name': "Earlier Applicant", 'email': 'gh.contact.outside@example.com'})
        applicant = self.env['hr.applicant'].create(
            {'partner_name': "Earlier Applicant", 'email_from': 'gh.contact.outside@example.com'})
        self.assertEqual(applicant.partner_id, outside)
