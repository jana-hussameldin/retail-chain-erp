import contextvars
import json
from collections import defaultdict

import babel.dates

from odoo import _, api, fields, models
from odoo.addons.ar_attendance.models.retail_attendance_day_escalation import (
    SPLIT_BALANCE_FROM)
from odoo.exceptions import UserError, ValidationError
from odoo.tools.misc import formatLang

from .retail_payroll_law import (
    PENALTY_MONTHLY_CAP_DAYS,
    lump_sum_income_tax, monthly_income_tax, monthly_income_tax_grossed_up,
)
from .hr_payroll_structure import FIGURE_OF_CODE, POSITIVE_CODES
from .hr_version import PAYROLL_MONTH_DAYS

# A payslip in one of these is still being worked on; every other state is a month that was
# decided, and its figures are what it recorded rather than what its sources say today.
OPEN_STATES = ('draft', 'verify')

# Set only while one of OCA's own state steps runs -- compute, confirm, back to draft, cancel,
# refund. A payslip's state moves there and nowhere else. Not a context key: a client sends any
# context it likes over RPC, and a ContextVar is reachable from Python only.
_STATE_STEP = contextvars.ContextVar('retail_payslip_state_step', default=False)

# Figures a payslip records at confirmation that payslips confirmed before they existed lack,
# with what they were on those payslips.
FIGURES_ADDED_SINCE = {
    'retail_motammem_minutes': 0, 'retail_motammem_amount': 0.0,
    'retail_incentive_amount': 0.0, 'retail_manual_day_days': 0.0,
    'retail_manual_day_amount': 0.0, 'retail_manual_day_brought': 0.0,
    'retail_manual_day_carried': 0.0}

# What the salary statement says of an attendance day, kept with those figures.
STATEMENT_DAY_FIELDS = (
    'state', 'deduction_days', 'deduction_step', 'hr_decision', 'hr_decision_reason',
    'late_minutes', 'early_leave_minutes', 'missing_punch', 'motammem_minutes',
    'permission_used', 'permission_minutes_charged', 'permission_requested')

# The disciplinary reasons a recorded deduction can carry -- inside the Article 143 cap. Till
# shortages and damaged goods are recovery, not punishment, and sit outside it.
from .retail_salary_charge import DISCIPLINARY_REASON_TYPES


class HrPayslip(models.Model):
    """The Retail Chain payslip: every figure worked out here, from the employee's own file and the
    month's own records, and the salary rules only place them.

    THE CHAIN, FROM THE EMPLOYEE TO THE NET
    ---------------------------------------
    The employee's file carries the wage, the contract start, the contract type, the insurance
    status and the insurance wage. The payslip reads them, the one fixed structure places them,
    and nothing on the payslip is chosen by hand except the two things the owner asked to keep
    flexible: whether this month is insured (insurance starts some time after hiring) and the
    manual additions and deductions, each with its reason.

    EACH MONTH STANDS ALONE
    -----------------------
    Every figure is read from the payslip's own 21st-to-20th window and nothing carries over from
    the month before -- except the next instalment of an advance, which is scheduled on purpose.

    THE HOLE OCA LEAVES OPEN
    ------------------------
    OCA's action_payslip_done computes and moves to done with no validation at all. A payslip with
    no contract start, no structure or no rules would still take a reference number and sit in
    every report as a settled month worth zero. Confirming is refused here instead, naming what is
    missing. Deliberately a subclass in our own module rather than an edit to OCA's file.
    """
    _inherit = 'hr.payslip'
    # Its «الفروع» side panel lists every branch (ar_hr, retail_branch_panel).
    _retail_branch_panel_fields = ('retail_department_id',)

    # ONE SETTLED PAYSLIP PER PERSON PER CYCLE -- THE HALF POSTGRES HAS TO HOLD
    # _retail_check_payable already refuses to confirm a payslip when the employee has any other
    # non-cancelled one for the same date_from, and names them. That covers the case somebody can
    # see. It cannot cover the one nobody sees: two transactions confirming at the same moment each
    # SELECT before the other COMMITs, both find nothing, and both succeed. The monthly report adds
    # up confirmed payslips, so that pays the month twice. A plain UNIQUE (employee_id, date_from)
    # would be wrong -- drafts and refunds legitimately repeat. Only a SETTLED, non-refund month may
    # not, which is a partial index, so UniqueIndex with a WHERE rather than Constraint (which can
    # only ADD CONSTRAINT, and a table constraint cannot be partial).
    _one_settled_payslip_per_cycle = models.UniqueIndex(
        "(employee_id, date_from) WHERE state IN ('done', 'paid') AND credit_note IS NOT TRUE",
        "This month is already settled for this employee. A second payslip for the same "
        "21st-to-20th cycle cannot be confirmed -- cancel the first one before confirming "
        "another.",
    )
    # Every payslip screen and check asks "this employee, this cycle", and the partial index above
    # only covers settled months.
    _employee_cycle_idx = models.Index("(employee_id, date_from)")

    # OCA defaults these to the calendar month. Retail Chain's financial month runs the 21st to
    # the 20th, the same window the monthly close, the permission reset, the forgotten-punch counter
    # and both dashboards use.
    date_from = fields.Date(
        default=lambda self: self.env.company._retail_financial_month()[0])
    date_to = fields.Date(
        default=lambda self: self.env.company._retail_financial_month()[1])
    # OCA leaves this in English and unlabelled for what it is.
    compute_date = fields.Date(string="Computed On")

    retail_currency_id = fields.Many2one(
        'res.currency', related='company_id.currency_id', readonly=True,
        help="hr.payslip carries a company but no currency of its own, and Monetary needs one.")

    # ------------------------------------------------------------------ read from the employee

    # Read-only, at the owner's instruction: a payslip reads the contract type from the employee's
    # own file and never sets it.
    retail_contract_type_id = fields.Many2one(
        'hr.contract.type', string="Contract Type",
        compute='_compute_retail_contract_type', store=True,
        help="Taken from the employee's own file. Set it there, in the Employees app -- this "
             "field only ever reads it.")

    retail_insured = fields.Boolean(
        string="Insured This Month", compute='_compute_retail_insurance_inputs', store=True,
        readonly=False, tracking=True,
        help="Taken from the employee's file when the payslip is made. Can be changed on this "
             "payslip while it is open: insurance often starts some time after hiring, and the "
             "month it starts in is decided here.")
    retail_insurance_wage = fields.Monetary(
        string="Insurance Wage", compute='_compute_retail_insurance_inputs', store=True,
        readonly=False, currency_field='retail_currency_id', tracking=True,
        help="The wage the employee is registered on with Social Insurance, from their file. Can "
             "be corrected on this payslip while it is open.")

    @api.depends('contract_id.contract_type_id', 'employee_id')
    def _compute_retail_contract_type(self):
        for payslip in self:
            payslip.retail_contract_type_id = (
                payslip.contract_id.contract_type_id
                or payslip.employee_id.sudo().version_id.contract_type_id)

    @api.depends('employee_id', 'contract_id')
    def _compute_retail_insurance_inputs(self):
        for payslip in self:
            employee = payslip.employee_id.sudo()
            payslip.retail_insured = employee.retail_insurance_status == 'insured'
            payslip.retail_insurance_wage = (
                payslip.contract_id.sudo().retail_insurance_wage
                or employee.version_id.retail_insurance_wage)

    # ------------------------------------------------------------------ the month's records

    retail_charge_ids = fields.Many2many(
        'retail.salary.charge', string="Recorded Deductions",
        compute='_compute_retail_charges',
        help="Deductions the branch accountant recorded against this employee inside this "
             "payslip's month and had approved. Advances are recovered separately, by instalment.")
    retail_charge_total = fields.Monetary(
        string="Recorded Deductions Total", compute='_compute_retail_charges',
        currency_field='retail_currency_id')
    retail_advance_ids = fields.Many2many(
        'retail.salary.charge', string="Advances Being Repaid",
        compute='_compute_retail_charges',
        help="Approved advances with an instalment falling due in this month.")

    @api.depends('employee_id', 'date_from', 'date_to', 'state')
    def _compute_retail_charges(self):
        """`approved` only -- an entry waiting on a signature must not come out of somebody's pay
        while the answer is still open. Once the payslip is decided, the entries it carried: the
        approved ones have moved to posted by then and would no longer be found."""
        Charge = self.env['retail.salary.charge'].sudo()
        Repayment = self.env['retail.advance.repayment'].sudo()
        for payslip in self:
            charges = advances = Charge.browse()
            if payslip.state not in OPEN_STATES and payslip.id:
                charges = Charge.search([('payslip_id', '=', payslip.id),
                                         ('charge_type', '=', 'deduction')])
                advances = Repayment.search([('payslip_id', '=', payslip.id)]).advance_id
            elif payslip.employee_id and payslip.date_from and payslip.date_to:
                charges = payslip._retail_with_missed(Charge.search([
                    ('employee_id', '=', payslip.employee_id.id),
                    ('charge_type', '=', 'deduction'),
                    ('state', '=', 'approved'),
                    ('date', '<=', payslip.date_to),
                ]), 'date')
                advances = Charge.search([
                    ('employee_id', '=', payslip.employee_id.id),
                    ('charge_type', '=', 'advance'),
                    ('state', '=', 'approved'),
                    ('residual', '>', 0),
                ]).filtered(lambda a: a._retail_installment_due(payslip.date_to) > 0)
            payslip.retail_charge_ids = charges
            payslip.retail_charge_total = sum(charges.mapped('amount'))
            payslip.retail_advance_ids = advances

    retail_overtime_hours = fields.Float(
        string="Approved Overtime Hours", digits=(16, 2),
        compute='_compute_retail_overtime',
        help="Overtime inside this month that the General Manager has approved. "
             "Hours still waiting for him are NOT counted.")
    retail_overtime_amount = fields.Monetary(
        string="Approved Overtime Pay", currency_field='retail_currency_id',
        compute='_compute_retail_overtime')

    @api.depends('employee_id', 'date_from', 'date_to', 'state', 'retail_confirmed_figures')
    def _compute_retail_overtime(self):
        names = ('retail_overtime_hours', 'retail_overtime_amount')
        for payslip in self:
            if payslip.state in OPEN_STATES:
                payslip.update(payslip._retail_live_overtime())
            else:
                payslip.update(payslip._retail_settled_figures(
                    names, payslip._retail_live_overtime))

    def _retail_live_overtime(self):
        records = self._retail_overtime_records()
        return {'retail_overtime_hours': sum(records.mapped('retail_overtime_hours')),
                'retail_overtime_amount': sum(records.mapped('retail_overtime_amount'))}

    def _retail_overtime_records(self):
        """`approved` and nothing else: anything before it waits for the General Manager to say
        it is paid. Never paid by a payslip yet, and, like the deductions and the journeys, an
        earlier month's overtime approved after that month's payslip was confirmed is carried by
        this one."""
        self.ensure_one()
        records = self.env['hr.attendance'].sudo()
        if not (self.employee_id and self.date_from and self.date_to):
            return records
        return self._retail_with_missed(records.search([
            ('employee_id', '=', self.employee_id.id),
            ('retail_overtime_state', '=', 'approved'),
            ('retail_payslip_id', '=', False),
            ('retail_shift_day', '<=', self.date_to),
        ]), 'retail_shift_day')

    retail_travel_ids = fields.Many2many(
        'retail.travel.allowance.request', string="Travel and Transfer Allowances",
        compute='_compute_retail_travel',
        help="Approved travel and branch-transfer allowances whose journey ended inside this "
             "month and which have not been paid yet.")
    retail_travel_total = fields.Monetary(
        string="Travel and Transfer Total", currency_field='retail_currency_id',
        compute='_compute_retail_travel')

    @api.depends('employee_id', 'date_from', 'date_to', 'state')
    def _compute_retail_travel(self):
        """`approved` only, never `paid` -- a request HR already disbursed by hand must not be
        carried again. Matched on the journey's end: a trip is paid in the month it finished.
        Once the payslip is decided, the requests it paid itself."""
        Request = self.env['retail.travel.allowance.request'].sudo()
        for payslip in self:
            requests = Request.browse()
            if payslip.state not in OPEN_STATES and payslip.id:
                requests = Request.search([('payslip_id', '=', payslip.id)])
            elif payslip.employee_id and payslip.date_from and payslip.date_to:
                requests = payslip._retail_with_missed(Request.search([
                    ('employee_id', '=', payslip.employee_id.id),
                    ('state', '=', 'approved'),
                    ('date_to', '<=', payslip.date_to),
                ]), 'date_to')
            payslip.retail_travel_ids = requests
            payslip.retail_travel_total = sum(requests.mapped('total_amount'))

    def _retail_with_missed(self, records, date_field):
        """`records` dated inside this month, plus those dated in an earlier month this person
        was already paid for -- approved after that payslip was confirmed, so no payslip ever
        carried them. An earlier month nobody has settled yet keeps its own items: its payslip
        carries them, and this one would carry them twice."""
        self.ensure_one()
        earlier = records.filtered(lambda r: r[date_field] < self.date_from)
        if not earlier:
            return records
        settled = self.sudo().search([
            ('employee_id', '=', self.employee_id.id), ('state', 'in', ('done', 'paid')),
            ('credit_note', '=', False), ('id', '!=', self._origin.id or 0),
            ('date_from', '<', self.date_from),
            ('date_to', '>=', min(earlier.mapped(date_field))),
        ])
        missed = earlier.filtered(lambda r: any(
            p.date_from <= r[date_field] <= p.date_to for p in settled))
        return (records - earlier) | missed

    retail_adjustment_ids = fields.One2many(
        'retail.payslip.adjustment', 'payslip_id', string="Manual Adjustments")

    # ------------------------------------------------------------------ the figures

    retail_cycle_working_days = fields.Integer(
        string="Days in the Payroll Month", compute='_compute_retail_pay',
        help="Always 30: the wage is paid over a 30-day month whatever the month's length. The "
             "monthly wage divided by this is the daily wage.")
    # The branch on the payslips list, stored so the payslips filter and group by it: the branch the
    # employee ended the payslip's month in, as the attendance of that month is filed, not the one
    # they are in today.
    retail_department_id = fields.Many2one(
        'hr.department', string="Branch", compute='_compute_retail_department_id',
        store=True, index=True, readonly=True)

    @api.depends('employee_id', 'date_to', 'employee_id.department_id',
                 'employee_id.retail_transfer_ids.applied',
                 'employee_id.retail_transfer_ids.date',
                 'employee_id.retail_transfer_ids.filed_from')
    def _compute_retail_department_id(self):
        for payslip in self:
            employee = payslip.employee_id.sudo()
            payslip.retail_department_id = (
                employee._retail_filed_department_on(payslip.date_to) if payslip.date_to
                else employee.department_id) if employee else False
    retail_paid_working_days = fields.Integer(
        string="Days Paid", compute='_compute_retail_pay',
        help="Of the 30, the days paid: 30 for a whole month, and for a month the employee "
             "joined or left inside, the calendar days employed, Fridays included.")
    retail_daily_rate = fields.Float(
        string="Daily Wage", digits=(16, 4), compute='_compute_retail_pay')
    retail_basic_amount = fields.Monetary(
        string="Basic Wage", compute='_compute_retail_pay',
        currency_field='retail_currency_id')
    retail_transport_amount = fields.Monetary(
        string="Transport and Travel", compute='_compute_retail_pay',
        currency_field='retail_currency_id')
    # The fixed allowance is paid for the days of the month the person was employed, so a joiner or
    # a leaver gets allowance / days in the month x days employed.
    retail_transport_allowance_amount = fields.Monetary(
        string="Transport Allowance Paid", compute='_compute_retail_pay',
        currency_field='retail_currency_id',
        help="The fixed monthly transport allowance on the employee's file, for the days of this "
             "month they were employed. Travel and transfer requests come on top of it.")
    # Recorded with the figures at confirmation, so the explanation of a settled month does not
    # move when the allowance on the file changes later.
    retail_transport_monthly = fields.Monetary(
        string="Monthly Transport Allowance", compute='_compute_retail_pay',
        currency_field='retail_currency_id')
    retail_transport_days = fields.Integer(
        string="Days Employed for Transport", compute='_compute_retail_pay')
    retail_transport_period_days = fields.Integer(
        string="Days in the Month", compute='_compute_retail_pay')
    retail_transport_detail = fields.Char(
        string="Transport Allowance", compute='_compute_retail_transport_detail',
        help="How the fixed transport allowance on this payslip was worked out.")
    retail_bonus_amount = fields.Monetary(
        string="Bonus", compute='_compute_retail_pay',
        currency_field='retail_currency_id',
        help="The manual additions HR entered as a bonus. Approved with the payslip.")
    retail_incentive_amount = fields.Monetary(
        string="Incentives", compute='_compute_retail_pay',
        currency_field='retail_currency_id',
        help="The manual additions HR entered as incentives. Approved with the payslip.")
    retail_adjustment_addition = fields.Monetary(
        string="Manual Additions", compute='_compute_retail_pay',
        currency_field='retail_currency_id')
    retail_gross_amount = fields.Monetary(
        string="Gross", compute='_compute_retail_pay', currency_field='retail_currency_id')
    retail_total_deductions = fields.Monetary(
        string="Total Deductions", compute='_compute_retail_total_deductions',
        currency_field='retail_currency_id',
        help="Everything taken from the gross: attendance, penalties, leave, advances and the "
             "employee's insurance share.")

    @api.depends_context('lang')
    @api.depends('retail_transport_allowance_amount', 'retail_transport_monthly',
                 'retail_transport_days', 'retail_transport_period_days')
    def _compute_retail_transport_detail(self):
        for payslip in self:
            payslip.retail_transport_detail = payslip._retail_transport_formula()

    def _retail_transport_formula(self):
        """"600.00 ÷ 30 × 15 days = 300.00", or False when there is no allowance to explain."""
        self.ensure_one()
        # Confirmed before the allowance was prorated: it paid the whole allowance, and a formula
        # worked out today would describe a figure it never paid.
        if self.state not in OPEN_STATES and 'retail_transport_monthly' not in (
                self.retail_confirmed_figures or {}):
            return False
        allowance = self.retail_transport_monthly
        paid = self.retail_transport_allowance_amount
        if not allowance:
            return False
        if self.retail_transport_days >= self.retail_transport_period_days:
            return _("%(allowance)s for the whole month", allowance="{:,.2f}".format(paid))
        return _("%(allowance)s ÷ %(period)s × %(days)s days = %(paid)s",
                 allowance="{:,.2f}".format(allowance),
                 period=self.retail_transport_period_days,
                 days=self.retail_transport_days, paid="{:,.2f}".format(paid))

    @api.depends('retail_gross_amount', 'retail_net_amount')
    def _compute_retail_total_deductions(self):
        for payslip in self:
            payslip.retail_total_deductions = round(
                payslip.retail_gross_amount - payslip.retail_net_amount, 2)

    retail_absence_days = fields.Float(
        string="Absence Days Deducted", digits=(16, 4), compute='_compute_retail_pay')
    retail_absence_amount = fields.Monetary(
        string="Absence", compute='_compute_retail_pay',
        currency_field='retail_currency_id')
    retail_lateness_days = fields.Float(
        string="Lateness Days Deducted", digits=(16, 4), compute='_compute_retail_pay')
    retail_lateness_amount = fields.Monetary(
        string="Lateness", compute='_compute_retail_pay',
        currency_field='retail_currency_id')
    retail_manual_day_days = fields.Float(
        string="Days Deducted by Hand", digits=(16, 4), compute='_compute_retail_pay',
        help="Days HR deducted by hand on attendance days. Not a penalty: outside the five-day "
             "cap.")
    retail_manual_day_amount = fields.Monetary(
        string="Manual Deduction on Attendance Days", compute='_compute_retail_pay',
        currency_field='retail_currency_id')
    retail_manual_day_brought = fields.Monetary(
        string="Manual Deduction Brought From Last Month", compute='_compute_retail_pay',
        currency_field='retail_currency_id',
        help="What last month's payslip could not take of its manual deduction. Part of this "
             "month's manual deduction.")
    retail_manual_day_carried = fields.Monetary(
        string="Manual Deduction Carried to Next Month", compute='_compute_retail_pay',
        currency_field='retail_currency_id',
        help="The part of the manual deduction this month's pay could not cover. The net never "
             "goes below zero: next month's payslip takes it.")
    # «وقت متمم»: the month's time not worked, by the minute.
    retail_motammem_minutes = fields.Integer(
        string="Time Not Worked (min)", compute='_compute_retail_pay',
        help="The minutes of the month's working days that were not worked, summed "
             "from the attendance days.")
    retail_motammem_amount = fields.Monetary(
        string="Time Not Worked", compute='_compute_retail_pay',
        currency_field='retail_currency_id',
        help="The minutes not worked at the basic wage over 30 days, over the full day's hours, "
             "over 60. Pay for time not worked, not a penalty: outside the five-day cap.")
    retail_missing_punch_days = fields.Float(
        string="Forgotten Punch Days Deducted", digits=(16, 4), compute='_compute_retail_pay')
    retail_missing_punch_amount = fields.Monetary(
        string="Forgotten Punches", compute='_compute_retail_pay',
        currency_field='retail_currency_id')
    retail_penalty_amount = fields.Monetary(
        string="Recorded Deductions", compute='_compute_retail_pay',
        currency_field='retail_currency_id')
    retail_disciplinary_amount = fields.Monetary(
        string="Penalties Counted Against the Cap", compute='_compute_retail_pay',
        currency_field='retail_currency_id',
        help="Every deduction that is a penalty in the legal sense: lateness, forgotten punches, "
             "the half day on top of each absence, and penalty entries. Article 143 caps these "
             "at five days' wage a month.")
    retail_penalty_cap_relief = fields.Monetary(
        string="Given Back Above the Cap", compute='_compute_retail_pay',
        currency_field='retail_currency_id')
    retail_adjustment_deduction = fields.Monetary(
        string="Manual Deductions", compute='_compute_retail_pay',
        currency_field='retail_currency_id')
    retail_advance_amount = fields.Monetary(
        string="Advance Instalment", compute='_compute_retail_pay',
        currency_field='retail_currency_id')
    retail_insurance_base = fields.Monetary(
        string="Insurance Wage Applied", compute='_compute_retail_pay',
        currency_field='retail_currency_id',
        help="The insurance wage kept inside the year's minimum and maximum.")
    retail_insurance_employee = fields.Monetary(
        string="Insurance (Employee)", compute='_compute_retail_pay',
        currency_field='retail_currency_id')
    retail_insurance_employer = fields.Monetary(
        string="Insurance (Employer)", compute='_compute_retail_pay',
        currency_field='retail_currency_id')
    retail_taxable_amount = fields.Monetary(
        string="Taxable Pay", compute='_compute_retail_pay',
        currency_field='retail_currency_id',
        help="The gross, less the attendance and recorded deductions, less the employee's "
             "insurance, less travel and transfer reimbursements (actual expenses, not pay).")
    retail_income_tax = fields.Monetary(
        string="Income Tax", compute='_compute_retail_pay',
        currency_field='retail_currency_id')
    retail_net_amount = fields.Monetary(
        string="Net", compute='_compute_retail_pay', currency_field='retail_currency_id')
    retail_missing_data = fields.Text(
        string="Missing From the Employee's File", compute='_compute_retail_pay')

    retail_deduction_month_closed = fields.Boolean(
        string="Attendance Month Closed", compute='_compute_retail_deduction_month_closed',
        help="Whether every attendance day behind this payslip's deductions sits in a month HR "
             "has closed. False means those figures can still move before payday.")

    # CONFIRMING BEFORE THE ATTENDANCE MONTH IS CLOSED The flag above was display-only: it told the
    # reader the figures could still move and then let them confirm anyway. A confirmed payslip is
    # never recomputed, so that produced a settled month resting on provisional deductions. The
    # refusal is a company switch, off by default (res_company.retail_require_closed_month): closing
    # a month is the owner's action alone (house rule), most branches have no roster yet, and a
    # first real month has to be payable. Off, the payslip is stamped instead; on, paying early is a
    # decision somebody signs with a reason, which then shows on the payslip.
    retail_pay_before_close = fields.Boolean(
        string="Pay Before the Attendance Month Is Closed", copy=False, tracking=True,
        help="Only needed when the company requires a closed month before payroll. Tick it to "
             "confirm anyway, and say why.")
    retail_pay_before_close_reason = fields.Char(
        string="Reason for Paying Early", copy=False, tracking=True)
    # Stamped at confirm time and never cleared: the record that THIS settled month rested on
    # deductions that could still have moved. A compute would re-answer the question later, once
    # the month had been closed, and say the comfortable thing rather than the true one.
    retail_confirmed_before_close = fields.Boolean(
        string="Confirmed on an Open Attendance Month", readonly=True, copy=False,
        help="This payslip was confirmed while the attendance days behind its deductions sat in "
             "a month nobody had closed, so those figures could still have changed afterwards. "
             "Recorded once, at the moment it was confirmed.")
    retail_open_deduction_days = fields.Integer(
        string="Open Deduction Days at Confirmation", readonly=True, copy=False)

    @api.depends('employee_id', 'date_from', 'date_to')
    def _compute_retail_deduction_month_closed(self):
        for payslip in self:
            days = (payslip._retail_attendance_days() | payslip._retail_motammem_days()
                    if payslip.employee_id and payslip.date_from and payslip.date_to
                    else self.env['retail.attendance.day'])
            payslip.retail_deduction_month_closed = bool(days) and all(
                days.mapped('is_closed'))

    def _retail_open_deduction_day_count(self):
        """How many of this month's deduction days, time not worked included, sit in a month
        nobody has closed."""
        self.ensure_one()
        if not self.employee_id or not self.date_from or not self.date_to:
            return 0
        days = self._retail_attendance_days() | self._retail_motammem_days()
        return len(days.filtered(lambda d: not d.is_closed))

    def _retail_stamp_open_month(self):
        """Record, at the moment of confirming, that this month was not closed yet.

        Stamped rather than computed on purpose. A computed field would be re-evaluated later,
        after the month had been closed, and would then report the comfortable answer instead of
        the true one -- and the whole point is to be able to tell afterwards which settled months
        rested on figures that could still have moved.
        """
        for payslip in self:
            open_days = payslip._retail_open_deduction_day_count()
            payslip.write({
                'retail_open_deduction_days': open_days,
                'retail_confirmed_before_close': bool(open_days),
            })

    def _retail_settings(self):
        self.ensure_one()
        return (self.company_id or self.env.company)._retail_payroll_settings()

    def _retail_tax_on(self, taxable, lump=0.0):
        """The month's income tax on `taxable`, by whichever treatment the company uses.

        `lump` is the part of `taxable` paid once rather than every month (leave cash). It is
        taxed for what it adds to the year, not annualised with the salary: see
        lump_sum_income_tax.

        The single place the question is answered. Three computes arrive at a taxable base --
        this one, the leave adjustments and the insured sick-leave refund -- and each used to
        call monthly_income_tax itself, so the gross-up setting would have applied to one of
        them and not the others, and a payslip's tax would have depended on which adjustments
        happened to be on it.
        """
        self.ensure_one()
        gross_up = self._retail_settings().retail_tax_gross_up
        salary = max(taxable - lump, 0.0)
        tax = monthly_income_tax_grossed_up(salary) if gross_up else monthly_income_tax(salary)
        return round(tax + lump_sum_income_tax(salary, min(lump, taxable), gross_up), 2)

    def _retail_employed_span(self):
        """(first, last) day of this payslip's month the person was employed, which may be empty
        (first > last). Deductions are taken inside it only: the basic pays nothing outside the
        contract, and a day judged before hiring or after leaving -- one sitting in a closed month
        the departure rebuild could not remove, say -- is not this person's absence."""
        self.ensure_one()
        contract = self.contract_id.sudo()
        start, end = self.employee_id._retail_employment_window()
        if contract.contract_date_end and start and contract.contract_date_end < start:
            # A contract from before the one they work on now: somebody back at work had the month
            # they left in paid from the day they came back, which is nothing.
            hired = self.employee_id.sudo().hire_date
            start, end = hired if hired and hired <= contract.contract_date_end else False, False
        first = max(day for day in (self.date_from, contract.contract_date_start, start) if day)
        last = min(day for day in (self.date_to, contract.contract_date_end, end) if day)
        return first, last

    def _retail_paid_by_settlement(self):
        """The payslips whose employee left inside their month: the End-of-Service Settlement
        pays that month, so the month's payroll sheets leave them out.
        Somebody taken back since has that day on the approved return, not on their file."""
        returns = self.env['retail.employee.return'].sudo().search(
            [('employee_id', 'in', self.employee_id.ids), ('state', '=', 'approved')])
        left_before = {}
        for back in returns:
            left_before.setdefault(back.employee_id.id, []).append(back.left_date)

        def left_inside(slip):
            employee = slip.employee_id.sudo()
            left = employee.departure_date or (
                not employee.active and employee.contract_date_end)
            return any(day and slip.date_from <= day <= slip.date_to
                       for day in [left, *left_before.get(employee.id, ())])

        return self.filtered(left_inside)

    def _retail_attendance_days(self):
        """This month's judged days that carry a deduction, less any HR waived."""
        self.ensure_one()
        return self._retail_attendance_days_by_slip()[self.id]

    def _retail_attendance_days_by_slip(self):
        """{payslip id: _retail_attendance_days} for many payslips in two queries: the
        payroll sheet asked once a row."""
        Day = self.env['retail.attendance.day'].sudo()
        spans = {slip.id: slip._retail_employed_span() for slip in self}
        employed = [slip for slip in self if spans[slip.id][0] <= spans[slip.id][1]]
        if not employed:
            return {slip.id: Day for slip in self}
        days = Day.search([
            ('employee_id', 'in', [slip.employee_id.id for slip in employed]),
            ('date', '>=', min(spans[slip.id][0] for slip in employed)),
            ('date', '<=', max(spans[slip.id][1] for slip in employed)),
            ('deduction_days', '>', 0),
        ])
        # Asked of the waivers themselves rather than read off the day's computed flag, which is
        # cached for the rest of the transaction and would miss a waiver made a moment ago.
        days -= self.env['retail.deduction.waiver'].sudo().search(
            [('day_id', 'in', days.ids), ('state', '=', 'confirmed')]).day_id
        return {slip.id: days.filtered(
            lambda day, slip=slip: day.employee_id == slip.employee_id
            and spans[slip.id][0] <= day.date <= spans[slip.id][1]) for slip in self}

    # Written once, at confirmation, from the figures the lines were computed from. Only what has no
    # line of its own is ever read back from here -- the days, the daily wage, the taxable base;
    # the money a line carries is read from the line.
    retail_confirmed_figures = fields.Json(
        string="Figures at Confirmation", readonly=True, copy=False)

    @api.depends('employee_id', 'contract_id', 'date_from', 'date_to', 'retail_insured',
                 'retail_insurance_wage', 'retail_adjustment_ids.amount',
                 'retail_adjustment_ids.kind', 'state', 'retail_confirmed_figures')
    def _compute_retail_pay(self):
        names = self._retail_fields_computed_by('_compute_retail_pay')
        for payslip in self:
            if payslip.state in OPEN_STATES:
                payslip.update(payslip._retail_apply_net_floor(payslip._retail_pay()))
            else:
                payslip.update(payslip._retail_settled_figures(names, payslip._retail_pay))

    def _retail_insurance_rates(self):
        """The insurance rates this payslip was computed on, read back from its own figures, so a
        confirmed one keeps naming them after HR changes the settings. None without insurance."""
        self.ensure_one()
        base = self.retail_insurance_base
        if not base:
            return None
        return {'employee_rate': round(self.retail_insurance_employee / base * 100, 2),
                'employer_rate': round(self.retail_insurance_employer / base * 100, 2)}

    @api.model
    def _retail_fields_computed_by(self, method):
        return [name for name, field in self._fields.items() if field.compute == method]

    def _retail_settled_figures(self, names, live):
        """The figures `names` of a confirmed or cancelled payslip, as it recorded them.

        Never recomputed from the records behind them: confirming is what moves those records --
        the deductions to posted, the last instalment of an advance to repaid, the journeys to
        paid -- so a live figure read afterwards describes a month nobody was paid. The lines are
        what was paid, so a figure with a line of its own is read from its line; the rest comes
        from what was recorded at confirmation. A payslip confirmed before that record existed has
        nothing better than `live` for those.
        """
        self.ensure_one()
        recorded = self.retail_confirmed_figures or {}
        figures = {name: recorded[name] for name in names if name in recorded}
        if recorded:
            # A figure added after this payslip was confirmed was nothing on it: no time not worked
            # was charged, and a day deducted by hand was on its lateness line. Read live, it would
            # recompute the whole payslip on every read and show today's minutes beside the line's
            # 0.
            for name, value in FIGURES_ADDED_SINCE.items():
                if name in names:
                    figures.setdefault(name, value)
        if len(figures) < len(names):
            current = live()
            figures.update({name: current[name] for name in names if name not in figures})
        totals = {}
        for line in self.line_ids:
            totals[line.code] = totals.get(line.code, 0.0) + line.total
        for code, name in FIGURE_OF_CODE.items():
            if name in figures:
                total = totals.get(code, 0.0)
                # "or 0.0": a negated zero would print as -0.00.
                figures[name] = (total if code in POSITIVE_CODES else -total) or 0.0
        return figures

    def _retail_record_figures(self):
        """Keep the figures behind the lines, at the moment the payslip is confirmed."""
        names = (self._retail_fields_computed_by('_compute_retail_pay')
                 + self._retail_fields_computed_by('_compute_retail_overtime'))
        days_of = self._retail_live_statement_days()
        for payslip in self:
            days, waived = days_of[payslip.id]
            payslip.retail_confirmed_figures = dict(
                {name: payslip[name] for name in names},
                statement_days=[
                    dict({name: day[name] for name in STATEMENT_DAY_FIELDS},
                         date=fields.Date.to_string(day.date), waived=day in waived)
                    for day in days.filtered(self._retail_statement_day_kept)])

    @api.model
    def _retail_statement_day_kept(self, day):
        return (day.deduction_days or day.late_minutes or day.missing_punch
                or day.motammem_minutes or day.permission_minutes_charged)

    def _retail_days_judged_again(self, domain, live):
        """The days matching `domain` as this payslip was confirmed on them, waived ones left
        out, when they are no longer what `live`, the same days read today, says. None when nothing
        moved, and when the payslip is open or kept no days."""
        self.ensure_one()
        if self.state in OPEN_STATES or 'statement_days' not in (
                self.retail_confirmed_figures or {}):
            return None

        # A day kept before a field was added to STATEMENT_DAY_FIELDS says nothing of that field.
        kept = self.retail_confirmed_figures['statement_days']
        names = [name for name in ('date', *STATEMENT_DAY_FIELDS)
                 if all(name in day for day in kept)]

        def judged(days):
            return {tuple(day[name] for name in names) for day in days}

        days, waived = self._retail_statement_days()[self.id]
        days = days.filtered_domain(domain)
        if judged(days) == judged(live.filtered(self._retail_statement_day_kept)):
            return None
        return days - waived

    def _retail_statement_days(self):
        """{payslip id: (days, waived days)} the salary statement explains, as they stood when
        the payslip was confirmed. The hourly run judges an open month again, so a deduction
        could print beside a day that no longer explained it. A payslip
        confirmed before the days were kept shows them as they are now."""
        Day = self.env['retail.attendance.day'].sudo()
        recorded = {slip.id: slip.retail_confirmed_figures['statement_days'] for slip in self
                    if slip.state not in OPEN_STATES
                    and 'statement_days' in (slip.retail_confirmed_figures or {})}
        result = self.filtered(
            lambda slip: slip.id not in recorded)._retail_live_statement_days()
        for slip_id, rows in recorded.items():
            days = waived = Day
            for row in rows:
                day = Day.new({name: row.get(name) for name in ('date', *STATEMENT_DAY_FIELDS)})
                days |= day
                if row['waived']:
                    waived |= day
            result[slip_id] = (days, waived)
        return result

    def _retail_live_statement_days(self):
        """_retail_statement_days from the attendance days of today, read in one go."""
        Day = self.env['retail.attendance.day'].sudo()
        if not self:
            return {}
        deducted = self._retail_attendance_days_by_slip()
        days_of = {}
        for day in Day.search([('employee_id', 'in', self.employee_id.ids),
                               ('date', '>=', min(self.mapped('date_from'))),
                               ('date', '<=', max(self.mapped('date_to')))], order='date'):
            days_of[day.employee_id.id] = days_of.get(day.employee_id.id, Day) | day
        result = {}
        for slip in self:
            days = days_of.get(slip.employee_id.id, Day).filtered(
                lambda day, slip=slip: slip.date_from <= day.date <= slip.date_to)
            result[slip.id] = (days, days.filtered('deduction_days') - deducted[slip.id])
        return result

    def _retail_pay(self):
        """Every figure on the payslip, as one dictionary of field values. Rounded to the piastre
        per line, once, at the end of each line's own arithmetic."""
        self.ensure_one()
        figures = dict.fromkeys([
            'retail_cycle_working_days', 'retail_paid_working_days',
            'retail_daily_rate', 'retail_basic_amount', 'retail_transport_amount',
            'retail_transport_allowance_amount', 'retail_transport_monthly',
            'retail_transport_days', 'retail_transport_period_days',
            'retail_adjustment_addition', 'retail_bonus_amount',
            'retail_incentive_amount', 'retail_gross_amount',
            'retail_absence_days', 'retail_absence_amount', 'retail_lateness_days',
            'retail_lateness_amount', 'retail_manual_day_days',
            'retail_manual_day_amount', 'retail_manual_day_brought',
            'retail_manual_day_carried', 'retail_motammem_minutes',
            'retail_motammem_amount', 'retail_missing_punch_days',
            'retail_missing_punch_amount', 'retail_penalty_amount',
            'retail_disciplinary_amount', 'retail_penalty_cap_relief',
            'retail_adjustment_deduction', 'retail_advance_amount',
            'retail_insurance_base', 'retail_insurance_employee',
            'retail_insurance_employer', 'retail_taxable_amount',
            'retail_income_tax', 'retail_net_amount'], 0)
        figures['retail_missing_data'] = False
        contract = self.contract_id.sudo()
        if not (self.employee_id and self.date_from and self.date_to and contract):
            return figures

        # Basic, over a 30-day month: 30 for a whole month, the calendar days employed for a part
        # one. Employed means the same span the transport and every deduction use, departure date
        # included. The basic used to stop at the contract's end only, so a leaver whose contract
        # was left open was paid the rest of the month -- and every month after, until somebody
        # closed it.
        cycle_days = PAYROLL_MONTH_DAYS
        first, last = self._retail_employed_span()
        paid_days = contract._retail_paid_month_days(
            self.date_from, self.date_to, first, last)
        rate = contract._retail_cycle_daily_rate()
        if paid_days == cycle_days:
            basic = contract.wage or 0.0
        else:
            basic = round(rate * paid_days, 2)

        # The fixed allowance for the days employed, Fridays included, over the same 30-day month as
        # the wage.
        monthly_transport = contract.retail_transport_allowance or 0.0
        period_days = PAYROLL_MONTH_DAYS
        transport_days = contract._retail_paid_month_days(
            self.date_from, self.date_to, first, last)
        if transport_days >= period_days:
            transport_allowance = monthly_transport
        else:
            transport_allowance = round(monthly_transport / period_days * transport_days, 2)
        transport = round(transport_allowance + self.retail_travel_total, 2)
        additions = sum(a.amount for a in self.retail_adjustment_ids if a.kind == 'addition')
        bonus = sum(a.amount for a in self.retail_adjustment_ids
                    if a.kind == 'addition' and a.addition_type == 'bonus')
        incentive = sum(a.amount for a in self.retail_adjustment_ids
                        if a.kind == 'addition' and a.addition_type == 'incentive')
        manual_deductions = sum(
            a.amount for a in self.retail_adjustment_ids if a.kind == 'deduction')
        gross = round(basic + transport + self.retail_overtime_amount + additions, 2)

        # The month's judged attendance days, each on its own line.
        days = self._retail_attendance_days()
        absence_days = sum(d.deduction_days for d in days if d.state == 'absent')
        missing_days = sum(d.deduction_days for d in days
                           if d.state != 'absent' and d.missing_punch)
        manual_days = sum(d._retail_manual_deduction_days() for d in days)
        late_days = sum(d.deduction_days for d in days
                        if d.state != 'absent' and not d.missing_punch
                        and not d._retail_manual_deduction_days())

        # Article 143: penalties together may not exceed five days' wage in the month. Only the
        # penalty share of an absence counts -- the day not worked is not a penalty.
        disciplinary = (sum(d._retail_disciplinary_days() for d in days) * rate
                        + sum(c.amount for c in self.retail_charge_ids
                              if c.reason_type in DISCIPLINARY_REASON_TYPES))
        cap_relief = round(max(disciplinary - PENALTY_MONTHLY_CAP_DAYS * rate, 0.0), 2)

        # Wage for time not worked, not a penalty, so outside the cap above, like the first day
        # of an absence.
        motammem_minutes = self._retail_motammem_minutes(first, last)
        motammem = round(motammem_minutes * self._retail_motammem_minute_rate(rate), 2)

        absence = round(absence_days * rate, 2)
        lateness = round(late_days * rate, 2)
        missing = round(missing_days * rate, 2)
        manual_day = round(manual_days * rate, 2)
        brought = self._retail_manual_day_brought()
        penalties = round(self.retail_charge_total, 2)
        advance = round(sum(a._retail_installment_due(self.date_to)
                            for a in self.retail_advance_ids), 2)

        # Social insurance, on the registered wage kept inside the bounds of HR's insurance
        # settings, at the settings' rates.
        base = employee_share = employer_share = 0.0
        missing_data = []
        if self.retail_insured:
            if self.retail_insurance_wage:
                insurance = self.env['retail.payroll.law']._insurance_settings()
                base = min(max(self.retail_insurance_wage, insurance['wage_min']),
                           insurance['wage_max'])
                employee_share = round(base * insurance['employee_rate'] / 100, 2)
                employer_share = round(base * insurance['employer_rate'] / 100, 2)
            else:
                missing_data.append(_("insured, but no insurance wage on the employee's file"))
        if not contract.contract_type_id:
            missing_data.append(_("no contract type on the employee's file"))
        if not contract.wage:
            missing_data.append(_("no basic wage on the employee's file"))
        if not contract.contract_date_start:
            missing_data.append(_("no contract start date on the employee's file"))

        attendance_and_recorded = absence + lateness + motammem + manual_day + missing \
            + penalties - cap_relief

        taxable = max(gross - self.retail_travel_total - attendance_and_recorded
                      - manual_deductions - employee_share, 0.0)
        # Owner's rule: income tax is the company's own liability, computed and shown for
        # information, but never taken out of what the employee is paid. Because the company bears
        # it, Law 91/2005 counts it as a taxable benefit of the employee, so the base includes the
        # tax itself -- see monthly_income_tax_grossed_up. The company setting decides, because
        # which treatment is correct is an accounting question still open with the accountant.
        tax = self._retail_tax_on(taxable)
        # What last month could not take comes off the net only: its taxable base was last month's.
        net = round(gross - attendance_and_recorded - manual_deductions - advance
                    - employee_share - brought, 2)

        figures.update({
            'retail_cycle_working_days': cycle_days,
            'retail_paid_working_days': paid_days,
            'retail_daily_rate': rate,
            'retail_basic_amount': basic,
            'retail_transport_amount': transport,
            'retail_transport_allowance_amount': transport_allowance,
            'retail_transport_monthly': monthly_transport,
            'retail_transport_days': min(transport_days, period_days),
            'retail_transport_period_days': period_days,
            'retail_adjustment_addition': round(additions - bonus - incentive, 2),
            'retail_bonus_amount': round(bonus, 2),
            'retail_incentive_amount': round(incentive, 2),
            'retail_gross_amount': gross,
            'retail_absence_days': absence_days,
            'retail_absence_amount': absence,
            'retail_lateness_days': late_days,
            'retail_lateness_amount': lateness,
            'retail_manual_day_days': manual_days,
            'retail_manual_day_amount': round(manual_day + brought, 2),
            'retail_manual_day_brought': brought,
            'retail_manual_day_carried': 0.0,
            'retail_motammem_minutes': motammem_minutes,
            'retail_motammem_amount': motammem,
            'retail_missing_punch_days': missing_days,
            'retail_missing_punch_amount': missing,
            'retail_penalty_amount': penalties,
            'retail_disciplinary_amount': round(disciplinary, 2),
            'retail_penalty_cap_relief': cap_relief,
            'retail_adjustment_deduction': round(manual_deductions, 2),
            'retail_advance_amount': advance,
            'retail_insurance_base': base,
            'retail_insurance_employee': employee_share,
            'retail_insurance_employer': employer_share,
            'retail_taxable_amount': round(taxable, 2),
            'retail_income_tax': tax,
            'retail_net_amount': net,
            'retail_missing_data': "\n".join(missing_data) or False,
        })
        self._retail_apply_line_exclusions(figures)
        return figures

    def _retail_motammem_domain(self, first, last):
        """The days of [first, last] that charge time not worked, less those HR waived -- the rule
        _retail_attendance_days_by_slip keeps for the other deductions."""
        Day = self.env['retail.attendance.day'].sudo()
        return [('employee_id', '=', self.employee_id.id), ('date', '>=', first),
                ('date', '<=', last), ('motammem_minutes', '>', 0)] \
            + Day._retail_waived_domain(False)

    def _retail_motammem_minutes(self, first, last):
        """The «المتمم» minutes of the employed days of this month, summed by the database in one
        query, not read day by day."""
        self.ensure_one()
        if first > last:
            return 0
        [(total,)] = self.env['retail.attendance.day'].sudo()._read_group(
            self._retail_motammem_domain(first, last), aggregates=['motammem_minutes:sum'])
        return total or 0

    def _retail_motammem_days(self):
        """The days of this month's employed span that charge time not worked."""
        self.ensure_one()
        first, last = self._retail_employed_span()
        if first > last:
            return self.env['retail.attendance.day']
        return self.env['retail.attendance.day'].sudo().search(
            self._retail_motammem_domain(first, last))

    def _retail_motammem_minute_rate(self, daily_rate):
        """Open question on the rate; until HR answers, a minute is the basic over 30 days (the daily
        rate), over the full day's hours (9, or 8 for the accountants, from the job), over 60.
        Form 4: 73 minutes of a basic of 11,625 is 52.38."""
        self.ensure_one()
        return daily_rate / self.employee_id._retail_full_day_hours() / 60

    # Which figure an exclusion actually zeroes, and which report column it corresponds to. SIEE is
    # the only one left here: it is the one deduction with no record of its own to refuse or waive
    # the way a recorded deduction or an attendance day already do. TAX was here -- it stopped being
    # a deduction from net at all that day, so there is nothing on it left to exclude. This map is
    # the only place a new one needs adding.
    _RETAIL_EXCLUDABLE_FIGURES = {
        'SIEE': 'retail_insurance_employee',
    }

    def _retail_apply_line_exclusions(self, figures):
        """Zero an excluded figure and add exactly what it would have cost back onto the net --
        nothing else in the figures moves, so excluding the insurance share does not quietly
        change the taxable income. See retail.payslip.line.exclusion."""
        self.ensure_one()
        if not self.id:
            return
        excluded = self.env['retail.payslip.line.exclusion'].sudo().search(
            [('payslip_id', '=', self.id)])
        for exclusion in excluded:
            field_name = self._RETAIL_EXCLUDABLE_FIGURES.get(exclusion.code)
            if not field_name or not figures.get(field_name):
                continue
            figures['retail_net_amount'] = round(
                figures['retail_net_amount'] + figures[field_name], 2)
            figures[field_name] = 0.0

    # ------------------------------------------------------------------ the contract, always

    def _retail_fill_contract(self):
        """The contract version in force for the month, and the one structure, on every payslip.

        OCA only picks them in the form's onchange, so a payslip made any other way -- a batch, the
        API, a test -- had neither, and ran no rule at all.
        """
        structure = self.env.ref('ar_payroll.structure_retail')
        for payslip in self:
            if not (payslip.employee_id and payslip.date_from and payslip.date_to):
                continue
            values = {}
            if not payslip.contract_id or payslip.contract_id.employee_id != payslip.employee_id:
                contracts = payslip.employee_id._get_contracts(
                    date_start=payslip.date_from, date_end=payslip.date_to).get(
                    payslip.employee_id.id, self.env['hr.version'])
                contract = contracts[:1] or payslip.employee_id.version_id
                if contract != payslip.contract_id:
                    values['contract_id'] = contract.id
            if payslip.struct_id != structure:
                values['struct_id'] = structure.id
            # The employee's own company -- their branch -- as OCA's form onchange would set it. A
            # payslip made any other way kept its creator's company, and the branch's own records
            # behind its lines were then out of reach from it.
            company = payslip.employee_id.sudo().company_id
            if company and payslip.company_id != company:
                values['company_id'] = company.id
            if values:
                super(HrPayslip, payslip.with_context(retail_recomputing=True)).write(values)

    # ------------------------------------------------------------------ always current while open

    _RETAIL_RECOMPUTE_TRIGGERS = ('employee_id', 'date_from', 'date_to', 'contract_id',
                                       'struct_id', 'input_line_ids', 'worked_days_line_ids',
                                       'retail_insured', 'retail_insurance_wage',
                                       'retail_adjustment_ids')

    # One person had seven payslips for October, six of them open, from New pressed again and again
    # -- the run skips whoever already has one, the New button never asked. One open payslip a
    # month: a refused one is corrected where it is, not made again. A draft beside a confirmed one
    # stays allowed (that is how a confirmed mistake is redone), and confirming two is refused
    # separately, in Python and by the partial unique index. A Python check and not an index: open
    # duplicates already exist in production, and an index would fail the module update until
    # somebody removed them.
    @api.constrains('employee_id', 'date_from', 'date_to', 'state', 'credit_note')
    def _retail_check_one_open_payslip(self):
        for payslip in self.filtered(lambda p: p.state in OPEN_STATES and not p.credit_note
                                     and p.employee_id and p.date_from and p.date_to):
            other = self.sudo().search([
                ('id', '!=', payslip.id),
                ('employee_id', '=', payslip.employee_id.id),
                ('state', 'in', OPEN_STATES),
                ('credit_note', '!=', True),
                ('date_from', '<=', payslip.date_to),
                ('date_to', '>=', payslip.date_from),
            ], limit=1)
            if other:
                raise ValidationError(_(
                    "%(employee)s already has a payslip for this month that is not confirmed "
                    "yet: %(payslip)s. Open it and correct it there instead of making a new one.",
                    employee=payslip.employee_id.name, payslip=other.display_name))

    @api.model
    def _retail_snap_to_cycle(self, vals):
        """If the caller passed a period that is not a full 21-20 cycle, snap it to the cycle
        the anchor date falls in. Owner's rule: payroll is a whole month; a
        fortnight picked from the form still produces one full month, not a slice of it."""
        date_from = fields.Date.to_date(vals.get('date_from'))
        date_to = fields.Date.to_date(vals.get('date_to'))
        anchor = date_from or date_to
        if not anchor:
            return
        full_from, full_to = self.env.company._retail_financial_month(anchor)
        if date_from != full_from or date_to != full_to:
            vals['date_from'] = full_from
            vals['date_to'] = full_to

    @api.model_create_multi
    def create(self, vals_list):
        records = self
        if not self.env.su and not _STATE_STEP.get():
            if any(values.get('state') not in (None, False, 'draft') for values in vals_list):
                raise UserError(self._retail_state_message())
            # A default_<field> key in the context sets the field too, after this check, inside
            # super.create: default_state='done' made a confirmed payslip with no General Manager.
            # Dropped, with the General Manager's own fields, as the guarded-state mixin does on its
            # models.
            records = self.with_context({
                key: value for key, value in self.env.context.items()
                if key not in ('default_state', 'default_retail_confirmed_figures')
                and not key.startswith('default_retail_gm_')})
        for values in vals_list:
            self._retail_snap_to_cycle(values)
        payslips = super(HrPayslip, records).create(vals_list)
        # OCA only names a payslip through the form's onchange or the batch wizard. Named here too,
        # but only where nothing already gave it one: refund_sheet passes its own name.
        unnamed = self.browse()
        for payslip, values in zip(payslips, vals_list):
            if not values.get('name'):
                unnamed += payslip
        unnamed._compute_name()
        payslips._retail_fill_contract()
        payslips._retail_recompute_lines()
        return payslips

    def _compute_name(self):
        """The Arabic name every payslip gets, whatever the viewer's language: it is the
        payslip's own name, an Egyptian payroll document, with the day and month spelled out."""
        for payslip in self:
            if not (payslip.employee_id and payslip.date_from and payslip.date_to):
                super(HrPayslip, payslip)._compute_name()
                continue
            payslip.name = "إيصال راتب - %s - %s ← %s" % (
                payslip.employee_id.name,
                self._retail_arabic_day_month(payslip.date_from),
                self._retail_arabic_day_month(payslip.date_to))

    @api.model
    def _retail_arabic_day_month(self, day):
        return babel.dates.format_date(day, format="d MMMM", locale='ar')

    # What a decided payslip's figures rest on. Changed afterwards, they would describe a month
    # nobody was paid, under a reference number that says it was settled.
    _RETAIL_SETTLED_FIELDS = _RETAIL_RECOMPUTE_TRIGGERS + (
        'line_ids', 'retail_confirmed_figures', 'retail_pay_before_close',
        'retail_pay_before_close_reason', 'credit_note')

    def _retail_check_open(self, fnames):
        decided = self.filtered(lambda p: p.state not in OPEN_STATES)
        touched = set(fnames) & set(self._RETAIL_SETTLED_FIELDS)
        if decided and touched:
            raise UserError(_(
                "%(payslip)s is confirmed or cancelled, so what it paid cannot change (%(fields)s). "
                "Cancel it and make the month again, or correct it on next month's payslip.",
                payslip=decided[0].display_name, fields=", ".join(sorted(touched))))

    def write(self, vals):
        # The state moves only inside OCA's own steps. A payroll officer writing state='done' over
        # RPC skipped the General Manager and everything confirming settles -- charges, advance
        # instalments, travel, overtime -- so the next month took them all again; writing 'draft'
        # reopened a month the General Manager had approved.
        if 'state' in vals and not self.env.su and not _STATE_STEP.get():
            raise UserError(self._retail_state_message())
        # Leaving draft is the one write that may carry the figures with it: OCA's own confirm
        # and compute write the state together with the lines.
        if vals.get('state') in OPEN_STATES or 'state' not in vals:
            self._retail_check_open(vals)
        if vals.get('date_from') or vals.get('date_to'):
            # Every draft payslip on the recordset gets its dates snapped: 'a fortnight is a
            # month' cannot be true for one row and false for the next. On a mixed recordset the
            # confirmed ones stop the write themselves through the state guards below.
            snapped = {'date_from': vals.get('date_from'),
                       'date_to': vals.get('date_to')}
            snapped = {k: v for k, v in snapped.items() if v}
            if snapped:
                if len(snapped) < 2 and self:
                    # Fill the missing one from the first draft record so the snap has an anchor.
                    first = next((p for p in self if p.state in ('draft', 'verify')), self[:1])
                    snapped.setdefault('date_from', first.date_from)
                    snapped.setdefault('date_to', first.date_to)
                self._retail_snap_to_cycle(snapped)
                vals['date_from'] = snapped['date_from']
                vals['date_to'] = snapped['date_to']
        result = super().write(vals)
        if not self.env.context.get('retail_recomputing') and (
                set(vals) & set(self._RETAIL_RECOMPUTE_TRIGGERS)):
            if set(vals) & {'employee_id', 'date_from', 'date_to'}:
                self._retail_fill_contract()
            self._retail_recompute_lines()
            # An officer renaming a payslip by hand keeps the name they gave it.
            if not vals.get('name'):
                self.filtered(lambda p: p.state == 'draft')._compute_name()
        return result

    def _retail_recompute_lines(self):
        """Keep the lines a live figure of the current rules while the payslip is open.

        Draft AND waiting: "Compute Payslip" moves a payslip to waiting, and when only draft was
        kept current a payslip computed once against an empty structure stayed empty for good.
        Never touches state or number.
        """
        for payslip in self.filtered(lambda p: p.state in ('draft', 'verify')):
            # Alone: see compute_sheet.
            payslip = payslip.with_prefetch()
            if not (payslip.employee_id and payslip.date_from and payslip.date_to
                    and payslip.contract_id):
                continue
            payslip.invalidate_recordset()
            lines = [(0, 0, line) for line in list(payslip.get_lines_dict().values())]
            payslip.line_ids.unlink()
            payslip.with_context(retail_recomputing=True).write({'line_ids': lines})
        self._retail_translate_line_names()

    def compute_sheet(self):
        # OCA computes by deleting the lines first, through the line model, before it writes.
        self._retail_check_open(['line_ids'])
        self._retail_fill_contract()
        self.invalidate_recordset()
        # One payslip at a time, each prefetching only itself. Deleting a payslip's lines empties
        # the whole cache, and our month figures (deductions, overtime, travel) are computed for
        # every payslip the record was fetched with: in one batch, each payslip recomputed all the
        # others' figures again, and 130 payslips took five minutes.
        for payslip in self:
            self._retail_state_step(super(HrPayslip, payslip.with_prefetch()).compute_sheet)
        self._retail_translate_line_names()
        return True

    def _retail_apply_net_floor(self, figures):
        """the net never goes below zero.

        Applied once, to the figures every layer has had its say on -- unpaid and sick leave,
        leave cash, holiday cash, the insurance line excluded -- and not inside the base
        computation, which those layers change afterwards. The advance
        gives way first: what is not taken stays owed, because confirming records what this
        payslip took (_retail_advance_taken) and the advance's last instalment picks up the
        rest. Then the days HR deducted by hand, carried to next month the same way. Then the
        penalties, forgiven rather than carried, as their excess over Article 143 already is.
        What can still overrun -- an insurance share, a recovery charge, a deduction typed on the
        payslip -- is money owed that cannot be taken in part, and _retail_check_payable
        refuses it. Income tax is left as computed: it is informational, and tax is handled
        outside the system."""
        net = figures.get('retail_net_amount') or 0.0
        if net >= 0:
            return figures
        advance = figures.get('retail_advance_amount') or 0.0
        if advance:
            taken = max(round(advance + net, 2), 0.0)
            net = round(net + advance - taken, 2)
            figures['retail_advance_amount'] = taken
        # A manual deduction on attendance days is no penalty, so it is not forgiven: like the
        # advance, what the month cannot cover is carried to the next payslip (change 17).
        manual = figures.get('retail_manual_day_amount') or 0.0
        if net < 0 and manual and self._retail_manual_day_carries():
            taken = max(round(manual + net, 2), 0.0)
            carried = round(manual - taken, 2)
            net = round(net + carried, 2)
            figures['retail_manual_day_amount'] = taken
            figures['retail_manual_day_carried'] = carried
        if net < 0 and self._retail_penalties_forgiven():
            relief = figures.get('retail_penalty_cap_relief') or 0.0
            room = max(round((figures.get('retail_disciplinary_amount') or 0.0) - relief, 2),
                       0.0)
            forgiven = min(room, -net)
            figures['retail_penalty_cap_relief'] = round(relief + forgiven, 2)
            net = round(net + forgiven, 2)
        figures['retail_net_amount'] = net
        return figures

    def _retail_manual_day_carries(self):
        """Whether the net floor carries a manual deduction to next month. A leaver's final
        month has no next one: its settlement absorbs the negative net instead."""
        return True

    def _retail_manual_day_brought(self):
        """What the employee's previous confirmed payslip carried of its manual deduction, as it
        recorded it at confirmation -- read from the record, not recomputed, so a payslip
        confirmed before the carry existed brings nothing."""
        self.ensure_one()
        previous = self.sudo().search([
            ('employee_id', '=', self.employee_id.id), ('state', 'in', ('done', 'paid')),
            ('credit_note', '=', False), ('date_to', '<', self.date_from),
            ('id', '!=', self._origin.id or 0)], order='date_to desc', limit=1)
        return round((previous.retail_confirmed_figures or {}).get(
            'retail_manual_day_carried') or 0.0, 2)

    def _retail_penalties_forgiven(self):
        """Whether the net floor forgives penalties on this payslip. A leaver's final month may
        have them taken from the settlement instead, as HR chooses on it."""
        return True

    def _retail_advance_taken(self):
        """(advance, amount) as this payslip actually took them: each advance's scheduled
        instalment, less whatever the net floor held back. Recorded as repaid when the payslip is
        confirmed, so an instalment not taken in full stays owed, and the advance's last
        instalment takes it (_retail_installment_due gives the last one the whole residual)."""
        self.ensure_one()
        left = self.retail_advance_amount
        taken = []
        for advance in self.retail_advance_ids:
            due = round(min(advance._retail_installment_due(self.date_to), max(left, 0.0)), 2)
            left = round(left - due, 2)
            taken.append((advance, due))
        return taken

    def _retail_state_message(self):
        return _("A payslip's status changes only through its own buttons: compute, confirm, "
                 "back to draft or cancel.")

    def _retail_state_step(self, step):
        token = _STATE_STEP.set(True)
        try:
            return step()
        finally:
            _STATE_STEP.reset(token)

    # This class is the first of ours to extend hr.payslip, so these sit right above OCA's own
    # methods: every override of ours runs first and calls down into them.
    def action_payslip_done(self):
        return self._retail_state_step(super().action_payslip_done)

    def action_payslip_cancel(self):
        return self._retail_state_step(super().action_payslip_cancel)

    def refund_sheet(self):
        return self._retail_state_step(super().refund_sheet)

    def action_payslip_draft(self):
        # A confirmed payslip is final. The header has no button to reopen it, but OCA's method
        # took any payslip back to draft over RPC, the General Manager's approval with it.
        done = self.filtered(lambda p: p.state == 'done')
        if done and not self.env.su:
            done._retail_check_open(['line_ids'])
        return self._retail_state_step(super().action_payslip_draft)

    def _retail_translate_line_names(self):
        """Give every line its rule's name in every installed language.

        A payslip line inherits a translatable name from the salary rule, but it is created with
        only the language of whoever -- or whatever -- computed it. A payslip recomputed by the
        system, or by an English session, then showed "Basic Wage" to an Arabic reader forever.
        """
        langs = [code for code, _name in self.env['res.lang'].get_installed()]
        lines = self.line_ids.filtered('salary_rule_id')
        # One statement per rule rather than two per line: a month's batch has some 800 lines and
        # a dozen rules, and the line-by-line write took four of the batch's ten seconds. The same
        # merge update_field_translations makes -- the languages given replace theirs, any other
        # stays -- so the names read back are the same.
        lines_by_rule = defaultdict(list)
        for line in lines:
            lines_by_rule[line.salary_rule_id].append(line.id)
        lines.flush_recordset(['name'])
        for rule, line_ids in lines_by_rule.items():
            names = {lang: rule.with_context(lang=lang).name for lang in langs}
            self.env.cr.execute(
                "UPDATE hr_payslip_line SET name = COALESCE(name, '{}'::jsonb) || %s::jsonb WHERE id IN %s",
                (json.dumps(names), tuple(line_ids)))
        lines.invalidate_recordset(['name'])

    # ------------------------------------------------------------------ the monthly report

    # One definition of every column the monthly report and the finance breakdown show, read off
    # the payslip's own lines -- the lines are what was paid. Deductions are shown as positive
    # amounts; the penalty column is net of what the Article 143 cap gave back.
    REPORT_COLUMNS = (
        ('basic', ('BASIC',)),
        ('allowances', ('TRANSPORT', 'ADJ_ADD', 'BONUS', 'INCENTIVE', 'LEAVE_CASH',
                        'HOLIDAY_CASH')),
        ('overtime', ('OT',)),
        ('gross', ('GROSS',)),
        ('absence', ('ABS', 'UNPAID', 'SICK')),
        # «إجمالي التأخير والمتمم» (form 1's footer): the time not worked beside the lateness.
        ('lateness', ('LATE', 'MOTAMMEM')),
        ('missing_punch', ('MISSP',)),
        ('manual_day', ('MANUAL',)),
        ('penalties', ('PEN', 'CAP')),
        ('manual_deductions', ('ADJ_DED',)),
        ('insurance', ('SIEE',)),
        ('tax', ('TAX',)),
        ('advances', ('ADV',)),
        ('net', ('NET',)),
        ('employer_insurance', ('SIER',)),
    )
    # Owner's rule: tax is not a deduction any more -- it is company cost, like the employer's
    # insurance share -- so it moved out of this tuple and into 'cost' below.
    _REPORT_DEDUCTIONS = ('absence', 'lateness', 'missing_punch', 'manual_day', 'penalties',
                          'recorded_deductions', 'manual_deductions', 'insurance', 'advances')

    def _retail_report_figures(self):
        """This payslip's row in the monthly report, as {column: amount}."""
        self.ensure_one()
        by_code = {}
        # A refund made before refunds were refused carries the original's signs: counted as it is,
        # it would add a second month's pay instead of taking the first one back.
        sign = -1 if self.credit_note else 1
        for line in self.line_ids:
            by_code[line.code] = by_code.get(line.code, 0.0) + sign * line.total
        figures = {}
        for column, codes in self.REPORT_COLUMNS:
            amount = sum(by_code.get(code, 0.0) for code in codes)
            # "+ 0.0" turns the -0.0 a negated zero gives into 0.0, which prints without a sign.
            figures[column] = round(-amount if column in self._REPORT_DEDUCTIONS else amount,
                                    2) + 0.0
        # The PEN line carries every recorded deduction, a penalty or not. A deduction recorded as
        # anything but a penalty -- a till shortage, damaged goods, "other" -- is its own figure, as
        # the Payroll Sheet already has it (other_charges): it printed as "Penalties" on every
        # report. Never more than the line holds, so what the cap and the net floor gave back cannot
        # turn either negative.
        others = sum(charge.amount for charge in self.retail_charge_ids
                     if charge.reason_type not in DISCIPLINARY_REASON_TYPES)
        recorded = round(min(max(others, 0.0), max(figures['penalties'], 0.0)), 2)
        figures['penalties'] = round(figures['penalties'] - recorded, 2) + 0.0
        figures['recorded_deductions'] = recorded + 0.0
        figures['deductions'] = round(sum(figures[c] for c in self._REPORT_DEDUCTIONS), 2)
        # The company's total cost for this month, which is what leaves the company, not what the
        # employee was entitled to before deductions. This used to be built on gross, and overstated
        # every month. Gross is the figure BEFORE the deductions the company keeps rather than pays:
        # a penalty, a lateness or absence cut, and an advance instalment -- which is not a cost at
        # all, it is the recovery of cash that left in an earlier month. Only NET actually goes out
        # to the employee. On top of it sit the two amounts the company pays to somebody else on
        # their behalf: the 18.75% employer insurance share and the income tax it remits.
        figures['cost'] = round(
            figures['net'] + figures['employer_insurance'] + figures['tax'], 2)
        return figures

    # ------------------------------------------------------------------ needs review

    retail_needs_review = fields.Boolean(
        string="Needs Review", tracking=True, copy=False,
        help="Flagged by the payroll officer for somebody to look at before it is confirmed or "
             "cancelled. Not a gate -- nothing here reads this field to block anything.")
    retail_needs_review_note = fields.Char(
        string="Review Note", copy=False,
        help="What needs checking. Shown next to the flag, not required to set it.")

    def action_retail_previous_cycle(self):
        """Move to the payslip of the same employee for the previous financial month, creating
        it in draft if none exists yet. Confirmed payslips are opened as they are."""
        return self._retail_neighbour_cycle(-1)

    def action_retail_next_cycle(self):
        return self._retail_neighbour_cycle(1)

    def action_retail_current_cycle(self):
        """The payslip of the financial month containing today (21st to 20th), opened or created
        in draft -- the month payroll is usually working on."""
        self.ensure_one()
        date_from, date_to = self.env.company._retail_financial_month()
        return self._retail_open_cycle(date_from, date_to)

    def _retail_open_cycle(self, date_from, date_to):
        neighbour = self.search([('employee_id', '=', self.employee_id.id),
                                 ('date_from', '=', date_from),
                                 ('state', '!=', 'cancel')], limit=1)
        if not neighbour:
            neighbour = self.create({'employee_id': self.employee_id.id,
                                     'date_from': date_from, 'date_to': date_to})
        return {'type': 'ir.actions.act_window', 'res_model': self._name,
                'res_id': neighbour.id, 'view_mode': 'form', 'target': 'current'}

    def action_retail_compute(self):
        """Compute, then say the answer: what the employee takes home after every deduction."""
        self.compute_sheet()
        self.ensure_one()
        currency = self.retail_currency_id
        fmt = lambda amount: formatLang(self.env, amount, currency_obj=currency)  # noqa: E731
        return {
            'type': 'ir.actions.client', 'tag': 'display_notification',
            'params': {
                'title': _("Net pay: %(net)s", net=fmt(self.retail_net_amount)),
                'message': _("Gross %(gross)s, minus %(deductions)s of deductions.",
                             gross=fmt(self.retail_gross_amount),
                             deductions=fmt(self.retail_total_deductions)),
                'type': 'success', 'sticky': False,
                'next': {'type': 'ir.actions.client', 'tag': 'soft_reload'},
            },
        }

    def _retail_neighbour_cycle(self, direction):
        self.ensure_one()
        from dateutil.relativedelta import relativedelta
        anchor = self.date_from + relativedelta(months=direction)
        date_from, date_to = self.env.company._retail_financial_month(anchor)
        return self._retail_open_cycle(date_from, date_to)

    def action_retail_toggle_needs_review(self):
        for payslip in self:
            payslip.retail_needs_review = not payslip.retail_needs_review
            payslip.message_post(body=(
                self.env._("Flagged for review by %(who)s.", who=self.env.user.name)
                if payslip.retail_needs_review else
                self.env._("Review flag cleared by %(who)s.", who=self.env.user.name)))


class RetailTransferPaidMonth(models.Model):
    _inherit = 'retail.employee.transfer'

    @api.model
    def _retail_month_settled(self, employee, departments, date_from, date_to):
        """A month the employee has been paid for is final: a transfer moves
        nothing of it to the new branch."""
        return super()._retail_month_settled(employee, departments, date_from, date_to) \
            or bool(self.env['hr.payslip'].sudo().search_count([
                ('employee_id', '=', employee.id), ('state', 'in', ('done', 'paid')),
                ('credit_note', '!=', True), ('date_from', '<=', date_to),
                ('date_to', '>=', date_from)], limit=1))


class HrPayslipLine(models.Model):
    """Every payslip line opens what is behind it."""
    _inherit = 'hr.payslip.line'

    # The lines of a decided payslip are what was paid. The officer may edit lines on an open one
    # through OCA's own access, and nothing stopped the same on a confirmed one.
    @api.model_create_multi
    def create(self, vals_list):
        lines = super().create(vals_list)
        lines.slip_id._retail_check_open(['line_ids'])
        return lines

    def write(self, vals):
        self.slip_id._retail_check_open(['line_ids'])
        return super().write(vals)

    @api.ondelete(at_uninstall=False)
    def _unlink_except_decided(self):
        self.slip_id._retail_check_open(['line_ids'])

    # OCA leaves both foreign keys unindexed. Reading one payslip's lines was a sequential scan of
    # every line ever computed, and deleting them on each recompute scanned the table once per
    # line through the parent_line_id foreign key: measured 81 ms against 0.4 ms indexed, on a
    # 24-month copy with 54,625 lines.
    slip_id = fields.Many2one(index=True)
    parent_line_id = fields.Many2one(index='btree_not_null')

    retail_legal_reference = fields.Text(
        string="Legal Reference", compute='_compute_retail_legal_reference')

    @api.depends('code', 'slip_id.company_id', 'slip_id.retail_insurance_base',
                 'slip_id.retail_insurance_employee', 'slip_id.retail_insurance_employer')
    @api.depends_context('lang')
    def _compute_retail_legal_reference(self):
        Law = self.env['retail.payroll.law']
        for line in self:
            settings = line.slip_id._retail_settings() if line.slip_id \
                else self.env.company._retail_payroll_settings()
            line.retail_legal_reference = Law._reference(
                line.code, gross_up=settings.retail_tax_gross_up,
                rates=line.slip_id._retail_insurance_rates() if line.slip_id else None) or False

    def action_retail_details(self):
        """The records behind this line: every violation and warning for an attendance line, the
        recorded entries for the deductions line, the advances for the instalment."""
        self.ensure_one()
        # sudo for the employee's id and name only: the employee usually sits in a branch company
        # other than the one the officer has active, and reading them plainly raised an access
        # error on a payslip the officer can see and is working on.
        payslip = self.slip_id.sudo()
        base = [('employee_id', '=', payslip.employee_id.id),
                ('date', '>=', payslip.date_from), ('date', '<=', payslip.date_to)]
        domains = {
            'ABS': [('state', '=', 'absent')],
            'LATE': [('state', 'in', ('permission', 'warning', 'deduction')),
                     ('missing_punch', '=', False), ('hr_decision', '!=', 'deduction')],
            'MANUAL': [('hr_decision', '=', 'deduction')],
            'MISSP': [('missing_punch', '=', True)],
            'MOTAMMEM': [('motammem_minutes', '>', 0)],
            'CAP': [('state', 'in', ('absent', 'warning', 'deduction'))],
        }
        values = {
            'line_id': self.id, 'payslip_id': payslip.id, 'code': self.code,
            'name': self.name, 'employee_id': payslip.employee_id.id,
            'date_from': payslip.date_from, 'date_to': payslip.date_to,
            'daily_rate': payslip.retail_daily_rate,
            'legal_reference': self.retail_legal_reference,
        }
        if self.code in domains:
            Day = self.env['retail.attendance.day'].sudo()
            days = Day.search(base + domains[self.code], order='date')
            confirmed_on = payslip._retail_days_judged_again(domains[self.code], days)
            # Owner's rule: the permission balance is read first, the cost second. Only the LATE
            # line ever has a permission-covered day in it -- ABS, MISSP and CAP domains above never
            # include state='permission' -- so this is where the split lives.
            if self.code == 'LATE':
                covered = days.filtered(lambda d: d.state == 'permission')
                days -= covered
                policy = payslip.employee_id.sudo()._retail_policy()
                # Not _permission_minutes_used_in_month: that helper counts strictly BEFORE the
                # day it is given, which is right when the day engine is asking "what is left
                # before I judge today" but wrong here, where date_to is the payslip's own last
                # day and must be counted IN, not excluded because it is the cutoff. Its filter
                # still applies: a day on an unconfirmed roster spent none of the balance when the
                # engine judged the month, so the slip must not show it as spent either.
                charged = Day.search([
                    ('employee_id', '=', payslip.employee_id.id),
                    ('permission_used', '=', True),
                    ('roster_unapproved', '=', False),
                    ('date', '>=', payslip.date_from), ('date', '<=', payslip.date_to),
                ]) if confirmed_on is None else confirmed_on
                balance = policy.permission_balance_minutes if policy else 0
                late_used, requested_used = charged._retail_split_used(balance)
                values.update(
                    show_permission_summary=True,
                    permission_balance_minutes=balance,
                    permission_used_minutes=sum(charged.mapped('permission_minutes_charged')),
                    split_balance=payslip.date_to >= SPLIT_BALANCE_FROM,
                    late_left_minutes=balance // 2 - late_used,
                    requested_left_minutes=balance // 2 - requested_used,
                    permission_day_ids=[(6, 0, covered.ids if confirmed_on is None else [])])
                values['permission_left_minutes'] = max(
                    0, values['permission_balance_minutes'] - values['permission_used_minutes'])
            if confirmed_on is None:
                values.update(show_days=True, day_ids=[(6, 0, days.ids)])
            else:
                # The hourly run judged these days again: today's would explain another figure.
                values.update(
                    show_confirmed_details=True,
                    confirmed_details=self.env['retail.salary.charge.report']
                    ._retail_line_sentences(payslip, self.code, confirmed_on))
        elif self.code in ('PEN', 'ADV'):
            charges = (payslip.retail_charge_ids if self.code == 'PEN'
                       else payslip.retail_advance_ids)
            values.update(show_charges=True, charge_ids=[(6, 0, charges.ids)])
        elif self.code in HrPayslip._RETAIL_EXCLUDABLE_FIGURES:
            exclusion = self.env['retail.payslip.line.exclusion'].sudo().search(
                [('payslip_id', '=', payslip.id), ('code', '=', self.code)], limit=1)
            values.update(
                show_exclusion=True, excludable_code=self.code,
                exclusion_id=exclusion.id or False)
        else:
            message = self.retail_legal_reference or ''
            if self.code == 'TRANSPORT':
                parts = [payslip.retail_transport_detail or '']
                parts += [_("%(request)s: %(amount)s", request=request.display_name,
                            amount="{:,.2f}".format(request.total_amount))
                          for request in payslip.retail_travel_ids]
                parts.append(message)
                message = "\n".join(part for part in parts if part)
            return {
                'type': 'ir.actions.client', 'tag': 'display_notification',
                'params': {'title': self.name, 'message': message,
                           'sticky': True, 'type': 'info'},
            }
        detail = self.env['retail.payslip.line.detail'].sudo().create(values)
        return {
            'type': 'ir.actions.act_window',
            'name': _("%(line)s: %(employee)s", line=self.name,
                      employee=payslip.employee_id.name),
            'res_model': 'retail.payslip.line.detail',
            'res_id': detail.id,
            'view_mode': 'form',
            'target': 'current',
            'context': {'retail_daily_rate': payslip.retail_daily_rate},
        }
