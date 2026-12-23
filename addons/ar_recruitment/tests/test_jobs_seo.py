"""The jobs site found on Google: every published job carries Google's
JobPosting as JSON-LD, the list its own title, and the SEO dialog's keywords come from Egypt."""
import json
import re
from unittest.mock import MagicMock, patch

from odoo.tests import HttpCase, tagged


@tagged('post_install', '-at_install')
class TestJobsSeo(HttpCase):

    def setUp(self):
        super().setUp()
        self.job = self.env['hr.job'].create({
            'name': "كاشير SEO", 'website_published': True, 'is_published': True,
            'no_of_recruitment': 3, 'description': "<p>استقبال الزباين والدفع</p>"})

    def test_a_job_page_carries_its_job_posting(self):
        page = self.url_open(self.job.website_url).text
        found = re.findall(r'<script type="application/ld\+json">(.*?)</script>', page, re.S)
        self.assertEqual(len(found), 1, "one JobPosting, as JSON-LD only")
        posting = json.loads(found[0])
        self.assertEqual((posting['@type'], posting['title']), ('JobPosting', "كاشير SEO"))
        self.assertEqual(posting['jobLocation']['address']['addressCountry'], 'EG')
        self.assertEqual(posting['totalJobOpenings'], 3)
        for key in ('datePosted', 'validThrough', 'hiringOrganization', 'description'):
            self.assertTrue(posting.get(key), key)
        self.assertNotIn('itemtype="https://schema.org/JobPosting"', page)
        self.assertIn("وظيفة كاشير SEO في نخيل ماركت", page.split('</title>')[0])

    def test_the_jobs_list_says_what_it_is(self):
        page = self.url_open('/jobs').text
        head = page.split('</head>')[0]
        self.assertIn("وظائف نخيل ماركت", head)
        self.assertIn('name="description"', head)

    def test_the_keywords_suggested_are_egypts(self):
        self.authenticate('admin', 'admin')
        answer = MagicMock(content=b'<toplevel/>')
        with patch('odoo.addons.website.controllers.main.requests.get', return_value=answer) as get:
            self.make_jsonrpc_request('/website/seo_suggest', {'keywords': "وظائف", 'lang': 'ar_001'})
        params = get.call_args.kwargs['params']
        self.assertEqual((params['hl'], params['gl']), ('ar', 'EG'))
