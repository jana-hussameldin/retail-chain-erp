"""The branch's evaluation of a candidate, and what it does to the application.

It is the company's paper form, "إشعار تعيين موظف جديد": HR sends a candidate to a branch for a
trial, where he is scored on five criteria from -2 to +2 and judged suitable or not,
with the feedback he is given. Submitting it moves the application on its own
:

    suitable, and the total is not negative -> Qualification
    not suitable -> refused, with the reason
    suitable but a negative total -> stays where it is, for HR to decide

WHAT THE FORM ASKS DEPENDS ON THE JOB
-------------------------------------
A template per kind of job: the general one is the whole paper form -- the trial's dates and the
three days' attendance -- and the butchers' one leaves both out. A new kind of job gets its own
template from the configuration screen, without code.

WHAT IT HOLDS
-------------
The candidate's name, the job and a phone number, copied onto the evaluation -- not the
application, which holds the national ID, the health declaration and the family details.
"""
from datetime import timedelta

from odoo import _, api, fields, models
from odoo.exceptions import UserError, ValidationError

SCORES = [('-2', 'Weak'), ('-1', 'Acceptable'), ('0', 'Good'), ('1', 'Very good'),
          ('2', 'Excellent')]
DEFAULT_CRITERIA = [
    'الالتزام بمواعيد الحضور والانصراف',
    'الانطباع المباشر والمظهر العام',
    'روح المبادرة والعمل الجماعي',
    'المعلومات الأساسية للوظيفة والخبرات السابقة',
    'النشاط والقدرة الذهنية والنفسية على تحمل ضغوط العمل',
]


class RetailEvaluationTemplate(models.Model):
    _name = 'retail.evaluation.template'
    _description = 'Candidate Evaluation Template'
    _order = 'sequence, id'

    name = fields.Char(required=True, translate=True)
    sequence = fields.Integer(default=10)
    active = fields.Boolean(default=True)
    is_default = fields.Boolean(
        string="Default template", help="Used for any job no other template names.")
    job_ids = fields.Many2many('hr.job', string="Jobs",
                               help="The jobs this template is used for.")
    show_period = fields.Boolean(string="Trial start and end dates", default=True)
    show_attendance = fields.Boolean(string="Attendance during the trial", default=True)
    criteria_ids = fields.One2many('retail.evaluation.template.criterion', 'template_id',
                                   string="Criteria")

    @api.model
    def _retail_link_butcher_jobs(self):
        template = self.env.ref('ar_recruitment.evaluation_template_butcher',
                                raise_if_not_found=False)
        if not template or template.job_ids:
            return
        jobs = self.env['hr.job'].sudo().with_context(active_test=False).search(
            [('name', 'ilike', 'جزار')])
        if jobs:
            template.job_ids = [(6, 0, jobs.ids)]

    @api.model
    def _for_job(self, job):
        template = self.search([('job_ids', 'in', job.ids)], limit=1) if job else self.browse()
        return template or self.search([('is_default', '=', True)], limit=1) or self.search(
            [], limit=1)


class RetailEvaluationTemplateCriterion(models.Model):
    _name = 'retail.evaluation.template.criterion'
    _description = 'Evaluation Criterion'
    _order = 'sequence, id'

    template_id = fields.Many2one('retail.evaluation.template', required=True,
                                 ondelete='cascade')
    sequence = fields.Integer(default=10)
    name = fields.Char(required=True, translate=True)


class RetailApplicantEvaluation(models.Model):
    _name = 'retail.applicant.evaluation'
    _description = 'Candidate Evaluation'
    _inherit = ['mail.thread', 'mail.activity.mixin', 'retail.guarded.state']
    _order = 'id desc'
    _rec_name = 'candidate_name'
    # The scores, dates, verdict and feedback are typed; which application the
    # evaluation moves, and how far it got, are written by the steps below only.
    _retail_guarded_fields = ('applicant_id', 'template_id', 'department_id', 'decision_id',
                                  'candidate_name', 'job_name', 'candidate_phone', 'state',
                                  'evaluated_by', 'evaluated_on', 'result')

    applicant_id = fields.Many2one('hr.applicant', required=True, ondelete='cascade',
                                   index=True, readonly=True)
    template_id = fields.Many2one('retail.evaluation.template', required=True,
                                  readonly=True)
    show_period = fields.Boolean(related='template_id.show_period')
    show_attendance = fields.Boolean(related='template_id.show_attendance')
    department_id = fields.Many2one('hr.department', string="Branch", required=True,
                                    index=True, tracking=True)
    # Copied, not related: what the trial needs, and nothing else of the application.
    candidate_name = fields.Char(string="Candidate", readonly=True)
    job_name = fields.Char(string="Job", readonly=True)
    candidate_phone = fields.Char(string="Phone", readonly=True)

    date_start = fields.Date(string="Trial starts")
    date_end = fields.Date(string="Trial ends")
    attendance_ids = fields.One2many('retail.applicant.evaluation.attendance',
                                     'evaluation_id', string="Attendance during the trial")
    line_ids = fields.One2many('retail.applicant.evaluation.line', 'evaluation_id',
                               string="Evaluation")
    total_score = fields.Integer(compute='_compute_total_score', store=True,
                                 string="Total")
    verdict = fields.Selection([('suitable', 'Suitable'), ('not_suitable', 'Not suitable')],
                               tracking=True)
    feedback = fields.Text(string="Feedback to the candidate", tracking=True)

    state = fields.Selection([('draft', 'Waiting for the evaluation'), ('done', 'Submitted')],
                             default='draft', required=True, tracking=True, index=True)
    evaluated_by = fields.Many2one('res.users', readonly=True, tracking=True)
    evaluated_on = fields.Datetime(readonly=True)
    result = fields.Char(readonly=True, tracking=True,
                         help="What submitting the evaluation did to the application.")
    # The second interview it is part of: the trial is scored and decided in that one place, and the
    # decision submits it. Empty for the evaluations sent on their own before.
    decision_id = fields.Many2one('retail.applicant.decision', readonly=True, index=True,
                                  ondelete='set null')

    @api.depends('line_ids.score')
    def _compute_total_score(self):
        for evaluation in self:
            evaluation.total_score = sum(int(line.score or 0) for line in evaluation.line_ids)

    @api.constrains('date_start', 'date_end')
    def _check_dates(self):
        for evaluation in self:
            if evaluation.date_start and evaluation.date_end \
                    and evaluation.date_end < evaluation.date_start:
                raise ValidationError(_("The trial ends before it starts."))

    # The trial's attendance rows are its first days: entering the start dates them.
    @api.onchange('date_start')
    def _onchange_trial_dates(self):
        self._retail_date_attendance()

    def write(self, vals):
        result = super().write(vals)
        if 'date_start' in vals:
            self._retail_date_attendance()
        return result

    def _retail_date_attendance(self):
        for evaluation in self:
            if not evaluation.date_start:
                continue
            for row in evaluation.attendance_ids:
                if row.day:
                    row.date = evaluation.date_start + timedelta(days=row.day - 1)

    @api.model
    def _retail_new_for(self, applicant, department, decision=None):
        template = self.env['retail.evaluation.template'].sudo()._for_job(applicant.job_id)
        if not template:
            if decision:
                return self.browse()
            raise UserError(_("There is no evaluation template yet. Add one in the "
                              "configuration."))
        values = {
            'applicant_id': applicant.id,
            'template_id': template.id,
            'department_id': department.id,
            'candidate_name': applicant.partner_name or applicant.display_name,
            'job_name': applicant.job_id.name or '',
            'candidate_phone': applicant.partner_phone or applicant.mobile_1 or '',
            'line_ids': [(0, 0, {'sequence': c.sequence, 'name': c.name})
                         for c in template.criteria_ids],
        }
        if template.show_attendance:
            values['attendance_ids'] = [(0, 0, {'day': n}) for n in (1, 2, 3)]
        if decision:
            values['decision_id'] = decision.id
        return self.sudo().create(values)

    def action_submit(self):
        for evaluation in self:
            if evaluation.state != 'draft':
                raise UserError(_("This evaluation has already been submitted."))
            # Submitted here, «not suitable» refused the applicant past the decision's required
            # reason and left the decision waiting.
            if evaluation.decision_id:
                raise UserError(_("This trial is part of a second interview: accept or reject "
                                  "the applicant there."))
            if not evaluation.verdict:
                raise UserError(_("Say whether the candidate is suitable."))
            if evaluation.line_ids.filtered(lambda line: not line.score):
                raise UserError(_("Score every criterion before submitting."))
            if evaluation.show_period and not (evaluation.date_start and evaluation.date_end):
                raise UserError(_("Enter the trial's start and end dates."))
            evaluation.check_access('write')
            evaluation = evaluation.sudo()
            evaluation.write({'state': 'done', 'evaluated_by': self.env.uid,
                              'evaluated_on': fields.Datetime.now()})
            evaluation._move_application()
        return True

    def _move_application(self):
        """Suitable with a total that is not negative: Qualification. Not suitable: refused."""
        self.ensure_one()
        applicant = self.applicant_id.sudo()
        if self.verdict == 'not_suitable':
            reason = self.env.ref('hr_recruitment.refuse_reason_1', raise_if_not_found=False)
            applicant.write({'refuse_reason_id': reason.id if reason else False,
                             'refuse_date': fields.Datetime.now(), 'active': False})
            result = _("Refused: not suitable in the branch evaluation.")
        elif self.total_score >= 0:
            stage = self.env.ref('hr_recruitment.stage_job1', raise_if_not_found=False)
            if stage and applicant.stage_id.sequence <= stage.sequence:
                applicant.stage_id = stage
            result = _("Moved to Qualification.")
        else:
            result = _("Suitable, but with a negative total (%(total)s): left for HR to decide.",
                       total=self.total_score)
        self.result = result
        applicant.message_post(body=_(
            "Branch evaluation by %(who)s: %(verdict)s, total %(total)s. %(result)s",
            who=self.env.user.name,
            verdict=dict(self._fields['verdict']._description_selection(self.env))[self.verdict],
            total=self.total_score, result=result))

    def action_reopen(self):
        if not self.env.user.has_group('hr.group_hr_user'):
            raise UserError(_("Only HR can reopen an evaluation."))
        self.check_access('write')
        self.sudo().write({'state': 'draft'})
        return True


class RetailApplicantEvaluationRow(models.AbstractModel):
    """A row under one evaluation, for good. Odoo checks the record rules before a write only,
    so a row could be pointed at another evaluation and rewrite that one
."""
    _name = 'retail.applicant.evaluation.row'
    _description = 'Candidate Evaluation Row'

    @api.model_create_multi
    def create(self, vals_list):
        if not self.env.su:
            self.env['retail.applicant.evaluation'].browse(
                {vals['evaluation_id'] for vals in vals_list if vals.get('evaluation_id')}
            ).check_access('write')
        return super().create(vals_list)

    def write(self, vals):
        if 'evaluation_id' in vals and not self.env.su \
                and any(row.evaluation_id.id != vals['evaluation_id'] for row in self):
            raise UserError(_("A row of an evaluation cannot be moved to another evaluation."))
        return super().write(vals)


class RetailApplicantEvaluationLine(models.Model):
    _name = 'retail.applicant.evaluation.line'
    _inherit = ['retail.applicant.evaluation.row']
    _description = 'Candidate Evaluation Line'
    _order = 'sequence, id'

    evaluation_id = fields.Many2one('retail.applicant.evaluation', required=True,
                                    ondelete='cascade')
    sequence = fields.Integer(default=10)
    name = fields.Char(string="Criterion", required=True)
    score = fields.Selection(SCORES)


class RetailApplicantEvaluationAttendance(models.Model):
    _name = 'retail.applicant.evaluation.attendance'
    _inherit = ['retail.applicant.evaluation.row']
    _description = 'Trial Attendance'
    _order = 'day'

    evaluation_id = fields.Many2one('retail.applicant.evaluation', required=True,
                                    ondelete='cascade')
    day = fields.Integer(string="Day", required=True)
    date = fields.Date()
    check_in = fields.Float(string="Check in")
    check_out = fields.Float(string="Check out")


class HrApplicant(models.Model):
    _inherit = 'hr.applicant'

    evaluation_ids = fields.One2many('retail.applicant.evaluation', 'applicant_id',
                                     string="Branch evaluations")
    evaluation_count = fields.Integer(compute='_compute_evaluation_count')

    def _compute_evaluation_count(self):
        for applicant in self:
            applicant.evaluation_count = len(applicant.evaluation_ids)

    def action_view_evaluations(self):
        self.ensure_one()
        return {
            'type': 'ir.actions.act_window', 'name': _("Branch Evaluations"),
            'res_model': 'retail.applicant.evaluation', 'view_mode': 'list,form',
            'domain': [('applicant_id', '=', self.id)],
        }
