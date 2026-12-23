"""The end-of-service settlement: what is still owed, both ways, when somebody leaves.

WHY THIS EXISTS
---------------
Departures are recorded (retail.departure archives the person with a reason, and the
dashboard's Turnover tab counts them) and the last month's payslip is computed correctly, because
the engine already pays only the calendar days the contract covered. Everything AFTER that was
done on paper:

  * the advance they still owe, which nothing recovered once they stopped having payslips
  * the annual leave they never took, which the regulation pays in cash at the end
  * the gratuity

So the money was right up to the last payslip and hand-written after it, which is exactly where a
leaver gets short-paid or over-paid and nobody can reconstruct why months later.

WHAT IS COMPUTED AND WHAT IS DELIBERATELY NOT
---------------------------------------------
Three of the four parts are already facts the system holds, so they are computed and each names
where it came from:

  * the final month's pay -- the NET line of the last payslip, which the engine produces;
                                   when HR has not made it, the settlement makes it, and confirms
                                   it when it is settled (one payslip a month, never a second)
  * unused annual leave -- the days still owed on the last working day, at the daily wage
                                   (work regulation, and Labour Law 14/2025 on leave not taken)
  * the outstanding advance -- the residual of every unsettled advance, recovered here

The gratuity is NOT computed. Its rules have not arrived (house rule 8: do not build on HR rules
that are not here yet), and a formula invented for it would be indistinguishable from one the
owner had approved. It is a field somebody enters with a note, and the settlement says plainly
that it was entered by hand rather than worked out. When the regulation arrives, that field grows
a compute and nothing else here changes.

SETTLED MEANS FROZEN
--------------------
Every figure is a stored compute whose dependencies are real fields: the employee, the last
working day, the final payslip's lines, the amounts entered by hand, and the settlement's own
advance repayments. None of them can move once the settlement is settled -- the inputs are refused
and a confirmed payslip's lines are fixed -- so nothing recomputes a settled figure. The leave
days and the open advances are found with searches no dependency can watch; on a draft they are
brought up to date by Refresh, and once more at the moment of settling.
"""
import base64

from odoo import _, api, fields, models
from odoo.exceptions import AccessError, UserError

from .retail_payroll_records import refuse_own_pay
from .hr_payslip_confirm import settling_final

# What a settlement is settled on. Changing one afterwards would change what was paid without
# anybody settling it again, so once it is no longer a draft they are refused.
SETTLED_ON = ('employee_id', 'last_working_day', 'final_payslip_id', 'gratuity_amount',
              'gratuity_note', 'other_additions', 'other_deductions', 'other_note',
              'penalty_handling')


class RetailFinalSettlement(models.Model):
    _name = 'retail.final.settlement'
    # Its «الفروع» side panel lists every branch (ar_hr, retail_branch_panel).
    _retail_branch_panel_fields = ('department_id',)
    _description = "End-of-service settlement"
    _order = 'last_working_day desc, id desc'
    # Paid on the 10th by the General Manager's final approval, as the month's payslips are paid.
    _inherit = ['mail.thread', 'retail.payable.mixin']

    name = fields.Char(string="Reference", readonly=True, copy=False, default="/")
    employee_id = fields.Many2one(
        'hr.employee', string="Employee", required=True, tracking=True,
        domain=[('active', 'in', (True, False))],
        help="Archived people are offered too: the settlement is usually drawn up after the "
             "departure has been recorded.")
    # Both taken when the employee is chosen and kept: a stored related would follow a later
    # transfer and file the settlement under a branch the person never left from.
    department_id = fields.Many2one(
        'hr.department', string="Branch", compute='_compute_from_employee', store=True,
        precompute=True, readonly=True)
    company_id = fields.Many2one(
        'res.company', string="Company", required=True, compute='_compute_from_employee',
        store=True, precompute=True, readonly=True)
    currency_id = fields.Many2one('res.currency', related='company_id.currency_id')
    last_working_day = fields.Date(
        string="Last Working Day", required=True, tracking=True,
        compute='_compute_last_working_day', store=True, precompute=True, readonly=False)
    # The employee's file is the one place the reason is kept (the Departures screen writes it
    # there); a second copy typed here disagreed with it. Not limited to HR officers as on the
    # employee: whoever reads the settlement -- Finance, the General Manager -- reads why. Followed
    # only while a draft: re-hiring the person clears the reason on their file, and a settled
    # settlement keeps what it was settled on. Asked here when the file has none: settling writes it
    # to the file with the last working day.
    departure_reason_id = fields.Many2one(
        'hr.departure.reason', string="Reason for Leaving",
        compute='_compute_departure_reason', store=True, readonly=False,
        groups='base.group_user')
    departure_on_file = fields.Boolean(string="Departure on File",
                                       compute='_compute_departure_on_file')
    # What the pay needs from the employee's file, completed here where it is missing: written to
    # the file, not kept twice.
    employee_wage = fields.Monetary(
        string="Monthly Wage", currency_field='currency_id', compute='_compute_file_facts',
        inverse='_inverse_file_facts')
    employee_contract_start = fields.Date(
        string="Contract Start", compute='_compute_file_facts', inverse='_inverse_file_facts')
    employee_hire_date = fields.Date(
        string="Hire Date", compute='_compute_file_facts', inverse='_inverse_file_facts')
    file_gaps = fields.Boolean(string="File Missing Pay Facts", compute='_compute_file_facts')
    state = fields.Selection(
        [('draft', "Draft"), ('done', "Settled"), ('cancel', "Cancelled")],
        default='draft', required=True, tracking=True, copy=False)

    # ---------------------------------------------------------------- what the system knows

    final_payslip_id = fields.Many2one(
        'hr.payslip', string="Final Payslip", copy=False,
        help="The last month's payslip. The engine already pays only the calendar days the "
             "contract covered, so the partial month needs no special arithmetic.")
    final_payslip_created_here = fields.Boolean(
        string="Final Payslip Made by the Settlement", readonly=True, copy=False,
        help="Nobody had made the final month's payslip, so the settlement made it with the "
             "payroll engine. It is confirmed together with the settlement.")
    # The final month's payslip was already confirmed when the settlement found it: it may have been
    # paid with the month's payroll, or held back because the departure was on file when the salary
    # sheet was printed. Only HR knows which, so HR says, and the settlement pays its net only when
    # it was not paid.
    final_payslip_confirmed_before = fields.Boolean(
        string="Final Payslip Already Confirmed", readonly=True, copy=False)
    final_month_paid = fields.Selection(
        [('unpaid', "Not paid yet: the settlement pays it"),
         ('paid', "Already paid with the month's payroll")],
        string="Final Month", copy=False, tracking=True,
        help="Asked only when the final month's payslip was confirmed before the settlement: "
             "paid with the month's payroll, it is not paid again here.")
    undo_pending = fields.Boolean(
        string="Undo Waiting for Approval", compute='_compute_undo_pending')
    user_may_act = fields.Boolean(compute='_compute_user_may_act')
    final_payslip_net = fields.Monetary(
        string="Final Month Net", compute='_compute_retail_final_month', store=True,
        currency_field='currency_id')
    # A rate, not an amount: Monetary would round it to the piastre before it is multiplied by
    # the days, and 21 days at 7,000 / 26 came to 5,653.83 instead of 5,653.85.
    daily_rate = fields.Float(
        string="Daily Wage", digits=(16, 4), compute='_compute_retail_final_month',
        store=True)
    leave_days_unused = fields.Float(
        string="Unused Annual Leave Days", digits=(16, 2),
        compute='_compute_retail_leave', store=True,
        help="The annual leave due in the leave year of the last working day, plus any carried "
             "into it, less the annual leave approved and dated up to that day. A request still "
             "waiting, or leave approved for later in the year, was never taken.")
    leave_balance_unknown = fields.Boolean(
        string="Leave Balance Unknown", compute='_compute_retail_leave', store=True,
        help="The employee has no hire date on file, so the leave year and what is due in it "
             "cannot be worked out. The days read zero because they are unknown, not because "
             "none are owed; settling is refused until the hire date is recorded.")
    leave_cash_amount = fields.Monetary(
        string="Unused Annual Leave", compute='_compute_retail_total', store=True,
        currency_field='currency_id',
        help="The unused annual leave days at the daily wage.")
    repayment_ids = fields.One2many(
        'retail.advance.repayment', 'settlement_id', string="Advance Repayments",
        readonly=True)
    advance_residual = fields.Monetary(
        string="Advance Still Owed", compute='_compute_retail_advances', store=True,
        currency_field='currency_id',
        help="What is left of every advance that was never fully recovered. Taken off the "
             "settlement, because there is no further payslip to take it from.")
    advance_charge_ids = fields.Many2many(
        'retail.salary.charge', string="Advances Recovered Here", readonly=True, copy=False,
        compute='_compute_retail_advances', store=True)
    # A deduction approved on somebody who left -- a cashier's shortage found after the last day,
    # say -- is taken off the settlement, there being no payslip after it. What the final month's
    # own payslip takes is not counted twice.
    deduction_charge_ids = fields.Many2many(
        'retail.salary.charge', 'retail_final_settlement_deduction_rel',
        'settlement_id', 'charge_id', string="Deductions Taken Here", readonly=True, copy=False,
        compute='_compute_retail_deductions', store=True)
    deductions_amount = fields.Monetary(
        string="Recorded Deductions", compute='_compute_retail_deductions', store=True,
        currency_field='currency_id',
        help="Deductions approved on the employee that no payslip took: taken off the "
             "settlement.")
    # What somebody leaves with is paid on the 10th after the financial month of their last working
    # day -- the 21st to the 20th.
    pay_date = fields.Date(
        string="Pay Date", compute='_compute_pay_date', store=True, index=True,
        help="The 10th after the financial month of the last working day: the day the final "
             "settlements of that month are paid.")

    # ---------------------------------------------------------------- what somebody enters

    # (review PAY-R2): a final month whose deductions run past the pay forgave its penalties to stay
    # at zero, though the settlement may hold leave cash that could take them. HR chooses,
    # settlement by settlement.
    penalty_handling = fields.Selection(
        [('forgive', "Forgiven, so the final month does not go below zero"),
         ('settle', "Taken from the settlement")],
        string="Penalties of the Final Month", default='forgive', required=True,
        help="Only matters when the final month's deductions are more than it pays. Forgiven: "
             "the penalties give way and the month nets to zero. Taken from the settlement: the "
             "month nets below zero and the settlement takes the difference from what it pays.")
    gratuity_amount = fields.Monetary(
        string="End-of-Service Gratuity", currency_field='currency_id', tracking=True,
        help="Entered by hand: the gratuity rules have not been issued yet, so nothing here "
             "works it out. Write where the figure came from in the note beside it.")
    gratuity_note = fields.Char(string="How the Gratuity Was Worked Out", tracking=True)
    other_additions = fields.Monetary(
        string="Other Additions", currency_field='currency_id', tracking=True)
    other_deductions = fields.Monetary(
        string="Other Deductions", currency_field='currency_id', tracking=True)
    other_note = fields.Char(string="Reason for the Other Amounts", tracking=True)

    total_amount = fields.Monetary(
        string="Total Payable", compute='_compute_retail_total', store=True,
        currency_field='currency_id')

    # The employment a settlement ends: since the last approved return before its last day
    # (ar_hr's employee return), or the first one when there is none. Somebody taken back and
    # leaving again is settled again; one employment is still settled once, in Postgres.
    employment_start = fields.Date(
        string="Employment Since Return", compute='_compute_employment_start', store=True,
        readonly=True, copy=False)

    _one_settlement_per_employment = models.UniqueIndex(
        "(employee_id, COALESCE(employment_start, '1900-01-01'::date)) WHERE state = 'done'",
        "This employee already has a settled end-of-service settlement for this employment. "
        "Cancel it before drawing up another.",
    )

    @api.depends('employee_id', 'last_working_day')
    def _compute_employment_start(self):
        returns = self.env['retail.employee.return'].sudo().search(
            [('employee_id', 'in', self.employee_id.ids), ('state', '=', 'approved')])
        for settlement in self:
            back = returns.filtered(
                lambda r: r.employee_id == settlement.employee_id and settlement.last_working_day
                and r.return_date <= settlement.last_working_day).mapped('return_date')
            settlement.employment_start = max(back) if back else False

    @api.depends('employee_id')
    def _compute_last_working_day(self):
        for settlement in self:
            settlement.last_working_day = settlement.employee_id.sudo().departure_date \
                or settlement.last_working_day or fields.Date.context_today(settlement)

    @api.depends('employee_id.departure_reason_id', 'state')
    def _compute_departure_reason(self):
        for settlement in self:
            on_file = settlement.employee_id.sudo().departure_reason_id
            # The file's reason while a draft; with none on file, what was chosen here stays.
            if settlement.state == 'draft' and on_file:
                settlement.departure_reason_id = on_file
            else:
                settlement.departure_reason_id = settlement.departure_reason_id

    @api.depends('employee_id')
    def _compute_departure_on_file(self):
        for settlement in self:
            employee = settlement.employee_id.sudo()
            settlement.departure_on_file = bool(employee.departure_date
                                                and employee.departure_reason_id)

    @api.depends('employee_id')
    def _compute_file_facts(self):
        for settlement in self:
            employee = settlement.employee_id.sudo()
            version = employee.version_id
            settlement.employee_wage = version.wage if version else 0.0
            settlement.employee_contract_start = version.contract_date_start if version else False
            settlement.employee_hire_date = employee.hire_date
            settlement.file_gaps = bool(employee) and not (
                version and version.wage > 0 and version.contract_date_start
                and employee.hire_date)

    def _inverse_file_facts(self):
        for settlement in self:
            if settlement.state != 'draft' or not settlement.employee_id:
                continue
            settlement._retail_check_may_change()
            employee = settlement.employee_id.sudo()
            version = employee.version_id
            hired = settlement.employee_hire_date
            if hired and hired != employee.hire_date:
                employee.with_env(self.env).check_access('write')
                employee.hire_date = hired
            if version:
                values = {}
                if settlement.employee_wage and settlement.employee_wage != version.wage:
                    if version.wage:
                        # A change, not a gap filled: as the user, so it is decided like any other
                        # wage change -- at once by HR, waiting for HR's approval from anybody else,
                        # never one's own -- and is refused to a role that may not edit contracts.
                        # Written in sudo, finance could rewrite a wage from the settlement form.
                        version.with_env(self.env).write({'wage': settlement.employee_wage})
                    else:
                        values['wage'] = settlement.employee_wage
                if settlement.employee_contract_start \
                        and settlement.employee_contract_start != version.contract_date_start:
                    values['contract_date_start'] = settlement.employee_contract_start
                if values:
                    # In sudo, for what the user may write on the contract anyway: hr.version
                    # gates its fields further than its access line.
                    version.with_env(self.env).check_access('write')
                    version.write(values)
            settlement._retail_complete_contract_start()
            # Read from the file again: they depend on the employee, not on what was written to
            # their version, so the cache still held the gap just filled.
            settlement.invalidate_recordset(['employee_wage', 'employee_contract_start',
                                             'employee_hire_date', 'file_gaps'])
            settlement._retail_refresh()

    def _retail_complete_contract_start(self):
        """A first contract with no start begins on the hire date: the file showed the hire
        date and the settlement said there was no contract start."""
        for settlement in self:
            employee = settlement.employee_id.sudo()
            version = employee.version_id
            if version and not version.contract_date_start and employee.hire_date \
                    and len(employee.version_ids) == 1:
                version.contract_date_start = employee.hire_date

    def _compute_undo_pending(self):
        pending = self.env['retail.settlement.undo'].sudo().search(
            [('settlement_id', 'in', self.ids), ('gm_state', '=', 'pending')]).settlement_id
        for settlement in self:
            settlement.undo_pending = settlement in pending

    @api.depends_context('uid')
    def _compute_user_may_act(self):
        user = self.env.user
        may_act = user._is_system() or not user._retail_is_watch_only()
        for settlement in self:
            settlement.user_may_act = may_act

    @api.depends('employee_id')
    def _compute_from_employee(self):
        for settlement in self:
            employee = settlement.employee_id.sudo()
            settlement.department_id = employee.department_id
            settlement.company_id = employee.company_id or self.env.company

    @api.depends('final_payslip_id', 'final_payslip_id.line_ids.total', 'employee_id',
                 'last_working_day')
    def _compute_retail_final_month(self):
        for settlement in self:
            payslip = settlement.final_payslip_id.sudo()
            settlement.final_payslip_net = payslip._retail_report_figures()['net'] \
                if payslip else 0.0
            settlement.daily_rate = settlement._retail_daily_rate()

    def _retail_daily_rate(self):
        """The daily wage the settlement values leave at: the same definition payroll uses.

        The monthly wage over 30. Taken from the final payslip when there is one, so the settlement and the
        last payslip can never value a day differently. Rounded once, here, so the stored rate and the
        amount worked out from it agree.
        """
        self.ensure_one()
        if self.final_payslip_id:
            return round(self.final_payslip_id.sudo().retail_daily_rate or 0.0, 4)
        version = self.employee_id.sudo().version_id
        if not (version and self.last_working_day):
            return 0.0
        company = self.company_id or self.env.company
        start, end = company._retail_financial_month(self.last_working_day)
        return round(version._retail_cycle_daily_rate(start, end), 4)

    @api.depends('employee_id', 'last_working_day')
    def _compute_retail_leave(self):
        for settlement in self:
            days, unknown = settlement._retail_leave_owed()
            settlement.leave_days_unused = days
            settlement.leave_balance_unknown = unknown

    def _retail_leave_owed(self):
        """(days, unknown): the annual leave still owed on the last working day.

        Not ar_leave's balance as it stands, which counts requests still waiting and leave
        approved for later in the year -- days a leaver never takes, and which were taken off
        the cash. What reduces it here is what was actually taken: annual leave approved and
        dated up to the last working day, and absences HR excused against the balance. Leave HR
        granted outside the balance was forgiven, so the card does not count it and neither does
        the cash here.
        """
        self.ensure_one()
        employee = self.employee_id.sudo()
        day = self.last_working_day
        if not (employee and day):
            return 0.0, False
        due = employee._retail_annual_entitlement_on(day)
        if due is None:
            return 0.0, True
        start, end = employee._retail_leave_year_of(day)
        if not start:
            return 0.0, False
        annual = self.env.ref('ar_leave.leave_type_annual')
        taken = sum(self._retail_leave_days_until(leave, day)
                    for leave in self.env['hr.leave'].sudo().search([
                        ('employee_id', '=', employee.id), ('holiday_status_id', '=', annual.id),
                        ('state', '=', 'validate'), ('retail_outside_balance', '=', False),
                        ('request_date_from', '>=', start), ('request_date_from', '<=', day)]))
        # The absences that still take their day: not one that became worked, nor one under the
        # annual leave just counted.
        taken += len(employee._retail_balance_reviews(start, day, leave_states=('validate',)))
        # Last year's carry-over still awaiting HR's decision is owed whichever way it goes -- its
        # only choices are carry and cash, never lapse -- so it is counted as carried rather than
        # dropped. Confirming the settlement records that decision, so payroll does not pay it
        # again. At what the old year left today, not the figure it closed with.
        pending = sum(max(row.days + row._retail_days_drift(), 0.0)
                      for row in self._retail_pending_carryover())
        # Unless a "set the balance" adjustment in this leave year already holds them: it fixed the
        # whole balance from paper, against a figure worked out without the rows still pending, so
        # counting them as well paid them twice.
        if self._retail_set_balance_holds(start, end):
            pending = 0.0
        owed = (due + employee._retail_annual_carried_into(start) + pending
                + employee._retail_annual_adjusted_in(start, end) - taken)
        return max(round(owed, 2), 0.0), False

    @staticmethod
    def _retail_leave_days_until(leave, day):
        """The part of `leave` taken up to `day`. A leave running past the last working day was
        counted whole, though nothing after the departure is worked, paid or cashed. Its own day count, shared out over its working days as Odoo counted
        them, so Fridays and public holidays come out as they did on the leave."""
        if not leave.request_date_to or leave.request_date_to <= day:
            return leave.number_of_days
        employee = leave.employee_id
        include_holidays = leave.holiday_status_id.include_public_holidays_in_duration
        # The domain hr.leave._get_durations counts the leave's own days with.
        domain = [('time_type', '=', 'leave'),
                  '|', ('holiday_id', '=', False), ('holiday_id', '!=', leave.id)]
        hours = employee.with_context(compute_leaves=not include_holidays)._list_work_time_per_day(
            leave.date_from, leave.date_to, calendar=leave.resource_calendar_id or None,
            domain=domain).get(employee.id, [])
        total = sum(spent for _on, spent in hours)
        if not total:
            return leave.number_of_days
        before = sum(spent for on, spent in hours if on <= day)
        return leave.number_of_days * before / total

    def _retail_set_balance_holds(self, start, end):
        """Whether a "set the balance" adjustment in the leave year [start, end] already holds
        the carry-over still pending; ar_leave's carried_into applies the same rule once the row
        is decided."""
        return bool(self.env['retail.leave.adjustment'].sudo().search_count([
            ('employee_id', '=', self.employee_id.id), ('balance_type', '=', 'annual'),
            ('method', '=', 'set'), ('date', '>=', start), ('date', '<=', end)]))

    def _retail_pending_carryover(self):
        """Year-end rows carrying into the leave year of the last working day, still undecided."""
        self.ensure_one()
        Carryover = self.env['retail.leave.carryover'].sudo()
        employee = self.employee_id.sudo()
        if not (employee and self.last_working_day):
            return Carryover
        start, _end = employee._retail_leave_year_of(self.last_working_day)
        if not start:
            return Carryover
        return Carryover.search([('employee_id', '=', employee.id), ('state', '=', 'pending'),
                                 ('next_year_start', '=', start)])

    @api.depends('employee_id', 'repayment_ids.amount', 'final_payslip_id.state')
    def _compute_retail_advances(self):
        """A draft reads what is still owed; anything else, what it recovered itself. Read live
        on a settled one, the advance it recovered would no longer be owed, and the total would
        pay the advance back to the leaver."""
        for settlement in self:
            if settlement.state == 'draft':
                advances = settlement._retail_open_advances()
                residual = sum(advances.mapped('residual'))
                # A final month still open takes its instalment when it is confirmed, before the
                # settlement recovers the rest: counted here too, the draft HR sends to the
                # General Manager took that instalment twice and read short of what is settled.
                payslip = settlement.final_payslip_id.sudo()
                if payslip and payslip.state in ('draft', 'verify'):
                    residual -= payslip.retail_advance_amount
            else:
                repayments = settlement.sudo().repayment_ids
                advances = repayments.advance_id
                residual = sum(repayments.mapped('amount'))
            settlement.advance_charge_ids = [(6, 0, advances.ids)]
            settlement.advance_residual = round(residual, 2)

    @api.depends('employee_id', 'state', 'final_payslip_id.state')
    def _compute_retail_deductions(self):
        """A draft reads what is still open; anything else, what it took itself."""
        Charge = self.env['retail.salary.charge'].sudo()
        for settlement in self:
            if settlement.state == 'draft':
                charges = settlement._retail_open_deductions()
            elif settlement.id:
                charges = Charge.search([('final_settlement_id', '=', settlement.id)])
            else:
                charges = Charge.browse()
            settlement.deduction_charge_ids = [(6, 0, charges.ids)]
            settlement.deductions_amount = round(sum(charges.mapped('amount')), 2)

    def _retail_open_deductions(self):
        """The deductions approved on this employee that nothing has taken yet, less those the
        final month's open payslip will take when it is confirmed."""
        self.ensure_one()
        if not self.employee_id:
            return self.env['retail.salary.charge']
        charges = self.env['retail.salary.charge'].sudo().search([
            ('employee_id', '=', self.employee_id.id), ('charge_type', '=', 'deduction'),
            ('state', '=', 'approved'), ('payslip_id', '=', False),
            ('final_settlement_id', '=', False)])
        payslip = self.final_payslip_id.sudo()
        if payslip and payslip.state in ('draft', 'verify'):
            charges -= payslip.retail_charge_ids
        return charges

    @api.depends('last_working_day')
    def _compute_pay_date(self):
        for settlement in self:
            settlement.pay_date = self.env['res.company']._retail_final_pay_day(
                settlement.last_working_day)

    @api.depends('final_payslip_net', 'leave_days_unused', 'daily_rate', 'gratuity_amount',
                 'other_additions', 'other_deductions', 'advance_residual', 'final_month_paid',
                 'deductions_amount', 'payroll_correction_amount')
    def _compute_retail_total(self):
        for settlement in self:
            settlement.leave_cash_amount = round(
                settlement.leave_days_unused * settlement.daily_rate, 2)
            final_net = 0.0 if settlement.final_month_paid == 'paid' \
                else settlement.final_payslip_net
            settlement.total_amount = round(
                final_net + settlement.leave_cash_amount
                + (settlement.gratuity_amount or 0.0) + (settlement.other_additions or 0.0)
                + settlement.payroll_correction_amount
                - settlement.advance_residual - settlement.deductions_amount
                - (settlement.other_deductions or 0.0), 2)

    # ---------------------------------------------------------------- paid on the 10th

    def _retail_pay_state_depends(self):
        return ['state']

    def _retail_payable_ready(self):
        return self.state == 'done'

    def _retail_payable_amount(self):
        return self.total_amount

    def _retail_payable_version(self):
        return self.employee_id.sudo().version_id

    def _retail_payable_branch(self):
        return self.department_id

    def _retail_final_payslip_paid_here(self):
        """The final month's payslips this settlement pays: confirmed, and not already paid with
        the month's payroll."""
        return self.filtered(lambda s: s.final_month_paid != 'paid').final_payslip_id.filtered(
            lambda slip: slip.state == 'done')

    def _retail_stamp_paid(self, day, method, note=False):
        # The final month is paid with the settlement, on the same day and the same way.
        result = super()._retail_stamp_paid(day, method, note)
        self._retail_final_payslip_paid_here().filtered(
            lambda slip: not slip.retail_paid_on)._retail_stamp_paid(day, method, note)
        return result

    def _retail_unpay(self, reason):
        paid_with = {settlement: settlement._retail_final_payslip_paid_here().filtered(
            lambda slip, day=settlement.retail_paid_on: slip.retail_paid_on == day)
            for settlement in self}
        result = super()._retail_unpay(reason)
        for payslips in paid_with.values():
            payslips._retail_unpay(reason)
        return result

    def _retail_paid_label(self):
        """How it is (or will be) paid, for the sheet: as paid, or as the file says today."""
        self.ensure_one()
        # The words the payroll sheet's payment column uses, from the employee's file.
        version = self.env['hr.version']
        labels = dict(version._fields['retail_payment_method']._description_selection(
            self.env))
        if self.retail_paid_method:
            return labels[self.retail_paid_method]
        method = self._retail_pay_method()
        return labels.get(method, '') if method else ''

    def action_retail_settlement_sheet(self):
        """The final settlements chosen, in the payroll sheet's shape, as an Excel file."""
        settlements = self.filtered(lambda s: s.state != 'cancel')
        if not settlements:
            raise UserError(_("Choose the final settlements to put on the sheet."))
        days = settlements.mapped('last_working_day')
        company = settlements[0].company_id
        start = company._retail_financial_month(min(days))[0]
        end = company._retail_financial_month(max(days))[1]
        report = self.env['retail.salary.charge.report'].create(
            {'date_from': start, 'date_to': end})
        content = report._final_settlement_sheet_xlsx(settlements)
        pay_days = sorted(set(d for d in settlements.mapped('pay_date') if d))
        name = "شيت التصفيات %s.xlsx" % (
            "صرف %s" % pay_days[0] if len(pay_days) == 1 else "%s - %s" % (start, end))
        attachment = self.env['ir.attachment'].create({
            'name': name, 'datas': base64.b64encode(content), 'res_model': report._name,
            'res_id': report.id,
            'mimetype': 'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet'})
        return {'type': 'ir.actions.act_url', 'target': 'self',
                'url': '/web/content/%s?download=true' % attachment.id}

    def action_retail_final_approval(self):
        """The General Manager's final approval on the settlements chosen, on their pay date."""
        days = set(self.filtered(lambda s: s.retail_pay_state == 'waiting').mapped('pay_date'))
        return self.env['retail.final.approval.wizard']._retail_open(
            self, date=min(days) if len(days) == 1 else None)

    def _retail_open_advances(self):
        """Every advance of this employee that was never fully recovered."""
        self.ensure_one()
        if not self.employee_id:
            return self.env['retail.salary.charge']
        return self.env['retail.salary.charge'].sudo().search([
            ('employee_id', '=', self.employee_id.id),
            ('charge_type', '=', 'advance'),
            ('is_settled', '=', False),
            ('state', 'in', ('approved', 'posted')),
        ])

    # ---------------------------------------------------------------- what may change, and how

    @api.model_create_multi
    def create(self, vals_list):
        if not self.env.su and any(vals.get('state', 'draft') != 'draft' for vals in vals_list):
            raise UserError(_("A settlement starts as a draft and is settled with its button."))
        # Numbered from the start: a draft read "/" until the day it was settled.
        for vals in vals_list:
            if vals.get('name', '/') == '/':
                vals['name'] = self.env['ir.sequence'].sudo().next_by_code(
                    'retail.final.settlement') or '/'
        settlements = super().create(vals_list)
        settlements._retail_complete_contract_start()
        return settlements

    def write(self, vals):
        # The buttons write the state themselves, after their checks; written straight, a
        # settlement could be marked settled without recovering the advance, or reopened while
        # its repayments stayed booked.
        if 'state' in vals and not self.env.su:
            raise UserError(_(
                "A settlement is settled, set back to draft or cancelled with its buttons."))
        decided = self.filtered(lambda s: s.state != 'draft')
        if decided and set(vals) & set(SETTLED_ON):
            raise UserError(_(
                "%(name)s is no longer a draft, so what it was settled on cannot change. Set it "
                "back to draft first.", name=decided[0].display_name))
        result = super().write(vals)
        if 'penalty_handling' in vals:
            # The final month is worked out again under the choice, so the draft shows it.
            for settlement in self.filtered('final_payslip_id'):
                payslip = settlement.final_payslip_id
                if payslip.state in ('draft', 'verify'):
                    payslip.sudo().compute_sheet()
            self._retail_refresh()
        return result

    @api.ondelete(at_uninstall=False)
    def _unlink_except_settled(self):
        if any(settlement.state == 'done' for settlement in self):
            raise UserError(_(
                "A settled settlement cannot be deleted. Set it back to draft or cancel it "
                "first, which also puts the advance it recovered back as owed."))

    def _retail_refresh(self):
        """Read every figure again from the records as they stand now. A draft only: the leave
        days and the open advances are found with searches no dependency can watch."""
        # The last working day as HR set it on the settlement: re-reading the employee would put
        # back the departure on file, and a correction typed before pressing Settle was lost.
        days = {settlement.id: settlement.last_working_day for settlement in self}
        self.modified(['employee_id', 'last_working_day', 'final_payslip_id'])
        for settlement in self:
            if days[settlement.id] and settlement.last_working_day != days[settlement.id]:
                settlement.last_working_day = days[settlement.id]

    def _retail_unsettle(self):
        """What this settlement took is owed again: the advance's repayments come off, and the
        deductions and corrections it carried are open again for whatever pays next."""
        self._retail_check_not_paid(_("undone"))
        self.sudo().repayment_ids.unlink()
        self.env['retail.salary.charge'].sudo().search([
            ('final_settlement_id', 'in', self.ids)]).write(
            {'state': 'approved', 'final_settlement_id': False})
        self.env['retail.payroll.correction'].sudo().search([
            ('final_settlement_id', 'in', self.ids)])._retail_release_settlement()
        self.modified(['repayment_ids', 'state'])

    # ---------------------------------------------------------------- actions

    def _retail_close_the_employment(self):
        """Close the employment on the last working day, recording it where it is not recorded.

        a settlement is made for anybody, with no earlier step to go through
        first. It used to refuse until Departures had been run, because the month is prorated by
        the days employed (`hr.payslip._retail_employed_span`) and a person still on file as
        employed is paid the whole of it. So instead of refusing, the settlement records the
        departure itself -- the same two dates Departures writes -- and lets the attendance side
        clean up after it. Nobody is archived: leaving is a date on the file, not the removal of
        a history.
        """
        self.ensure_one()
        employee = self.employee_id.sudo()
        if self.env['retail.employee.return'].sudo().search_count([
                ('employee_id', '=', employee.id), ('state', '=', 'approved'),
                ('return_date', '>', self.last_working_day)], limit=1):
            # Back at work since: the return closed that employment, and the file is the new one's.
            return
        previous_departure = employee.departure_date
        values = {}
        if employee.departure_date != self.last_working_day:
            values['departure_date'] = self.last_working_day
        if self.departure_reason_id and not employee.departure_reason_id:
            values['departure_reason_id'] = self.departure_reason_id.id
        if values:
            employee.write(values)
        version = employee.version_id
        end = version.contract_date_end if version else False
        # Earlier when the contract ran past the last day; later too when it ended on the last day
        # as it was before HR corrected it. A contract that ended on a date of its own is not
        # stretched.
        if version and (not end or end > self.last_working_day
                        or (end == previous_departure and end < self.last_working_day)):
            version.contract_date_end = self.last_working_day
        if values or version:
            # The roster rows, the judged days and the stale violations after the last day, the
            # same way Departures leaves them.
            employee._retail_leave_attendance()

    def _retail_ensure_final_payslip(self):
        """Link the payslip of the month the last working day falls in, making it when there is
        none, and compute it if it is still open.

        Never a second payslip for the month: whatever HR already made, in any state but
        cancelled, is the one used, and the engine's one-payslip-a-month check refuses any made
        after it. The month is computed by the payroll engine itself, so the tax, insurance,
        deductions and the advance instalment are what any other payslip would carry, and are
        settled once, when it is confirmed.
        """
        self.ensure_one()
        if self.state != 'draft':
            raise UserError(_("This settlement is not a draft."))
        Payslip = self.env['hr.payslip'].sudo()
        employee, day = self.employee_id, self.last_working_day
        linked = self.final_payslip_id.sudo()
        if linked and (linked.employee_id != employee or linked.state == 'cancel'
                       or not linked.date_from <= day <= linked.date_to):
            # A draft this settlement made for another month is its own leftover; one HR made is
            # theirs to keep.
            leftover = linked if self.final_payslip_created_here \
                and linked.state in ('draft', 'verify') else Payslip
            self.sudo().write({'final_payslip_id': False, 'final_payslip_created_here': False,
                               'final_payslip_confirmed_before': False,
                               'final_month_paid': False})
            # Computing it moved it to 'verify', which OCA does not delete.
            leftover.action_payslip_draft()
            leftover.unlink()
            linked = Payslip
        if not linked:
            found = Payslip.search([
                ('employee_id', '=', employee.id),
                ('date_from', '<=', day), ('date_to', '>=', day),
                ('state', '!=', 'cancel'), ('credit_note', '!=', True)])
            linked = found.sorted(lambda p: p.state != 'done')[:1]
            created = False
            if not linked:
                self._retail_close_the_employment()
                company = self.company_id or self.env.company
                start, end = company._retail_financial_month(day)
                linked = Payslip.create(
                    {'employee_id': employee.id, 'date_from': start, 'date_to': end})
                created = True
            self.sudo().write({'final_payslip_id': linked.id,
                               'final_payslip_created_here': created,
                               'final_payslip_confirmed_before': linked.state == 'done',
                               'final_month_paid': self.final_month_paid
                               if linked.state == 'done' else False})
        if linked.state != 'done':
            # Whatever would stop it being confirmed is said now, when HR sends the settlement,
            # not when the General Manager approves it.
            self._retail_close_the_employment()
            # Inside the settlement's own exemption: a leaver's final month may net below zero,
            # which this settlement absorbs (PAY-1), and nothing outside it may (PAY-R1).
            with settling_final(linked):
                if linked.retail_gm_state == 'pending':
                    # HR had already sent the month to the General Manager, who was told its net.
                    # Recomputing it under sudo here would leave that figure behind its own
                    # lines, and his Approve would dead-end on "the net is now ..., not the ...
                    # you were sent" on a payslip nobody visibly touched. Sending it again
                    # replaces what he was told.
                    linked._retail_send_to_gm()
                else:
                    linked._retail_fill_contract()
                    linked.compute_sheet()
                    linked._retail_check_payable()
        return linked

    def _retail_check_final_month_answered(self):
        """A final payslip confirmed before the settlement: HR has said whether it was paid."""
        self.ensure_one()
        if self.final_payslip_confirmed_before and not self.final_month_paid:
            raise UserError(_(
                "%(name)s's final month payslip was already confirmed before this settlement. "
                "Say whether it was paid with the month's payroll, so it is not paid twice.",
                name=self.employee_id.name or ''))

    def _retail_check_ready(self):
        """What HR has to have written down before a settlement is settled or sent."""
        self.ensure_one()
        if self.state != 'draft':
            raise UserError(_("This settlement is not a draft."))
        if self.gratuity_amount and not self.gratuity_note:
            raise UserError(_(
                "The gratuity is entered by hand because its rules have not been issued yet, so "
                "it needs a note saying where the figure came from."))
        if (self.other_additions or self.other_deductions) and not self.other_note:
            raise UserError(_("The other amounts need a reason written down."))
        self._retail_complete_contract_start()
        self._retail_refresh()
        if self.leave_balance_unknown:
            raise UserError(_(
                "%(name)s has no hire date on file, so the annual leave owed on the last working "
                "day cannot be worked out. Record the hire date, then refresh the figures.",
                name=self.employee_id.name or ''))

    def action_retail_attach_final_payslip(self):
        """The final month's payslip: the one HR made, or one the settlement makes."""
        self._retail_check_may_change()
        self.ensure_one()
        self._retail_complete_contract_start()
        self._retail_ensure_final_payslip()
        return True

    def action_retail_settle(self):
        """Settle it: confirm the final month, record the advance recovery, freeze the figures."""
        self.ensure_one()
        self._retail_check_ready()
        # A leaver's leaving date is locked and corrected only through HR's correction, which
        # moves the drafts with it; a draft still on another day would write that day back.
        employee = self.employee_id.sudo().with_context(active_test=False)
        if not employee.active and employee.departure_reason_id and employee.departure_date \
                and employee.departure_date != self.last_working_day:
            raise UserError(_(
                "%(name)s left on %(left)s according to their file, and this settlement says "
                "%(day)s. Correct the leaving date on the employee (Correct leaving date), or set "
                "the settlement's last working day to %(left)s.",
                name=employee.name, left=employee.departure_date, day=self.last_working_day))
        # The departure on the file, whatever state the final month is in: with that month
        # already confirmed by HR, nothing below recorded it, and the reason chosen here was lost.
        self._retail_close_the_employment()
        payslip = self._retail_ensure_final_payslip()
        self._retail_check_final_month_answered()
        if payslip.state != 'done':
            # Before the advances are read: the payslip books this month's instalment, and the
            # settlement recovers only what is left after it.
            with settling_final(payslip):
                payslip.action_payslip_done()

        # The figures as of now, not as of whenever the draft was last read: a repayment
        # recorded elsewhere since then must not be recovered a second time.
        self._retail_refresh()
        advances = self._retail_open_advances()
        deductions = self._retail_open_deductions()
        corrections = self._retail_open_corrections()

        if self.name == "/":
            self.name = self.env['ir.sequence'].next_by_code(
                'retail.final.settlement') or _("Settlement %(id)s", id=self.id)
        # Settled BEFORE the repayments exist, so that once they do the advance figures are read
        # from them: what this settlement recovered, which is what the draft said was owed.
        self.sudo().write({'state': 'done'})
        pending = self._retail_pending_carryover()
        if pending:
            # Closed whether the settlement counted them or a set balance already held them. A cash
            # request still waiting for the General Manager is withdrawn with it: approved after
            # this, it would have had payroll pay the same days a second time.
            start, end = self.employee_id.sudo()._retail_leave_year_of(self.last_working_day)
            held = self._retail_set_balance_holds(start, end)
            asked = {row: row.gm_requested_by_id.partner_id
                     for row in pending.filtered(lambda row: row.gm_state == 'pending')}
            # Recorded at the figure the settlement counted.
            for row in pending:
                drift = row._retail_days_drift()
                if drift:
                    row.write({'days': max(round(row.days + drift, 2), 0.0),
                               'balance_at_close': round(row.balance_at_close + drift, 2)})
            # Withdrawn, not left looking approved by somebody.
            pending.write({'decision': 'carry', 'state': 'decided', 'decided_by': self.env.uid,
                           'decided_on': fields.Datetime.now(), 'gm_state': False,
                           'gm_note': False, 'gm_approver': False,
                           'gm_requested_by_id': False})
            days = sum(pending.mapped('days'))
            if held:
                self.message_post(body=_(
                    "%(days)s day(s) of last year's unused leave were still awaiting a decision. "
                    "The balance HR set from paper already holds them, so they are recorded as "
                    "carried and nothing more is paid for them.", days=days))
            else:
                self.message_post(body=_(
                    "%(days)s day(s) of last year's unused leave were still awaiting a decision. "
                    "They are paid in this settlement and recorded as carried, so payroll will "
                    "not pay them again.", days=days))
            for row, requester in asked.items():
                row.message_post(body=_(
                    "The cash request was withdrawn by the final settlement %(settlement)s, "
                    "which settled these days.", settlement=self.display_name),
                    partner_ids=requester.ids)
        Repayment = self.env['retail.advance.repayment'].sudo()
        for charge in advances:
            residual = charge.residual
            if residual > 0:
                Repayment.create({'advance_id': charge.id, 'settlement_id': self.id,
                                  'amount': residual, 'date': self.last_working_day})
        # Read before the state moved, then recorded as taken here: from now on the settlement
        # reads them from these links.
        deductions.write({'state': 'posted', 'final_settlement_id': self.id})
        corrections._retail_carry_on_settlement(self)
        self.modified(['state'])
        return True

    def action_retail_refresh(self):
        """Re-read the figures. The leave and the advance balance are found with searches, so
        they are not invalidated when something changes on another screen."""
        self._retail_check_may_change()
        self.ensure_one()
        if self.state != 'draft':
            raise UserError(_("Only a draft is refreshed: a settled settlement keeps the figures "
                              "it was settled on."))
        self._retail_complete_contract_start()
        self._retail_refresh()
        return True

    def _retail_check_may_change(self):
        """The buttons write through sudo, so who may press them is checked here: whoever may
        edit the settlement, except a watch-only reader -- the owner holds the CEO group to read,
        not to act."""
        if self.env.su:
            return
        self.check_access('write')
        user = self.env.user
        if not user._is_system() and user._retail_is_watch_only():
            raise AccessError(_("You follow settlements; you do not change them."))

    def _retail_check_not_own(self):
        """A leaver's last pay, leave cash and gratuity are their pay: an HR officer leaving has
        theirs settled, or undone, by a colleague."""
        refuse_own_pay(self.env, self.employee_id, _(
            "This is your own end-of-service settlement; another HR officer decides it."))

    def _retail_undo_held(self):
        """The settled ones among these, unless HR (or the system) is the one pressing: since
        HR undoes a settlement itself,
        and anybody else's undoing waits for HR's approval -- the operations manager's before."""
        settled = self.filtered(lambda s: s.state == 'done')
        settled._retail_check_not_own()
        Undo = self.env['retail.settlement.undo']
        if settled and Undo._retail_gm_user_approves(Undo._retail_gm_level()):
            return self.browse()
        return settled

    def action_retail_cancel(self):
        self._retail_check_may_change()
        self._retail_check_not_paid(_("cancelled"))
        if any(settlement.state == 'cancel' for settlement in self):
            raise UserError(_("This settlement is already cancelled."))
        if any(settlement.gm_state == 'pending' for settlement in self):
            raise UserError(_("This settlement is waiting for approval. Have it refused first."))
        held = self._retail_undo_held()
        if held:
            return held._retail_ask_undo('cancel')
        self._retail_do_cancel()
        return True

    def action_retail_draft(self):
        self._retail_check_may_change()
        self._retail_check_not_paid(_("set back to draft"))
        if any(settlement.state == 'draft' for settlement in self):
            raise UserError(_("This settlement is already a draft."))
        held = self._retail_undo_held()
        if held:
            return held._retail_ask_undo('draft')
        self._retail_do_draft()
        return True

    def _retail_ask_undo(self, act):
        """The request HR decides, open for whoever asks to write the reason on."""
        self.ensure_one()
        if self.undo_pending:
            raise UserError(_("Undoing this settlement is already waiting for approval."))
        return {
            'type': 'ir.actions.act_window', 'res_model': 'retail.settlement.undo',
            'view_mode': 'form', 'views': [(False, 'form')], 'target': 'new',
            'name': _("Cancel the Settlement") if act == 'cancel' else _("Set Back to Draft"),
            'context': {'default_settlement_id': self.id, 'default_act': act},
        }

    # Private, so not callable over RPC: the public buttons above decide who may undo. In both,
    # the state is written before the repayments come off, so the advance figures are read again
    # under the new state: owed again on a draft, nothing recovered on a cancelled one.
    def _retail_do_cancel(self):
        self.sudo().write({'state': 'cancel'})
        self._retail_unsettle()
        self._retail_reopen_negative_final()

    def _retail_do_draft(self):
        self.sudo().write({'state': 'draft'})
        self._retail_unsettle()
        self._retail_reopen_negative_final()
        self._retail_refresh()

    def _retail_reopen_negative_final(self):
        """A final payslip confirmed below zero was paid only through this settlement's total.
        With the settlement undone nothing nets it, and a confirmed negative salary is what the
        owner ruled out: it goes back to draft with it."""
        for settlement in self:
            payslip = settlement.final_payslip_id
            if payslip.state == 'done' and payslip.retail_net_amount < 0:
                payslip.sudo().action_payslip_draft()
                settlement.message_post(body=_(
                    "The final payslip %(payslip)s had a negative net that only this settlement "
                    "absorbed, so it is back in draft with it.", payslip=payslip.display_name))


class HrPayslipFinalSettlement(models.Model):
    _inherit = 'hr.payslip'

    def _retail_manual_day_carries(self):
        if self._origin.id and self.env['retail.final.settlement'].sudo().search_count([
                ('final_payslip_id', '=', self._origin.id), ('state', 'in', ('draft', 'done'))]):
            return False
        return super()._retail_manual_day_carries()

    def _retail_penalties_forgiven(self):
        if self._origin.id and self.env['retail.final.settlement'].sudo().search_count([
                ('final_payslip_id', '=', self._origin.id), ('state', 'in', ('draft', 'done')),
                ('penalty_handling', '=', 'settle')]):
            return False
        return super()._retail_penalties_forgiven()

    def _retail_check_not_settled_final(self):
        # The settlement paid this payslip's net. Cancelled underneath it, the month would be
        # paid again by the next payslip made for it; set back to draft, the next compute_sheet
        # rewrites its lines and the settled figures move with them.
        settled = self.env['retail.final.settlement'].sudo().search(
            [('final_payslip_id', 'in', self.ids), ('state', '=', 'done')], limit=1)
        if settled:
            raise UserError(_(
                "%(payslip)s is the final month of the settled settlement %(settlement)s, which "
                "paid its net. Cancel the settlement or set it back to draft first.",
                payslip=settled.final_payslip_id.display_name, settlement=settled.display_name))

    def action_payslip_cancel(self):
        self._retail_check_not_settled_final()
        return super().action_payslip_cancel()

    def action_payslip_draft(self):
        # OCA's own method takes a payslip in any state back to draft, and the header here drops
        # its button -- but it stays callable over RPC by anybody who may write on a payslip.
        self._retail_check_not_settled_final()
        return super().action_payslip_draft()

    @api.ondelete(at_uninstall=False)
    def _unlink_except_settled_final(self):
        self._retail_check_not_settled_final()


class HrEmployeeFinalSettlement(models.Model):
    _inherit = 'hr.employee'

    def _retail_settled_final(self):
        """The settled final settlement of this employment, if it is settled: one of a person
        hired again since belongs to the employment before, and settles nothing of this one."""
        self.ensure_one()
        start, _end = self._retail_employment_window()
        return self.env['retail.final.settlement'].sudo().search([
            ('employee_id', '=', self.id), ('state', '=', 'done'),
        ] + ([('last_working_day', '>=', start)] if start else []), limit=1)

    def _retail_employment_start_on(self, day):
        """The start of the employment that ends on `day`, as settlements store it: the last
        approved return on or before it, or False for the first employment."""
        self.ensure_one()
        back = self.env['retail.employee.return'].sudo().search(
            [('employee_id', '=', self.id), ('state', '=', 'approved'),
             ('return_date', '<=', day)], order='return_date desc', limit=1)
        return back.return_date or False

    def _retail_annual_adjusted_in(self, start, end):
        """Less the days an earlier employment's settlement paid out in this leave year: somebody
        back in the same year had them again."""
        adjusted = super()._retail_annual_adjusted_in(start, end)
        since, _last = self._retail_employment_window()
        if not since or since <= start:
            return adjusted
        paid = self.env['retail.final.settlement'].sudo().search([
            ('employee_id', '=', self.id), ('state', '=', 'done'),
            ('last_working_day', '>=', start), ('last_working_day', '<=', end),
            ('last_working_day', '<', since)])
        return adjusted - sum(paid.mapped('leave_days_unused'))

    def _retail_settlements_on(self, day, state):
        self.ensure_one()
        return self.env['retail.final.settlement'].sudo().search([
            ('employee_id', '=', self.id), ('state', '=', state),
            ('employment_start', '=', self._retail_employment_start_on(day))])

    def _retail_check_leaving_date_correctable(self):
        """The settled settlement of this employment was paid on the leaving date as it is."""
        super()._retail_check_leaving_date_correctable()
        for employee in self:
            settled = employee._retail_settlements_on(employee.sudo().departure_date, 'done')
            if settled:
                raise UserError(_(
                    "%(name)s's final settlement %(settlement)s is settled on this leaving date. "
                    "Cancel or reset the settlement first.",
                    name=employee.name, settlement=settled[0].display_name))

    def _retail_leaving_date_corrected(self, old, new):
        """A draft settlement of this employment follows the corrected date: settled as it was,
        it would have written the old date back to the file."""
        followed = super()._retail_leaving_date_corrected(old, new)
        drafts = self._retail_settlements_on(old, 'draft')
        if not drafts:
            return followed
        drafts.write({'last_working_day': new})
        for draft in drafts:
            if draft.final_payslip_id:
                draft._retail_ensure_final_payslip()
        drafts._retail_refresh()
        moved = _("Draft settlement %(names)s moved to the new date and its figures worked out "
                  "again.", names=", ".join(drafts.mapped('display_name')))
        return "%s %s" % (followed, moved) if followed else moved

    def _retail_check_no_settled_final(self, what):
        """Somebody whose final settlement is settled has nothing left to take `what` from."""
        for employee in self:
            settled = employee._retail_settled_final()
            if settled:
                raise UserError(_(
                    "%(employee)s left and their final settlement %(settlement)s is already "
                    "settled, so nothing would take %(what)s. Set the settlement back to draft "
                    "first.", employee=employee.name, settlement=settled.display_name, what=what))



class RetailEmployeeReturnSettlement(models.Model):
    _inherit = 'retail.employee.return'

    def action_hr_approve(self):
        """Coming back waits for nothing, but the month they left in is paid
        by a settlement, and nobody was told when there was none."""
        waiting = self.filtered(lambda record: record.state != 'approved')
        result = super().action_hr_approve()
        for record in waiting.filtered(lambda r: r.state == 'approved' and r.left_date):
            employee = record.employee_id
            if any(employee._retail_settlements_on(record.left_date, state)
                   for state in ('done', 'cancel')):
                continue
            record.sudo().activity_schedule(
                'mail.mail_activity_data_todo', user_id=self.env.uid,
                summary=_("The month %(name)s left in is not paid yet", name=employee.name),
                note=_("They left on %(day)s with no End-of-Service Settlement. Make one with "
                       "%(day)s as the last working day: it pays that month.",
                       day=record.left_date))
        return result
