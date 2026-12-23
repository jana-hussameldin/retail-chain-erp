"""The empty Job Positions screen can never load Odoo's sample recruitment data.

hr_recruitment offers a "Load sample data" button on an empty kanban. On this database one click
writes invented job positions and applicants into the live records, with nothing afterwards to
tell them apart from real ones.
"""
from odoo.exceptions import UserError
from odoo.tests import TransactionCase, tagged


@tagged('post_install', '-at_install')
class TestNoSampleData(TransactionCase):

    def test_the_recruitment_sample_data_cannot_be_loaded(self):
        with self.assertRaises(UserError):
            self.env['hr.job']._action_load_recruitment_scenario()
        self.assertFalse(self.env['hr.applicant.category'].search([('name', '=', 'Demo')]))
