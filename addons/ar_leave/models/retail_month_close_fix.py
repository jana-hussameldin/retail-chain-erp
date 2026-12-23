from odoo import _, api, fields, models
from odoo.exceptions import UserError

# The review's own choices, so the row reads -- and translates -- as the absence form does.
CLASSIFICATIONS = [('unexcused', 'Without permission'),
                   ('permission', 'With permission'),
                   ('annual', 'Annual leave'),
                   ('casual', 'Casual leave'),
                   ('mission', 'Official errand')]


class RetailMonthCloseFixLeave(models.TransientModel):
    """The absences holding the month on the settle screen: red, the close waits for every one
."""
    _inherit = 'retail.month.close.fix'

    absence_line_ids = fields.One2many('retail.month.close.fix.absence', 'wizard_id',
                                       string="Absences")
    absence_reason = fields.Char(string="Reason for refusing absences")
    absence_select_all = fields.Boolean(string="Select all absences", default=True)
    absence_count = fields.Integer(compute='_compute_absence_count')

    @api.depends('close_id')
    def _compute_absence_count(self):
        Review = self.env['retail.absence.review'].sudo()
        for wizard in self:
            wizard.absence_count = Review.search_count(
                wizard.close_id.sudo()._retail_undecided_absence_domain()) \
                if wizard.close_id else 0

    def _retail_fix_blocking(self):
        return super()._retail_fix_blocking() + self.absence_count

    @api.model
    def _retail_fix_kinds(self):
        return super()._retail_fix_kinds() + ['absence']

    @api.model
    def _retail_fix_rows(self, close):
        rows = super()._retail_fix_rows(close)
        reviews = self.env['retail.absence.review'].sudo().search(
            close._retail_undecided_absence_domain(), order='date, id')
        rows['absence'] = [{'review_id': review.id} for review in reviews]
        return rows

    @api.onchange('absence_select_all')
    def _onchange_absence_select_all(self):
        self._retail_fix_select_all('absence')


class RetailMonthCloseFixAbsence(models.TransientModel):
    """An absence still waiting: HR classifies and approves or refuses it, and an errand still
    waiting for the General Manager or the operations manager is theirs or HR's. The row offers the
    person looking only their own step, through the review's own buttons."""
    _name = 'retail.month.close.fix.absence'
    _inherit = 'retail.month.close.fix.line'
    _description = 'Absence Holding the Month Close'
    _fix_kind = 'absence'
    _fix_reminder_action = 'ar_leave.action_absence_review'

    review_id = fields.Many2one('retail.absence.review', required=True, ondelete='cascade')
    # What HR says the day was, chosen on the row and written to the review when it is approved.
    classification = fields.Selection(
        CLASSIFICATIONS, string="Absence type", compute='_compute_from_review', store=True,
        readonly=False)
    reason = fields.Char(compute='_compute_from_review', store=True, readonly=False)
    classify = fields.Boolean(compute='_compute_fix_line',
                              help="The type and the reason can still be chosen on this row.")
    remind = fields.Boolean(compute='_compute_fix_line')

    @api.depends('review_id')
    def _compute_selected(self):
        super()._compute_selected()

    @api.depends('review_id')
    def _compute_from_review(self):
        for line in self:
            review = line.review_id.sudo()
            line.classification = review.classification
            line.reason = review.reason

    @api.depends_context('uid')
    @api.depends('review_id')
    def _compute_fix_line(self):
        user = self.env.user
        is_hr = user.has_group('hr.group_hr_user')
        Review = self.env['retail.absence.review']
        states = dict(Review._fields['state']._description_selection(self.env))
        for line in self:
            review = line.review_id.sudo()
            own = bool(review.employee_id & user.employee_ids)
            decide, refuse, note = False, False, False
            if own:
                note = _("Your own absence: somebody else decides it.")
            elif review.state == 'errand':
                if line._fix_errand_approver():
                    decide, refuse = 'approve', True
            elif review.state == 'submitted' and is_hr:
                decide, refuse = 'approve', True
            if not decide and not note:
                note = _("Not yours to decide.")
            if review.state == 'errand':
                holder = _("With the %(approver)s", approver=review._retail_role_label(
                    review.errand_approver_role))
            else:
                holder = states.get(review.state)
            line.update({
                'employee_id': review.employee_id,
                'day': review.date,
                'holder': holder,
                'decide': decide,
                'may_refuse': refuse,
                'note': note,
                'classify': bool(decide) and review.state == 'submitted',
                'remind': not decide or review.state == 'errand',
            })

    def _fix_errand_approver(self):
        try:
            self.review_id._check_errand_approver()
        except UserError:
            return False
        return True

    def _fix_approve(self):
        self.ensure_one()
        review = self.review_id
        if self.classify:
            # Written as the person pressing, with their own access, as from the absence form.
            values = {}
            if self.classification != review.classification:
                values['classification'] = self.classification
            if (self.reason or '') != (review.reason or ''):
                values['reason'] = self.reason
            if values:
                review.write(values)
        if review.state == 'errand' and not review._is_hr():
            review.action_approve_errand()
        else:
            review.action_approve()

    def _fix_refuse(self, reason):
        self.ensure_one()
        review = self.review_id
        if review.state == 'errand' and not review._is_hr():
            review._retail_refuse_errand(reason)
            return
        review.write({'refusal_reason': reason})
        review.action_refuse()

    def _fix_recipients(self):
        self.ensure_one()
        review = self.review_id.sudo()
        Users = self.env['res.users']
        if review.state == 'errand':
            return Users._retail_general_managers() if review.errand_approver_role == 'ceo' \
                else Users._retail_operations_managers()
        return self.env['retail.task.board']._retail_hr_officers()

    def _fix_push_action(self):
        self.ensure_one()
        if self.review_id.sudo().state == 'errand':
            return 'ar_leave.action_absence_errand_approval'
        return self._fix_reminder_action

    def _fix_reminder(self, count, period):
        return _("%(who)s reminds you: %(count)s absence(s) in %(period)s wait for you. The "
                 "month cannot close until each is decided.",
                 who=self.env.user.name, count=count, period=period)
