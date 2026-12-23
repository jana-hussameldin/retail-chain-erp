"""The recruitment cycle as the owner approved it: five stages that move by
themselves, a repeat applicant or former employee flagged, a refusal message, and the stock
buttons nobody here uses taken away."""
from datetime import datetime
from urllib.parse import unquote

from odoo.tests import Form, HttpCase, TransactionCase, new_test_user, tagged

HR_GROUPS = 'base.group_user,hr.group_hr_user,hr_recruitment.group_hr_recruitment_user'


@tagged('post_install', '-at_install')
class TestRecruitmentCycle(TransactionCase):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.hr_user = new_test_user(cls.env, login='rc_cycle_hr', groups=HR_GROUPS)
        cls.job = cls.env['hr.job'].create({'name': "Cycle Cashier"})

    def _applicant(self, **values):
        return self.env['hr.applicant'].create(dict(
            {'partner_name': "Cycle Candidate", 'job_id': self.job.id,
             'mobile_1': "01012345678"}, **values))

    def test_five_stages_with_our_names(self):
        Stage = self.env['hr.recruitment.stage']
        self.assertFalse(self.env.ref('hr_recruitment.stage_job2', raise_if_not_found=False),
                         "First Interview is gone")
        names = {xmlid: self.env.ref(xmlid).with_context(lang='en_US').name for xmlid in (
            'hr_recruitment.stage_job1', 'hr_recruitment.stage_job4',
            'hr_recruitment.stage_job5')}
        self.assertEqual(names, {'hr_recruitment.stage_job1': "HR Interview",
                                 'hr_recruitment.stage_job4': "Accepted",
                                 'hr_recruitment.stage_job5': "Hired"})

        renamed = self.env.ref('hr_recruitment.stage_job4')
        renamed.name = "عرض مكتوب"
        Stage._retail_shape_stages()
        self.assertEqual(renamed.name, "عرض مكتوب", "a name HR chose is theirs")

    def test_setting_the_interview_hour_moves_it_to_the_hr_interview(self):
        applicant = self._applicant()
        self.assertEqual(applicant.stage_id, self.env.ref('hr_recruitment.stage_job0'))
        applicant.retail_interview_at = datetime(2026, 10, 20, 8, 0)
        self.assertEqual(applicant.stage_id, self.env.ref('hr_recruitment.stage_job1'))

    def test_a_repeat_applicant_and_a_former_employee_are_flagged(self):
        number = '29901010112345'
        first = self._applicant(id_card_number=number)
        self.assertFalse(first.retail_history_note)

        first.action_archive()
        second = self._applicant(id_card_number=number)
        self.assertEqual(second.retail_applied_before, 1)
        self.assertIn("1", second.retail_history_note)
        self.assertIn(second, self.env['hr.applicant'].search(
            [('retail_applied_before', '>', 0)]))
        # Odoo 19 hands `= 0` and `!= 0` over as sets; they found nothing.
        Applicant = self.env['hr.applicant'].with_context(active_test=False)
        self.assertIn(second, Applicant.search([('retail_applied_before', '!=', 0)]))
        fresh = self._applicant(id_card_number='29901010154321')
        self.assertIn(fresh, Applicant.search([('retail_applied_before', '=', 0)]))
        self.assertNotIn(fresh, Applicant.search([('retail_applied_before', '!=', 0)]))

        employee = self.env['hr.employee'].create({'name': "Former Cycle Employee",
                                                   'identification_id': number})
        employee.action_archive()
        second.invalidate_recordset(['retail_history_note', 'retail_former_employee_id'])
        self.assertEqual(second.retail_former_employee_id, employee)
        self.assertIn("Former Cycle Employee", second.retail_history_note)

    def test_hr_sets_the_hour_and_types_the_id_in_the_form(self):
        """In the form the record is a draft whose id is not a number yet: the invitation and the
        history are computed there too, as HR types."""
        applicant = self._applicant(id_card_number='29901010112345')
        self._applicant(id_card_number='29901010112399').action_archive()
        with Form(applicant.with_user(self.hr_user)) as form:
            form.retail_interview_at = datetime(2026, 10, 20, 8, 0)
            self.assertIn("GH-%d" % applicant.id, form.retail_invitation)
            form.id_card_number = '29901010112399'
            self.assertIn("1", form.retail_history_note,
                          "the other application with the number typed now")
        new = Form(self.env['hr.applicant'].with_user(self.hr_user))
        new.partner_name = "Typed In The Form"
        new.retail_interview_at = datetime(2026, 10, 20, 8, 0)
        self.assertIn("GH-0", new.retail_invitation)

    def test_a_refused_applicant_gets_a_polite_word(self):
        applicant = self._applicant()
        self.assertFalse(applicant.retail_rejection_whatsapp, "nothing to send while open")
        applicant.action_archive()
        url = applicant.retail_rejection_whatsapp
        self.assertTrue(url.startswith("https://wa.me/201012345678?text="))
        text = unquote(url.split('text=')[1])
        self.assertIn("GH-%d" % applicant.id, text)
        self.assertIn("01000000001", text)

        action = applicant.with_user(self.hr_user).action_retail_send_rejection()
        self.assertEqual(action['url'], url)

    def test_sms_and_talent_pools_are_out_of_the_way(self):
        sms = self.env.ref('hr_recruitment_sms.action_applicant_send_sms', raise_if_not_found=False)
        if sms:
            self.assertFalse(sms.binding_model_id)
        self.assertFalse(self.env.ref('hr_recruitment.menu_hr_talent_pools').active)


@tagged('post_install', '-at_install')
class TestApplyFormSteps(HttpCase):

    def test_the_form_is_three_steps(self):
        job = self.env['hr.job'].create({'name': "Three Steps Job", 'is_published': True})
        page = self.url_open('/jobs/apply/%d' % job.id).text
        self.assertIn('data-step="3"', page)
        self.assertNotIn('data-step="4"', page)
        self.assertEqual(page.count('class="rc-stepper-item"'), 3)
        for kept in ('partner_name', 'id_card_number', 'mobile_1', 'qualification',
                     'rc_experience_list', 'declaration_agreed'):
            self.assertIn(kept, page, kept)
        for moved in ('health_details', 'parent_name', 'rc_relatives_table',
                      'rc_references_table', 'religion'):
            self.assertNotIn(moved, page, "%s is HR's at the interview" % moved)
        # The governorates to choose from, each with the code its national ID carries.
        self.assertIn('data-code="21"', page)
        self.assertIn('الجيزة', page)
