import logging

from odoo import _, api, fields, models
from odoo.exceptions import UserError

_logger = logging.getLogger(__name__)


class RetailExpenseApproval(models.Model):
    """A total, a period, and who raised it. Two people approve it: the accounts manager and the
    General Manager. Either of them may refuse it.

    WHAT IT OPENS ON, AND WHAT IT CAN REACH
    ---------------------------------------
    The screen opens on the figure and a short set of headline rows, because a decision about
    money starts with the amount. It is not a wall: "Full Detail" hands over to whatever produced
    the figure, and the Finance Manager who wants to see how a month was built can see it.

    The separation that remains is the entry point, not the content. Finance arrives through this
    module rather than through payroll, so approving spending is a screen of its own with two
    buttons on it, and the detail is somewhere it goes on purpose rather than the place it has to
    start. That also means a role that only ever approves can be given exactly that.

    WHAT THIS MODEL DELIBERATELY DOES NOT HOLD
    ------------------------------------------
    Nothing payroll-shaped. The headline rows are a label and an amount; the detail lives in the
    module that owns it and is reached through a hook. This model has no idea what a branch, a
    payslip or an employee is, and it stays that way -- see the dependency note below.

    WHY IT DEPENDS ON NOTHING OF OURS
    ---------------------------------
    Payroll depends on this module and raises requests into it. Reversing that would put payroll
    on this module's dependency line and hand anybody with access here a route into it. The
    direction of the arrow is the control.

    It also makes the next kind of expense cheap: rent, suppliers, a one-off purchase are a new
    value in expense_type and a caller, not another approval workflow to build and keep in step.
    """
    _name = 'retail.expense.approval'
    _description = 'Expense Approval'
    _order = 'period_from desc, id desc'
    _inherit = ['mail.thread', 'mail.activity.mixin']
    _rec_name = 'display_name'

    # A selection rather than a free text or a related model, so that a new kind of expense is a
    # deliberate addition somebody has to make rather than whatever a caller happens to pass.
    expense_type = fields.Selection(
        [('payroll', 'Payroll')],
        required=True, readonly=True, index=True, tracking=True,
        help="What kind of spending this is. New kinds are added here as the company starts "
             "putting them through approval.")

    description = fields.Char(
        required=True, readonly=True, tracking=True,
        help="What is being approved, in one line. This and the total are what Finance reads.")

    period_from = fields.Date(required=True, readonly=True, tracking=True)
    period_to = fields.Date(required=True, readonly=True, tracking=True)

    total_amount = fields.Monetary(
        required=True, readonly=True, tracking=True,
        help="The figure being approved. The headline rows below say roughly where it goes; "
             "Full Detail opens the whole thing.")
    currency_id = fields.Many2one(
        'res.currency', required=True, readonly=True,
        default=lambda self: self.env.company.currency_id)
    company_id = fields.Many2one(
        'res.company', required=True, readonly=True,
        default=lambda self: self.env.company)

    requested_by = fields.Many2one(
        'res.users', required=True, readonly=True, tracking=True,
        help="Who raised it. Finance may need to go back to somebody, and this is who.")
    requested_on = fields.Datetime(
        required=True, readonly=True, default=fields.Datetime.now)

    state = fields.Selection(
        [('to_approve', 'Awaiting Approval'),
         ('approved', 'Approved'),
         ('refused', 'Refused')],
        default='to_approve', required=True, readonly=True, index=True, tracking=True)

    # The two signatures. Either may come first; the request is approved when both are there.
    approved_finance_by = fields.Many2one(
        'res.users', string="Accounts Manager", readonly=True, copy=False, tracking=True)
    approved_finance_on = fields.Datetime(
        string="Accounts Manager Approved On", readonly=True, copy=False)
    approved_gm_by = fields.Many2one(
        'res.users', string="General Manager", readonly=True, copy=False, tracking=True)
    approved_gm_on = fields.Datetime(
        string="General Manager Approved On", readonly=True, copy=False)
    waiting_on = fields.Char(
        compute='_compute_waiting_on',
        help="Whose signature this request still needs.")

    @api.depends_context('lang')
    @api.depends('state', 'approved_finance_by', 'approved_gm_by')
    def _compute_waiting_on(self):
        for record in self:
            missing = []
            if record.state == 'to_approve':
                if not record.approved_finance_by:
                    missing.append(_("Accounts Manager"))
                if not record.approved_gm_by:
                    missing.append(_("General Manager"))
            record.waiting_on = "، ".join(missing) or False

    decided_by = fields.Many2one('res.users', readonly=True, copy=False, tracking=True)
    decided_on = fields.Datetime(readonly=True, copy=False)
    note = fields.Text(
        readonly=True, copy=False, tracking=True,
        help="Optional. Anything Finance wants on the record alongside the decision.")

    # The origin, as an unresolved reference rather than a many2one. It is here so a caller can
    # find its own request again and so the same month is not raised twice -- NOT for reading
    # through: a many2one would put the other model on this one's dependency line, which is the
    # coupling the module exists to avoid.
    source_model = fields.Char(readonly=True, index=True)
    source_id = fields.Integer(readonly=True, index=True)

    # One request waiting per source, not one ever: a month reopened and closed again after
    # Finance decided is a new figure, and goes as a new request beside the decided one rather
    # than rewriting what was signed. Partial, so a UniqueIndex (a table constraint cannot be).
    _source_open_unique = models.UniqueIndex(
        "(source_model, source_id, expense_type) WHERE state = 'to_approve'",
        "That period already has an approval request of this kind waiting for a decision.",
    )

    @api.depends('description', 'period_from', 'period_to')
    def _compute_display_name(self):
        for record in self:
            record.display_name = record.description or ''

    # ------------------------------------------------------------------ raising one

    @api.model
    def _retail_raise_request(self, expense_type, description, period_from, period_to, total_amount,
                      source_model=False, source_id=False, currency=None, requested_by=None):
        """The way in, for any module that needs a figure approved.

        Private, so a client cannot call it: it creates under sudo, and from a client it would
        put a request of any amount, in anybody's name, in front of both approvers.

        Idempotent on the source while undecided: a caller that runs twice for the same origin gets
        the request still waiting rather than a second one, because two open requests for one
        month are two answers to one question. Once that one is decided, a new request is raised:
        the decided one keeps the figure that was signed.
        """
        if source_model and source_id:
            existing = self.sudo().search([
                ('source_model', '=', source_model),
                ('source_id', '=', source_id),
                ('expense_type', '=', expense_type),
                ('state', '=', 'to_approve'),
            ], limit=1)
            if existing:
                return existing

        request = self.sudo().create({
            'expense_type': expense_type,
            'description': description,
            'period_from': period_from,
            'period_to': period_to,
            'total_amount': total_amount,
            'currency_id': (currency or self.env.company.currency_id).id,
            'requested_by': (requested_by or self.env.user).id,
            'source_model': source_model or False,
            'source_id': source_id or 0,
        })
        _logger.info(
            "retail expense: raised %s request %s for %.2f (%s to %s)",
            expense_type, request.id, total_amount, period_from, period_to)
        return request

    # ------------------------------------------------------------------ the headline rows

    line_ids = fields.One2many(
        'retail.expense.approval.line', 'approval_id', readonly=True,
        string="Where It Goes",
        help="A few rows saying roughly how the total splits. Enough to read the request without "
             "leaving it; not a substitute for the detail behind Full Detail.")

    detail_available = fields.Boolean(
        compute='_compute_detail_available',
        help="Whether the module that raised this request offers a detailed view of it. Computed "
             "rather than stored: it depends on which modules are installed, and a stored answer "
             "would go stale the day one of them is.")

    @api.depends('source_model', 'source_id')
    def _compute_detail_available(self):
        for record in self:
            record.detail_available = bool(record._detail_source())

    def _detail_source(self):
        """The record that produced the figure, if it is still there and still offers detail.

        Resolved by name rather than held in a many2one on purpose. A many2one would put the other
        model on this module's dependency line, and the direction of that line is the whole
        control: payroll depends on this, never the reverse.
        """
        self.ensure_one()
        if not self.source_model or not self.source_id:
            return False
        if self.source_model not in self.env:
            return False
        model = self.env[self.source_model]
        if not hasattr(model, '_retail_expense_detail_action'):
            return False
        record = model.sudo().browse(self.source_id).exists()
        return record or False

    def _retail_set_headline_rows(self, rows):
        """Replace the headline rows with what the caller says they are now.

        Replaced rather than added to: every figure behind them can be corrected, and rows that
        only ever accumulated would keep yesterday answer beside today with nothing to separate
        them. Same reasoning as the branch breakdown itself.
        """
        self.ensure_one()
        if self.state != 'to_approve':
            raise UserError(_(
                "This request has already been decided, so its figures are fixed. A signature "
                "belongs to the number it was given."))
        self.sudo().line_ids.unlink()
        self.env['retail.expense.approval.line'].sudo().create([{
            'approval_id': self.id,
            'name': row['name'],
            'amount': row['amount'],
            'note': row.get('note') or False,
        } for row in rows])
        return True

    def _retail_refresh_figures(self):
        """Ask the source for its figures again, for a request nobody has decided yet.

        A request is raised the moment HR closes the month, which is usually BEFORE the payslips
        for it have been computed -- so it would be born reading zero and stay there; the source
        calls this as its figures settle. Once a decision has been taken the figures are what was
        decided. A signature given before the decision belongs to the number it was given, so a
        total that moves takes it off, and that approver signs the new one.
        """
        for record in self:
            if record.state != 'to_approve':
                raise UserError(_(
                    "This request has already been decided, so its figures are fixed. A signature "
                    "belongs to the number it was given."))
            source = record._detail_source()
            if not source or not hasattr(source, '_retail_expense_refresh'):
                continue
            figures = source._retail_expense_refresh()
            values = {'total_amount': figures['total']}
            moved = record.currency_id.compare_amounts(figures['total'], record.total_amount)
            signed = record.approved_finance_by | record.approved_gm_by
            if moved and signed:
                values.update({'approved_finance_by': False, 'approved_finance_on': False,
                               'approved_gm_by': False, 'approved_gm_on': False})
            record.sudo().write(values)
            record.sudo()._retail_set_headline_rows(figures.get('rows') or [])
            if moved and signed:
                record.sudo().message_post(body=_(
                    "The total moved to %(total).2f, so the signatures given on the earlier "
                    "figure (%(who)s) were taken off. It needs both again.",
                    total=figures['total'], who=", ".join(signed.mapped('name'))))
        return True

    def action_view_detail(self):
        """Hand over to the module that owns the detail, rather than reproducing it here.

        A second report of the same numbers is a second thing to keep in step with the first, and
        the two disagree the first time either one is changed alone.
        """
        self.ensure_one()
        source = self._detail_source()
        if not source:
            raise UserError(_(
                "There is no detailed view for this request.\n\n"
                "Either it was raised without one, or the module that produced it is no longer "
                "installed. The figure and the period on this screen are still what was asked "
                "for."))
        return source._retail_expense_detail_action()

    # ------------------------------------------------------------------ the decision

    APPROVER_GROUP = 'ar_expense_approval.group_expense_approver'
    GM_GROUP = 'ar_expense_approval.group_expense_approver_gm'

    # Readonly on a field is the form's, not the server's: an approver holds write on the model,
    # and without this could set both signatures and the state himself, or rewrite an approved
    # total. Only the buttons and the raising module write these, under sudo, after their checks.
    _GUARDED_FIELDS = (
        'expense_type', 'description', 'period_from', 'period_to', 'total_amount',
        'currency_id', 'company_id', 'requested_by', 'requested_on', 'state',
        'approved_finance_by', 'approved_finance_on', 'approved_gm_by', 'approved_gm_on',
        'decided_by', 'decided_on', 'source_model', 'source_id', 'line_ids',
    )

    def write(self, vals):
        if not self.env.su:
            touched = set(vals) & set(self._GUARDED_FIELDS)
            # The note sits beside the decision, so it is fixed with it.
            if 'note' in vals and any(r.state != 'to_approve' for r in self):
                touched.add('note')
            touched = sorted(touched)
            if touched:
                raise UserError(_(
                    "%(fields)s change only through the request's own buttons.",
                    fields=", ".join(self._fields[name].string or name for name in touched)))
        return super().write(vals)

    def _signing_steps(self):
        """The signatures the current user can give: (by_field, on_field) per role they hold."""
        steps = []
        if self.env.user.has_group(self.APPROVER_GROUP):
            steps.append(('approved_finance_by', 'approved_finance_on'))
        if self.env.user.has_group(self.GM_GROUP) and not self._user_only_watches():
            steps.append(('approved_gm_by', 'approved_gm_on'))
        return steps

    WATCH_ONLY_GROUP = 'retail_dashboard.group_watch_only'

    def _user_only_watches(self):
        """The watch-only owner holds the CEO group, which implies the GM signature, to read
        what the General Manager reads; he signs nothing. Looked up by xmlid because this module
        depends on none of ours; without the dashboard nobody only watches."""
        watch = self.env.ref(self.WATCH_ONLY_GROUP, raise_if_not_found=False)
        return bool(watch) and watch in self.env.user.sudo().all_group_ids

    def _check_approver(self):
        if self._signing_steps():
            return
        # An unfilled role and an unauthorised user are different problems with different fixes.
        if not (self._approver_role_is_filled(self.APPROVER_GROUP)
                or self._approver_role_is_filled(self.GM_GROUP)):
            raise UserError(_(
                "Nobody has been given an Expense Approver role yet, so nothing here can be "
                "decided by anybody.\n\n"
                "The request stays where it is. Once somebody holds the role they can decide it; "
                "nothing is lost in the meantime."))
        raise UserError(_(
            "Approving spending is the accounts manager's and the General Manager's decision, "
            "and you hold neither role."))

    @api.model
    def _approver_role_is_filled(self, xmlid=None):
        group = self.env.ref(xmlid or self.APPROVER_GROUP, raise_if_not_found=False)
        if not group:
            return False
        # admin and __system__ belong to almost everything by construction, so counting them would
        # report the role as staffed when nobody has been appointed. Same exclusion as elsewhere.
        placeholders = [
            self.env.ref('base.user_admin', raise_if_not_found=False),
            self.env.ref('base.user_root', raise_if_not_found=False),
        ]
        excluded = [u.id for u in placeholders if u]
        return bool(self.env['res.users'].sudo().search_count([
            # all_group_ids: the roles are given through umbrella groups (the finance manager's,
            # the CEO's), and group_ids holds only the ones assigned directly.
            ('all_group_ids', 'in', group.ids), ('id', 'not in', excluded),
        ]))

    def _check_pending(self):
        wrong = self.filtered(lambda r: r.state != 'to_approve')
        if wrong:
            raise UserError(_("%(count)s of these have already been decided.", count=len(wrong)))

    def action_approve(self):
        """Sign for the roles the user holds. Approved once both signatures are there. Nothing
        is paid here; the money moves outside this system."""
        self._check_approver()
        self._check_pending()
        steps = self._signing_steps()
        now = fields.Datetime.now()
        for record in self:
            unsigned = [(by, on) for by, on in steps if not record[by]]
            if not unsigned:
                raise UserError(_("You have already approved %(what)s.", what=record.description))
            # Two signatures are two people. Somebody holding both roles -- the owner as General
            # Manager and accounts manager, say -- otherwise gave both in one click, and the
            # second signature checked nothing.
            if self.env.user in (record.approved_finance_by | record.approved_gm_by):
                raise UserError(_(
                    "You have already signed %(what)s. The second signature is somebody else's.",
                    what=record.description))
            by, on = unsigned[0]
            record.sudo().write({by: self.env.uid, on: now})
            if record.approved_finance_by and record.approved_gm_by:
                record.sudo().write(
                    {'state': 'approved', 'decided_by': self.env.uid, 'decided_on': now})
                record.message_post(body=_(
                    "Approved by the accounts manager and the General Manager: %(total).2f. The "
                    "payment itself is made outside this system.", total=record.total_amount))
                record._notify_requester(approved=True)
            else:
                record.message_post(body=_(
                    "Approved by %(who)s. Still waiting for: %(waiting)s.",
                    who=self.env.user.name, waiting=record.waiting_on))
        return True

    def action_refuse(self):
        """Finance will not release it. The requester is told, and told only that."""
        self._check_approver()
        self._check_pending()
        for record in self:
            record.sudo().write({
                'state': 'refused',
                'decided_by': self.env.uid,
                'decided_on': fields.Datetime.now(),
            })
            record.message_post(body=_(
                "Refused by %(who)s.", who=self.env.user.name))
            record._notify_requester(approved=False)
        return True

    def _notify_requester(self, approved):
        """Tell whoever raised it, and tell them nothing else.

        No amount and no reason. Finance may have written a note and may not have -- it is
        optional on purpose -- and forwarding whatever happens to be there would make an optional
        field into the channel through which the two departments talk. They talk directly; this
        says the answer arrived.
        """
        self.ensure_one()
        if not self.requested_by:
            return
        self.activity_schedule(
            'mail.mail_activity_data_todo',
            user_id=self.requested_by.id,
            summary=_("Expense request approved") if approved
            else _("Expense request refused"),
            note=_("%(what)s was approved by the accounts manager and the General Manager.",
                   what=self.description) if approved
            else _("%(what)s was refused by %(who)s. Speak to them about what needs to change.",
                   what=self.description, who=self.decided_by.name or ''),
        )


class RetailExpenseApprovalLine(models.Model):
    """One headline row: a label and an amount.

    Deliberately that and no more. A row here has no idea whether it is a branch, a supplier or a
    cost centre, which is what lets the next kind of expense reuse the screen instead of adding
    another one. Anything richer belongs in the module that knows what the rows mean.
    """
    _name = 'retail.expense.approval.line'
    _description = 'Expense Approval Headline Row'
    _order = 'amount desc, id'

    approval_id = fields.Many2one(
        'retail.expense.approval', required=True, ondelete='cascade', index=True)
    name = fields.Char(required=True, string="Where")
    amount = fields.Monetary(required=True)
    note = fields.Char(help="Anything the caller wants read alongside the row.")
    currency_id = fields.Many2one(
        'res.currency', related='approval_id.currency_id', readonly=True)
