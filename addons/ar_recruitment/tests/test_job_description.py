"""The job's description reaches the staffing request and the advert."""
from odoo.tests import HttpCase, TransactionCase, new_test_user, tagged

DUTIES = "<p>رص البضاعة على الأرفف - وصف اختبار</p>"


@tagged('post_install', '-at_install')
class TestStaffingRequestDescription(TransactionCase):

    def setUp(self):
        super().setUp()
        root = self.env.ref('ar_hr.branches_department')
        self.branch = self.env['hr.department'].create({'name': "Description Branch",
                                                        'parent_id': root.id})
        self.hr_user = new_test_user(self.env, login='rc_desc_hr', groups=(
            'base.group_user,hr.group_hr_user,hr_recruitment.group_hr_recruitment_user'))
        self.job = self.env['hr.job'].create({'name': "Description Aisles", 'description': DUTIES})

    def _request(self, **values):
        return self.env['retail.staffing.request'].with_user(self.hr_user).create(dict({
            'department_id': self.branch.id, 'job_id': self.job.id, 'quantity': 1,
            'reason': 'resignation'}, **values))

    def test_choosing_the_job_fills_in_its_description(self):
        request = self._request()

        self.assertIn("رص البضاعة على الأرفف", request.description)

    def test_the_request_keeps_its_own_copy_of_the_description(self):
        request = self._request()

        request.with_user(self.hr_user).description = "<p>خبرة سنة في الألبان</p>"

        self.assertIn("الألبان", request.description)
        self.assertIn("رص البضاعة على الأرفف", self.job.description)
        self.assertNotIn("الألبان", self.job.description)

    def test_another_job_brings_its_own_description(self):
        other = self.env['hr.job'].create({'name': "Description Butcher",
                                           'description': "<p>تقطيع اللحوم</p>"})
        request = self._request()

        request.job_id = other

        self.assertIn("تقطيع اللحوم", request.description)

    def test_a_description_written_at_creation_is_kept(self):
        request = self._request(description="<p>وصف الفرع نفسه</p>")

        self.assertIn("وصف الفرع نفسه", request.description)


@tagged('post_install', '-at_install')
class TestJobPageDescription(HttpCase):
    """A candidate reads what the job is, on the list and on the job's own page."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        root = cls.env.ref('ar_hr.branches_department')
        branch = cls.env['hr.department'].create({'name': "Job Page Description Branch",
                                                  'parent_id': root.id})
        cls.job = cls.env['hr.job'].create({'name': "Job Page Description Cashier",
                                            'description': DUTIES})
        cls.env['retail.staffing.request'].create({
            'department_id': branch.id, 'job_id': cls.job.id, 'quantity': 1,
            'reason': 'expansion', 'state': 'approved'})
        cls.job._retail_sync_openings()

    def test_the_job_page_shows_the_description(self):
        page = self.url_open('/jobs/%d' % self.job.id).text

        self.assertIn("Job Page Description Cashier", page)
        self.assertIn("رص البضاعة على الأرفف", page)

    def test_the_jobs_list_shows_the_description(self):
        page = self.url_open('/jobs').text

        self.assertIn("رص البضاعة على الأرفف", page)
