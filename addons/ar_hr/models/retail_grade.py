from odoo import fields, models


class RetailGrade(models.Model):
    """Pay/seniority grade held by an employee.

    Deliberately a model rather than a Selection: HR maintains the list from the interface, so the
    company can end up with more or fewer than the ten grades seeded with the module. The grade is
    also unrelated to the reporting hierarchy and to hr.job -- two employees doing the same job may
    hold different grades.
    """
    _name = 'retail.grade'
    _description = "Employee Grade"
    _order = 'sequence, name'

    # Not translatable on purpose. A translatable Char is stored as JSONB, and the unique
    # constraint below then compares whole JSON documents: {"en_US": "G7"} and
    # {"en_US": "G7", "ar_001": "G7"} are different values, so duplicates would slip through the
    # moment a translation exists. Grade names are codes that read the same in every language.
    name = fields.Char(required=True)
    sequence = fields.Integer(default=10, help="Orders grades from the most senior to the most junior.")
    active = fields.Boolean(default=True, help="Archive a grade instead of deleting it once employees hold it.")
    evaluation_type = fields.Selection(
        selection=[
            ('kpi', "KPIs"),
            ('points_100', "100 Points"),
        ],
        string="Evaluation Type",
        required=True,
        default='points_100',
        help="Appraisal model that applies to employees holding this grade.",
    )
    medical_insurance_tier = fields.Char(
        string="Medical Insurance Tier",
        help="Free text for now; HR has not supplied the medical insurance details per grade yet.",
    )

    _name_uniq = models.Constraint(
        'unique (name)',
        "A grade with this name already exists.",
    )
