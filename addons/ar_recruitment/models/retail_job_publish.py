"""What a candidate will read, seen and corrected before the job goes up.

Approve or refuse: the window opens on the job as the website will show it,
and HR either approves it -- it goes up as it reads -- edits the wording first, or refuses it,
with the reason written on the job. A job with no description yet opens on a draft to complete
instead of an empty page.

"Publish" put the job straight on the website, so HR first saw its wording as a candidate does --
after it was live. It now opens the job's two texts (the job itself, and why work with us) for a
last read and edit, and the branches it is offered at. One branch: the candidate is not asked
which one, and is shown its address. Several: they pick among those. None: every branch, as
before.
"""
from markupsafe import Markup, escape

from odoo import _, api, fields, models
from odoo.exceptions import UserError
from odoo.tools import is_html_empty

# The skeleton a job with nothing written yet opens on: the headings a candidate looks for.
DRAFT_DESCRIPTION = (
    "<p>مطلوب <b>%(job)s</b> للعمل في نخيل ماركت.</p>"
    "<h4>المهام</h4><ul><li>...</li></ul>"
    "<h4>الشروط</h4><ul><li>...</li></ul>"
    '<h4>مواعيد العمل</h4><p>...</p>'
)
# What is left of the draft where nothing was written in.
DRAFT_GAP = ">...<"


class HrJobWebsiteBranches(models.Model):
    _inherit = 'hr.job'

    retail_website_branch_ids = fields.Many2many(
        'hr.department', 'retail_job_website_branch_rel', 'job_id', 'department_id',
        string="Offered at", domain=lambda self: self.env['hr.department']._retail_branches_domain(),
        help="The branches HR offers this job at on the website, on top of the branches with an "
             "approved request. Empty: every branch.")

    # The website runs as the main company and the branches are companies of their own, so a job
    # left on one branch company is hidden from candidates (404) and from HR working in another
    # (403). A published job belongs to the whole chain; who it is for is said by the branches
    # it is offered at above.
    @api.model_create_multi
    def create(self, vals_list):
        jobs = super().create(vals_list)
        jobs._retail_publish_chain_wide()
        return jobs

    def write(self, vals):
        result = super().write(vals)
        if {'is_published', 'website_published', 'company_id'} & set(vals):
            self._retail_publish_chain_wide()
        return result

    def _retail_publish_chain_wide(self):
        tied = self.filtered(lambda job: job.is_published and job.company_id)
        if tied:
            tied.sudo().write({'company_id': False})

    def _retail_chosen_branches(self):
        """The branches with an approved request and those HR chose; empty means every one."""
        self.ensure_one()
        job = self.sudo()
        return (job.retail_opening_ids.department_id
                | job.retail_website_branch_ids).sorted('name')

    def _retail_offered_branches(self):
        """The branches a candidate may pick for this job."""
        Department = self.env['hr.department'].sudo()
        return self._retail_chosen_branches() or Department.search(
            Department._retail_branches_domain(), order='name')

    def action_retail_publish_preview(self):
        self.ensure_one()
        self._retail_check_publisher()
        return {
            'type': 'ir.actions.act_window',
            'name': _("Check the job before it goes up"),
            'res_model': 'retail.job.publish',
            'view_mode': 'form',
            'target': 'new',
            'context': {'default_job_id': self.id},
        }


class RetailJobPublish(models.TransientModel):
    _name = 'retail.job.publish'
    _description = "Job publish preview"

    job_id = fields.Many2one('hr.job', required=True, ondelete='cascade')
    job_name = fields.Char(related='job_id.name', string="Job")
    branch_ids = fields.Many2many(
        'hr.department', string="Offered at",
        domain=lambda self: self.env['hr.department']._retail_branches_domain(),
        help="One branch: the candidate is not asked, and sees its address. Several: they pick "
             "one of them. None: every branch.")
    requested_branch_ids = fields.Many2many(
        'hr.department', string="Asked for by", compute='_compute_requested_branch_ids',
        help="Branches with an approved request for this job: offered whatever is chosen above.")
    no_of_recruitment = fields.Integer(string="To hire")
    # Sanitised as hr.job's own two fields are, so the text is saved exactly as it will show.
    description = fields.Html(string="The job", sanitize_attributes=False, sanitize_form=False,
                              help="Duties, requirements, hours, who it reports to.")
    website_description = fields.Html(string="Why work with us", sanitize_attributes=False,
                                      sanitize_form=False)
    mode = fields.Selection([('review', "Review"), ('edit', "Edit"), ('refuse', "Refuse")],
                            default='review', required=True)
    refuse_reason = fields.Text(string="Why it does not go up")
    # Set here because this is where HR opens the job to applicants.
    auto_interview = fields.Boolean(related='job_id.retail_auto_interview', readonly=False)
    interview_from = fields.Float(related='job_id.retail_interview_from', readonly=False)
    interview_to = fields.Float(related='job_id.retail_interview_to', readonly=False)
    interview_minutes = fields.Integer(related='job_id.retail_interview_minutes', readonly=False)
    interview_day_ids = fields.Many2many(related='job_id.retail_interview_day_ids',
                                         readonly=False)
    interview_from_time = fields.Selection(related='job_id.retail_interview_from_time',
                                           readonly=False)
    interview_to_time = fields.Selection(related='job_id.retail_interview_to_time',
                                         readonly=False)
    branch_label = fields.Char(compute='_compute_branch_label')

    @api.model
    def default_get(self, fields_list):
        values = super().default_get(fields_list)
        job = self.env['hr.job'].browse(values.get('job_id') or self.env.context.get(
            'default_job_id'))
        if job:
            draft = is_html_empty(job.description)
            values.update({
                'branch_ids': [(6, 0, job.retail_website_branch_ids.ids)],
                'no_of_recruitment': job.no_of_recruitment,
                'description': Markup(DRAFT_DESCRIPTION) % {'job': escape(job.name)}
                if draft else job.description,
                'website_description': job.website_description,
                # Nothing to approve yet: straight to the wording.
                'mode': 'edit' if draft else 'review',
            })
        return values

    @api.depends('branch_ids', 'requested_branch_ids')
    def _compute_branch_label(self):
        for wizard in self:
            branches = (wizard.branch_ids | wizard.requested_branch_ids).sorted('name')
            wizard.branch_label = " · ".join(branches.mapped('name')) or _("Every branch")

    @api.depends('job_id')
    def _compute_requested_branch_ids(self):
        for wizard in self:
            wizard.requested_branch_ids = wizard.job_id.sudo().retail_opening_ids.department_id

    def action_publish(self):
        self.ensure_one()
        job = self.job_id
        job._retail_check_publisher()
        if is_html_empty(self.description):
            raise UserError(_("Write what the job is before it goes up: a candidate reads that "
                              "first."))
        if DRAFT_GAP in self.description:
            raise UserError(_("Some of the draft is still blank: fill in or remove every "
                              "\"...\" before the job goes up."))
        job.write({
            'retail_website_branch_ids': [(6, 0, self.branch_ids.ids)],
            'no_of_recruitment': self.no_of_recruitment,
            'description': self.description,
            'website_description': self.website_description,
        })
        job.action_retail_publish()
        return {'type': 'ir.actions.act_window_close'}

    def _reopen(self, mode):
        self.mode = mode
        return {
            'type': 'ir.actions.act_window', 'res_model': self._name, 'res_id': self.id,
            'view_mode': 'form', 'target': 'new', 'name': _("Check the job before it goes up"),
        }

    def action_edit(self):
        return self._reopen('edit')

    def action_review(self):
        return self._reopen('review')

    def action_ask_refuse(self):
        return self._reopen('refuse')

    def action_refuse(self):
        """Not on the website, and the job says why, for whoever opens it next."""
        self.ensure_one()
        self.job_id._retail_check_publisher()
        reason = (self.refuse_reason or '').strip()
        if not reason:
            raise UserError(_("Write why it does not go up, so the next person knows."))
        self.job_id.message_post(body=_("Not published: %s", reason))
        return {'type': 'ir.actions.act_window_close'}
