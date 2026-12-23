# -*- coding: utf-8 -*-
from odoo import fields, models


class RetailApplicantExperience(models.Model):
    _name = 'retail.applicant.experience'
    _description = 'Applicant Previous Work Experience'
    _order = 'date_from desc'

    applicant_id = fields.Many2one(
        'hr.applicant', string='Applicant', required=True, ondelete='cascade',
    )
    company_name = fields.Char(string='Company Name', required=True)
    job_title = fields.Char(string='Job Title')
    date_from = fields.Date(string='From')
    date_to = fields.Date(string='To')
    salary = fields.Char(string='Salary')
    leave_reason = fields.Char(string='Reason for Leaving')
