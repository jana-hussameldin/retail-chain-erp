"""After the application: HR reminded an hour before the interview, and the
candidate following their application with their national ID and the end of their mobile."""
import re
from datetime import timedelta

from odoo import fields
from odoo.tests import HttpCase, TransactionCase, new_test_user, tagged

# The last four digits of the mobile every test applicant gives, 01012345678.
MOBILE_END = "5678"

HR_GROUPS = 'base.group_user,hr.group_hr_user,hr_recruitment.group_hr_recruitment_user'


class _Applicants:

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.recruiter = new_test_user(cls.env, login='rc_follow_hr', groups=HR_GROUPS)
        cls.job = cls.env['hr.job'].create({'name': "Followup Cashier"})

    @classmethod
    def _applicant(cls, **values):
        return cls.env['hr.applicant'].create(dict(
            {'partner_name': "Mona Followup", 'job_id': cls.job.id, 'mobile_1': "01012345678",
             'user_id': cls.recruiter.id}, **values))


@tagged('post_install', '-at_install')
class TestInterviewReminder(_Applicants, TransactionCase):

    def _chat_count(self):
        return self.env['mail.message'].sudo().search_count([
            ('model', '=', 'discuss.channel'), ('body', 'ilike', 'Mona Followup')])

    def test_hr_is_reminded_once_an_hour_before(self):
        applicant = self._applicant(
            retail_interview_at=fields.Datetime.now() + timedelta(minutes=40))
        later = self._applicant(partner_name="Not Yet",
                                retail_interview_at=fields.Datetime.now() + timedelta(hours=5))
        before = self._chat_count()

        self.env['hr.applicant']._cron_retail_interview_reminders()
        self.assertTrue(applicant.retail_interview_reminded)
        self.assertFalse(later.retail_interview_reminded, "five hours away is not yet")
        self.assertEqual(self._chat_count(), before + 1, "the recruiter on the application")

        self.env['hr.applicant']._cron_retail_interview_reminders()
        self.assertEqual(self._chat_count(), before + 1, "once per interview hour")

        applicant.retail_interview_at = fields.Datetime.now() + timedelta(minutes=30)
        self.assertFalse(applicant.retail_interview_reminded, "a new hour earns a new reminder")


@tagged('post_install', '-at_install')
class TestApplicationStatus(_Applicants, TransactionCase):

    def test_the_candidate_sees_their_own_step(self):
        applicant = self._applicant(id_card_number="29801021234567")
        Statuses = self.env['hr.applicant']._retail_public_statuses
        status, = Statuses("29801021234567", MOBILE_END)
        self.assertEqual(status['reference'], "GH-%d" % applicant.id)
        self.assertEqual([s['state'] for s in status['steps']], ['current', 'todo', 'todo', 'todo'])

        applicant.retail_interview_at = fields.Datetime.now() + timedelta(days=1)
        status, = Statuses("29801021234567", MOBILE_END)
        self.assertEqual(status['steps'][1]['state'], 'current')
        self.assertTrue(status['interview']['day'])

        applicant.action_archive()
        status, = Statuses("29801021234567", MOBILE_END)
        self.assertTrue(status['closed'])

    def test_the_national_id_and_the_mobile_show_every_application_made_with_it(self):
        """; and the national ID
        alone no longer opens them -- the last four digits of a mobile given on one must match.
        Since each mobile opens the applications it was given on, and those only."""
        older = self._applicant(id_card_number="29801021234567")
        again = self._applicant(id_card_number="29801021234567", mobile_2="01012345678",
                                mobile_1="01099999999")
        newer = self._applicant(id_card_number="29801021234567", mobile_1="01155555555")
        self._applicant(id_card_number="29901021234567")
        Statuses = self.env['hr.applicant']._retail_public_statuses

        found = Statuses("٢٩٨٠١٠٢١٢٣٤٥٦٧", "٥٥٥٥")
        self.assertEqual([s['reference'] for s in found], ["GH-%d" % newer.id],
                         "the newer mobile opens its own application, in Eastern digits")
        self.assertEqual([s['reference'] for s in Statuses("29801021234567", MOBILE_END)],
                         ["GH-%d" % again.id, "GH-%d" % older.id],
                         "every application the mobile was given on, newest first")
        self.assertTrue(found[0]['applied_on'])
        self.assertEqual(Statuses("29801021234567", ""), [], "the national ID alone opens nothing")
        self.assertEqual(Statuses("29801021234567", "1234"), [], "nor with another mobile")
        self.assertEqual(Statuses("29801021234567", "555"), [], "three digits are not four")
        self.assertEqual(Statuses("2980102123456", MOBILE_END), [], "13 digits is no national ID")
        self.assertEqual(Statuses("GH-%d" % older.id, MOBILE_END), [], "an application number opens nothing")
        self.assertEqual(Statuses("", ""), [])

    def test_an_application_planted_with_somebody_elses_id_opens_only_itself(self):
        """anybody may apply with another person's national ID and their own
        mobile. That application used to open every one made with the ID."""
        victim = self._applicant(id_card_number="29801021234567",
                                 retail_interview_at=fields.Datetime.now() + timedelta(days=2))
        planted = self._applicant(partner_name="Planted", id_card_number="29801021234567",
                                  mobile_1="01177778888")
        Statuses = self.env['hr.applicant']._retail_public_statuses

        self.assertEqual([s['reference'] for s in Statuses("29801021234567", "8888")],
                         ["GH-%d" % planted.id], "the attacker sees their own application only")
        self.assertEqual([s['reference'] for s in Statuses("29801021234567", MOBILE_END)],
                         ["GH-%d" % victim.id])

    def test_the_calendar_opens(self):
        action = self.env.ref('ar_recruitment.action_interview_calendar')
        arch = self.env['hr.applicant'].get_views([(action.view_id.id, 'calendar')])
        self.assertIn('retail_interview_at', arch['views']['calendar']['arch'])


@tagged('post_install', '-at_install')
class TestApplicationStatusPage(_Applicants, HttpCase):

    def test_a_visitor_follows_the_application(self):
        applicant = self._applicant(id_card_number="29801021234567")
        page = self.url_open('/jobs/status')
        self.assertEqual(page.status_code, 200)
        self.assertIn('name="mobile_end"', page.text, "the national ID and the mobile's last digits")
        self.assertIn('href="/jobs/status"', self.url_open('/jobs').text,
                      "every page of the site links to the status page")
        token = re.search(r'name="csrf_token" value="([^"]+)"', page.text).group(1)

        def ask(national_id, mobile_end):
            return self.url_open('/jobs/status', data={
                'csrf_token': token, 'national_id': national_id, 'mobile_end': mobile_end})

        for national_id, mobile_end in (("29901021234567", MOBILE_END), ("29801021234567", ""),
                                        ("29801021234567", "0000")):
            wrong = ask(national_id, mobile_end)
            self.assertIn("لم نجد طلبًا", wrong.text)
            self.assertNotIn("Mona", wrong.text)
            self.assertNotIn(MOBILE_END, wrong.text.split('rc-status-form')[-1],
                             "the mobile is never written back into the page")

        right = ask("29801021234567", MOBILE_END)
        self.assertIn("أهلًا Mona", right.text)
        self.assertIn("استلمنا طلبك", right.text)
        self.assertIn("GH-%d" % applicant.id, right.text)

        self._applicant(id_card_number="29801021234567")
        both = ask("29801021234567", MOBILE_END)
        self.assertIn("لديك 2 طلبات", both.text)
        self.assertEqual(both.text.count('class="rc-status-card'), 2)
