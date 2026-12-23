# -*- coding: utf-8 -*-
from odoo import fields, models


class RetailApplicantTraining(models.Model):
    _name = 'retail.applicant.training'
    _description = 'Applicant Training Courses'
    _order = 'course_date desc'

    applicant_id = fields.Many2one(
        'hr.applicant', string='Applicant', required=True, ondelete='cascade',
    )
    course_name = fields.Char(string='Course Name', required=True)
    institute = fields.Char(string='Institute')
    course_date = fields.Date(string='Date')
