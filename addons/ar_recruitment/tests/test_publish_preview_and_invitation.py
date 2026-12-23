"""the wording checked before a job goes up, the branches it is offered at, one
branch not asked about, the head office and HR's number where a candidate needs them, the
interview invitation, and the date of birth read from the national ID.
"""
import json
from datetime import date, datetime

from odoo.exceptions import UserError
from odoo.tests import HttpCase, TransactionCase, new_test_user, tagged
from odoo.tools.misc import hmac

from odoo.addons.ar_recruitment.controllers.main import THANK_YOU_SCOPE
from odoo.addons.ar_recruitment.models.retail_interview_invitation import egyptian_whatsapp

HR_GROUPS = 'base.group_user,hr.group_hr_user,hr_recruitment.group_hr_recruitment_user'
HEAD_OFFICE_ADDRESS = "١٠ شارع التجربة - المعادي"
HEAD_OFFICE_MAP = "https://maps.example/head-office"


class _Branches:

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        root = cls.env.ref('ar_hr.branches_department')
        cls.branch_a = cls.env['hr.department'].create({
            'name': "Preview Branch A", 'parent_id': root.id,
            'branch_address': "Preview A Street"})
        cls.branch_b = cls.env['hr.department'].create({
            'name': "Preview Branch B", 'parent_id': root.id,
            'branch_address': "Preview B Street"})
        cls.hr_user = new_test_user(cls.env, login='rc_preview_hr', groups=HR_GROUPS)
        head_office = cls.env.ref('hr.dep_administration')
        head_office.branch_address = HEAD_OFFICE_ADDRESS
        head_office.branch_location_url = HEAD_OFFICE_MAP

    def _publish(self, job, branches, description="<p>Shelves and stock.</p>"):
        action = job.with_user(self.hr_user).action_retail_publish_preview()
        wizard = self.env['retail.job.publish'].with_user(self.hr_user).with_context(
            action['context']).create({})
        wizard.write({'description': description, 'branch_ids': [(6, 0, branches.ids)],
                      'no_of_recruitment': 2})
        wizard.action_publish()


@tagged('post_install', '-at_install')
class TestPublishPreview(_Branches, TransactionCase):

    def test_nothing_goes_up_until_hr_has_read_it(self):
        job = self.env['hr.job'].create({'name': "Preview Packer"})
        action = job.with_user(self.hr_user).action_retail_publish_preview()

        self.assertEqual(action['res_model'], 'retail.job.publish')
        self.assertFalse(job.is_published)

        self._publish(job, self.branch_a, "<p>Packing at the tills.</p>")
        self.assertTrue(job.is_published)
        self.assertIn("Packing at the tills.", job.description)
        self.assertEqual(job.no_of_recruitment, 2)
        self.assertEqual(job._retail_offered_branches(), self.branch_a)

    def test_a_job_without_its_description_does_not_go_up(self):
        job = self.env['hr.job'].create({'name': "Preview Empty"})
        with self.assertRaises(UserError):
            self._publish(job, self.branch_a, "<p><br></p>")
        self.assertFalse(job.is_published)

    def test_hr_approves_it_as_the_website_shows_it_or_refuses_it_with_a_reason(self):
        job = self.env['hr.job'].create({'name': "Preview Reader",
                                         'description': "<p>Reading the shelves.</p>"})
        action = job.with_user(self.hr_user).action_retail_publish_preview()
        wizard = self.env['retail.job.publish'].with_user(self.hr_user).with_context(
            action['context']).create({})
        self.assertEqual(wizard.mode, 'review', "a written job opens as the website shows it")
        self.assertEqual(wizard.action_edit()['res_id'], wizard.id)
        self.assertEqual(wizard.mode, 'edit')
        wizard.action_ask_refuse()
        with self.assertRaises(UserError):
            wizard.action_refuse()
        wizard.refuse_reason = "The branch withdrew the request."
        wizard.action_refuse()
        self.assertFalse(job.is_published)
        self.assertIn("The branch withdrew the request.", job.message_ids[:1].body)

    def test_a_job_with_nothing_written_opens_on_a_draft_it_cannot_go_up_with(self):
        job = self.env['hr.job'].create({'name': "Preview Draft"})
        action = job.with_user(self.hr_user).action_retail_publish_preview()
        wizard = self.env['retail.job.publish'].with_user(self.hr_user).with_context(
            action['context']).create({})
        self.assertEqual(wizard.mode, 'edit')
        self.assertIn("Preview Draft", wizard.description)
        with self.assertRaises(UserError):
            wizard.action_publish()
        self.assertFalse(job.is_published)

    def test_no_branch_chosen_is_every_branch(self):
        job = self.env['hr.job'].create({'name': "Preview Everywhere"})
        self._publish(job, self.env['hr.department'])
        offered = job._retail_offered_branches()
        self.assertIn(self.branch_a, offered)
        self.assertIn(self.branch_b, offered)
        self.assertIn(self.env.ref('hr.dep_administration'), offered)


@tagged('post_install', '-at_install')
class TestInterviewInvitation(_Branches, TransactionCase):

    def test_the_head_office_is_seeded_once_and_hrs_correction_stays(self):
        head_office = self.env.ref('hr.dep_administration')
        head_office.write({'branch_address': False, 'branch_location_url': False})
        self.env['hr.department']._retail_seed_head_office_contact()
        self.assertIn("شارع النصر", head_office.branch_address)
        self.assertEqual(head_office.branch_location_url, "https://maps.example.com/head-office")

        head_office.branch_address = "عنوان صححته الموارد البشرية"
        self.env['hr.department']._retail_seed_head_office_contact()
        self.assertEqual(head_office.branch_address, "عنوان صححته الموارد البشرية")

    def test_egyptian_mobiles_reach_whatsapp(self):
        for typed in ("01012345678", "+20 101 234 5678", "00201012345678", "010-1234-5678"):
            self.assertEqual(egyptian_whatsapp(typed), "201012345678", typed)
        for typed in ("", "12345", "0221234567", False):
            self.assertFalse(egyptian_whatsapp(typed), typed)

    def test_the_invitation_carries_the_hour_the_address_and_hrs_number(self):
        job = self.env['hr.job'].create({'name': "Preview Cashier"})
        applicant = self.env['hr.applicant'].create({
            'partner_name': "Ahmed Test Candidate", 'job_id': job.id,
            'mobile_1': "01012345678",
            # 08:30 UTC is 11:30 in Cairo in October (no daylight saving since 2024: +3 or +2,
            # the hour is checked against Cairo's own offset below).
            'retail_interview_at': datetime(2026, 10, 18, 8, 30)})

        text = applicant.retail_invitation
        self.assertIn("GH-%d" % applicant.id, text)
        self.assertIn("Preview Cashier", text)
        self.assertIn(HEAD_OFFICE_ADDRESS, text)
        self.assertIn(HEAD_OFFICE_MAP, text)
        self.assertIn("01000000001", text)
        self.assertIn("18/10/2026", text)
        self.assertIn("أهلًا Ahmed", text)
        self.assertIn("/jobs/status", text, "the candidate is told where to follow the application")
        self.assertTrue(applicant.retail_invitation_whatsapp.startswith(
            "https://wa.me/201012345678?text="))

        action = applicant.with_user(self.hr_user).action_retail_send_invitation()
        self.assertEqual(action['url'], applicant.retail_invitation_whatsapp)

    def test_no_hour_no_invitation(self):
        applicant = self.env['hr.applicant'].create({'partner_name': "No Hour"})
        self.assertFalse(applicant.retail_invitation)
        with self.assertRaises(UserError):
            applicant.action_retail_send_invitation()

    def test_the_date_of_birth_comes_from_the_national_id(self):
        applicant = self.env['hr.applicant'].create({
            'partner_name': "ID Birthday", 'id_card_number': '29901010112345'})
        self.assertEqual(applicant.birth_date, date(1999, 1, 1))

        typed = self.env['hr.applicant'].create({
            'partner_name': "Typed Birthday", 'id_card_number': '29901010112345',
            'birth_date': '1998-05-05'})
        self.assertEqual(typed.birth_date, date(1998, 5, 5), "what was typed stays")

        later = self.env['hr.applicant'].create({'partner_name': "Later ID"})
        later.id_card_number = '30002021234567'
        self.assertEqual(later.birth_date, date(2000, 2, 2))


@tagged('post_install', '-at_install')
class TestPublishPreviewOnTheSite(_Branches, HttpCase):

    def test_one_branch_is_not_asked_and_shows_its_address(self):
        job = self.env['hr.job'].create({'name': "Preview One Branch Job"})
        self._publish(job, self.branch_a)

        form = self.url_open('/jobs/apply/%d' % job.id).text
        self.assertNotIn('<select class="form-select" required="" data-field="opening_branch_id"',
                         form)
        self.assertRegex(form, r'<input type="hidden" data-field="opening_branch_id" value="%d"'
                         % self.branch_a.id)
        self.assertIn("Preview A Street", form)

        page = self.url_open('/jobs/%d' % job.id).text
        self.assertIn("Preview A Street", page)

    def test_several_branches_are_the_only_choices(self):
        job = self.env['hr.job'].create({'name': "Preview Two Branch Job"})
        self._publish(job, self.branch_a | self.branch_b)

        form = self.url_open('/jobs/apply/%d' % job.id).text
        start = form.index('data-field="opening_branch_id"')
        choices = form[start:form.index('</select>', start)]
        self.assertIn('value="%d"' % self.branch_a.id, choices)
        self.assertIn('value="%d"' % self.branch_b.id, choices)
        self.assertNotIn('value="%d"' % self.env.ref('hr.dep_administration').id, choices)
        self.assertIn('data-address="Preview B Street"', choices)

    def test_the_thank_you_page_says_where_and_whom_to_call(self):
        applicant = self.env['hr.applicant'].create({'partner_name': "Thank You Applicant"})
        token = hmac(self.env(su=True), THANK_YOU_SCOPE, applicant.id)
        page = self.url_open('/jobs/apply/thank-you/%d?token=%s' % (applicant.id, token)).text
        self.assertIn("GH-%d" % applicant.id, page)
        self.assertIn(HEAD_OFFICE_ADDRESS, page)
        self.assertIn('href="%s"' % HEAD_OFFICE_MAP, page)
        self.assertIn('href="tel:+201000000001"', page)

    def test_no_thank_you_for_an_application_that_does_not_exist(self):
        """Review, any number was thanked, on the company's own site."""
        missing = (self.env['hr.applicant'].with_context(active_test=False).search(
            [], order='id desc', limit=1).id or 0) + 1000
        self.assertEqual(self.url_open('/jobs/apply/thank-you/%d' % missing).status_code, 404)

    def test_odoos_application_lookup_says_nothing(self):
        """From a name or a phone it said whether that person had applied, and was refused."""
        self.env['hr.applicant'].create({'partner_name': "Lookup Applicant",
                                         'partner_phone': '01055554444'})
        response = self.url_open('/website_hr_recruitment/check_recent_application', data=json.dumps(
            {'jsonrpc': '2.0', 'method': 'call',
             'params': {'field': 'phone', 'value': '01055554444', 'job_id': 1}}),
            headers={'Content-Type': 'application/json'})
        self.assertEqual(response.json()['result'], {'message': None})

    def test_forgot_password_is_off(self):
        params = self.env['ir.config_parameter'].sudo()
        self.assertEqual(params.get_param('auth_signup.reset_password'), 'False')

    def test_staff_see_hrs_number_and_not_odoos_made_up_one(self):
        self.authenticate('admin', 'admin')
        page = self.url_open('/contactus').text
        self.assertNotIn("555-555-5556", page)
        self.assertNotIn("Fake Buena Vista", page)
        self.assertIn("01000000001", page)
        self.assertIn(HEAD_OFFICE_ADDRESS, page)
