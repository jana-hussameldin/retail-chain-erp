# -*- coding: utf-8 -*-
from odoo import fields, models


class RetailApplicantReference(models.Model):
    _name = 'retail.applicant.reference'
    _description = 'Applicant Reference Contact'
    _order = 'id'

    applicant_id = fields.Many2one(
        'hr.applicant', string='Applicant', required=True, ondelete='cascade',
    )
    name = fields.Char(string='Name', required=True)
    mobile = fields.Char(string='Mobile Number')
