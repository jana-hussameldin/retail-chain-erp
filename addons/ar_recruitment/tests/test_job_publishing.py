"""Publishing a job does what it says: "Publish" puts the job on
the website whether or not a branch asked for it, a branch's approved request publishes its job by
itself, HR can take it off and it stays off, the link HR copies is the candidate's page, and
someone hired from an application starts with a hire date.
"""
from odoo.exceptions import UserError
from odoo.tests import HttpCase, TransactionCase, new_test_user, tagged

from odoo.addons.ar_recruitment.tests.common import accept_with_trial

HR_GROUPS = 'base.group_user,hr.group_hr_user,hr_recruitment.group_hr_recruitment_user'


class _Openings:

    @classmethod
    def setUpClass(cls):
        # Class-level, as in test_jobs_apply_controller: a branch made per test collided on its
        # branch code with the one an HttpCase request left behind.
        super().setUpClass()
        root = cls.env.ref('ar_hr.branches_department')
        cls.branch = cls.env['hr.department'].create({'name': "Publishing Branch",
                                                      'parent_id': root.id})
        cls.hr_user = new_test_user(cls.env, login='rc_pub_hr', groups=HR_GROUPS)
        cls.ops_user = new_test_user(cls.env, login='rc_pub_ops',
                                     groups='base.group_user,ar_hr.group_operations_manager')
        # The second interview is another HR officer's.
        cls.second_hr = new_test_user(cls.env, login='rc_pub_hr2', groups=HR_GROUPS)
        cls.leader = new_test_user(cls.env, login='rc_pub_leader',
                                   groups='base.group_user,ar_hr.group_team_leader')
        cls.job = cls.env['hr.job'].create({'name': "Publishing Cashier",
                                            'department_id': cls.branch.id,
                                            'no_of_recruitment': 0})

    def _open(self, quantity=1):
        """HR approves, operations confirms: the way a branch's opening goes live."""
        request = self.env['retail.staffing.request'].with_user(self.hr_user).create({
            'department_id': self.branch.id, 'job_id': self.job.id, 'quantity': quantity,
            'reason': 'expansion'})
        request.with_user(self.hr_user).action_approve()
        request.with_user(self.ops_user).action_retail_gm_approve()
        self.assertEqual(request.state, 'approved')
        return request


@tagged('post_install', '-at_install')
class TestJobPublishing(_Openings, TransactionCase):

    def test_hr_publishes_a_job_no_branch_has_asked_for(self):
        """Pressing
        Publish used to open a staffing request instead, and nothing reached the website."""
        result = self.job.with_user(self.hr_user).action_retail_publish()

        self.assertIs(result, True, "it publishes, it does not open a form")
        self.assertTrue(self.job.is_published)
        self.assertTrue(self.job.website_published, "what the visitors' record rule reads")
        self.assertEqual(self.job.retail_website_state, 'live')

    def test_a_published_job_belongs_to_the_whole_chain(self):
        """A job left on a branch company was hidden from candidates: the website is the main
        company's. Who it is for is said by the branches it is offered at, not its company."""
        branch_company = self.env['res.company'].create({'name': "Publishing Branch Company"})
        self.job.company_id = branch_company
        self.hr_user.company_ids |= branch_company
        self.job.with_user(self.hr_user).with_company(branch_company).action_retail_publish()
        self.assertFalse(self.job.company_id)

        self.job.company_id = branch_company
        self.assertFalse(self.job.company_id, "published, it stays chain-wide")

        self.job.is_published = False
        self.job.company_id = branch_company
        self.assertEqual(self.job.company_id, branch_company, "a job off the website keeps it")

    def test_a_job_hr_put_up_stays_up_through_a_sync(self):
        # The sync rewrites is_published from the openings, and this job has none: without its
        # own flag it would be taken down by the very next request that changed anywhere.
        self.job.write({'no_of_recruitment': 3})
        self.job.with_user(self.hr_user).action_retail_publish()

        self.env['hr.job']._retail_sync_all_openings()

        self.assertTrue(self.job.is_published)
        self.assertEqual(self.job.no_of_recruitment, 3,
                         "HR's own target, not the openings' zero written over it")

    def test_every_way_of_publishing_counts_as_hr_putting_it_up(self):
        job = self.job.with_user(self.hr_user)
        for values in ({'is_published': True}, {'website_published': True}):
            job.write({'is_published': False})
            job.write(values)
            self.env['hr.job']._retail_sync_all_openings()
            self.assertTrue(self.job.is_published, values)
        born = self.env['hr.job'].with_user(self.hr_user).create(
            {'name': "Born Published", 'is_published': True})
        self.env['hr.job']._retail_sync_all_openings()
        self.assertTrue(born.is_published, "created published is published by HR")

    def test_no_context_a_client_can_send_lets_watch_only_publish_anything(self):
        watch = self.env.ref('retail_dashboard.group_watch_only', raise_if_not_found=False)
        if not watch:
            self.skipTest("retail_dashboard is not installed")
        watcher = new_test_user(self.env, login='rc_pub_watch_ctx',
                                groups=HR_GROUPS + ',retail_dashboard.group_watch_only')
        job = self.job.with_user(watcher).with_context(retail_syncing_openings=True)
        with self.assertRaises(UserError):
            job.write({'is_published': True})
        self.assertFalse(self.job.is_published)

        self._open()
        self.job.with_user(self.hr_user).with_context(
            retail_syncing_openings=True).write({'is_published': False})
        self.assertTrue(self.job.retail_unpublished_by_hand,
                        "taking it off with the key still has to be remembered")

    def test_taking_off_a_job_hr_put_up_keeps_it_off(self):
        self.job.with_user(self.hr_user).action_retail_publish()
        self.job.with_user(self.hr_user).action_retail_unpublish()

        self.env['hr.job']._retail_sync_all_openings()

        self.assertFalse(self.job.is_published)
        self.assertEqual(self.job.retail_website_state, 'paused')

    def test_management_approval_publishes_and_hr_can_take_it_off_for_good(self):
        self._open()
        self.assertTrue(self.job.is_published)
        self.assertTrue(self.job.website_published, "what the visitors' record rule reads")
        self.assertEqual(self.job.retail_website_state, 'live')

        self.job.with_user(self.hr_user).action_retail_unpublish()
        self.env['hr.job']._retail_sync_all_openings()
        self.assertFalse(self.job.is_published, "the next sync brought it back")
        self.assertEqual(self.job.retail_website_state, 'paused')

        self.assertTrue(self.job.with_user(self.hr_user).action_retail_publish())
        self.assertTrue(self.job.is_published)
        self.assertEqual(self.job.retail_website_state, 'live')

    def test_a_new_opening_puts_a_job_hr_took_off_back_on(self):
        self._open()
        self.job.with_user(self.hr_user).action_retail_unpublish()
        self._open()
        self.assertTrue(self.job.is_published)

    def test_hr_approving_puts_the_job_live_with_no_management_step(self):
        """HR approves a staffing request itself."""
        request = self.env['retail.staffing.request'].with_user(self.hr_user).create({
            'department_id': self.branch.id, 'job_id': self.job.id, 'quantity': 1,
            'reason': 'expansion'})
        request.with_user(self.hr_user).action_approve()
        self.job.invalidate_recordset(['retail_website_state'])
        self.assertEqual(self.job.retail_website_state, 'live')

    def test_filling_the_opening_takes_the_job_off(self):
        request = self._open()
        request.with_user(self.hr_user).action_done()
        self.assertFalse(self.job.is_published)
        self.assertEqual(self.job.retail_website_state, 'closed')

    def test_only_hr_publishes(self):
        self._open()
        watch = self.env.ref('retail_dashboard.group_watch_only', raise_if_not_found=False)
        outsiders = [self.leader]
        if watch:
            outsiders.append(new_test_user(
                self.env, login='rc_pub_watch',
                groups=HR_GROUPS + ',retail_dashboard.group_watch_only'))
        for user in outsiders:
            with self.assertRaises(UserError, msg=user.login):
                self.job.with_user(user).action_retail_unpublish()
        self.assertTrue(self.job.is_published)

    def test_job_page_opens_the_candidates_page_not_the_website_app(self):
        action = self.job.open_website_url()
        self.assertEqual(action['type'], 'ir.actions.act_url')
        self.assertEqual(action['target'], 'new')
        self.assertEqual(action['url'], self.job.full_url)
        self.assertIn('/jobs/', action['url'])
        self.assertNotIn('/odoo', action['url'])

    def test_every_job_screen_has_the_link_to_copy(self):
        self._open()
        views = self.env['hr.job'].with_user(self.hr_user).get_views(
            [(False, 'form'), (self.env.ref('hr_recruitment.view_hr_job_kanban').id, 'kanban'),
             (False, 'list')])['views']
        for view_type, widget in (('form', 'CopyClipboardChar'),
                                  ('kanban', 'CopyClipboardJobLinkButton'),
                                  ('list', 'CopyClipboardChar')):
            arch = views[view_type]['arch']
            self.assertIn('name="full_url"', arch, view_type)
            self.assertIn(widget, arch, view_type)
            self.assertIn('retail_website_state', arch, view_type)
        request = self.env['retail.staffing.request'].search([('job_id', '=', self.job.id)])
        self.assertEqual(request.job_url, self.job.full_url)


@tagged('post_install', '-at_install')
class TestHiringFromAnApplication(_Openings, TransactionCase):

    def test_the_employee_starts_with_a_hire_date(self):
        self._open()
        applicant = self.env['hr.applicant'].create({'partner_name': "Hired With A Date",
                                                     'job_id': self.job.id})
        applicant.retail_hr_interview_notes = "Passed"
        applicant.with_user(self.hr_user).action_retail_pass_hr()
        decision = applicant.retail_decision_ids
        accept_with_trial(decision, decision.decider_id)

        action = applicant.create_employee_from_applicant()

        employee = self.env['hr.employee'].browse(action['res_id'])
        self.assertTrue(employee.hire_date)
        self.assertEqual(employee.department_id, self.branch)

    def test_the_watching_owner_is_never_the_operations_decider(self):
        watch = self.env.ref('retail_dashboard.group_watch_only', raise_if_not_found=False)
        if not watch:
            self.skipTest("retail_dashboard is not installed")
        # A supervisor's second interview is another HR officer's, never one who holds HR's group
        # only to watch.
        owner = new_test_user(self.env, login='rc_pub_owner',
                              groups='base.group_user,hr.group_hr_user')
        owner.group_ids = [(4, watch.id)]
        self.job.retail_interview_level = 'operations'
        applicant = self.env['hr.applicant'].create({'partner_name': "Routed Past The Owner",
                                                     'job_id': self.job.id,
                                                     'department_id': self.branch.id})
        decider = applicant._retail_decider()[2]
        self.assertTrue(decider)
        self.assertNotEqual(decider, owner)


@tagged('post_install', '-at_install')
class TestTheJobsLinkAsACandidateSeesIt(_Openings, HttpCase):

    def test_an_approved_opening_is_on_the_website_and_a_paused_one_is_not(self):
        self._open()
        page = self.url_open(self.job.website_url, allow_redirects=False)
        self.assertEqual(page.status_code, 200)
        self.assertIn("Publishing Cashier", self.url_open('/jobs').text)

        self.job.with_user(self.hr_user).action_retail_unpublish()
        page = self.url_open(self.job.website_url, allow_redirects=False)
        self.assertIn(page.status_code, (301, 302, 303, 404))
        self.assertNotIn("Publishing Cashier", self.url_open('/jobs').text)

    def test_staff_opening_the_jobs_link_get_the_candidates_page(self):
        self._open()
        self.authenticate('admin', 'admin')
        for path in ('/jobs', self.job.website_url):
            page = self.url_open(path).text
            self.assertNotIn('o_frontend_to_backend_nav', page, path)
            self.assertNotIn('id="top"', page, "%s shows the site's header" % path)
            self.assertNotIn('+ <i>New</i>', page, path)

    def test_the_website_app_still_edits_the_jobs_with_its_header(self):
        self.authenticate('admin', 'admin')
        page = self.url_open('/jobs', headers={'Sec-Fetch-Dest': 'iframe'}).text
        self.assertIn('id="top"', page)
