from markupsafe import Markup

from odoo import _, api, fields, models
from odoo.exceptions import UserError, ValidationError
from odoo.tools.misc import formatLang

# Rate codes. The figures themselves live in data/retail_travel_data.xml, never here.
RATE_BRANCH_TRANSFER = 'BRANCH_TRANSFER'
RATE_BRANCH_MEAL = 'BRANCH_MEAL'
RATE_GOV_MEAL_DAILY = 'GOV_MEAL_DAILY'
RATE_GOV_OVERNIGHT = 'GOV_OVERNIGHT'
RATE_GOV_TRANSPORT = 'GOV_TRANSPORT'
RATE_GOV_TARIFF_FACTOR = 'GOV_TARIFF_FACTOR'


class RetailTravelAllowanceRequest(models.Model):
    """A trip, what it is owed, who approved it and what evidence came with it.

    NOT PART OF THE SALARY STRUCTURE, DELIBERATELY
    ----------------------------------------------
    Confirmed with the user: the monthly salary is basic plus a transport allowance and nothing
    else. This is a different kind of money -- it is attached to an event, claimed against tickets,
    approved before the journey and paid before the return. Most employees will have none in a
    given month. Modelling it as a salary component would put a permanent field on everybody to
    describe something occasional, and would make "was this trip approved?" unanswerable.

    EVERY FIGURE IS A FLOOR
    -----------------------
    The single rule the user gave for all of it: "كل الحالات فيها استثناءات وقابلة للزيادة". So no
    amount here is fixed and none is a ceiling. Each one is checked against the approved policy
    rate and:

        below it -> refused, and the message names the approved figure
        equal -> the ordinary case
        above it -> allowed, and `increase_reason` becomes mandatory

    Requiring the reason only on the way up is what keeps the exception visible. A generous
    approval is legitimate; a generous approval nobody can explain later is the thing that makes
    an auditor distrust the whole table.

    THE TWO KINDS OF TRIP
    ---------------------
    They share a state machine and almost nothing else, so the fields are separated rather than
    overloaded:

      branch moving between branches -- a transfer allowance and a meal allowance
      governorate travelling between governorates -- a tariff-derived allowance per day, an
                   estimated transport figure, a daily meal, a conditional overnight, and whatever
                   extra fares the trip actually incurred
    """
    _name = 'retail.travel.allowance.request'
    _description = 'Travel Allowance Request'
    _order = 'date_from desc, id desc'
    _inherit = ['mail.thread', 'mail.activity.mixin', 'retail.guarded.state', 'retail.dated.branch.mixin']
    # Each one is set by its own button after the button has checked who is pressing. Without this
    # whoever may write a request could write state='approved' on its own request over RPC and
    # payroll would carry it on the next payslip.
    _retail_guarded_fields = ('state', 'submitted_by', 'submitted_on', 'approved_by',
                                  'approved_on', 'paid_by', 'paid_on')
    # What the approver approved. Once decided, these move only by sending the request back to
    # draft and through approval again, or a 150 approved could be paid as 5,000.
    _retail_decided_figures = (
        'employee_id', 'travel_type', 'date_from', 'date_to', 'from_department_id',
        'to_department_id', 'repeat_count', 'transfer_allowance', 'branch_meal_allowance',
        'governorate_id', 'governorate_tariff', 'governorate_factor', 'travel_allowance',
        'transport_allowance', 'meal_allowance', 'has_overnight', 'overnight_allowance',
        'extra_transport', 'increase_reason')
    _retail_branch_date = 'date_from'
    # Worked out from the figures above and never typed: total_amount is what payroll pays, and a
    # stored compute takes a direct write and keeps it until a figure moves.
    _retail_computed_figures = ('total_amount', 'days', 'above_policy')
    # What the governorate's fare depends on. Changed on a submitted request, the fare the form
    # showed was never saved (readonly, no force_save) and the old governorate's stayed.
    _retail_tariff_inputs = ('travel_type', 'governorate_id', 'date_from')

    name = fields.Char(compute='_compute_name', store=True)
    # restrict, not cascade: a paid request is the record of money that left the company, and
    # deleting the person used to delete it with them in silence. Leavers are archived.
    employee_id = fields.Many2one(
        'hr.employee', required=True, ondelete='restrict', index=True, tracking=True)
    department_id = fields.Many2one(
        'hr.department', compute='_compute_retail_dated_branch', store=True, index=True,
        readonly=True, string='Department',
        help="The branch the employee belonged to on this record's own date, not the one they"
             " are in today: a transfer leaves the past where it happened.")
    company_id = fields.Many2one(
        related='employee_id.company_id', store=True, readonly=True)
    currency_id = fields.Many2one(
        'res.currency', related='company_id.currency_id', readonly=True)

    travel_type = fields.Selection(
        [('branch', 'Between branches'), ('governorate', 'Between governorates')],
        required=True, default='branch', tracking=True)

    date_from = fields.Date(required=True, tracking=True)
    date_to = fields.Date(required=True, tracking=True)
    days = fields.Integer(compute='_compute_days', store=True)
    purpose = fields.Text(
        required=True, tracking=True,
        help="Why the journey is being made. Read by whoever approves it, and by anybody "
             "reviewing the payment afterwards.")

    # ------------------------------------------------------------------ between branches Branches
    # only, never the sections inside them. Filtering on parent_id would not do it: every branch
    # sits under a single parent department called الفروع, so that matches the parent and nothing
    # else. Without this domain the dropdown offered التشغيل, الكاشير, المالية and the rest beside
    # the branch itself, and a transfer filed against a section reads as a branch it is not.
    # work_location_id is the marker, and it belongs to ar_hr, which this module depends on. It is
    # set for exactly the departments that are a place of work in their own right -- the nine
    # branches and head office -- by _retail_sync_work_location on create and write, so a branch
    # opened tomorrow appears here without anybody remembering to mark it. Not branch_company_id,
    # which marks the same ten today but belongs to ar_branch_management. Odoo orders modules by
    # dependency depth, which loads ar_travel first, so that field was not in the registry yet when
    # this view was validated and the whole upgrade died on "Unknown field
    # hr.department.branch_company_id". Not branch_code either: that one is a label somebody
    # chooses, left deliberately empty until they do, so filtering on it would hide a real branch
    # whose letter is still pending.
    _BRANCH_ONLY = "[('work_location_id', '!=', False)]"

    # Two different things happen to these two fields, and they are separate on purpose. WHERE THE
    # JOURNEY STARTS is filtered for free. hr.department carries Odoo's standard multi-company rule,
    # every branch is its own company, so picking a branch in the company switcher already narrows
    # this list to that branch. Nothing in this module does that, and nothing here should: writing
    # the same filter a second time would be a rule that has to be kept in step with one we do not
    # own. What is added is only the default -- see _default_from_department. WHERE IT ENDS has the
    # opposite problem: the same rule leaves the destination list holding the branch you are already
    # in, and a transfer is by definition to somewhere else. The context flag is read by
    # hr_department.web_name_search, which answers that one dropdown across companies, as names and
    # nothing else.
    from_department_id = fields.Many2one(
        'hr.department', string='From Branch', domain=_BRANCH_ONLY,
        default=lambda self: self._default_from_department(),
        help="The branch the employee normally works at.")
    to_department_id = fields.Many2one(
        'hr.department', string='To Branch', domain=_BRANCH_ONLY,
        context={'retail_travel_destination': True},
        help="The branch they are going to. This is a temporary assignment for pay purposes and "
             "changes nothing about where the employee belongs.")
    repeat_count = fields.Integer(
        string='Times Repeated', default=0,
        help="How many times this same move has already happened. The policy allows the transfer "
             "allowance to be raised when it repeats; this is here so the approver can see it.")

    transfer_allowance = fields.Monetary(tracking=True)
    branch_meal_allowance = fields.Monetary(tracking=True)

    @api.model
    def _default_from_department(self):
        """The branch of whatever company is selected in the switcher, or nothing.

        Filling this in is not a shortcut: it is the branch the reader is standing in, and having
        to pick it from a one-item list is the kind of small friction that gets skipped and then
        filed wrong. The list is already narrowed to that one branch by the multi-company rule,
        so the default only says out loud what the dropdown was going to offer anyway.

        Nothing is defaulted on the parent company, which is where somebody looking at the whole
        group stands: there is no one branch to mean, and guessing one would be a figure somebody
        has to notice and correct rather than one they chose.
        """
        company = self.env.company
        if not company.parent_id:
            return False
        return self.env['hr.department'].search(
            [('company_id', '=', company.id), ('work_location_id', '!=', False)], limit=1)

    # ------------------------------------------------------------------ between governorates
    governorate_id = fields.Many2one('retail.governorate.tariff', string='Governorate')
    governorate_tariff = fields.Float(readonly=True, digits=(16, 2))
    governorate_factor = fields.Float(readonly=True, digits=(16, 2))
    travel_allowance = fields.Monetary(
        tracking=True,
        help="The nearest governorate's approved tariff multiplied by the policy factor, for each "
             "day of the trip. Computed when the tariff table has the governorate; may be raised.")
    transport_allowance = fields.Monetary(
        tracking=True,
        help="An estimate, set by the approver at the time. The policy guides 300 to 500, and "
             "more is allowed with a reason.")
    meal_allowance = fields.Monetary(
        tracking=True, help="The daily meal allowance multiplied by the number of days.")
    has_overnight = fields.Boolean(tracking=True)
    overnight_allowance = fields.Monetary(tracking=True)
    extra_transport = fields.Monetary(
        tracking=True,
        help="Additional fares the trip actually incurred, estimated at the time of the request. "
             "No policy minimum -- this one is entirely case by case.")

    total_amount = fields.Monetary(compute='_compute_total', store=True, tracking=True)

    # ------------------------------------------------------------------ the exception trail
    increase_reason = fields.Text(
        tracking=True,
        help="Required whenever any figure is granted above the approved policy rate. This is the "
             "record of the exception, and it is what makes a generous approval auditable.")
    above_policy = fields.Boolean(compute='_compute_above_policy', store=True)
    # Two renderings, one calculation. The table is what a person reads on the form; the plain
    # text is what goes inside the refusal a person gets when they grant above the policy
    # without writing why, and a dialog cannot show markup. Both are built in one pass from
    # _policy_floors so neither can drift from the other.
    policy_table = fields.Html(
        compute='_compute_policy_summary', sanitize=False,
        help="Each approved figure beside what this request grants, and the difference.")
    policy_summary = fields.Text(
        compute='_compute_policy_summary',
        help="What the approved policy guarantees for this trip, next to what is being granted.")
    tariff_missing = fields.Boolean(compute='_compute_policy_summary')

    # ------------------------------------------------------------------ evidence and state
    attachment_ids = fields.Many2many(
        'ir.attachment', 'retail_travel_attachment_rel', 'request_id', 'attachment_id',
        string='Supporting Documents',
        help="Tickets and anything else supporting the claim. Asked for with the request, but no "
             "longer required to submit it.")
    attachment_count = fields.Integer(compute='_compute_attachment_count')
    # The guarantee was MOVED, not dropped. Submitting used to be refused outright without
    # documents, which turned out to block a legitimate case -- the tickets are not always in hand
    # when the journey is arranged. So the request goes through, and the gap becomes visible work
    # instead: the approver is told, before they decide, that they are approving money with nothing
    # behind it yet. Same shape as the phone number and the national ID, both of which stopped being
    # refused at the model and became a flag plus a reminder. A blocked legitimate path is worse
    # than a visible incomplete one. Stored so it can be filtered on. Its own compute method rather
    # than sharing _compute_attachment_count, because that one is not stored and two fields computed
    # together must agree on store -- reading the unstored one would otherwise write the stored one.
    documents_missing = fields.Boolean(
        compute='_compute_documents_missing', store=True, string="No Documents Attached",
        help="True when nothing has been attached. The request can still be submitted and "
             "approved; this is here so nobody approves it without knowing.")

    state = fields.Selection(
        [('draft', 'Draft'),
         ('submitted', 'Submitted'),
         ('approved', 'Approved'),
         ('paid', 'Paid'),
         ('refused', 'Refused')],
        default='draft', required=True, tracking=True, index=True)

    submitted_by = fields.Many2one('res.users', readonly=True, tracking=True)
    submitted_on = fields.Datetime(readonly=True)
    approved_by = fields.Many2one('res.users', readonly=True, tracking=True)
    approved_on = fields.Datetime(readonly=True)
    paid_by = fields.Many2one('res.users', readonly=True, tracking=True)
    paid_on = fields.Datetime(readonly=True)
    payment_reference = fields.Char(tracking=True)
    refusal_reason = fields.Text(
        tracking=True,
        help="Why the request was refused. Mandatory on refusal: the requester is going to ask, "
             "and 'refused' with nothing beside it is not an answer anybody can act on.")

    # ------------------------------------------------------------------ computes

    @api.depends('employee_id', 'travel_type', 'date_from')
    def _compute_name(self):
        # Stored, so written once in one language for everybody: Arabic, the company's language,
        # when it is installed. The raw selection was English whatever the reader spoke.
        lang = self.env['res.lang']._get_code('ar_001') or self.env.lang
        labels = dict(self._fields['travel_type']._description_selection(
            self.with_context(lang=lang).env))
        for request in self:
            kind = labels.get(request.travel_type, '')
            request.name = "%s - %s - %s" % (
                request.employee_id.name or '', kind, request.date_from or '')

    @api.depends('date_from', 'date_to')
    def _compute_days(self):
        for request in self:
            if request.date_from and request.date_to:
                # Inclusive: a trip that leaves and returns on the same day is one day, not zero.
                request.days = (request.date_to - request.date_from).days + 1
            else:
                request.days = 0

    @api.depends('attachment_ids')
    def _compute_documents_missing(self):
        for request in self:
            request.documents_missing = not request.attachment_ids

    def _compute_attachment_count(self):
        for request in self:
            request.attachment_count = len(request.attachment_ids)

    @api.depends('travel_type', 'transfer_allowance', 'branch_meal_allowance',
                 'travel_allowance', 'transport_allowance', 'meal_allowance',
                 'has_overnight', 'overnight_allowance', 'extra_transport')
    def _compute_total(self):
        for request in self:
            if request.travel_type == 'branch':
                request.total_amount = request.transfer_allowance + request.branch_meal_allowance
            else:
                request.total_amount = (
                    request.travel_allowance + request.transport_allowance
                    + request.meal_allowance + request.extra_transport
                    + (request.overnight_allowance if request.has_overnight else 0.0))

    def _policy_floors(self):
        """The approved minimum for each figure on this request, as {field: (label, floor)}."""
        self.ensure_one()
        Rate = self.env['retail.travel.rate'].sudo()
        on = self.date_from
        if self.travel_type == 'branch':
            return {
                'transfer_allowance': (_("Transfer allowance"),
                                       Rate._value(RATE_BRANCH_TRANSFER, on)),
                'branch_meal_allowance': (_("Meal allowance"),
                                          Rate._value(RATE_BRANCH_MEAL, on)),
            }
        floors = {
            'meal_allowance': (_("Meal allowance (%(days)s days)", days=self.days),
                               Rate._value(RATE_GOV_MEAL_DAILY, on) * max(self.days, 0)),
            'transport_allowance': (_("Transport allowance"),
                                    Rate._value(RATE_GOV_TRANSPORT, on)),
        }
        if self.has_overnight:
            floors['overnight_allowance'] = (_("Overnight allowance"),
                                             Rate._value(RATE_GOV_OVERNIGHT, on))
        if self.governorate_tariff and self.governorate_factor:
            floors['travel_allowance'] = (
                _("Travel allowance (tariff x%(factor)g x %(days)s days)",
                  factor=self.governorate_factor, days=self.days),
                self.governorate_tariff * self.governorate_factor * max(self.days, 0))
        return floors

    @api.depends('travel_type', 'days', 'has_overnight', 'transfer_allowance',
                 'branch_meal_allowance', 'travel_allowance', 'transport_allowance',
                 'meal_allowance', 'overnight_allowance', 'governorate_tariff',
                 'governorate_factor')
    def _compute_above_policy(self):
        for request in self:
            above = False
            for field_name, (_label, floor) in request._policy_floors().items():
                if floor and request[field_name] > floor + 0.005:
                    above = True
                    break
            request.above_policy = above

    @api.depends_context('lang')
    @api.depends('travel_type', 'days', 'has_overnight', 'governorate_id', 'date_from',
                 'transfer_allowance', 'branch_meal_allowance', 'travel_allowance',
                 'transport_allowance', 'meal_allowance', 'overnight_allowance')
    def _compute_policy_summary(self):
        for request in self:
            request.tariff_missing = bool(
                request.travel_type == 'governorate'
                and request.governorate_id
                and not request.governorate_tariff)
            lines = []
            for field_name, (label, floor) in request._policy_floors().items():
                granted = request[field_name]
                mark = ''
                if floor and granted > floor + 0.005:
                    mark = _("  <- above policy, reason required")
                elif floor and granted < floor - 0.005:
                    mark = _("  <- BELOW the approved figure")
                lines.append("%s: %s %.2f  /  %s %.2f%s" % (
                    label, _("policy"), floor, _("granted"), granted, mark))
            if request.tariff_missing:
                lines.append(request._tariff_missing_reason())
            request.policy_summary = "\n".join(lines)
            request.policy_table = request._policy_table()

    def _policy_table(self):
        """The same figures as a table, because the eye compares columns and not sentences.

        This was a block of text - "Transfer allowance: policy 100.00 / granted 120.00 <- above
        policy" - which reads badly in any language and worse in Arabic: the numbers, the slash
        and the arrow run left to right inside a right-to-left line, so the one thing the reader
        came to do, hold two figures side by side, is the one thing it did not let them do.

        Amounts go through formatLang, so they carry the currency and the digits the rest of Odoo
        shows. Labels are escaped by the Markup formatting rather than trusted: they are
        translated strings today, and a label is exactly the kind of thing that becomes editable
        the day somebody makes the policy configurable.
        """
        self.ensure_one()
        floors = self._policy_floors()
        if not floors:
            return False

        def money(amount):
            return formatLang(self.env, amount, currency_obj=self.currency_id)

        rows = []
        for field_name, (label, floor) in floors.items():
            granted = self[field_name]
            difference = granted - floor
            if not floor:
                state = Markup('<span class="text-muted">%s</span>') % _("No policy figure")
            elif difference > 0.005:
                state = Markup('<span class="badge text-bg-warning">%s</span>') % _(
                    "Above policy, reason required")
            elif difference < -0.005:
                state = Markup('<span class="badge text-bg-danger">%s</span>') % _(
                    "Below the approved figure")
            else:
                state = Markup('<span class="text-muted">%s</span>') % _("As approved")

            if abs(difference) > 0.005:
                shown = Markup('%s%s') % ('+' if difference > 0 else '', money(difference))
            else:
                shown = Markup('&#8212;')

            rows.append(Markup(
                '<tr><td>%s</td><td class="text-end">%s</td><td class="text-end">%s</td>'
                '<td class="text-end">%s</td><td>%s</td></tr>'
            ) % (label, money(floor), money(granted), shown, state))

        return Markup(
            '<table class="table table-sm">'
            '<thead><tr><th>%s</th><th class="text-end">%s</th><th class="text-end">%s</th>'
            '<th class="text-end">%s</th><th>%s</th></tr></thead>'
            '<tbody>%s</tbody></table>'
        ) % (_("Item"), _("Policy"), _("Granted"), _("Difference"), _("Status"),
             Markup('').join(rows))

    def _tariff_missing_reason(self):
        """Why this trip has no fare to work from, in the words that lead somewhere.

        The two cases look identical on the request and are different jobs for whoever reads it:
        a governorate the table has never heard of has to be added, while one marked as awaiting
        an HR tariff is already on the sheet and only needs its figure. Saying "add it to the
        table" about a row that is plainly there sends the reader looking for a problem that is
        not the problem.

        sudo for the read, not for the decision: everybody who raises a request needs
        to know why it will not go, and the tariff table is a table of approved rates rather than
        anything about a person.
        """
        self.ensure_one()
        governorate = self.governorate_id.sudo()
        if governorate.tariff_unknown:
            return _(
                "%(gov)s is on the tariff table but its fare has not been approved yet, so the "
                "travel allowance has no basis. HR enters the fare on the governorate and clears "
                "the awaiting mark.", gov=governorate.name)
        return _(
            "There is no approved tariff on file for %(gov)s, so the travel allowance has no "
            "basis. Ask HR to add that governorate to the tariff table first.",
            gov=governorate.name)

    # ------------------------------------------------------------------ defaults from policy

    @api.onchange('travel_type', 'date_from', 'date_to', 'governorate_id', 'has_overnight')
    def _onchange_apply_policy_defaults(self):
        self._apply_policy_defaults()

    def _apply_policy_defaults(self):
        """Fill each figure with the approved minimum, without ever pulling one back down.

        ONLY EMPTY figures are filled. Two different mistakes are avoided by that one word:

        * Pulling a number DOWN would undo an exception somebody had already decided on -- they
          raise the meal allowance, then tick the overnight box, and their decision vanishes.
        * Pushing a number UP would silently rewrite a figure a human deliberately typed. Somebody
          entering 60 against a policy of 100 has made a mistake worth telling them about, and
          quietly correcting it to 100 teaches them nothing and hides that it happened. The
          constraint refuses it at submission instead, naming the approved figure.

        So this fills blanks and never argues with a number that is already there.

        A method rather than only an onchange, and called again on submission, because an onchange
        never fires for a record created by an import or through the API. Without that second call
        the governorate tariff would stay at zero on those paths, the travel-allowance floor would
        evaluate to nothing, and a request could be approved below the approved fare with no
        complaint -- the same class of gap as a roster correction that never re-pairs its punches.
        """
        self.ensure_one()
        Rate = self.env['retail.travel.rate'].sudo()
        on = self.date_from or fields.Date.context_today(self)

        if self.travel_type == 'branch':
            for field_name, code in (('transfer_allowance', RATE_BRANCH_TRANSFER),
                                     ('branch_meal_allowance', RATE_BRANCH_MEAL)):
                if not self[field_name]:
                    self[field_name] = Rate._value(code, on)
            return

        self.update(self._retail_tariff_values())

        if not self.travel_allowance:
            self.travel_allowance = (
                self.governorate_tariff * self.governorate_factor * max(self.days or 0, 0))

        if not self.meal_allowance:
            self.meal_allowance = Rate._value(RATE_GOV_MEAL_DAILY, on) * max(self.days or 0, 0)

        if not self.transport_allowance:
            self.transport_allowance = Rate._value(RATE_GOV_TRANSPORT, on)

        if self.has_overnight:
            if not self.overnight_allowance:
                self.overnight_allowance = Rate._value(RATE_GOV_OVERNIGHT, on)
        else:
            # Unticking the overnight box is a statement that there was none, so the figure goes
            # with it -- leaving it behind would pay for a night nobody stayed.
            self.overnight_allowance = 0.0

    def _retail_tariff_values(self):
        """The governorate's fare and the policy factor in force on the trip's first day."""
        self.ensure_one()
        on = self.date_from or fields.Date.context_today(self)
        Tariff = self.env['retail.governorate.tariff'].sudo()
        current = Tariff._in_force(self.governorate_id, on) if self.governorate_id else False
        return {
            'governorate_tariff': current.tariff if current else 0.0,
            'governorate_factor': self.env['retail.travel.rate'].sudo()._value(
                RATE_GOV_TARIFF_FACTOR, on, default=2.0),
        }

    # ------------------------------------------------------------------ constraints

    @api.constrains('date_from', 'date_to')
    def _check_dates(self):
        for request in self:
            if request.date_to < request.date_from:
                raise ValidationError(_("The return date cannot be before the departure date."))

    @api.constrains('travel_type', 'from_department_id', 'to_department_id', 'governorate_id')
    def _check_type_fields(self):
        for request in self:
            if request.travel_type == 'branch':
                if not (request.from_department_id and request.to_department_id):
                    raise ValidationError(_(
                        "A transfer between branches needs both the branch being left and the "
                        "branch being visited."))
                if request.from_department_id == request.to_department_id:
                    raise ValidationError(_(
                        "The two branches are the same, so nothing is being travelled between."))
            elif not request.governorate_id:
                raise ValidationError(_(
                    "Travel between governorates needs the governorate being travelled to."))

    @api.constrains('transfer_allowance', 'branch_meal_allowance', 'travel_allowance',
                    'transport_allowance', 'meal_allowance', 'overnight_allowance',
                    'extra_transport', 'increase_reason', 'state')
    def _check_against_policy(self):
        """Below the approved figure is refused; above it needs a reason. Never a ceiling."""
        for request in self:
            if request.state == 'draft':
                # A half-filled draft is not a claim yet. The gate is on submission.
                continue
            for field_name, (label, floor) in request._policy_floors().items():
                granted = request[field_name]
                if floor and granted < floor - 0.005:
                    raise ValidationError(_(
                        "%(label)s is %(granted).2f, which is below the %(floor).2f that HR "
                        "approved for it.\n\nThe policy figures are a minimum, not a target: an "
                        "approver may grant more when the trip warrants it, but nobody may grant "
                        "less. Raise the amount, or correct the dates if the trip is shorter than "
                        "entered.",
                        label=label, granted=granted, floor=floor))
            if request.above_policy and not (request.increase_reason or '').strip():
                raise ValidationError(_(
                    "This request grants more than the approved policy figure, which is allowed -- "
                    "but the reason has to be written down.\n\n%(summary)s",
                    summary=request.policy_summary or ''))
            for amount_field in ('extra_transport',):
                if request[amount_field] < 0:
                    raise ValidationError(_("An allowance cannot be negative."))

    # ------------------------------------------------------------------ the workflow

    # Odoo strips a button the reader's groups do not allow, so somebody without the approver
    # role opens a submitted request and simply finds nothing there: no button, no explanation,
    # no way to tell a missing right from a broken screen. The same partial-staffing problem the
    # advance ladder already answers -- an unfilled or unheld step has to say which it is.
    approval_hint = fields.Char(compute='_compute_approval_hint')
    # Whether this reader may change the dates and figures: on a draft, or on a submitted request
    # when he is the one who decides it, or HR. The form reads it so the branch is not offered
    # fields that write would refuse once the request is waiting for approval.
    figures_editable = fields.Boolean(compute='_compute_figures_editable')

    # HR decides a travel request. Never by whoever submitted it, and never by the traveller
    # (_check_approver): another HR officer decides those.
    def _may_approve(self):
        user = self.env.user
        return user.has_group('hr.group_hr_user') and user._retail_decides_hr_work()

    def _approver_label(self):
        return _("HR")

    def _may_correct_submitted(self):
        """Whether this user may change a submitted request's figures before it is decided: the
        approver, who corrects what he is about to sign, and HR. Not the branch."""
        return self._may_approve() or self.env.user.has_group('hr.group_hr_user')

    @api.depends_context('uid')
    @api.depends('state', 'submitted_by', 'employee_id')
    def _compute_figures_editable(self):
        for request in self:
            request.figures_editable = request.state == 'draft' or (
                request.state == 'submitted' and request._may_correct_submitted())

    @api.depends_context('uid')
    @api.depends('state', 'submitted_by', 'employee_id')
    def _compute_approval_hint(self):
        for request in self:
            approver = request._approver_label()
            if request.state != 'submitted':
                request.approval_hint = False
            elif request.submitted_by == self.env.user:
                request.approval_hint = _(
                    "You submitted this request, so it is waiting for %(approver)s to approve "
                    "it. Nobody approves their own request.", approver=approver)
            elif request._may_approve():
                request.approval_hint = False
            else:
                request.approval_hint = _(
                    "This is approved by %(approver)s, so the Approve and Refuse buttons are not "
                    "shown to you. The branch sends the employee; somebody else decides the "
                    "money.", approver=approver)

    def _check_approver(self):
        # The traveller is paid the allowance and the submitter asked for it: neither decides,
        # whatever role they hold, so the role check comes after.
        own = self.filtered(lambda r: r.submitted_by == self.env.user)
        if own:
            raise UserError(_(
                "You submitted %(name)s yourself, so %(approver)s has to decide it.",
                name=own[0].name, approver=own[0]._approver_label()))
        travelling = self.filtered(lambda r: r.employee_id.user_id == self.env.user)
        if travelling:
            raise UserError(_(
                "%(name)s is your own trip, so %(approver)s has to decide it.",
                name=travelling[0].name, approver=travelling[0]._approver_label()))
        if not self._may_approve():
            raise UserError(_(
                "Travel is approved by %(approver)s.\n\n"
                "The branch is the one sending the employee, so approving its own request "
                "would be approving its own decision.", approver=self._approver_label()))

    def action_submit(self):
        for request in self:
            if request.state != 'draft':
                raise UserError(_("Only a draft request can be submitted."))
            request.check_access('write')
            request._retail_check_no_overlap()
            request._apply_policy_defaults()
            if request.tariff_missing:
                raise UserError(request._tariff_missing_reason())
            request.sudo().write({
                'state': 'submitted',
                'submitted_by': self.env.uid,
                'submitted_on': fields.Datetime.now(),
                'refusal_reason': False,
            })
        return True

    def _retail_check_no_overlap(self):
        """Refuse a second request for days another one of the same person already covers.

        Each was approved on its own and payroll paid both. A second real trip
        on the same day goes on the first request.
        """
        self.ensure_one()
        other = self.sudo().search([
            ('id', '!=', self.id), ('employee_id', '=', self.employee_id.id),
            ('state', 'in', ('submitted', 'approved', 'paid')),
            ('date_from', '<=', self.date_to), ('date_to', '>=', self.date_from),
        ], limit=1)
        if other:
            raise UserError(_(
                "%(employee)s already has %(other)s for these days. Add this trip to it instead "
                "of raising a second request.",
                employee=self.employee_id.name, other=other.name))

    def action_approve(self):
        self._check_approver()
        for request in self:
            if request.state != 'submitted':
                raise UserError(_("Only a submitted request can be approved."))
            # What is signed is the table's fare on the trip's first day, whatever was stored.
            if request.travel_type == 'governorate':
                fare = request._retail_tariff_values()
                if any(request[name] != value for name, value in fare.items()):
                    request.sudo().write(fare)
            if request.tariff_missing:
                raise UserError(request._tariff_missing_reason())
            request._retail_check_no_overlap()
            request.sudo().write({
                'state': 'approved',
                'approved_by': self.env.uid,
                'approved_on': fields.Datetime.now(),
            })
        return True

    def action_open_refusal(self):
        """Ask for the reason in a dialog rather than on the form.

        Whoever decides may hold read access only -- the General Manager above the Operations
        Manager's own trip -- so the reason could not be typed into the request itself: he could
        approve such a trip but never refuse it.
        """
        self._check_approver()
        return {
            'type': 'ir.actions.act_window',
            'name': _("Refuse a Travel Request"),
            'res_model': 'retail.travel.refusal',
            'view_mode': 'form',
            'target': 'new',
            'context': {'default_request_ids': self.ids},
        }

    def action_refuse(self, reason=None):
        self._check_approver()
        if reason and (reason or '').strip():
            self.sudo().write({'refusal_reason': reason})
        for request in self:
            if request.state not in ('submitted', 'approved'):
                raise UserError(_("Only a submitted or approved request can be refused."))
            if not (request.refusal_reason or '').strip():
                raise UserError(_(
                    "Write the reason for refusing before refusing.\n\n"
                    "The employee has already been told they are travelling, so somebody has to "
                    "be able to tell them why the allowance was not granted."))
            request.sudo().write({'state': 'refused', 'approved_by': self.env.uid,
                           'approved_on': fields.Datetime.now()})
        return True

    def action_mark_paid(self):
        """Disbursement outside the normal route. HR only.

        Wherever an approved allowance is carried automatically -- payroll does this -- marking it
        paid here takes it OFF that route, since anything already paid is deliberately skipped so
        nobody is paid twice.

        That cost used to be invisible and it was paid for: a request was approved and marked paid
        five seconds later, and the allowance simply never appeared, with nothing to explain why.
        The button now says what it does before it does it.
        """
        if not self.env.user.has_group('hr.group_hr_user'):
            raise UserError(_("Only HR can record a travel allowance as paid."))
        for request in self:
            if request.state != 'approved':
                raise UserError(_(
                    "Only an approved request can be paid. The policy is explicit that approval "
                    "comes before the money."))
            request.sudo().write({
                'state': 'paid',
                'paid_by': self.env.uid,
                'paid_on': fields.Datetime.now(),
            })
        return True

    def _unpay_blockers(self):
        """Why this payment cannot simply be reversed, if it cannot.

        Extended where more is known: ar_payroll adds the payslip that carried it, since
        a payslip is a settlement this module cannot see.
        """
        self.ensure_one()
        if self.payment_reference:
            return _(
                "This payment has a reference (%(ref)s), so something was actually settled "
                "against it. Raise a correcting request instead, so both the payment and the "
                "correction stay on the record.", ref=self.payment_reference)
        return False

    def action_unpay(self):
        """Reverse a hand-payment that never actually settled anything.

        A paid request is normally frozen, and it should be: it is money that has left. But
        "paid" is also one mis-click away from "approved", and a request marked paid by hand with
        nothing recorded against it has settled nothing -- there is nothing to reconcile and
        nothing to unwind. Reversing that is a correction rather than a rewrite of history, and
        it is the only way to put the allowance back where the automatic route can find it.

        The moment anything real stands behind the payment, this refuses. A payment somebody can
        point at is a fact, and the answer to a wrong one is a correcting request.
        """
        if not self.env.user.has_group('hr.group_hr_user'):
            raise UserError(_("Only HR can reverse a payment."))
        for request in self:
            if request.state != 'paid':
                raise UserError(_("Only a paid request can have its payment reversed."))
            blocker = request._unpay_blockers()
            if blocker:
                raise UserError(blocker)
            was = request.paid_by
            request.sudo().write({'state': 'approved', 'paid_by': False, 'paid_on': False})
            request.message_post(body=_(
                "Payment reversed by %(who)s. It had been marked paid by %(was)s with nothing "
                "recorded against it, so nothing had actually been settled.",
                who=self.env.user.name, was=was.name or "?"))
        return True

    def action_reset_to_draft(self):
        for request in self:
            if request.state == 'paid':
                raise UserError(_(
                    "This allowance has already been paid, so it cannot be reopened. If it was "
                    "marked paid by mistake and nothing was actually settled, use Reverse "
                    "Payment. Otherwise raise a correcting request, so both the payment and the "
                    "correction stay on the record."))
            request.check_access('write')
            # A decision is undone only by whoever may take it, or by HR.
            if request.state in ('approved', 'refused') and not (
                    request._may_approve() or self.env.user.has_group('hr.group_hr_user')):
                raise UserError(_(
                    "%(name)s has already been decided, so only %(approver)s or HR can send it "
                    "back to draft.", name=request.name, approver=request._approver_label()))
            request.sudo().write({'state': 'draft', 'approved_by': False, 'approved_on': False,
                           'submitted_by': False, 'submitted_on': False})
        return True

    def write(self, vals):
        # A paid request is settled money. Nothing about it moves except the payment reference,
        # which is often filled in after the transfer clears. The one exception is reversing the
        # payment itself, which is a state change and would otherwise be blocked by the very freeze
        # it is undoing: paid back to approved, and only from server code (action_unpay after its
        # own checks, or ar_payroll cancelling the payslip that carried it). It used to be opened by
        # a context key, which any client can set, so an RPC call could move a paid request back and
        # have it paid twice.
        editable_after_payment = {'payment_reference'}
        # The fare and factor are the tariff table's, readonly on the form only. Typed over RPC once
        # submitted, a 1000 fare made a 6000 allowance read "As approved" with no reason asked. A
        # draft is re-read on submission, so only it may carry them.
        if not self.env.su and any(r.state != 'draft' for r in self):
            vals = {k: v for k, v in vals.items()
                    if k not in ('governorate_tariff', 'governorate_factor')}
        if self.env.su and vals.get('state', 'approved') == 'approved':
            editable_after_payment |= {'state', 'paid_by', 'paid_on', 'payslip_id'}
        computed = set(vals) & set(self._retail_computed_figures)
        if computed and not self.env.su:
            self._retail_refuse_computed(computed)
        decided = set(vals) & set(self._retail_decided_figures)
        for request in self:
            if request.state == 'paid' and set(vals) - editable_after_payment:
                raise UserError(_(
                    "%(name)s has already been paid and cannot be edited. Raise a correcting "
                    "request so both entries stay visible.", name=request.name))
            # The reference is what stops Reverse Payment on a real hand payment, so the branch may
            # correct it but not empty it; that is HR's.
            if (request.state == 'paid' and 'payment_reference' in vals
                    and request.payment_reference
                    and not (vals['payment_reference'] or '').strip()
                    and not self.env.su and not self.env.user.has_group('hr.group_hr_user')):
                raise UserError(_(
                    "The payment reference of %(name)s shows the money was settled, so it can be "
                    "corrected but not emptied. Ask HR if it should be removed.",
                    name=request.name))
            if (decided and not self.env.su
                    and request.state not in ('draft', 'submitted')):
                raise UserError(_(
                    "%(name)s has already been decided, so its dates and figures cannot change. "
                    "Send it back to draft and through approval again.", name=request.name))
            # Submitted, the figures are the ones the approver is reading. Only he may correct them
            # before deciding, and HR; the branch takes its request back to draft to change it and
            # submits it again. It could write 5,000 over the 150 the approver had open, and Approve
            # signed the stored figure he never saw.
            if (decided and not self.env.su and request.state == 'submitted'
                    and not request._may_correct_submitted()):
                raise UserError(_(
                    "%(name)s is waiting for approval, so its dates and figures cannot change. "
                    "Send it back to draft to change it, then submit it again.",
                    name=request.name))
        result = super().write(vals)
        if set(vals) & set(self._retail_tariff_inputs) and 'governorate_tariff' not in vals:
            for request in self.filtered(lambda r: r.travel_type == 'governorate'
                                         and r.state in ('draft', 'submitted')):
                request.sudo().write(request._retail_tariff_values())
        return result

    def _retail_refuse_computed(self, names):
        raise UserError(_(
            "%(fields)s are worked out from the request's figures and cannot be typed in.",
            fields=", ".join(self._fields[name].string for name in sorted(names))))

    @api.model_create_multi
    def create(self, vals_list):
        if not self.env.su:
            for vals in vals_list:
                computed = set(vals) & set(self._retail_computed_figures)
                if computed:
                    self._retail_refuse_computed(computed)
        return super().create(vals_list)
