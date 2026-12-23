"""The one definition of "what counts as a branch" the roster wizard, the shift assignment
wizard, the dashboard and the analytics app all have to agree on: every real branch, plus
Administration, and nothing that sits underneath one -- confirmed with
after the roster wizard's own branch picker, having no domain of its own, offered every
department in the company and looked like it was showing job titles where branches were
expected."""
from odoo.tests import tagged

from odoo.addons.ar_hr.tests.common import RetailHrCase


@tagged('post_install', '-at_install')
class TestBranchesDomain(RetailHrCase):

    def setUp(self):
        super().setUp()
        self.root = self.env.ref('ar_hr.branches_department')
        self.head_office = self.env.ref('hr.dep_administration')
        self.branch = self.env['hr.department'].create(
            {'name': "Domain Test Branch", 'parent_id': self.root.id})
        self.section = self.env['hr.department'].create(
            {'name': "Domain Test Tills", 'parent_id': self.branch.id})

    def _offered(self):
        return self.env['hr.department'].search(
            self.env['hr.department']._retail_branches_domain())

    def test_a_real_branch_is_offered(self):
        self.assertIn(self.branch, self._offered())

    def test_administration_is_offered(self):
        self.assertIn(self.head_office, self._offered())

    def test_a_section_under_a_branch_is_not_offered(self):
        """The exact case that looked like "job titles instead of branches": a branch's own
        section, offered alongside real branches because nothing excluded it."""
        self.assertNotIn(self.section, self._offered())

    def test_an_unrelated_top_level_department_is_not_offered(self):
        stray = self.env['hr.department'].create({'name': "Domain Test Stray"})
        self.assertNotIn(stray, self._offered())
