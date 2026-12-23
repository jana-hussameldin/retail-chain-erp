"""The review before probation ends.

Ten days before an employee's three months of probation end (clause 9), HR gets a review to fill
in with the branch: the same criteria the candidate was judged on at the trial, the attendance of
the probation beside them, and one decision -- keep them on, or end the service. Keeping on needs
nothing more: the contract becomes annual by itself when probation ends. Ending the service gives
HR a task to do it before the last day of probation, which is the only time it can be done without
notice.
"""
from datetime import timedelta

from markupsafe import Markup

from odoo import _, api, fields, models
from odoo.exceptions import UserError

from .retail_applicant_evaluation import SCORES

REVIEW_DAYS_BEFORE = 10


class RetailProbationReview(models.Model):
    _name = 'retail.probation.review'
    _description = "End of Probation Review"
    _inherit = ['mail.thread', 'mail.activity.mixin', 'retail.guarded.state']
    _order = 'probation_end, id'
    # Whose review it is, and HR's decision, are written by the cron and the buttons only: over RPC
    # a review could be repointed at any employee, or decided past the button's checks.
    _retail_guarded_fields = ('employee_id', 'department_id', 'job_name', 'hire_date',
                                  'probation_end', 'state', 'decided_by', 'decided_on')

    employee_id = fields.Many2one('hr.employee', required=True, index=True, ondelete='cascade',
                                  readonly=True)
    department_id = fields.Many2one('hr.department', string="Branch", index=True, readonly=True)
    job_name = fields.Char(string="Job", readonly=True)
    hire_date = fields.Date(readonly=True)
    probation_end = fields.Date(string="Probation ends", readonly=True, index=True)
    line_ids = fields.One2many('retail.probation.review.line', 'review_id',
                               string="Evaluation")
    total_score = fields.Integer(compute='_compute_total_score', store=True, string="Total")
    attendance_html = fields.Html(compute='_compute_attendance_html', sanitize=False,
                                  string="Attendance during probation")
    verdict = fields.Selection([('confirm', "Keep on"), ('end', "End the service")],
                               tracking=True)
    feedback = fields.Text(string="Notes")
    state = fields.Selection([('draft', "With HR"), ('done', "Decided")], default='draft', required=True,
                             tracking=True, index=True)
    decided_by = fields.Many2one('res.users', readonly=True, tracking=True)
    decided_on = fields.Datetime(readonly=True)

    _one_per_probation = models.Constraint(
        'unique (employee_id, probation_end)', "This probation already has a review.")

    def _compute_display_name(self):
        for review in self:
            review.display_name = review.employee_id.sudo().name or ''

    @api.depends('line_ids.score')
    def _compute_total_score(self):
        for review in self:
            review.total_score = sum(int(line.score) for line in review.line_ids if line.score)

    def _compute_attendance_html(self):
        for review in self:
            employee = review.employee_id.sudo()
            if not (review.hire_date and hasattr(employee, 'retail_month_summary')):
                review.attendance_html = False
                continue
            lines = employee.retail_month_summary(
                review.hire_date, min(review.probation_end or fields.Date.context_today(review),
                                      fields.Date.context_today(self)))
            review.attendance_html = Markup('<table class="table table-sm mb-0"><tr>%s</tr><tr>%s</tr></table>') % (
                Markup('').join(Markup('<th class="text-center">%s</th>') % line['label']
                                for line in lines),
                Markup('').join(Markup('<td class="text-center fw-bold">%s</td>') % line['value']
                                for line in lines))

    def write(self, vals):
        # The server keeps the form's own rule: nothing changes once it is decided.
        if not self.env.su and {'verdict', 'line_ids', 'feedback'} & set(vals) \
                and self.filtered(lambda r: r.state == 'done'):
            raise UserError(_("This review has already been decided."))
        return super().write(vals)

    # ------------------------------------------------------------------ making them

    @api.model
    def _retail_new_for(self, employee):
        employee = employee.sudo()
        template = self.env['retail.evaluation.template'].sudo()._for_job(employee.job_id)
        department = employee.department_id
        branch = department._retail_branch() or department
        return self.sudo().create({
            'employee_id': employee.id,
            'department_id': branch.id,
            'job_name': employee.job_id.name or employee.job_title or '',
            'hire_date': employee.hire_date,
            'probation_end': employee.retail_probation_end,
            'line_ids': [(0, 0, {'sequence': criterion.sequence, 'name': criterion.name})
                         for criterion in template.criteria_ids],
        })

    @api.model
    def _cron_retail_probation_reviews(self):
        """Every day: a review for each probation ending in the next ten days that has none."""
        today = fields.Date.context_today(self)
        Employee = self.env['hr.employee'].sudo()
        made = self.browse()
        for employee in Employee.search([
                ('retail_is_executive', '=', False),
                ('retail_probation_end', '>=', today),
                ('retail_probation_end', '<=', today + timedelta(days=REVIEW_DAYS_BEFORE))]):
            if not self.sudo().search_count([
                    ('employee_id', '=', employee.id),
                    ('probation_end', '=', employee.retail_probation_end)]):
                made |= self._retail_new_for(employee)
        return made

    # ------------------------------------------------------------------ the steps

    def action_decide(self):
        if not self.env.user.has_group('hr.group_hr_user'):
            raise UserError(_("HR approves the end of probation review."))
        for review in self.filtered(lambda r: r.state == 'draft'):
            if not review.verdict:
                raise UserError(_("Say whether to keep the employee on or end the service."))
            if review.line_ids.filtered(lambda line: not line.score):
                raise UserError(_("Score every criterion before approving."))
            review.sudo().write({'state': 'done', 'decided_by': self.env.uid,
                                 'decided_on': fields.Datetime.now()})
            review.sudo().activity_feedback(['mail.mail_activity_data_todo'])
            if review.verdict == 'end':
                review.sudo().activity_schedule(
                    'mail.mail_activity_data_todo', user_id=self.env.uid,
                    date_deadline=review.probation_end,
                    summary=_("End the service of %(name)s before probation ends",
                              name=review.employee_id.sudo().name))
        return True

    def action_reopen(self):
        if not self.env.user.has_group('hr.group_hr_user'):
            raise UserError(_("Only HR can reopen a review."))
        self.sudo().write({'state': 'draft', 'decided_by': False, 'decided_on': False})
        return True


class RetailProbationReviewLine(models.Model):
    _name = 'retail.probation.review.line'
    _description = "End of Probation Review Line"
    _inherit = ['retail.guarded.state']
    _order = 'sequence, id'
    # A line never moves to another review, and its score is fixed once the review is decided.
    _retail_guarded_fields = ('review_id',)

    review_id = fields.Many2one('retail.probation.review', required=True, ondelete='cascade')
    sequence = fields.Integer(default=10)
    name = fields.Char(string="Criterion", required=True)
    score = fields.Selection(SCORES)

    def write(self, vals):
        if not self.env.su and self.review_id.filtered(lambda r: r.state != 'draft'):
            raise UserError(_("This review has already been decided."))
        return super().write(vals)
