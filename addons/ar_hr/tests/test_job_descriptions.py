from odoo.tests import TransactionCase, tagged


@tagged('post_install', '-at_install')
class TestJobDescriptions(TransactionCase):
    """A draft description reaches a job that has none, and never one HR has written."""

    def test_an_empty_job_gets_its_draft_and_a_written_one_is_kept(self):
        Job = self.env['hr.job']
        blank = Job.create({'name': 'أمن'})  # spelled with hamza: the seed's key is "امن"
        written = Job.create({'name': 'جزار', 'description': '<p>وصف HR</p>'})
        unknown = Job.create({'name': 'وظيفة غير معروفة'})

        Job._retail_seed_job_descriptions()

        self.assertIn('المهام', blank.description)
        self.assertIn('G7', blank.description)
        self.assertIn('وصف HR', written.description)
        self.assertNotIn('المهام', written.description)
        self.assertFalse(unknown.description and 'المهام' in unknown.description)

    def test_running_twice_changes_nothing(self):
        Job = self.env['hr.job']
        job = Job.create({'name': 'كاشير'})
        Job._retail_seed_job_descriptions()
        first = job.description
        self.assertEqual(Job._retail_seed_job_descriptions(), 0)
        self.assertEqual(job.description, first)
