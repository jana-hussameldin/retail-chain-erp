"""A branch needs people; HR records it, decides, and the job opens.

A branch tells HR what it needs -- which job, how many, why, by when -- and HR writes the request
and approves or refuses it: a branch has no login. Approving opens the job on
the website with that many places, and every application for the job is linked to the oldest open
request for it. When as many people as asked for have been hired, the request closes by itself.
"""
from odoo import _, api, fields, models
from odoo.exceptions import UserError

# Marked on the cursor, never the context: a client sets any context it likes on a write, so a
# context key would let anyone publish past the gate below.
SYNCING_OPENINGS_KEY = 'retail_syncing_openings'


class RetailStaffingRequest(models.Model):
    _name = 'retail.staffing.request'
    _description = "Staffing Request"
    _inherit = ['mail.thread', 'mail.activity.mixin', 'retail.guarded.state']
    _order = 'state_sequence, request_date desc, id desc'
    # An approved request is an open job on the website: only the steps below move it there.
    _retail_guarded_fields = ('state', 'decided_by', 'decided_on', 'requested_by')
    # What was asked for is what HR decided on; once decided it does not change.
    _retail_locked_after_draft = ('job_id', 'department_id', 'quantity')

    name = fields.Char(compute='_compute_name', store=True)
    department_id = fields.Many2one(
        'hr.department', string="Branch", required=True, tracking=True, index=True,
        domain=lambda self: self.env['hr.department']._retail_branches_domain())
    job_id = fields.Many2one('hr.job', string="Job", required=True, tracking=True)
    # The request's own copy: it starts from the job's description, and what is changed in it stays
    # here -- the job's description is what the website shows for every branch, so it is never
    # written back.
    description = fields.Html(
        string="Job description", compute='_compute_description', store=True, readonly=False,
        sanitize_attributes=False)
    quantity = fields.Integer(string="How many", default=1, required=True, tracking=True)
    reason = fields.Selection(
        [('resignation', "Someone left"), ('expansion', "More work / expansion"),
         ('season', "Busy season"), ('new_branch', "New branch or section"),
         ('other', "Other")],
        string="Why", required=True, default='resignation', tracking=True)
    note = fields.Text(string="Details")
    request_date = fields.Date(string="Requested on", default=fields.Date.context_today,
                               required=True, readonly=True)
    needed_by = fields.Date(string="Needed by", tracking=True)
    # Not copied: a duplicate is a new question from whoever asks it, so it starts as their draft
    # and opens nothing until HR approves it.
    requested_by = fields.Many2one('res.users', string="Requested by", readonly=True,
                                   default=lambda self: self.env.user, copy=False)
    state = fields.Selection(
        [('draft', "With HR"), ('approved', "Approved, hiring"),
         ('done', "Filled"), ('refused', "Refused")],
        default='draft', required=True, tracking=True, index=True, copy=False)
    state_sequence = fields.Integer(compute='_compute_state_sequence', store=True)
    decided_by = fields.Many2one('res.users', string="Decided by", readonly=True, tracking=True,
                                 copy=False)
    decided_on = fields.Datetime(string="Decided on", readonly=True, copy=False)
    refusal_reason = fields.Text(string="Why it was refused", tracking=True, copy=False)
    applicant_ids = fields.One2many('hr.applicant', 'staffing_request_id', string="Candidates")
    applicant_count = fields.Integer(compute='_compute_progress', string="Candidates")
    hired_count = fields.Integer(compute='_compute_progress', string="Hired")
    progress = fields.Char(compute='_compute_progress', string="Progress")
    # The public page, to pass the job round.
    job_url = fields.Char(related='job_id.full_url', string="Link for candidates")

    _positive_quantity = models.Constraint('CHECK (quantity > 0)', "Ask for at least one person.")

    @api.depends('job_id', 'department_id', 'quantity')
    def _compute_name(self):
        for request in self:
            request.name = "%s × %s - %s" % (request.quantity or 0, request.job_id.name or '',
                                             request.department_id.name or '')

    @api.depends('job_id')
    def _compute_description(self):
        for request in self:
            request.description = request.job_id.sudo().description

    @api.depends('state')
    def _compute_state_sequence(self):
        order = {'draft': 1, 'approved': 2, 'done': 4, 'refused': 5}
        for request in self:
            request.state_sequence = order.get(request.state, 9)

    def _compute_progress(self):
        Applicant = self.env['hr.applicant'].sudo().with_context(active_test=False)
        for request in self:
            linked = Applicant.search([('staffing_request_id', '=', request.id)])
            request.applicant_count = len(linked)
            request.hired_count = len(linked.filtered(lambda a: a.application_status == 'hired'))
            request.progress = _("%(hired)s of %(wanted)s hired",
                                 hired=request.hired_count, wanted=request.quantity)

    def write(self, vals):
        if not self.env.su and set(self._retail_locked_after_draft) & set(vals) \
                and any(request.state != 'draft' for request in self):
            raise UserError(_("The job, branch and number asked for change only while the "
                              "request is a draft."))
        result = super().write(vals)
        # The rules were checked on the branch it had; a draft pointed at another branch is checked
        # again as it now is.
        if not self.env.su and 'department_id' in vals:
            self.check_access('write')
        return result

    # ------------------------------------------------------------------ who may do what

    def _is_hr(self):
        return self.env.user.has_group('hr_recruitment.group_hr_recruitment_user')

    def _check_hr(self):
        if not self._is_hr():
            raise UserError(_("Only HR approves or refuses a staffing request."))

    # ------------------------------------------------------------------ the steps

    def action_approve(self):
        """Approved: the job opens on the website, at this branch, with the places asked for."""
        self._check_hr()
        for request in self:
            if request.state != 'draft':
                raise UserError(_("Only a request waiting for HR can be approved."))
        self.sudo().write({'state': 'approved', 'decided_by': self.env.uid,
                           'decided_on': fields.Datetime.now(), 'refusal_reason': False})
        # A new opening is a decision to hire for the job, so it overrides HR's earlier pause.
        self.job_id.sudo().retail_unpublished_by_hand = False
        self.job_id._retail_sync_openings()
        return True

    def action_refuse(self):
        self._check_hr()
        for request in self:
            if request.state not in ('draft', 'approved'):
                raise UserError(_("Only an open request can be refused."))
            if not (request.refusal_reason or '').strip():
                raise UserError(_("Write why the request is refused."))
        self.sudo().write({'state': 'refused', 'decided_by': self.env.uid,
                           'decided_on': fields.Datetime.now()})
        self.job_id._retail_sync_openings()
        return True

    def action_done(self):
        self._check_hr()
        self.filtered(lambda r: r.state == 'approved').sudo().write({'state': 'done'})
        self.job_id._retail_sync_openings()
        return True

    def action_reset(self):
        self._check_hr()
        self.filtered(lambda r: r.state == 'refused').sudo().write({'state': 'draft'})
        return True

    def action_view_applicants(self):
        self.ensure_one()
        return {'type': 'ir.actions.act_window', 'name': _("Candidates"),
                'res_model': 'hr.applicant', 'view_mode': 'list,form',
                'domain': [('staffing_request_id', '=', self.id)],
                'context': {'active_test': False, 'default_staffing_request_id': self.id,
                            'default_job_id': self.job_id.id,
                            'default_department_id': self.department_id.id}}

    def _retail_close_if_filled(self):
        """Closes itself once as many people as asked for have been hired."""
        # The counts have no dependencies to invalidate them: read when the job opened, they would
        # still say nobody was hired.
        self.invalidate_recordset(['applicant_count', 'hired_count', 'progress'])
        for request in self.filtered(lambda r: r.state == 'approved'):
            if request.hired_count >= request.quantity:
                request.sudo().state = 'done'
                request.sudo().message_post(body=_("Filled: %(progress)s.",
                                                   progress=request.progress))
        self.job_id._retail_sync_openings()


class HrJobOpenings(models.Model):
    """A job is on the website only while a branch has it open.

    An opening is an approved staffing request: a job at one branch with a number of places. The
    website lists those jobs and nothing else, names the branches they are open at, and refuses an
    application to a job or a branch that is not open -- including one reached by typing its link.
    """
    _inherit = 'hr.job'

    retail_opening_ids = fields.One2many(
        'retail.staffing.request', 'job_id', string="Open at",
        domain=[('state', '=', 'approved')])
    # Kept apart from is_published, which every sync rewrites from the openings: without it a job
    # HR took off the website came back at the next upgrade or the next request that changed.
    retail_unpublished_by_hand = fields.Boolean(
        string="Taken off the website by HR", copy=False, readonly=True)
    # HR's own publish, with no branch behind it. Kept apart from is_published for the same reason
    # as the flag above: every sync rewrites is_published from the openings, and without this a job
    # HR put up itself would come straight back down at the next sync, since it has no opening to
    # keep it.
    retail_published_by_hand = fields.Boolean(
        string="Put on the website by HR", copy=False, readonly=True)
    retail_website_state = fields.Selection(
        [('live', "On the website"), ('paused', "Taken off by HR"),
         ('waiting', "Waiting for management approval"), ('closed', "Not on the website")],
        string="Website", compute='_compute_retail_website_state')

    @api.depends('is_published', 'retail_unpublished_by_hand', 'retail_opening_ids')
    def _compute_retail_website_state(self):
        waiting = set(self.env['retail.staffing.request'].sudo().search(
            [('job_id', 'in', self.ids), ('gm_state', '=', 'pending')]).job_id.ids)
        for job in self:
            if job.is_published:
                job.retail_website_state = 'live'
            elif job.retail_unpublished_by_hand:
                job.retail_website_state = 'paused'
            else:
                job.retail_website_state = 'waiting' if job.id in waiting else 'closed'

    def _retail_sync_openings(self):
        """Published while open anywhere or put up by HR, unless HR took it off, with the places
        still to fill across its branches."""
        for job in self.sudo().with_context(active_test=False):
            openings = job.retail_opening_ids
            openings.invalidate_recordset(['hired_count'])
            published = bool(openings) or job.retail_published_by_hand
            values = {'is_published': published and not job.retail_unpublished_by_hand}
            # The target is the openings' to set only while there are openings, or when nothing
            # else is keeping the job up. A job HR published itself carries HR's own number, and
            # a sync writing the openings' zero over it would empty the target on the page.
            if openings or not job.retail_published_by_hand:
                values['no_of_recruitment'] = sum(
                    max(o.quantity - o.hired_count, 0) for o in openings)
            if any(job[name] != value for name, value in values.items()):
                cache = self.env.cr.cache
                before = cache.get(SYNCING_OPENINGS_KEY) or frozenset()
                cache[SYNCING_OPENINGS_KEY] = before | {job.id}
                try:
                    job.write(values)
                finally:
                    cache[SYNCING_OPENINGS_KEY] = before

    @api.model
    def _retail_published_key(self, vals):
        syncing = self.env.cr.cache.get(SYNCING_OPENINGS_KEY) or frozenset()
        if self.ids and set(self.ids) <= syncing:
            return None
        return next((key for key in ('is_published', 'website_published') if key in vals), None)

    def _retail_check_published(self, published):
        # Watch-only is the one refusal left. A job with no branch behind it used to be refused
        # here, because the website listed only jobs with an opening; HR's own publish is enough,
        # and the website offers such a job at every branch instead.
        if not self.env.su and self.env.user._retail_is_watch_only():
            raise UserError(_("You can see the jobs, but publishing them is up to HR."))

    @api.model_create_multi
    def create(self, vals_list):
        for vals in vals_list:
            key = self._retail_published_key(vals)
            if key and vals[key]:
                self.new({'name': vals.get('name')})._retail_check_published(True)
                # Created published is HR publishing it; without the flag the first sync after
                # would find no opening and take it straight back down.
                vals['retail_published_by_hand'] = True
        return super().create(vals_list)

    def write(self, vals):
        # Every way of publishing ends here: the form's toggle and the website's own
        # Published/Unpublished switch both write website_published, which sets is_published.
        key = self._retail_published_key(vals)
        if key:
            self._retail_check_published(vals[key])
            vals = dict(vals, retail_unpublished_by_hand=not vals[key],
                        retail_published_by_hand=bool(vals[key]))
        return super().write(vals)

    def _retail_check_publisher(self):
        if not self.env.user.has_group('hr_recruitment.group_hr_recruitment_user') \
                or self.env.user._retail_is_watch_only():
            raise UserError(_("Only HR publishes a job or takes it off the website."))

    def action_retail_publish(self):
        """On the website now, whether or not a branch has asked for it.

        It used to open a staffing request instead when no branch had an approved one, and HR
        pressing "Publish" got a form asking which branch, with nothing on the website. A branch's
        approved request still publishes its job by itself and narrows the branches a candidate
        may pick; HR's own publish offers the job at every branch."""
        self.ensure_one()
        self._retail_check_publisher()
        self.write({'is_published': True})
        return True

    def action_retail_unpublish(self):
        self._retail_check_publisher()
        self.write({'is_published': False})
        return True

    def open_website_url(self):
        # The stock button opens the page inside the Website app, whose bar carries "New" and
        # "Edit"; that address was what got copied and sent to candidates. This is the page a
        # candidate sees, in a tab of its own; the Website app still edits it.
        self.ensure_one()
        return {'type': 'ir.actions.act_url', 'url': self.full_url, 'target': 'new'}

    @api.model
    def _retail_sync_all_openings(self):
        self.with_context(active_test=False).search([])._retail_sync_openings()

    @api.model
    def _search_get_detail(self, website, order, options):
        # The /jobs listing: a job a branch has open, or one HR put up itself. It used to keep the
        # second kind off, which was the point when HR could not publish without a branch; left as
        # it was, a job HR published would have had its own page and its link, and never appeared in
        # the list a candidate browses.
        detail = super()._search_get_detail(website, order, options)
        detail['base_domain'].append(['|', ('retail_opening_ids', '!=', False),
                                      ('retail_published_by_hand', '=', True)])
        return detail


class HrApplicantStaffing(models.Model):
    _inherit = 'hr.applicant'

    staffing_request_id = fields.Many2one(
        'retail.staffing.request', string="Staffing Request", index=True,
        domain="[('state', '=', 'approved')]",
        help="The branch's request this candidate answers. Filled in by itself for an application "
             "to a job with an open request.")

    @api.model_create_multi
    def create(self, vals_list):
        applicants = super().create(vals_list)
        Request = self.env['retail.staffing.request'].sudo()
        for applicant in applicants.filtered(lambda a: not a.staffing_request_id and a.job_id):
            domain = [('state', '=', 'approved'), ('job_id', '=', applicant.job_id.id)]
            if applicant.department_id:
                domain.append(('department_id', '=', applicant.department_id.id))
            request = Request.search(domain, order='request_date, id', limit=1)
            if request:
                values = {'staffing_request_id': request.id}
                if not applicant.department_id:
                    values['department_id'] = request.department_id.id
                applicant.sudo().write(values)
        return applicants

    def write(self, vals):
        result = super().write(vals)
        if {'date_closed', 'stage_id', 'active', 'employee_id'} & set(vals):
            self.sudo().staffing_request_id._retail_close_if_filled()
        return result
