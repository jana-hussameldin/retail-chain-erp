"""The applicant's card on the board: age and governorate, the new ones left
waiting, the call and WhatsApp for HR only, and the board as the first thing Applications opens."""
from datetime import date, timedelta

from odoo import fields
from odoo.tests import TransactionCase, new_test_user, tagged

HR_GROUPS = 'base.group_user,hr.group_hr_user,hr_recruitment.group_hr_recruitment_user'


@tagged('post_install', '-at_install')
class TestApplicantCard(TransactionCase):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.hr_user = new_test_user(cls.env, login='rc_card_hr', groups=HR_GROUPS)
        cls.interviewer = new_test_user(
            cls.env, login='rc_card_interviewer',
            groups='base.group_user,hr_recruitment.group_hr_recruitment_interviewer')
        cls.job = cls.env['hr.job'].create({'name': "Card Baker"})
        cls.applicant = cls.env['hr.applicant'].create({
            'partner_name': "Card Candidate", 'job_id': cls.job.id,
            'birth_date': date(2000, 1, 1), 'current_governorate': "الجيزة",
            'mobile_1': "0100 123 4567"})

    def test_the_card_reads_age_and_governorate(self):
        today = fields.Date.context_today(self.applicant)
        age = today.year - 2000 - ((today.month, today.day) < (1, 1))
        self.assertEqual(self.applicant.retail_card_facts, "%s years · الجيزة" % age)
        self.assertEqual(self.applicant.retail_initial, "C")

    def test_only_a_new_application_left_too_long_says_it_waits(self):
        self.assertFalse(self.applicant.retail_waiting_label)
        self.env.cr.execute("UPDATE hr_applicant SET create_date = %s WHERE id = %s",
                            (fields.Datetime.now() - timedelta(days=5), self.applicant.id))
        self.applicant.invalidate_recordset(['create_date', 'retail_waiting_label'])
        self.assertEqual(self.applicant.retail_waiting_label, "Waiting 5 days")
        self.applicant.stage_id = self.env.ref('hr_recruitment.stage_job1')
        self.assertFalse(self.applicant.retail_waiting_label,
                         "once HR has moved it, it is no longer waiting on anyone")

    def test_hr_calls_and_chats_in_one_press(self):
        card = self.applicant.with_user(self.hr_user)
        self.assertEqual(card.retail_call_url, "tel:01001234567")
        self.assertEqual(card.retail_chat_url, "https://wa.me/201001234567")

    def test_the_interviewer_does_not_get_the_number(self):
        fields_seen = self.env['hr.applicant'].with_user(self.interviewer).fields_get()
        self.assertNotIn('retail_call_url', fields_seen)
        self.assertNotIn('retail_chat_url', fields_seen)

    def test_the_application_opens_on_who_it_is(self):
        self.assertEqual(self.applicant.retail_hero_line,
                         "Card Baker · Application GH-%s · Applied today" % self.applicant.id)
        card = self.applicant.with_user(self.hr_user)
        self.assertEqual(card.action_retail_open_chat()['url'], card.retail_chat_url)
        self.assertEqual(card.action_retail_call()['url'], "tel:01001234567")
        arch = self.env['hr.applicant'].with_user(self.hr_user).get_views(
            [(False, 'form')])['views']['form']['arch']
        self.assertIn('o_rc_app_hero', arch)
        self.assertEqual(arch.count('name="partner_name"'), 2,
                         "the name once in the head, once hidden in Odoo's own group")

    def test_applications_open_on_the_board(self):
        action = self.env.ref('hr_recruitment.crm_case_categ0_act_job')
        first = action.view_ids.sorted('sequence')[:1]
        self.assertEqual(first.view_mode, 'kanban')
        arch = self.env['hr.applicant'].with_user(self.hr_user).get_views(
            [(first.view_id.id, 'kanban')])['views']['kanban']['arch']
        self.assertIn('rc-app-card', arch)
        self.assertIn('retail_chat_url', arch)
