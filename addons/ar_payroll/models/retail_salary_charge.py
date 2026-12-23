import logging

from dateutil.relativedelta import relativedelta

from odoo import _, api, fields, models
from odoo.exceptions import UserError, ValidationError

_logger = logging.getLogger(__name__)

# Company default. Overridable through ir.config_parameter, like every other threshold here.
DEFAULT_ADVANCE_MAX_PERCENT = 20.0

# Labour Law 14/2025: a disciplinary deduction may not exceed five days' wage in one month, whatever
# the number of violations inside it -- confirmed with correcting an earlier draft of this same rule
# that said one day. One day is not the cap; it is the ceiling below which a verbal warning stands
# in for the written investigation a bigger deduction requires.
DISCIPLINARY_MONTHLY_CAP_DAYS = 5.0
DISCIPLINARY_INVESTIGATION_THRESHOLD_DAYS = 1.0

# Which reason is a penalty in the legal sense, and therefore inside the cap above -- confirmed with
# 'other' is deliberately left out: the owner has not said which side it falls on, and that is a
# legal call, not a coding one. Till shortages and damaged goods are compensation or recovery, not
# punishment, and the owner is checking their own cap for those with a lawyer separately -- so
# neither carries one here yet.
DISCIPLINARY_REASON_TYPES = ('penalty',)


def _rate_text(rate):
    """A daily wage to the four decimals the payslip keeps it in, without the zeros a round one
    would trail: 300.00, 233.3333. Cut to two decimals, 3 x 233.33 beside 700.00 would not add
    up."""
    whole, decimals = ('%.4f' % rate).split('.')
    return '%s.%s' % (whole, decimals.rstrip('0').ljust(2, '0'))


class RetailSalaryCharge(models.Model):
    """One deduction or one advance against one employee, recorded by the branch accountant.

    WHO RECORDS, AND WHO DECIDES
    ----------------------------
    Changed at the owner's request. The branch's accountant RECORDS a deduction or an
    advance for its own people and submits it. HR DECIDES: whatever a branch submits waits for an HR
    officer, and nothing a branch enters touches a payslip until HR has agreed. An advance above the
    cap additionally needs the General Manager.

    The separation the earlier rule protected is kept, it just moved: the branch that decided a
    penalty no longer has a colleague type it in, it types it in itself and somebody else -- HR --
    approves it. One person deciding and approving their own decision is still what is prevented.

    WHAT REPLACES THE SPREADSHEET
    -----------------------------
    Every month the accountant used to send an Excel sheet with name, advance, deduction, total
    and note. Those five columns are the report on this model, and they are now a view of records
    that were each entered once with a reason and an author, rather than a document retyped every
    month with no history behind it.

    THE ADVANCE RULES
    -----------------
      * an advance may not exceed 20% of the BASIC wage -- not basic plus transport, which the
        user stated explicitly
      * no new advance while an earlier one is still outstanding
      * above the cap it is not simply refused: it needs HR and the General Manager

    All three are refusals with an explanation rather than silent adjustments, because a number
    somebody typed and a number the system quietly changed are different things, and only one of
    them teaches the person anything.
    """
    _name = 'retail.salary.charge'
    # Its «الفروع» side panel lists every branch (ar_hr, retail_branch_panel).
    _retail_branch_panel_fields = ('department_id',)
    _description = 'Salary Deduction or Advance'
    _order = 'date desc, id desc'
    _inherit = ['mail.thread', 'mail.activity.mixin', 'retail.guarded.state', 'retail.dated.branch.mixin']
    # Moved only by the buttons, through sudo after their own check. The mixin also keeps a
    # default_state key in the context from creating an entry already approved.
    _retail_guarded_fields = ('state', 'approved_hr_by', 'approved_hr_on', 'approved_gm_by',
                                  'approved_gm_on', 'approved_operations_by',
                                  'approved_operations_on', 'approved_finance_by',
                                  'approved_finance_on', 'final_settlement_id')
    _retail_branch_date = 'date'

    name = fields.Char(compute='_compute_name', store=True)
    # Somebody who left is offered too: a deduction approved on them is taken off their final
    # settlement.
    employee_id = fields.Many2one(
        'hr.employee', required=True, ondelete='restrict', index=True, tracking=True,
        domain=[('active', 'in', (True, False))])
    # Not only HR's, as the date on the contract is: whoever records the entry -- the branch --
    # sees that the person has left and where the deduction will be taken.
    employee_departure_date = fields.Date(
        related='employee_id.departure_date', string="Left On", groups='base.group_user',
        help="The employee's last working day, when they have left.")
    department_id = fields.Many2one(
        'hr.department', compute='_compute_retail_dated_branch', store=True, index=True,
        readonly=True, string='Department',
        help="The branch the employee belonged to on this record's own date, not the one they"
             " are in today: a transfer leaves the past where it happened.")
    company_id = fields.Many2one(
        related='employee_id.company_id', store=True, readonly=True)
    currency_id = fields.Many2one(
        'res.currency', related='company_id.currency_id', readonly=True)

    charge_type = fields.Selection(
        [('deduction', 'Deduction'), ('advance', 'Advance')],
        required=True, default='deduction', tracking=True, index=True)
    reason_type = fields.Selection(
        [('cashier_shortage', 'Cashier shortage'),
         ('damaged_goods', 'Damaged or spoiled goods'),
         ('penalty', 'Penalty'),
         ('uniform', 'Uniform cost'),
         ('advance', 'Salary advance'),
         ('other', 'Other')],
        required=True, default='cashier_shortage', tracking=True)
    # Clause 22 of the work regulation: the uniform is the company's, and its cost is charged to
    # the employee in two cases only.
    uniform_ground = fields.Selection(
        [('negligence', 'Neglected or damaged'),
         ('left_early', 'Left before 3 months of work')],
        string="Why the uniform is charged", tracking=True,
        help="Clause 22: the uniform's value is charged to the employee only if they neglected or "
             "damaged it, or left before three consecutive months of work.")
    # Clause 28: an advance after the 15th of the month and after the first month of work, or at
    # the management's discretion. Not refused -- the discretion is HR's -- but said out loud.
    policy_note = fields.Char(
        compute='_compute_policy_note', compute_sudo=True,
        help="Where this entry departs from the work regulation, for whoever approves it.")
    reason = fields.Text(
        required=True, tracking=True,
        help="What happened, in the words the employee would be told. This is the column that "
             "used to be the note on the monthly sheet.")

    # Typed, except for a penalty recorded in days (penalty_days below), which works it out.
    # compute_sudo=False: the compute has to know who is asking (see _compute_amount).
    amount = fields.Monetary(
        required=True, tracking=True, compute='_compute_amount', store=True, readonly=False,
        precompute=True, compute_sudo=False)
    # A penalty approved from a violation is days of pay: its amount divided by the days is the
    # employee's daily wage, so whoever reads it can work out the salary. The branch reads the
    # violation and its days, never this amount. The same holds for a penalty HR records here in
    # days.
    violation_ids = fields.One2many('retail.violation', 'charge_id', readonly=True)
    wage_derived = fields.Boolean(
        compute='_compute_wage_derived', store=True, index=True,
        string="Worked Out From the Wage",
        help="The amount was computed from the employee's wage (a penalty in days of pay), so the "
             "branch does not see this entry.")
    date = fields.Date(required=True, default=fields.Date.context_today, tracking=True, index=True)

    # ------------------------------------------------------------------ the cashier shortage case
    # The policy links a till shortage to the cashier who was responsible for that till. The roster
    # records who worked which SHIFT; it does not record who stood at which till, or who held the
    # float. So there is no data to derive responsibility from, and the accountant chooses the
    # employee by hand -- which they were doing on paper anyway, from the cashier's own report.
    # Written down rather than left as a silent limitation: the moment the roster records a till,
    # this becomes derivable, and whoever reads it then should know why it was not.
    shortage_reported_on = fields.Date(
        help="The day the till came up short, if it is not the day this was recorded.")

    # ------------------------------------------------------------------ advances
    installment_count = fields.Integer(
        string="Instalments", default=1, tracking=True,
        help="How many monthly payslips recover this advance, in equal parts. The last one takes "
             "whatever is left after rounding.")
    first_deduction_date = fields.Date(
        string="First Deduction In",
        help="The first instalment is taken by the payslip of the financial month this date "
             "falls in. Empty means the month of the advance itself.")
    # A fixed share of the basic wage is the wage, and so is a yes/no against one: a branch that
    # may type any amount on its own draft and read the flag back finds the wage in twenty tries.
    # The branch accountant does not read these (house rule 10): they
    # record advances and penalties without seeing them, and the refusal they get above a cap
    # says so without a figure.
    _WAGE_DERIVED_READERS = ('hr.group_hr_user,payroll.group_payroll_user,'
                             'ar_hr.group_finance_manager,ar_hr.group_ceo,'
                             'ar_hr.group_operations_manager')
    # The amounts themselves, which give the wage back in one read (the cap is a fifth of it, the
    # room five days of it less what was taken), are not the operations manager's either: he sees
    # every page but the pay, and signs a penalty on the flags above.
    _WAGE_AMOUNT_READERS = ('hr.group_hr_user,payroll.group_payroll_user,'
                            'ar_hr.group_finance_manager,ar_hr.group_ceo')

    installment_amount = fields.Monetary(
        compute='_compute_installment', compute_sudo=True,
        help="One month's instalment: the advance divided by the number of instalments.")
    installment_above_legal_share = fields.Boolean(
        compute='_compute_installment', compute_sudo=True, groups=_WAGE_DERIVED_READERS,
        help="One instalment takes more than 10% of the basic wage. Labour Law 14/2025, Article "
             "113, limits the repayment of a loan from the employer to 10% of the wage a month.")
    repayment_ids = fields.One2many(
        'retail.advance.repayment', 'advance_id', string="Repayments", readonly=True)
    amount_repaid = fields.Monetary(
        compute='_compute_amount_repaid', store=True, tracking=True,
        help="How much of this advance has been recovered so far through confirmed payslips.")
    residual = fields.Monetary(compute='_compute_residual', store=True)
    is_settled = fields.Boolean(compute='_compute_residual', store=True)

    # Two compute methods for two fields that look like one calculation, because Odoo says so and it
    # is right: `above_cap` is stored and `cap_amount` is not, and sharing a method meant that
    # merely READING cap_amount could recompute and WRITE above_cap. Odoo reports that as a warning
    # rather than an error, which is the worse outcome -- the web UI and all 424 tests carried on
    # passing, and the only thing that broke was `odoo shell`, whose startup turns warnings into
    # errors. It looked for a while like the shell was broken. compute_sudo on both because the cap
    # is derived from contract_wage, which almost nobody may read: the figure produced is a limit,
    # not a salary.
    cap_amount = fields.Monetary(
        compute='_compute_cap_amount', compute_sudo=True, groups=_WAGE_AMOUNT_READERS,
        help="20% of this employee's basic wage.")
    above_cap = fields.Boolean(
        compute='_compute_above_cap', compute_sudo=True, store=True,
        groups=_WAGE_DERIVED_READERS)

    # ------------------------------------------------------------------ the disciplinary cap Same
    # two-method split as the advance cap above, and the same reason: sharing one compute between a
    # stored and an unstored field lets reading the unstored one silently write the stored one.
    disciplinary_room_left = fields.Monetary(
        compute='_compute_disciplinary_room_left', compute_sudo=True,
        groups=_WAGE_AMOUNT_READERS,
        help="Five days' wage, minus every disciplinary deduction already confirmed against this "
             "employee this financial month -- the automatic ones (the penalty share of an "
             "absence or a lateness violation) as well as this screen's own penalty entries. "
             "What is left for this one entry to fit inside.")
    disciplinary_above_cap = fields.Boolean(
        compute='_compute_disciplinary_above_cap', compute_sudo=True, store=True,
        groups=_WAGE_DERIVED_READERS,
        help="This entry alone would take the month past the five-day cap Labour Law 14/2025 "
             "sets on disciplinary deductions. Confirming it is refused, not merely warned "
             "about -- the amount has to come down, or wait for next month's room.")
    investigation_note = fields.Text(
        string="Written Investigation",
        help="Required above one day's wage: what was investigated and found, in the words the "
             "employee was told. Below one day, an oral warning is enough and this stays empty.")
    investigation_required = fields.Boolean(
        compute='_compute_investigation_required', compute_sudo=True,
        groups=_WAGE_DERIVED_READERS,
        help="Whether this entry is disciplinary and over one day's wage, so the written "
             "investigation is required rather than optional.")

    # ------------------------------------------------------------------ a penalty in days The
    # General Manager decides some penalties as a number of days, outside the system, and HR records
    # them. The amount is then the days at the daily wage, worked out as a violation's is
    # (retail.violation._raise_deduction), so the five-day cap and the investigation above a day
    # read it as they read any other penalty. The amount over the days is the daily wage, so neither
    # the days nor the sum are for anybody who may not read the pay. Not copied: Odoo 19 reads every
    # copied field as whoever duplicates, and would refuse a branch its duplicate. Precomputed, so
    # the amount can be priced from it before the insert; see _add_precomputed_values for what that
    # costs on the build production runs.
    penalty_days = fields.Float(
        string="Penalty Days", digits=(16, 2), tracking=True, copy=False,
        compute='_compute_penalty_days', store=True, readonly=False, precompute=True,
        groups=_WAGE_AMOUNT_READERS,
        help="A penalty decided as a number of days: the amount is these days at the employee's "
             "daily wage, the monthly wage over 30. In quarters of a day, up to five, all Labour "
             "Law 14/2025 allows in penalties in a month. Left empty, the amount is typed.")
    penalty_days_summary = fields.Char(
        string="Days at the Daily Wage", compute='_compute_penalty_days_summary',
        compute_sudo=True, groups=_WAGE_AMOUNT_READERS)
    # What the form makes the amount read-only on. The days themselves cannot be: the form shows
    # the amount to the branch too, and a field the branch may not read cannot decide it.
    amount_from_days = fields.Boolean(
        string="Amount From Days", compute='_compute_amount_from_days', compute_sudo=True,
        help="The amount is worked out from the penalty days, so it is not typed.")

    # From a penalty over a day's pay waited for a second signature: the operations manager's for
    # branch staff, the General Manager's for head office and a branch manager. HR signs a penalty
    # of any size alone -- the five-day cap and the written investigation are still checked at every
    # signature -- and the General Manager keeps the advances below.
    gm_required = fields.Boolean(
        compute='_compute_gm_required', compute_sudo=True, store=True,
        groups=_WAGE_DERIVED_READERS,
        help="An advance above the cap, or an advance for a member of HR: the General Manager "
             "approves it as well as HR.")
    # Nothing waits for the operations manager any more. Kept rather than removed: his record
    # rule reads it, so he now reads no entry, and the signatures he gave stay where they are.
    operations_required = fields.Boolean(
        compute='_compute_operations_required', compute_sudo=True, store=True,
        groups=_WAGE_DERIVED_READERS,
        help="No longer used: until 18 November 2026 a penalty of more than a day's pay on a "
             "branch employee waited for the operations manager as well as HR.")

    def _retail_is_disciplinary(self):
        self.ensure_one()
        return self.reason_type in DISCIPLINARY_REASON_TYPES

    def _retail_disciplinary_total_this_cycle(self, employee):
        """Every disciplinary deduction already confirmed against `employee` in the financial
        month this record's own date falls in -- the manual penalty entries on this screen and
        the automatic share of the attendance deductions, added together because the law caps
        them as one figure, not two.
        """
        anchor = self.date or fields.Date.context_today(self)
        date_from, date_to = self.env['res.company']._retail_financial_month(anchor)

        Charge = self.env['retail.salary.charge'].sudo()
        manual = Charge.search([
            ('id', '!=', self._origin.id or 0),
            ('employee_id', '=', employee.id),
            ('reason_type', 'in', DISCIPLINARY_REASON_TYPES),
            ('state', 'in', ('approved', 'posted')),
            ('date', '>=', date_from), ('date', '<=', date_to),
        ])
        manual_total = sum(manual.mapped('amount'))

        Day = self.env['retail.attendance.day'].sudo()
        days = Day.search([
            ('employee_id', '=', employee.id),
            ('date', '>=', date_from), ('date', '<=', date_to),
            ('state', 'in', ('absent', 'deduction')),
        ])
        rate = self._retail_rate(employee)
        days -= self.env['retail.deduction.waiver'].sudo().search(
            [('day_id', 'in', days.ids), ('state', '=', 'confirmed')]).day_id
        automatic_total = sum(day._retail_disciplinary_days() for day in days) * rate

        return manual_total + automatic_total

    def _retail_rate(self, employee):
        """The daily wage of the financial month this record's date falls in -- the same rate the
        payslip for that month converts every day-based figure at."""
        anchor = self.date or fields.Date.context_today(self)
        date_from, date_to = self.env['res.company']._retail_financial_month(anchor)
        version = employee.sudo().version_id
        return version._retail_cycle_daily_rate(date_from, date_to) if version else 0.0

    @api.depends('employee_id', 'date', 'reason_type')
    def _compute_disciplinary_room_left(self):
        for charge in self:
            if not charge.employee_id:
                charge.disciplinary_room_left = 0.0
                continue
            rate = charge._retail_rate(charge.employee_id)
            cap = DISCIPLINARY_MONTHLY_CAP_DAYS * rate
            used = charge._retail_disciplinary_total_this_cycle(charge.employee_id)
            charge.disciplinary_room_left = max(cap - used, 0.0)

    @api.depends('employee_id', 'date', 'reason_type', 'amount', 'charge_type')
    def _compute_disciplinary_above_cap(self):
        for charge in self:
            charge.disciplinary_above_cap = bool(
                charge.charge_type == 'deduction' and charge._retail_is_disciplinary()
                and charge.amount > charge.disciplinary_room_left + 0.005)

    @api.depends('reason_type', 'amount', 'charge_type', 'employee_id', 'date')
    def _compute_investigation_required(self):
        for charge in self:
            rate = charge._retail_rate(charge.employee_id) if charge.employee_id else 0.0
            threshold = DISCIPLINARY_INVESTIGATION_THRESHOLD_DAYS * rate
            charge.investigation_required = bool(
                charge.charge_type == 'deduction' and charge._retail_is_disciplinary()
                and threshold and charge.amount > threshold + 0.005)

    @api.depends('employee_id', 'date', 'reason_type', 'amount', 'charge_type', 'above_cap')
    def _compute_gm_required(self):
        for charge in self:
            # An HR officer's own advance: HR approving it would be the officer's colleagues
            # deciding for one of their own.
            charge.gm_required = bool(charge.charge_type == 'advance' and (
                charge.above_cap or charge._retail_employee_is_hr()))

    # The same dependencies as before, so the upgrade's recomputation reaches the entries still
    # open (migrations/19.0.1.45.0).
    @api.depends('employee_id', 'date', 'reason_type', 'amount', 'charge_type')
    def _compute_operations_required(self):
        self.operations_required = False

    def _retail_employee_is_hr(self):
        self.ensure_one()
        user = self.employee_id.sudo().user_id
        return bool(user) and user.has_group(self.HR_APPROVER)

    state = fields.Selection(
        [('draft', 'Draft'),
         ('to_approve', 'Awaiting approval'),
         ('approved', 'Approved'),
         ('posted', 'In a payslip'),
         ('refused', 'Refused')],
        default='draft', required=True, tracking=True, index=True)

    # ------------------------------------------------------------------ the approvals HR for
    # everything a branch submits; the General Manager as well above the advance cap. The Finance
    # pair is no longer asked for and is kept only so the approvals already given under the old
    # three-signature rule stay on the record.
    approved_hr_by = fields.Many2one('res.users', readonly=True, tracking=True)
    approved_hr_on = fields.Datetime(readonly=True)
    approved_finance_by = fields.Many2one('res.users', readonly=True, tracking=True)
    approved_finance_on = fields.Datetime(readonly=True)
    approved_gm_by = fields.Many2one('res.users', readonly=True, tracking=True)
    approved_gm_on = fields.Datetime(readonly=True)
    approved_operations_by = fields.Many2one(
        'res.users', string="Approved by the Operations Manager", readonly=True, tracking=True)
    approved_operations_on = fields.Datetime(
        string="Operations Manager Approved On", readonly=True)
    refusal_reason = fields.Text(tracking=True)
    # The Refuse button's condition: whether it is offered turns on who is looking.
    retail_may_refuse = fields.Boolean(compute='_compute_retail_may_refuse')

    # ------------------------------------------------------------------ partial staffing The roles
    # are being filled one at a time, starting with head office. So at any moment some of the three
    # approval levels may have nobody in them, and the chain has to say WHICH one it is waiting on.
    # The two bad alternatives are both worse than stopping: skipping an unstaffed level would
    # approve money nobody signed for, and failing with "you do not hold that role" tells the reader
    # nothing about why the request is stuck.
    approval_blocked_reason = fields.Text(
        compute='_compute_approval_blocked_reason',
        help="Which approval levels cannot proceed because nobody has been appointed to them yet.")
    approval_blocked = fields.Boolean(compute='_compute_approval_blocked_reason')

    # ------------------------------------------------------------------ the audit trail
    recorded_by = fields.Many2one(
        'res.users', readonly=True, default=lambda self: self.env.user, tracking=True,
        help="The accountant who entered this. Never changes, whatever happens to the record "
             "afterwards.")
    recorded_on = fields.Datetime(
        readonly=True, default=fields.Datetime.now,
        help="When it was entered, as distinct from the date it applies to.")
    payslip_id = fields.Many2one(
        'hr.payslip', readonly=True, ondelete='set null', copy=False, tracking=True, index=True,
        help="The payslip that carried this. Set when the payslip is confirmed.")
    # Somebody who left has no payslip after the last one: a deduction approved on them is taken off
    # their final settlement instead, which sets this when it is settled.
    final_settlement_id = fields.Many2one(
        'retail.final.settlement', string="Final Settlement", readonly=True,
        ondelete='restrict', copy=False, tracking=True, index='btree_not_null',
        help="The final settlement that took this deduction off what it paid the leaver.")

    @api.depends('violation_ids', 'penalty_days')
    def _compute_wage_derived(self):
        for charge in self:
            charge.wage_derived = bool(charge.violation_ids or charge.penalty_days > 0)

    def _retail_takes_days(self):
        """A penalty deduction: the one entry that may be recorded in days of pay."""
        self.ensure_one()
        return self.charge_type == 'deduction' and self._retail_is_disciplinary()

    @api.depends('charge_type', 'reason_type')
    def _compute_penalty_days(self):
        # Days left on an entry that stopped being a penalty would go on pricing its amount.
        for charge in self:
            if not charge._retail_takes_days():
                charge.penalty_days = 0.0

    @api.depends('penalty_days', 'employee_id', 'date', 'charge_type', 'reason_type')
    def _compute_amount(self):
        """A penalty in days: the days at the daily wage of the month the entry's date falls in,
        the rate the cap and the payslip read. Any other entry keeps the amount typed on it."""
        # Only for whoever reads the pay, or the server. The form recomputes this as the branch
        # too, whenever the employee or the date changes: priced as superuser, days slipped into
        # its own draft would come back as the daily wage; read as the branch, the days would be
        # refused, and its form with them.
        if not (self.env.su or self.env.user.has_groups(self._WAGE_AMOUNT_READERS)):
            return
        for charge in self:
            # Read and not depended on: once submitted, an entry keeps the amount it was signed
            # for, whatever the wage does afterwards.
            if charge.state != 'draft':
                continue
            if charge.penalty_days <= 0 or not charge._retail_takes_days():
                # A penalty in days changed to another kind of entry loses its days
                # (_compute_penalty_days), and on the form its amount with them: a figure worked
                # out from the daily wage left behind would sit on an entry that is no longer
                # wage-derived, where the branch reads it. HR types the new amount; a write that
                # comes without one is refused (write).
                if charge._retail_days_dropped():
                    charge.amount = 0.0
                continue
            rate = charge._retail_rate(charge.employee_id) if charge.employee_id else 0.0
            # No wage gives zero, which _check_amount refuses and says why.
            charge.amount = round(charge.penalty_days * rate, 2)

    def _add_precomputed_values(self, vals_list):
        # The Odoo build production and staging run fills each precomputed field by reading it as
        # the user creating the record, compute_sudo or not, and penalty_days is the wage readers'
        # alone: every deduction or advance created by anybody else was refused. Later builds read
        # it as superuser, which is why CI never saw it. Days not given are always none --
        # _compute_penalty_days only ever clears them -- so they are given as none, and nothing is
        # read for them.
        for vals in vals_list:
            vals.setdefault('penalty_days', 0.0)
        return super()._add_precomputed_values(vals_list)

    def _retail_days_dropped(self):
        """Whether this is a form of an entry priced from penalty days that it has just lost: the
        saved entry has days, the form, after a change of reason or type, none."""
        self.ensure_one()
        origin = self._origin
        return bool(origin) and origin != self and not self.penalty_days \
            and origin.sudo().penalty_days > 0

    def copy_data(self, default=None):
        # A duplicate keeps its days, and so its price and its being wage-derived. Not by
        # copy=True on the field: Odoo reads every copied field as whoever duplicates, and the
        # branch, which may not read the days, could no longer duplicate its own entries.
        vals_list = super().copy_data(default=default)
        default = default or {}
        for charge, values in zip(self, vals_list):
            days = charge.sudo().penalty_days
            if days and 'penalty_days' not in default:
                values['penalty_days'] = days
        return vals_list

    @api.depends_context('lang')
    @api.depends('penalty_days', 'amount', 'employee_id', 'date')
    def _compute_penalty_days_summary(self):
        for charge in self:
            days = charge.penalty_days
            if days <= 0 or charge.amount <= 0:
                charge.penalty_days_summary = False
                continue
            rate = charge._retail_rate(charge.employee_id) if charge.employee_id else 0.0
            # The rate the amount was worked out at: today's, unless the wage has moved since, and
            # then the one the amount itself carries.
            if abs(round(days * rate, 2) - charge.amount) > 0.005:
                rate = charge.amount / days
            charge.penalty_days_summary = _(
                "%(days)s day(s) × %(rate)s = %(amount)s",
                days="%g" % days, rate=_rate_text(rate), amount="%.2f" % charge.amount)

    @api.depends('penalty_days')
    def _compute_amount_from_days(self):
        for charge in self:
            charge.amount_from_days = charge.penalty_days > 0

    @api.depends('employee_id', 'charge_type', 'amount', 'wage_derived')
    def _compute_name(self):
        # Stored, so written once for everybody: in Arabic, the company's language, when it is
        # installed. The raw selection was English whatever the reader spoke.
        lang = self.env['res.lang']._get_code('ar_001') or self.env.lang
        labels = dict(self._fields['charge_type']._description_selection(
            self.with_context(lang=lang).env))
        for charge in self:
            kind = labels.get(charge.charge_type, '')
            # Without the amount when it is days of pay: the name is shown wherever the entry is
            # named, the penalty that raised it included.
            charge.name = "%s - %s" % (charge.employee_id.name or '', kind) \
                if charge.wage_derived \
                else "%s - %s - %.2f" % (charge.employee_id.name or '', kind, charge.amount or 0.0)

    @api.depends('repayment_ids.amount')
    def _compute_amount_repaid(self):
        for charge in self:
            charge.amount_repaid = sum(charge.repayment_ids.mapped('amount'))

    @api.depends('amount', 'installment_count', 'charge_type', 'employee_id')
    def _compute_installment(self):
        for charge in self:
            count = max(charge.installment_count or 1, 1)
            charge.installment_amount = round((charge.amount or 0.0) / count, 2)
            wage = charge.employee_id.sudo().version_id.wage or 0.0
            # Article 113's 10% is for an advance spread over instalments. One taken back whole in
            # its own month is that month's wage paid early, not a loan, and answers to the owner's
            # own 20% cap only.
            charge.installment_above_legal_share = bool(
                charge.charge_type == 'advance' and wage and count > 1
                and charge.installment_amount > wage * 0.10 + 0.005)

    def _retail_installment_due(self, date_to):
        """What this advance takes from the payslip ending on date_to: one instalment, and
        nothing before its first month has come. The last scheduled instalment takes whatever is
        left, so 1,000 in three is 333.33, 333.33 and 333.34 -- not three of 333.33 and a fourth
        month for the piastre."""
        self.ensure_one()
        start = self.first_deduction_date or self.date
        if self.charge_type != 'advance' or not start or start > date_to:
            return 0.0
        # Scheduled by the amount repaid, not by how many repayments there were: a month the net
        # floor took only part of an instalment would otherwise use up a whole slot, and the last
        # instalment would carry the whole shortfall, above Article 113's 10%. A short month now
        # makes the schedule a month longer instead.
        count = max(self.installment_count or 1, 1)
        if self.amount_repaid >= self.installment_amount * (count - 1) - 0.005:
            return round(self.residual, 2)
        return round(min(self.installment_amount, self.residual), 2)

    @api.constrains('installment_count')
    def _check_installment_count(self):
        for charge in self:
            if charge.charge_type == 'advance' and charge.installment_count < 1:
                raise ValidationError(_("An advance is recovered in at least one instalment."))

    @api.depends('amount', 'amount_repaid', 'charge_type')
    def _compute_residual(self):
        for charge in self:
            if charge.charge_type == 'advance':
                charge.residual = max(charge.amount - charge.amount_repaid, 0.0)
            else:
                charge.residual = 0.0
            charge.is_settled = charge.residual <= 0.0

    def _retail_cap_for(self, charge):
        """20% of the basic wage. One place, read by both computes."""
        basic = charge.employee_id.sudo().contract_wage or charge.employee_id.sudo().wage or 0.0
        return basic * self._advance_max_percent() / 100.0

    @api.depends('employee_id', 'amount', 'charge_type')
    def _compute_cap_amount(self):
        for charge in self:
            charge.cap_amount = self._retail_cap_for(charge)

    @api.depends('employee_id', 'amount', 'charge_type')
    def _compute_above_cap(self):
        for charge in self:
            cap = self._retail_cap_for(charge)
            charge.above_cap = bool(
                charge.charge_type == 'advance' and cap and charge.amount > cap + 0.005)

    @api.model
    def _advance_max_percent(self):
        raw = self.env['ir.config_parameter'].sudo().get_param(
            'ar_payroll.advance_max_percent')
        try:
            value = float(raw) if raw else DEFAULT_ADVANCE_MAX_PERCENT
        except (TypeError, ValueError):
            value = DEFAULT_ADVANCE_MAX_PERCENT
        return value if value > 0 else DEFAULT_ADVANCE_MAX_PERCENT

    @api.depends_context('lang')
    @api.depends('charge_type', 'date', 'employee_id')
    def _compute_policy_note(self):
        for charge in self:
            notes = []
            if charge.charge_type == 'advance' and charge.date:
                if charge.date.day < 15:
                    notes.append(_("requested before the 15th of the month"))
                hired = charge.employee_id.sudo().hire_date
                if hired and charge.date < hired + relativedelta(months=1):
                    notes.append(_("within the first month of work"))
            charge.policy_note = _(
                "Clause 28 of the work regulation: an advance is given after the 15th of the month "
                "and after the first month of work, or at the management's discretion. This one "
                "is %(what)s.", what=_(" and ").join(notes)) if notes else False

    @api.constrains('reason_type', 'uniform_ground', 'date', 'employee_id')
    def _check_uniform_ground(self):
        for charge in self.filtered(lambda c: c.reason_type == 'uniform'):
            if charge.charge_type != 'deduction':
                raise ValidationError(_("The uniform's cost is a deduction, not an advance."))
            if not charge.uniform_ground:
                raise ValidationError(_(
                    "Clause 22: the uniform's cost is charged only for neglect or damage, or for "
                    "leaving before three months of work. Choose which one applies."))
            hired = charge.employee_id.sudo().hire_date
            if charge.uniform_ground == 'left_early' and hired and charge.date \
                    and charge.date >= hired + relativedelta(months=3):
                raise ValidationError(_(
                    "%(employee)s joined on %(hired)s, more than three months before %(date)s, "
                    "so leaving is no ground to charge the uniform (clause 22).",
                    employee=charge.employee_id.name, hired=hired, date=charge.date))

    # ------------------------------------------------------------------ constraints

    @api.constrains('amount')
    def _check_amount(self):
        for charge in self:
            if charge.amount <= 0:
                # A penalty in days comes to zero when there is no wage to price it at, and that
                # is the thing to say.
                charge._check_penalty_days()
                raise ValidationError(_(
                    "The amount has to be more than zero. To cancel a charge, refuse it -- that "
                    "keeps the record and the reason, which a zero does not."))

    @api.constrains('penalty_days', 'charge_type', 'reason_type', 'employee_id', 'date')
    def _check_penalty_days(self):
        for charge in self:
            days = charge.penalty_days
            if not days:
                continue
            if days < 0:
                raise ValidationError(_("Days cannot be negative."))
            if not charge._retail_takes_days():
                raise ValidationError(_(
                    "Only a penalty is recorded in days of pay; any other deduction, and an "
                    "advance, is recorded as an amount."))
            if days > DISCIPLINARY_MONTHLY_CAP_DAYS + 0.001:
                raise ValidationError(_(
                    "%(days)s days is more than a penalty can be: Labour Law 14/2025 allows at "
                    "most five days' pay in penalties in a month.", days="%g" % days))
            if abs(days * 4 - round(days * 4)) > 0.001:
                raise ValidationError(_(
                    "Penalty days are counted in quarters of a day (0.25, 0.5, 0.75, 1, 1.25 and "
                    "so on), and %(days)s is not one of them.", days="%g" % days))
            # A draft only: a submitted entry keeps the amount it was signed for, wage or not.
            if charge.state == 'draft' and not (
                    charge.employee_id and charge._retail_rate(charge.employee_id)):
                raise ValidationError(_(
                    "%(employee)s has no basic wage on file, so %(days)s day(s) of pay cannot be "
                    "turned into an amount. Record the wage first.",
                    employee=charge.employee_id.name, days="%g" % days))

    @api.constrains('charge_type', 'employee_id', 'state')
    def _check_no_outstanding_advance(self):
        """No new advance while an earlier one is still being repaid.

        Checked against every advance that is not refused, including ones still awaiting approval:
        two requests in flight at once would each pass a check the other invalidates.
        """
        for charge in self.filtered(lambda c: c.charge_type == 'advance'
                                    and c.state != 'refused'):
            outstanding = self.search([
                ('id', '!=', charge.id),
                ('employee_id', '=', charge.employee_id.id),
                ('charge_type', '=', 'advance'),
                ('state', 'not in', ('refused',)),
                ('is_settled', '=', False),
            ], limit=1)
            if outstanding:
                raise ValidationError(_(
                    "%(employee)s still owes %(residual).2f on the advance recorded on "
                    "%(date)s.\n\nA new advance cannot be given until that one is repaid. If this "
                    "is meant to replace it, settle the old one first so the record shows what "
                    "actually happened.",
                    employee=charge.employee_id.name, residual=outstanding.residual,
                    date=outstanding.date))

    @api.constrains('amount', 'charge_type', 'employee_id', 'state')
    def _check_advance_cap(self):
        """An advance over the cap cannot simply be saved as approved -- it needs HR and the General Manager."""
        percent = self._advance_max_percent()
        for charge in self.filtered(lambda c: c.charge_type == 'advance'):
            if not charge.sudo().above_cap:
                continue
            if charge.state in ('approved', 'posted') and not charge._has_required_approvals():
                raise ValidationError(_(
                    "%(amount).2f is more than %(percent).0f%% of %(employee)s's basic wage."
                    "\n\nAn advance above the cap is allowed, but only with two approvals: HR "
                    "and the General Manager. Submit it for approval instead of approving it "
                    "directly.",
                    amount=charge.amount, percent=percent, employee=charge.employee_id.name))

    # ------------------------------------------------------------------ who is appointed

    HR_APPROVER = 'hr.group_hr_user'
    GM_APPROVER = 'ar_hr.group_ceo'
    OPS_APPROVER = 'ar_hr.group_operations_manager'

    def _retail_refresh_caps(self):
        """Work the cap flags out again from the wage and the month as they stand now.

        Both are stored, and neither can depend on what actually moves them: the wage sits on
        the contract, and the room left in the month on the other entries and the attendance
        days. Read as stored, an advance that went over the cap after a wage cut was approved by
        HR alone, and two penalties drafted side by side against one cap were both approved.

        A draft penalty in days is priced again too, at the daily wage as it stands when it is
        confirmed (_compute_amount); a submitted one keeps the amount it was signed for.
        """
        self.modified(['employee_id'])

    def _required_steps(self):
        """The approvals this charge needs, as (group, by_field): HR always, and the General
        Manager too for an advance above the cap or for a member of HR. A penalty is HR's alone
; the operations manager's step is only what an entry still flagged for
        him from before asks for (operations_required)."""
        self.ensure_one()
        steps = [(self.HR_APPROVER, 'approved_hr_by')]
        if self.sudo().gm_required:
            steps.append((self.GM_APPROVER, 'approved_gm_by'))
        elif self.sudo().operations_required:
            steps.append((self.OPS_APPROVER, 'approved_operations_by'))
        return steps

    def _retail_reads_wage(self):
        return self.env.su or self.env.user.has_groups(self._WAGE_DERIVED_READERS)

    def _retail_visible_steps(self):
        """_required_steps, as whoever is reading may be shown them. Whether the General Manager
        is asked is a yes/no against a day's pay or a fifth of the wage, so a branch is shown the
        HR step alone: a slot appearing on its own draft's amount bisected the wage."""
        steps = self._required_steps()
        return steps if self._retail_reads_wage() else steps[:1]

    @api.model
    def _role_is_staffed(self, xmlid):
        """Does anybody actually hold this role?

        Internal users only: the base 'Administrator' and the __system__ user are members of
        almost everything by construction, and counting them would report a role as staffed when
        no real person has been appointed to it.
        """
        group = self.env.ref(xmlid, raise_if_not_found=False)
        if not group:
            return False
        return bool(group.sudo().user_ids.filtered(
            lambda u: u.active and not u._is_system() and u.login != 'admin'))

    @api.depends_context('lang')
    @api.depends('state', 'gm_required', 'operations_required', 'charge_type', 'approved_hr_by',
                 'approved_gm_by', 'approved_operations_by')
    def _compute_approval_blocked_reason(self):
        labels = {
            self.HR_APPROVER: _("HR"),
            self.GM_APPROVER: _("General Manager"),
            self.OPS_APPROVER: _("Operations Manager"),
        }
        staffed = {x: self._role_is_staffed(x) for x in labels}
        for charge in self:
            missing = []
            if charge.state == 'to_approve':
                for xmlid, by_field in charge._retail_visible_steps():
                    if not charge[by_field] and not staffed[xmlid]:
                        missing.append(labels[xmlid])
            charge.approval_blocked = bool(missing)
            charge.approval_blocked_reason = _(
                "Waiting for somebody to be appointed as: %(roles)s.\n\n"
                "This request is not stuck by mistake and it has not been skipped -- the level "
                "simply has nobody in it yet. It will move as soon as the role is filled.",
                roles="، ".join(missing)) if missing else False

    def _has_required_approvals(self):
        self.ensure_one()
        return all(self[by_field] for _group, by_field in self._required_steps())

    # ------------------------------------------------------------------ the workflow

    RECORDER_GROUPS = ('ar_payroll.group_branch_accountant', 'hr.group_hr_user')

    def _check_recorder(self):
        if not any(self.env.user.has_group(group) for group in self.RECORDER_GROUPS):
            raise UserError(_(
                "Deductions and advances are submitted by the branch accountant, or "
                "entered by HR."))

    def _retail_move(self, values):
        """Write a step of the workflow. The only way the state and the signatures move.

        sudo, because every caller has just checked who is pressing; write lets these fields
        through for env.su alone. A context key used to open that door, and a client sends any
        context it likes, so a branch could approve its own draft in one call. sudo keeps the
        user, so the chatter still names who did it.
        """
        return self.sudo().write(values)

    def _retail_check_disciplinary_room(self):
        """Refuse a penalty that no longer fits the month's five-day cap, read as of now.

        Whoever may not read the wage is told it does not fit, never by how much: the room left
        is a share of the wage, and printed in the refusal it was the wage, one try away.
        """
        for charge in self.filtered(lambda c: c.charge_type == 'deduction'
                                    and c._retail_is_disciplinary()):
            if not charge.sudo().disciplinary_above_cap:
                continue
            if self.env.user.has_groups(self._WAGE_AMOUNT_READERS):
                raise UserError(_(
                    "%(name)s cannot be confirmed: Labour Law 14/2025 caps disciplinary "
                    "deductions at five days' wage a month, and only %(room).2f is left of "
                    "it for %(employee)s this month. Lower the amount to fit, or record the "
                    "rest once next month's room opens.",
                    name=charge.name or _("This entry"),
                    room=charge.sudo().disciplinary_room_left, employee=charge.employee_id.name))
            raise UserError(_(
                "%(name)s cannot be confirmed: it would take %(employee)s past the five days' "
                "wage Labour Law 14/2025 allows in penalties this month. Lower the amount or "
                "record it next month; HR can tell you what still fits.",
                name=charge.name or _("This entry"), employee=charge.employee_id.name))

    def _retail_check_investigation(self):
        for charge in self:
            if charge.charge_type == 'deduction' and charge._retail_is_disciplinary() \
                    and charge.sudo().investigation_required \
                    and not (charge.investigation_note or '').strip():
                raise UserError(_(
                    "%(name)s is over one day's wage, so it needs the written investigation "
                    "before it can be confirmed -- what was investigated and found, in the "
                    "words the employee was told. Below one day, an oral warning is enough "
                    "and this is not asked for.", name=charge.name or _("This entry")))

    def action_confirm(self):
        """Submit the charge.

        From a branch it always waits for HR. Entered by an HR officer, it is HR's own approval
        already, so it takes effect at once -- unless it is an advance above the cap or a penalty
        of more than a day's pay, which then waits for the General Manager.
        """
        return self._retail_confirm()

    def _retail_confirm(self):
        """action_confirm, for a violation's penalty as well: the HR officer approving the
        violation signs its deduction here."""
        self._check_recorder()
        if any(charge.state != 'draft' for charge in self):
            raise UserError(_("Only a draft charge can be confirmed."))
        self._retail_refresh_caps()
        # Every check and message here that turns on the wage is for those who may read it. For
        # a branch, a refusal or a chatter line that came and went with the amount typed on its
        # own draft was the daily rate, bisected by confirm and reset; HR meets the same checks
        # when it approves (_approve_step), and the branch hears the outcome from HR.
        reads_wage = self._retail_reads_wage()
        if reads_wage:
            self._retail_check_disciplinary_room()
            self._retail_check_investigation()
        user = self.env.user
        is_hr = user.has_group(self.HR_APPROVER) and user._retail_decides_hr_work()
        for charge in self:
            # An HR officer entering his own advance or deduction does not sign for it: another
            # officer does.
            if is_hr and not charge._retail_is_own():
                charge._retail_move({'approved_hr_by': self.env.uid,
                                         'approved_hr_on': fields.Datetime.now()})
            if charge._has_required_approvals():
                charge._retail_move({'state': 'approved'})
                continue
            charge._retail_move({'state': 'to_approve'})
            if not reads_wage:
                charge.message_post(body=_("Submitted by the branch accountant; waiting for HR to "
                                           "approve it."))
            elif charge.charge_type == 'advance' and charge.sudo().above_cap:
                charge.message_post(body=_(
                    "Above the %(percent).0f%% cap, so it needs approval from HR and the General "
                    "Manager.", percent=self._advance_max_percent()))
            elif charge.charge_type == 'advance' and charge.sudo().gm_required:
                charge.message_post(body=_(
                    "An advance for a member of HR, so it needs approval from another HR officer "
                    "and the General Manager."))
            elif charge._retail_is_own():
                charge.message_post(body=_("Your own entry; another HR officer approves it."))
            else:
                charge.message_post(body=_("Submitted by the branch accountant; waiting for HR to "
                                           "approve it."))
        return True

    def _retail_is_own(self):
        """Whether this entry is against the person pressing the button. Nobody signs for their
        own advance or deduction, whatever role they hold."""
        self.ensure_one()
        return not self.env.su and self.employee_id.sudo().user_id == self.env.user

    def _retail_holds(self, group):
        """Whether the current user signs for `group`. The watch-only owner holds the CEO group
        to read what the General Manager reads, not to sign for him."""
        if group == self.GM_APPROVER:
            return self.env.su or self.env.user._retail_is_gm_approver()
        if group == self.OPS_APPROVER:
            return self.env.su or (self.env.user.has_group(group)
                                   and not self.env.user._retail_is_watch_only())
        if group == self.HR_APPROVER:
            # HR signs as one who decides HR's work: somebody holding HR's group only to watch
            # (the owner, the CCO) signs nothing, as for wages, payslips and settlements.
            user = self.env.user
            return self.env.su or (user.has_group(group) and user._retail_decides_hr_work())
        return self.env.su or self.env.user.has_group(group)

    def _retail_may_decide(self):
        """HR and the General Manager decide any entry; the operations manager only those waiting
        on his own signature."""
        if self._retail_holds(self.HR_APPROVER) or self._retail_holds(self.GM_APPROVER):
            return True
        return self._retail_holds(self.OPS_APPROVER) and self._retail_waits_on_operations()

    def _retail_waits_on_operations(self):
        """Every entry is with HR and still lacks the operations manager's signature. Once it is
        decided his part is over: an approved deduction may be one the General Manager decided on
        its violation, and refusing or reopening it overturned him."""
        return bool(self) and all(
            charge.state == 'to_approve' and charge.sudo().operations_required
            and not charge.sudo().approved_operations_by
            and 'approved_operations_by' in [by for _group, by in charge._required_steps()]
            for charge in self)

    def _retail_is_operations_only(self):
        """The operations manager, holding none of the roles that record or decide any entry."""
        user = self.env.user
        return not self.env.su and user.has_group(self.OPS_APPROVER)             and not self._retail_holds(self.HR_APPROVER)             and not self._retail_holds(self.GM_APPROVER)             and not any(user.has_group(group) for group in self.RECORDER_GROUPS)

    @api.depends_context('uid')
    @api.depends('state', 'operations_required', 'approved_operations_by')
    def _compute_retail_may_refuse(self):
        for charge in self:
            charge.retail_may_refuse = charge.state in ('to_approve', 'approved')                 and charge._retail_may_decide()

    def _approve_step(self, group, by_field, on_field, label):
        if not self._retail_holds(group):
            # Two different situations wear the same error otherwise: "somebody else holds this
            # role" and "nobody holds it at all". The second is the one that will happen daily
            # while the roles are being filled in, and it is not the approver's mistake.
            if not self._role_is_staffed(group):
                raise UserError(_(
                    "Nobody has been appointed as %(label)s yet, so this level cannot be "
                    "approved.\n\nThe request stays where it is until the role is filled. It "
                    "has not been skipped and nothing is wrong with it.", label=label))
            raise UserError(_(
                "This step is approved by %(label)s, and you do not hold that role.", label=label))
        if any(charge.state != 'to_approve' for charge in self):
            raise UserError(_("Only a charge awaiting approval can be approved."))
        # The caps as of now: the wage may have been cut, or another penalty approved, since the
        # entry was submitted -- and what it needs is decided by them.
        self._retail_refresh_caps()
        self._retail_check_disciplinary_room()
        self._retail_check_investigation()
        for charge in self:
            if charge._retail_is_own():
                raise UserError(_(
                    "%(name)s is against you, so somebody else approves it.",
                    name=charge.name or _("This entry")))
            if by_field not in [by for _group, by in charge._required_steps()]:
                raise UserError(_("%(name)s does not wait for %(label)s.",
                                  name=charge.name or _("This entry"), label=label))
            if by_field == 'approved_hr_by' and charge.recorded_by == self.env.user:
                raise UserError(_(
                    "You recorded this charge yourself, so another HR officer has to approve it."))
            charge._retail_move({by_field: self.env.uid, on_field: fields.Datetime.now()})
            if charge._has_required_approvals():
                charge._retail_move({'state': 'approved'})
            elif by_field == 'approved_hr_by':
                # Said here rather than when the branch submitted it: see _retail_confirm.
                if charge.sudo().operations_required:
                    charge.message_post(body=_(
                        "Approved by HR; it also needs the Operations Manager's approval."))
                else:
                    charge.message_post(body=_(
                        "Approved by HR; it also needs the General Manager's approval."))
        return True

    def action_approve_hr(self):
        return self._approve_step(self.HR_APPROVER, 'approved_hr_by', 'approved_hr_on',
                                  _("HR"))

    def action_approve_gm(self):
        return self._approve_step(self.GM_APPROVER, 'approved_gm_by', 'approved_gm_on',
                                  _("the General Manager"))

    def action_approve_operations(self):
        return self._approve_step(self.OPS_APPROVER, 'approved_operations_by',
                                  'approved_operations_on', _("the Operations Manager"))

    def action_refuse(self):
        if not self._retail_may_decide():
            raise UserError(_(
                "A charge is refused by HR or the General Manager, or by the Operations Manager "
                "when it waits for him."))
        for charge in self:
            if charge.state == 'posted':
                raise UserError(_(
                    "This charge has already been carried by a payslip, so it cannot be refused. "
                    "Record a correcting entry instead, so both stay visible."))
            charge._retail_check_not_partly_repaid()
            # Refusing one's own deduction takes it off one's own pay, as approving it would
            # sign for it: somebody else decides it.
            if charge._retail_is_own():
                raise UserError(_(
                    "%(name)s is against you, so somebody else refuses it.",
                    name=charge.name or _("This entry")))
            if not (charge.refusal_reason or '').strip():
                raise UserError(_(
                    "Write the reason for refusing before refusing. The employee will ask."))
            charge._retail_move({'state': 'refused'})
        return True

    def action_reset_to_draft(self):
        """Back to draft, every signature spent. The branch reopens what it has not had decided
        yet; an approved or refused entry is reopened by HR or the General Manager, who decide."""
        may_approve = self._retail_may_decide()
        if not may_approve:
            self._check_recorder()
        for charge in self:
            if charge.state == 'posted':
                raise UserError(_(
                    "This charge has already been carried by a payslip and cannot be reopened."))
            charge._retail_check_not_partly_repaid()
            if charge.state in ('approved', 'refused') and not may_approve:
                raise UserError(_("An approved entry is reopened by HR or the General Manager."))
            charge._retail_move({'state': 'draft'})
        return True

    def _retail_partly_repaid(self):
        """An advance some payslip has already taken an instalment of. It stays 'approved' until
        its last instalment, yet from the first one it is as settled as a posted entry: the
        repayments hang on it and the General Manager signed for this amount."""
        self.ensure_one()
        return self.charge_type == 'advance' and bool(self.sudo().repayment_ids)

    def _retail_check_not_partly_repaid(self):
        """Refused or reopened between instalments, a 9,000 advance with 3,000 repaid dropped out
        of every payslip and the final settlement, so the 6,000 left was never recovered; reopened,
        its amount could be lowered to what was repaid and approved again by HR alone, past the
        General Manager."""
        for charge in self:
            if charge._retail_partly_repaid():
                raise UserError(_(
                    "Part of this advance has already been recovered through payslips, so it "
                    "cannot be refused or reopened. Let it run to its end, or record a "
                    "correcting entry, so the repayments stay visible."))

    # ------------------------------------------------------------------ audit

    _RETAIL_DECISION_FIELDS = ('approved_hr_by', 'approved_hr_on', 'approved_gm_by',
                                   'approved_gm_on', 'approved_operations_by',
                                   'approved_operations_on', 'approved_finance_by',
                                   'approved_finance_on')

    @api.model_create_multi
    def create(self, vals_list):
        if not self.env.su:
            for values in vals_list:
                if values.get('state', 'draft') != 'draft' or any(
                        values.get(name) for name in self._RETAIL_DECISION_FIELDS):
                    raise UserError(_(
                        "A deduction or an advance is recorded as a draft and then confirmed; "
                        "its approvals are given with the buttons."))
        for values in vals_list:
            # Stamped rather than defaulted, so an import or an API call cannot supply its own
            # author. Who entered a deduction is the first thing anybody asks about it.
            values['recorded_by'] = self.env.uid
            values['recorded_on'] = fields.Datetime.now()
        charges = super().create(vals_list)
        charges.employee_id._retail_check_no_settled_final(_("a deduction or an advance"))
        for charge in charges:
            charge.message_post(body=_(
                "Recorded by %(who)s: %(kind)s of %(amount).2f. Reason: %(reason)s",
                who=self.env.user.name,
                kind=dict(self._fields['charge_type'].selection).get(charge.charge_type, ''),
                amount=charge.amount, reason=charge.reason or ''))
        return charges

    _RETAIL_SIGNED_FIELDS = {'amount', 'employee_id', 'charge_type', 'reason_type', 'date',
                                 'installment_count', 'first_deduction_date', 'penalty_days'}

    _RETAIL_CHATTER_FIELDS = {'message_ids', 'message_follower_ids', 'activity_ids',
                                  'message_main_attachment_id'}

    def write(self, values):
        # The audit fields are the record's own history and are never rewritten, whatever route
        # the write arrives by.
        for protected in ('recorded_by', 'recorded_on'):
            values.pop(protected, None)
        # The state and the approvals move only through the buttons, which check who is pressing
        # them and what the entry needs, then write as sudo. A branch has write access to its own
        # drafts, so written straight they were one RPC call away: a draft created already
        # approved, an own draft posted, an approved entry sent back to draft with HR's signature
        # still on it. Nothing in the context counts: the client chooses it.
        if not self.env.su and set(values) & ({'state'} | set(self._RETAIL_DECISION_FIELDS)):
            raise UserError(_(
                "A deduction or an advance moves from draft to approved through its buttons, "
                "which check who signs it."))
        # His write access is there for the refusal reason on what waits for him, and nothing
        # else: the rule lets him write every entry he reads, drafts and decided ones included.
        if self._retail_is_operations_only():
            allowed = set(self._RETAIL_CHATTER_FIELDS)
            if self._retail_waits_on_operations():
                allowed.add('refusal_reason')
            if set(values) - allowed:
                raise UserError(_(
                    "The Operations Manager approves or refuses a penalty waiting for him, and "
                    "writes the reason when refusing; changing an entry is for HR or the branch "
                    "accountant."))
        may_approve = self.env.su or self._retail_may_decide()
        # The signatures were given for this amount, this employee and this kind of entry. Edited
        # after them -- even by HR, even by the General Manager -- the payslip carried a figure
        # nobody approved, under the signatures of those who approved another one.
        signed = self.filtered(lambda c: c.state in ('to_approve', 'approved'))
        if signed and not self.env.su and set(values) & self._RETAIL_SIGNED_FIELDS:
            raise UserError(_(
                "%(name)s has been submitted for approval, so what it says can no longer change. "
                "Send it back to draft to change it; it is then approved again.",
                name=signed[0].name))
        if values.get('state') == 'draft':
            # Back to draft is a new submission, and every signature on it is spent.
            values.update(dict.fromkeys(self._RETAIL_DECISION_FIELDS, False))
        # Once it is with HR or decided, the branch changes nothing on it: the form hid the fields
        # only for a posted entry, so an approved deduction's amount, employee or reason could be
        # changed after HR signed it, and the payslip took the new figure. Sending it back to
        # draft is the way to change it, and HR then approves it again.
        decided = self.filtered(lambda c: c.state in ('to_approve', 'approved', 'refused'))
        if decided and not may_approve and values.get('state') != 'draft' \
                and set(values) - self._RETAIL_CHATTER_FIELDS - {'state', 'refusal_reason'}:
            raise UserError(_(
                "%(name)s is with HR or already decided. Send it back to draft to change it; it "
                "is then approved again.", name=decided[0].name))
        # An advance partly repaid is frozen as a posted entry is: lowered to what was repaid, or
        # given more instalments, its schedule no longer matches the money the payslips already
        # took, and nobody signed for the new figure.
        posted = self.filtered(lambda c: c.state == 'posted' or c._retail_partly_repaid())
        if posted and set(values) - {'amount_repaid', 'residual', 'is_settled', 'state',
                                     'payslip_id', 'final_settlement_id', 'message_ids',
                                     'message_follower_ids', 'activity_ids'}:
            raise UserError(_(
                "%(name)s has already been carried by a payslip and cannot be edited. Record a "
                "correcting entry instead.", name=posted[0].name))
        # A penalty in days changed to another kind of entry loses its days, and the amount they
        # were priced at cannot stay behind on it, wage-derived and no longer marked so: the
        # change comes with the entry's own amount, as the form asks for it.
        priced = self.browse()
        if {'reason_type', 'charge_type'} & set(values) and 'amount' not in values:
            priced = self.filtered(lambda c: c.sudo().penalty_days > 0)
        result = super().write(values)
        dropped = priced.filtered(lambda c: not c.sudo().penalty_days)
        if dropped:
            raise UserError(_(
                "%(name)s was priced from penalty days, and only a penalty is recorded in days. "
                "Changed to another kind of entry, it needs an amount of its own: type its "
                "amount with the change.", name=dropped[0].name))
        return result
