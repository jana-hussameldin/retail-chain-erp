"""The Employees screen's side panel only holds fields a panel can show, whatever the install order."""
from lxml import etree

from odoo.tests import TransactionCase, tagged
from odoo.tools.safe_eval import safe_eval


@tagged('post_install', '-at_install')
class TestEmployeeSearchpanel(TransactionCase):

    def test_the_panel_holds_no_one2many_or_many2many(self):
        arch = self.env['hr.employee'].get_views([(False, 'search')])['views']['search']['arch']
        panel = etree.fromstring(arch).find('searchpanel')
        fields = self.env['hr.employee']._fields
        for node in panel.iter('field'):
            with self.subTest(field=node.get('name')):
                self.assertIn(fields[node.get('name')].type, ('many2one', 'selection'))

    def test_the_employees_screen_opens_on_every_ticked_branch(self):
        """Not on the first ticked company alone: HR's is head office, and a new employee saved
        into his branch dropped out of the list."""
        context = safe_eval(self.env.ref('hr.open_view_employee_list_my').context,
                            {'allowed_company_ids': [1, 2]})
        self.assertNotIn('searchpanel_default_company_id', context)

    def test_the_branch_job_filter_applies_after_every_default_priority_view(self):
        view = self.env.ref('ar_hr.view_employee_filter_searchpanel_retail')
        self.assertGreater(view.priority, 16)
