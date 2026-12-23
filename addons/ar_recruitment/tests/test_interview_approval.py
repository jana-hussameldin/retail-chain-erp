"""HR approves an application before it gets an interview."""
import re
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

from odoo import fields
from odoo.exceptions import UserError
from odoo.tests import HttpCase, TransactionCase, new_test_user, tagged

CAIRO = ZoneInfo('Africa/Cairo')
UTC = ZoneInfo('UTC')
HR_GROUPS = 'base.group_user,hr.group_hr_user,hr_recruitment.group_hr_recruitment_user'
MOBILE_END = "5678"
HEAD_OFFICE_MAP = "https://maps.example/approval-head-office"


class _Approval:

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.hr_user = new_test_user(cls.env, login='rc_approve_hr', groups=HR_GROUPS)
        cls.interviewer = new_test_user(
            cls.env, login='rc_approve_interviewer',
            groups='base.group_user,hr_recruitment.group_hr_recruitment_interviewer')
        cls.job = cls.env['hr.job'].create({'name': "Approval Cashier"})

    def setUp(self):
        super().setUp()
        # Nobody else's interview in the way: the slots are shared by every job.
        self.env['hr.applicant'].with_context(active_test=False).search(
            [('retail_interview_at', '!=', False)]).write({'retail_interview_at': False})

    def _applicant(self, **values):
        return self.env['hr.applicant'].create(dict(
            {'partner_name': "Approval Candidate", 'job_id': self.job.id,
             'mobile_1': "01012345678", 'id_card_number': "29801031234567"}, **values))

    def _approve(self, applicant):
        return applicant.with_user(self.hr_user).action_retail_approve_interview()


@tagged('post_install', '-at_install')
class TestInterviewApproval(_Approval, TransactionCase):

    def test_an_application_waits_for_hr(self):
        applicant = self._applicant()
        self.assertFalse(applicant.retail_interview_at, "applying books nothing")
        self.assertEqual(applicant.retail_approval_state, 'waiting')
        self.assertEqual(applicant.stage_id, self.env.ref('hr_recruitment.stage_job0'))
        self.assertIn(applicant, self.env['hr.applicant'].search(
            [('retail_interview_approved', '=', False), ('retail_interview_at', '=', False)]))

    def test_approval_books_the_next_free_slot_and_says_so(self):
        applicant = self._applicant()
        self._approve(applicant)

        self.assertTrue(applicant.retail_interview_approved)
        self.assertEqual(applicant.retail_interview_approved_by, self.hr_user)
        self.assertTrue(applicant.retail_interview_approved_on)
        self.assertEqual(applicant.retail_approval_state, 'booked')
        moment = applicant.retail_interview_at.replace(tzinfo=UTC).astimezone(CAIRO)
        self.assertGreater(moment.date(), datetime.now(CAIRO).date())
        self.assertEqual((moment.hour, moment.minute), (12, 0), "the first slot of the hours")
        self.assertEqual(applicant.stage_id, self.env.ref('hr_recruitment.stage_job1'),
                         "moved to the HR interview")
        message = applicant.message_ids.filtered(
            lambda m: 'Approved for the interview' in (m.body or ''))
        self.assertEqual(len(message), 1)
        self.assertIn(applicant._retail_when_label(), message.body)
        self.assertEqual(message.author_id, self.hr_user.partner_id)

        second = self._applicant(partner_name="Second Candidate", id_card_number="29801031234568")
        self._approve(second)
        self.assertEqual(second.retail_interview_at - applicant.retail_interview_at,
                         timedelta(minutes=15), "the next one takes the next slot")

    def test_the_chatter_reads_arabic_for_an_arabic_user(self):
        if not self.env['res.lang']._lang_get('ar_001'):
            self.skipTest("Arabic is not installed")
        self.hr_user.lang = 'ar_001'
        applicant = self._applicant()
        self._approve(applicant)
        bodies = applicant.message_ids.mapped('body')
        self.assertTrue(any("وافقت على المقابلة · الموعد" in (body or '') for body in bodies),
                        bodies)

    def test_a_job_without_hours_leaves_the_date_to_hr(self):
        self.job.retail_auto_interview = False
        applicant = self._applicant()
        action = self._approve(applicant)
        self.assertTrue(applicant.retail_interview_approved)
        self.assertFalse(applicant.retail_interview_at)
        self.assertEqual(applicant.retail_approval_state, 'approved')
        self.assertEqual(action['tag'], 'display_notification', "HR is told to set it by hand")
        self.assertEqual(applicant.stage_id, self.env.ref('hr_recruitment.stage_job1'))

    def test_only_recruitment_can_approve(self):
        applicant = self._applicant(interviewer_ids=[(6, 0, self.interviewer.ids)])
        with self.assertRaises(UserError):
            applicant.with_user(self.interviewer).action_retail_approve_interview()
        self.assertFalse(applicant.retail_interview_approved)
        with self.assertRaises(UserError, msg="approval is the button's, never an edit"):
            applicant.with_user(self.hr_user).write({'retail_interview_approved': True})

    def test_hr_chooses_another_free_slot_but_never_a_taken_one(self):
        first, second = self._applicant(), self._applicant(
            partner_name="Other Candidate", id_card_number="29801031234569")
        self._approve(first)
        self._approve(second)

        board = second.with_user(self.hr_user).retail_interview_slots
        self.assertTrue(board['can_choose'])
        self.assertEqual(len(board['days']), 3)
        slots = [slot for day in board['days'] for slot in day['slots']]
        self.assertEqual([s['label'] for s in slots[:4]], ['12:00', '12:15', '12:30', '12:45'])
        self.assertTrue(slots[0]['taken'] and not slots[0]['chosen'], "the first one's")
        self.assertTrue(slots[1]['chosen'] and not slots[1]['taken'], "its own")

        with self.assertRaises(UserError):
            second.with_user(self.hr_user).action_retail_choose_slot(slots[0]['value'])
        with self.assertRaises(UserError, msg="not one of the job's interview times"):
            second.with_user(self.hr_user).action_retail_choose_slot(
                fields.Datetime.to_string(fields.Datetime.to_datetime(slots[0]['value'])
                                          + timedelta(minutes=5)))
        with self.assertRaises(UserError):
            second.with_user(self.interviewer).action_retail_choose_slot(slots[2]['value'])

        second.with_user(self.hr_user).action_retail_choose_slot(slots[2]['value'])
        self.assertEqual(fields.Datetime.to_string(second.retail_interview_at),
                         slots[2]['value'])
        board = second.with_user(self.hr_user).retail_interview_slots
        chosen = [slot['label'] for day in board['days'] for slot in day['slots'] if slot['chosen']]
        self.assertEqual(chosen, ['12:30'])
        self.assertTrue(board['chosen']['hour'].startswith('12:30'))

    def test_one_national_id_holds_one_chosen_slot_per_job(self):
        first = self._applicant()
        self._approve(first)
        repeat = self._applicant(partner_name="Repeat Candidate")
        self._approve(repeat)
        self.assertFalse(repeat.retail_interview_at, "the same person, the same job")
        slots = [slot for day in repeat.with_user(self.hr_user).retail_interview_slots['days']
                 for slot in day['slots'] if not slot['taken']]
        with self.assertRaises(UserError):
            repeat.with_user(self.hr_user).action_retail_choose_slot(slots[0]['value'])

    def test_waiting_applications_cannot_choose_a_slot(self):
        applicant = self._applicant()
        board = applicant.with_user(self.hr_user).retail_interview_slots
        self.assertFalse(board['can_choose'])
        value = board['days'][0]['slots'][0]['value']
        with self.assertRaises(UserError):
            applicant.with_user(self.hr_user).action_retail_choose_slot(value)

    def test_the_list_opens_the_applicants_file(self):
        applicant = self._applicant()
        action = applicant.with_user(self.hr_user).action_retail_open_applicant()
        self.assertEqual((action['res_model'], action['res_id']), ('hr.applicant', applicant.id))


@tagged('post_install', '-at_install')
class TestInterviewApprovalOnTheStatusPage(_Approval, HttpCase):

    def test_the_applicant_sees_the_review_then_the_interview(self):
        head_office = self.env.ref('hr.dep_administration')
        head_office.branch_location_url = HEAD_OFFICE_MAP
        applicant = self._applicant()
        page = self.url_open('/jobs/status')
        token = re.search(r'name="csrf_token" value="([^"]+)"', page.text).group(1)

        def ask():
            return self.url_open('/jobs/status', data={
                'csrf_token': token, 'national_id': "29801031234567", 'mobile_end': MOBILE_END}).text

        before = ask()
        self.assertIn('class="rc-pill rc-pill-wait">تُراجَع</span>', before)
        self.assertIn("الموارد البشرية تراجع طلبك. ادخل هنا في أي وقت لتعرف إلى أين وصل: إذا قُبلت "
                      "ستجد موعد المقابلة والعنوان هنا، وسيصلك أيضًا على واتساب.", before)
        self.assertNotIn(HEAD_OFFICE_MAP, before)

        self._approve(applicant)
        after = ask()
        self.assertIn('class="rc-pill rc-pill-ok">مقابلة</span>', after)
        self.assertNotIn("تُراجَع", after)
        self.assertIn("مقر الشركة الرئيسي (الإدارة)", after)
        self.assertIn('href="%s"' % HEAD_OFFICE_MAP, after)
        self.assertIn("افتح الموقع على الخريطة", after)
        self.assertIn("أحضر معك البطاقة ورقم الطلب.", after)
        self.assertIn("12:00 م", after)
