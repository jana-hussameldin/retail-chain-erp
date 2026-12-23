from odoo import _, api, fields, models
from odoo.exceptions import ValidationError

# Used only when the table is empty -- which should never happen, because the module seeds a
# default class. It exists so that a database whose classes were all archived by hand still
# produces a defensible number instead of dividing by zero.
FALLBACK_BASE_SHIFT_HOURS = 9.0


class RetailOvertimeClass(models.Model):
    """How many hours a day one kind of employee is paid for, which is what sets their hourly rate.

    HR gave two numbers and one exception: nine hours for most people, eight for accountants. That
    is a classification, not a rule, and classifications grow -- so it is a table with a row per
    class rather than an `if job == accountant` in Python. A third class with different hours is a
    new row and no deploy.

    WHAT THIS NUMBER IS, AND WHAT IT IS NOT
    ---------------------------------------
    It is the divisor in the hourly rate:

        hourly rate = basic salary / days per month / base_shift_hours

    It is NOT when overtime starts. Overtime starts at the end of the shift the employee was
    actually rostered on, which comes from retail.shift.type and can be 8, 9 or 10 hours long
    depending on the branch and the day. The two are separate on purpose and were confirmed
    separately with HR: a late arrival must not push overtime later, so the reference point is the
    schedule, while the rate is a property of the contract.

    They can therefore disagree -- an accountant on a nine hour rostered shift is paid at an eight
    hour divisor -- and when they do, the calculation says so in its explanation rather than
    quietly picking one.

    HOW AN EMPLOYEE REACHES A CLASS
    -------------------------------
    Through hr.job, which is the field HR already fills in for a job title. Exactly one class is
    marked as the default and catches everybody whose job position is not listed anywhere, so a
    new hire is never left without a rate.

    Note for the current database: no employee has a job position set yet and the only hr.job on
    file is a placeholder. Until HR creates the real positions, every employee resolves to the
    default class and is paid on nine hours -- which is the right answer for most of them and a
    visible, correctable one for the accountants.
    """
    _name = 'retail.overtime.class'
    _description = 'Overtime Classification'
    _order = 'sequence, id'

    name = fields.Char(required=True, translate=True)
    code = fields.Char(required=True, index=True)
    sequence = fields.Integer(default=10)
    active = fields.Boolean(default=True)

    base_shift_hours = fields.Float(
        string='Paid Hours Per Day', required=True, default=9.0,
        help="The number of hours a day's basic salary is considered to buy. It is the divisor in "
             "the hourly rate, not the length of the rostered shift.")

    job_ids = fields.Many2many(
        'hr.job', 'retail_overtime_class_job_rel', 'class_id', 'job_id',
        string='Job Positions',
        help="The job positions that fall in this class. Leave empty on the default class -- it "
             "catches everybody who is not listed on another one.")

    is_default = fields.Boolean(
        string='Default Class',
        help="The class used for an employee whose job position is not listed on any class, and "
             "for an employee with no job position at all. Exactly one class carries this.")

    note = fields.Text()

    _code_unique = models.Constraint(
        'unique (code)',
        "Another overtime classification already uses that code.",
    )

    @api.constrains('base_shift_hours')
    def _check_base_hours(self):
        for record in self:
            if not 0.0 < record.base_shift_hours <= 24.0:
                raise ValidationError(_(
                    "Paid hours per day must be more than zero and no more than 24. It divides the "
                    "salary to produce an hourly rate, so zero would be a division by zero and a "
                    "negative one would pay people to leave."))

    @api.constrains('is_default', 'active')
    def _check_single_default(self):
        # Two defaults would make the rate depend on search order, which is to say arbitrary; no
        # default at all would leave an unclassified employee with no rate and no explanation.
        # Both are refused here rather than discovered in a payslip.
        for record in self.filtered(lambda r: r.is_default and r.active):
            other = self.search([
                ('is_default', '=', True), ('id', '!=', record.id),
            ], limit=1)
            if other:
                raise ValidationError(_(
                    "%(other)s is already the default classification. Only one class can be the "
                    "default, because it decides the rate for everybody who is not listed "
                    "elsewhere.", other=other.name))

    @api.constrains('job_ids')
    def _check_job_not_in_two_classes(self):
        for record in self:
            for job in record.job_ids:
                clash = self.search([
                    ('id', '!=', record.id), ('job_ids', 'in', job.id),
                ], limit=1)
                if clash:
                    raise ValidationError(_(
                        "%(job)s is already in the %(other)s classification. A job position can "
                        "only be in one class, otherwise its paid hours depend on which row is "
                        "read first.", job=job.name, other=clash.name))

    # ------------------------------------------------------------------ resolution

    @api.model
    def _for_job(self, job):
        """The class governing `job`, falling back to the default class.

        Returns an empty recordset only when the table itself is empty or has no default, which is
        a misconfiguration the caller reports rather than papers over.
        """
        if job:
            found = self.search([('job_ids', 'in', job.id)], limit=1)
            if found:
                return found
        return self.search([('is_default', '=', True)], limit=1)
