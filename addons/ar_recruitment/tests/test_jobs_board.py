"""The Job Positions screen: four figures that open their rows, the jobs
grouped by where they stand, and nothing of it for anyone but HR."""
from datetime import datetime, time, timedelta
from zoneinfo import ZoneInfo

from freezegun import freeze_time

from odoo import fields
from odoo.tests import TransactionCase, new_test_user, tagged

from odoo.addons.ar_recruitment.models.retail_jobs_board import _utc

HR_GROUPS = 'base.group_user,hr.group_hr_user,hr_recruitment.group_hr_recruitment_user'


@tagged('post_install', '-at_install')
class TestJobsBoard(TransactionCase):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.hr_user = new_test_user(cls.env, login='rc_board_hr', groups=HR_GROUPS)
        cls.employee_user = new_test_user(cls.env, login='rc_board_plain', groups='base.group_user')
        cls.job = cls.env['hr.job'].create({'name': "Board Cashier", 'no_of_recruitment': 3,
                                            'is_published': True})

    def _figures(self, user):
        return {card['key']: card['value']
                for card in self.env['hr.job'].with_user(user).retail_jobs_board()}

    def test_jobs_stand_where_their_website_and_target_put_them(self):
        self.assertEqual(self.job.retail_listing, 'hiring')
        self.job.no_of_recruitment = 0
        self.assertEqual(self.job.retail_listing, 'published')
        self.job.is_published = False
        self.assertEqual(self.job.retail_listing, 'closed')

    def test_the_figures_count_and_open_the_same_rows(self):
        self._check_the_figures()

    @freeze_time('2026-10-20 20:58:00')
    def test_the_figures_two_minutes_before_cairo_midnight(self):
        """23:58 in Cairo: "five minutes from now" was already tomorrow there, and the interview
        set for today went missing from the card."""
        self._check_the_figures()

    def _check_the_figures(self):
        # Noon on Cairo's today, the day the card counts -- not "in five minutes", which after
        # 23:55 in Cairo is tomorrow's interview.
        today = fields.Datetime.now().replace(tzinfo=ZoneInfo('UTC')).astimezone(
            ZoneInfo('Africa/Cairo')).date()
        before = self._figures(self.hr_user)
        applicant = self.env['hr.applicant'].create({
            'partner_name': "Board Candidate", 'job_id': self.job.id,
            'retail_interview_at': _utc(today, time(12))})
        after = self._figures(self.hr_user)

        self.assertGreaterEqual(after['to_hire'], 3)
        self.assertEqual(after['new_week'], before['new_week'] + 1)
        self.assertEqual(after['interviews_today'], before['interviews_today'] + 1)
        for key, value in after.items():
            if key == 'hire_days':
                continue
            action = self.env['hr.job'].with_user(self.hr_user).action_retail_jobs_board_open(key)
            rows = self.env[action['res_model']].with_user(self.hr_user).search(action['domain'])
            counted = sum(rows.mapped('no_of_recruitment')) if key == 'to_hire' else len(rows)
            self.assertEqual(counted, value, key)
        self.assertIn(applicant, self.env['hr.applicant'].search(
            self.env['hr.job']._retail_jobs_board_domains()['new_week'][1]))

    def test_only_hr_gets_the_figures(self):
        self.assertEqual(self.env['hr.job'].with_user(self.employee_user).retail_jobs_board(), [])
        self.assertFalse(self.env['hr.job'].with_user(
            self.employee_user).action_retail_jobs_board_open('new_week'))

    def test_a_card_names_its_branches_or_every_branch(self):
        self.assertEqual(self.job.retail_branch_label, "Every branch")
        branch = self.env['hr.department'].create({
            'name': "Board Branch", 'parent_id': self.env.ref('ar_hr.branches_department').id})
        self.job.retail_website_branch_ids = branch
        self.job.invalidate_recordset(['retail_branch_label'])
        self.assertEqual(self.job.retail_branch_label, "Board Branch")

    def test_the_screen_and_its_figures_reach_the_browser(self):
        view = self.env.ref('hr_recruitment.view_hr_job_kanban')
        arch = self.env['hr.job'].get_views([(view.id, 'kanban')])['views']['kanban']['arch']
        self.assertIn('js_class="retail_jobs_kanban"', arch)
        self.assertNotIn('default_group_by', arch, "the tabs replaced the three columns")
        card = arch[arch.index('t-name="card"'):]
        self.assertNotIn('fa-clock-o', card, "the red activity clock is gone from the card")
        QWeb = self.env['ir.qweb']
        js = QWeb._get_asset_bundle('web.assets_web', js=True, css=False).js().raw.decode()
        self.assertIn('retail_jobs_kanban', js)
        self.assertIn('ar_recruitment.JobsBoard', js)
        css = QWeb._get_asset_bundle('web.assets_web', js=False, css=True).css()[:1].raw.decode()
        self.assertIn('o_retail_jobs_figure', css, "the stylesheet did not compile")

    def test_a_card_counts_its_applicants_by_step_and_the_ones_left_waiting(self):
        Applicant = self.env['hr.applicant']
        new = Applicant.create({'partner_name': "Funnel New", 'job_id': self.job.id})
        old = Applicant.create({'partner_name': "Funnel Old", 'job_id': self.job.id})
        Applicant.create({'partner_name': "Funnel HR", 'job_id': self.job.id,
                          'stage_id': self.env.ref('hr_recruitment.stage_job1').id})
        self.env.cr.execute("UPDATE hr_applicant SET create_date = %s WHERE id = %s",
                            (fields.Datetime.now() - timedelta(days=4), old.id))
        Applicant.invalidate_model(['create_date'])
        job = self.job.with_user(self.hr_user)
        self.assertEqual((job.retail_count_new, job.retail_count_hr,
                          job.retail_count_second, job.retail_count_accepted), (2, 1, 0, 0))
        self.assertEqual(job.retail_count_waiting, 1, "only the one older than three days")
        self.assertIn(new, Applicant.search([('job_id', '=', self.job.id)]))

    def test_the_hire_bar_counts_against_what_the_job_set_out_to_fill(self):
        job = self.job.with_user(self.hr_user)
        self.assertEqual((job.retail_hired, job.retail_wanted, job.retail_hired_percent),
                         (0, 3, 0))

    def test_the_tabs_count_every_job_once(self):
        tabs = self.env['hr.job'].with_user(self.hr_user).retail_jobs_tabs()
        self.assertEqual([tab['key'] for tab in tabs], ['hiring', 'published', 'closed'])
        self.assertEqual(sum(tab['count'] for tab in tabs),
                         self.env['hr.job'].with_user(self.hr_user).search_count([]))
        listing = {tab['key']: tab for tab in tabs}
        self.assertGreaterEqual(listing['hiring']['count'], 1)

    def test_the_time_to_hire_is_the_average_of_the_last_hires(self):
        # A copied database has its own hires in the last 90 days; the average is the test's alone.
        self.env.cr.execute("UPDATE hr_applicant SET date_closed = NULL WHERE date_closed IS NOT NULL")
        self.env['hr.applicant'].invalidate_model(['date_closed'])
        self.assertEqual(self._figures(self.hr_user)['hire_days'], "—", "no hire yet")
        applicant = self.env['hr.applicant'].create({'partner_name': "Quick Hire",
                                                     'job_id': self.job.id})
        self.env.cr.execute(
            "UPDATE hr_applicant SET create_date = %s, date_closed = %s WHERE id = %s",
            (fields.Datetime.now() - timedelta(days=10), fields.Datetime.now(), applicant.id))
        self.env['hr.applicant'].invalidate_model(['create_date', 'date_closed'])
        self.assertEqual(self._figures(self.hr_user)['hire_days'], 10)

    def test_a_card_shows_its_latest_applicants_and_the_jobs_site_link(self):
        Applicant = self.env['hr.applicant']
        for name in ("Ahmed", "Basma", "Camelia", "Dina", "Emad"):
            Applicant.create({'partner_name': name, 'job_id': self.job.id})
        job = self.job.with_user(self.hr_user)
        self.assertEqual(len(job.retail_recent_initials.split('|')), 4)
        self.assertEqual(job.retail_recent_more, 1)
        self.assertTrue(self.env['hr.job'].retail_jobs_site_url().endswith('/jobs'))

    @freeze_time('2026-10-05 10:00:00')
    def test_hired_this_month_is_the_financial_month(self):
        """Hired on 25 September is this month on 5 October: the month runs from the 21st, as on
        the dashboard and the payslip. It counted from the 1st."""
        applicant = self.env['hr.applicant'].create({'partner_name': "September Hire",
                                                     'job_id': self.job.id})
        self.env.cr.execute("UPDATE hr_applicant SET date_closed = %s WHERE id = %s",
                            (datetime(2026, 9, 25, 8, 0), applicant.id))
        self.env['hr.applicant'].invalidate_model(['date_closed'])
        domain = self.env['hr.job']._retail_jobs_board_domains()['hired_month'][1]
        self.assertIn(applicant, self.env['hr.applicant'].search(domain))
        self.env.cr.execute("UPDATE hr_applicant SET date_closed = %s WHERE id = %s",
                            (datetime(2026, 9, 20, 8, 0), applicant.id))
        self.env['hr.applicant'].invalidate_model(['date_closed'])
        self.assertNotIn(applicant, self.env['hr.applicant'].search(domain),
                         "the 20th belongs to the month before")
