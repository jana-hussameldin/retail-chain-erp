"""A new job position can be added from the employee form, through the job's own form, while a typed word no longer becomes a position on its own."""
from lxml import etree

from odoo.tests import TransactionCase, tagged


@tagged('post_install', '-at_install')
class TestEmployeeFormJob(TransactionCase):

    def test_the_job_is_created_through_its_form_not_typed(self):
        arch = etree.fromstring(self.env['hr.employee'].get_views([(False, 'form')])['views']['form']['arch'])
        options = [node.get('options') or '' for node in arch.iter('field') if node.get('name') == 'job_id']
        self.assertTrue(options)
        self.assertTrue(all('no_quick_create' in o and 'no_create' not in o.replace('no_quick_create', '')
                            for o in options))
