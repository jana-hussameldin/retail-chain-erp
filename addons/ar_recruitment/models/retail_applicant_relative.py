# -*- coding: utf-8 -*-
from odoo import fields, models


class RetailApplicantRelative(models.Model):
    _name = 'retail.applicant.relative'
    _description = 'Applicant Relative at the Company'
    _order = 'id'

    applicant_id = fields.Many2one(
        'hr.applicant', string='Applicant', required=True, ondelete='cascade',
    )
    name = fields.Char(string='Name', required=True)
    job_title = fields.Char(string='Job Title')
    branch_id = fields.Many2one('hr.department', string='Branch')
    relation = fields.Char(string='Relationship')
