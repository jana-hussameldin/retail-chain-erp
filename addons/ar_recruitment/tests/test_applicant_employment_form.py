"""The employment-form fields and their experience/training sub-tables round-trip on hr.applicant.

retail.applicant.experience/training are new models (not an inherit of anything hr_recruitment
ships), so nothing exercises them unless a test does -- and their ondelete='cascade' is the kind of
thing that silently stops working if a future change swaps the applicant_id field for something else.
"""
from odoo.exceptions import ValidationError
from odoo.tests import TransactionCase, new_test_user, tagged


@tagged('post_install', '-at_install')
class TestApplicantEmploymentForm(TransactionCase):

    def test_employment_form_fields_and_subtables_round_trip(self):
        applicant = self.env['hr.applicant'].create({
            'partner_name': 'Test Applicant',
            'birth_place': 'Cairo',
            'marital_status': 'single',
            'experience_ids': [(0, 0, {
                'company_name': 'Previous Co',
                'job_title': 'Cashier',
            })],
            'training_ids': [(0, 0, {
                'course_name': 'First Aid',
            })],
        })

        self.assertEqual(applicant.experience_ids.company_name, 'Previous Co')
        self.assertEqual(applicant.training_ids.course_name, 'First Aid')

        applicant.unlink()

        self.assertFalse(self.env['retail.applicant.experience'].search(
            [('company_name', '=', 'Previous Co')]))

    def test_hr_officer_can_manage_the_subtables(self):
        user = new_test_user(self.env, login='rc_recruit_applicant_form', groups='hr.group_hr_user')
        applicant = self.env['hr.applicant'].create({'partner_name': 'Test Applicant 2'})

        experience = self.env['retail.applicant.experience'].with_user(user).create({
            'applicant_id': applicant.id,
            'company_name': 'Another Co',
        })

        self.assertTrue(experience)

    # ------------------------------------------------------------------ national ID

    def test_a_14_digit_national_id_is_accepted(self):
        applicant = self.env['hr.applicant'].create({
            'partner_name': 'ID Test', 'id_card_number': '29901019876543'})

        self.assertEqual(applicant.id_card_number, '29901019876543')

    def test_a_national_id_in_eastern_digits_is_stored_in_western_ones(self):
        """Review stored as typed, it gave no birth date and the status page, which
        searches the Western form, never found the application."""
        for typed in ('٢٩٩٠١٠١٠١١٢٣٤٥', '۲۹۹۰۱۰۱۰۱۱۲۳۴۵'):
            with self.subTest(typed=typed):
                applicant = self.env['hr.applicant'].create({
                    'partner_name': 'ID Test', 'id_card_number': typed, 'mobile_1': '01012345678'})
                self.assertEqual(applicant.id_card_number, '29901010112345')
                self.assertEqual(str(applicant.birth_date), '1999-01-01')
                self.assertTrue(self.env['hr.applicant']._retail_public_statuses(
                    '29901010112345', '5678'))

        applicant.write({'id_card_number': '٣٠٠٠٢٠٢١٢٣٤٥٦٧'})
        self.assertEqual(applicant.id_card_number, '30002021234567')

    def test_mobiles_in_eastern_digits_are_stored_in_western_ones(self):
        applicant = self.env['hr.applicant'].create({
            'partner_name': 'Mobile Test', 'mobile_1': '٠١٠١٢٣٤٥٦٧٨',
            'whatsapp_number': '۰۱۱۱۲۳۴۵۶۷۸'})
        self.assertEqual((applicant.mobile_1, applicant.whatsapp_number),
                         ('01012345678', '01112345678'))
        applicant.write({'mobile_2': '٠١٢١٢٣٤٥٦٧٨'})
        self.assertEqual(applicant.mobile_2, '01212345678')

    def test_a_national_id_in_other_unicode_digits_is_refused(self):
        with self.assertRaises(ValidationError):
            self.env['hr.applicant'].create({
                'partner_name': 'ID Test', 'id_card_number': '२९९०१०१९८७६५४३'})

    def test_a_national_id_that_is_not_14_digits_is_refused(self):
        with self.assertRaises(ValidationError):
            self.env['hr.applicant'].create({
                'partner_name': 'ID Test', 'id_card_number': '12345'})

    def test_a_national_id_with_letters_is_refused(self):
        with self.assertRaises(ValidationError):
            self.env['hr.applicant'].create({
                'partner_name': 'ID Test', 'id_card_number': '2990101987654A'})

    # ------------------------------------------------------------------ military service

    def test_military_service_dates_in_order_are_accepted(self):
        applicant = self.env['hr.applicant'].create({
            'partner_name': 'Military Test', 'military_status': 'served',
            'military_service_date_from': '2018-01-01',
            'military_service_date_to': '2019-06-01'})

        self.assertEqual(applicant.military_status, 'served')

    def test_military_service_end_before_start_is_refused(self):
        with self.assertRaises(ValidationError):
            self.env['hr.applicant'].create({
                'partner_name': 'Military Test', 'military_status': 'served',
                'military_service_date_from': '2019-06-01',
                'military_service_date_to': '2018-01-01'})

    # ------------------------------------------------------------------ relatives & references

    def test_relatives_and_references_round_trip(self):
        applicant = self.env['hr.applicant'].create({
            'partner_name': 'Relatives Test',
            'has_relatives_at_company': True,
            'relative_ids': [(0, 0, {'name': 'Cousin', 'relation': 'Cousin'})],
            'reference_ids': [(0, 0, {'name': 'A Reference', 'mobile': '01000000000'})],
        })

        self.assertEqual(applicant.relative_ids.name, 'Cousin')
        self.assertEqual(applicant.reference_ids.mobile, '01000000000')

    # ------------------------------------------------------------------ HR decision reads and
    # writes the real pipeline, not a parallel opinion

    def test_hr_decision_defaults_to_under_review(self):
        applicant = self.env['hr.applicant'].create({'partner_name': 'Decision Test'})

        self.assertEqual(applicant.hr_decision, 'under_review')

    def test_setting_accepted_moves_the_applicant_to_the_hired_stage(self):
        hired_stage = self.env['hr.recruitment.stage'].search([('hired_stage', '=', True)],
                                                               limit=1)
        applicant = self.env['hr.applicant'].create({'partner_name': 'Decision Test'})
        # Hiring needs both interviews passed; how they are passed is test_interview_routing's
        # subject, not this one's.
        applicant.sudo().retail_interview_stage = 'accepted'

        applicant.hr_decision = 'accepted'

        self.assertEqual(applicant.stage_id, hired_stage)
        self.assertTrue(applicant.active)

    def test_setting_rejected_archives_the_applicant(self):
        applicant = self.env['hr.applicant'].create({'partner_name': 'Decision Test'})

        applicant.hr_decision = 'rejected'

        self.assertFalse(applicant.active)
        # active=False is exactly what makes the read-side compute answer 'rejected' again.
        self.assertEqual(applicant.with_context(active_test=False).hr_decision, 'rejected')

    # ------------------------------------------------------------------ sensitive fields
    # (Law 151/2020): religion and the health declaration are for HR only

    def test_a_recruitment_officer_without_hr_cannot_read_religion_or_health(self):
        officer = new_test_user(self.env, login='rc_recruit_sensitive_officer',
                                groups='hr_recruitment.group_hr_recruitment_user')
        applicant = self.env['hr.applicant'].create({
            'partner_name': 'Sensitive Test', 'religion': 'muslim',
            'has_health_issue': True, 'health_details': 'Confidential detail'})

        fields = applicant.with_user(officer).fields_get()

        self.assertNotIn('religion', fields)
        self.assertNotIn('has_health_issue', fields)
        self.assertNotIn('health_details', fields)

    def test_an_hr_user_can_read_religion_and_health(self):
        hr_user = new_test_user(self.env, login='rc_recruit_sensitive_hr',
                                groups='hr.group_hr_user')
        applicant = self.env['hr.applicant'].create({
            'partner_name': 'Sensitive Test 2', 'religion': 'muslim'})

        fields = applicant.with_user(hr_user).fields_get()

        self.assertIn('religion', fields)
