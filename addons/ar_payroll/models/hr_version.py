from datetime import timedelta

from odoo import api, fields, models

PAYROLL_OFFICER_GROUP = 'ar_payroll.group_payroll_officer'
# Owner and the wage is paid over a 30-day month, whatever the month's length -- 28, 30 or 31 days,
# the full month is 30 and one day is the wage over 30. It replaced the scheduled working days of
# each month (26 or 27), which employees read as "they only pay 26".
PAYROLL_MONTH_DAYS = 30
MANAGER_GATED = 'hr.group_hr_manager'


def grant_payroll_officer_contract_access(model):
    """Let the Payroll Officer group READ the contract fields hr gates to HR Manager.

    WHY THIS IS NEEDED AT ALL, AND WHY ADDING THE GROUP TO _PAY_READERS WAS NOT ENOUGH
    _PAY_READERS gates OUR five fields. Odoo's own wage, contract_wage, contract_date_start,
    contract_date_end, struct_id and the is_* contract flags are gated to hr.group_hr_manager by
    hr itself, and the payroll engine reads nearly all of them: _get_contracts alone touches the
    dates and the flags. So a Payroll Officer who had been added to _PAY_READERS still could not
    generate a payslip -- which is exactly what the suite reported.

    Every manager-gated field on hr.version rather than a hand-written list, because this model
    IS the contract: its manager-gated fields are the pay and the dates, which is a payroll
    officer's whole remit. A list would also rot silently the next time hr adds a field the
    engine reads. Called for hr.employee too: hr mirrors exactly these
    contract fields onto the employee card, gated the same way, and the Payroll Setup page is
    built on the card -- so without this the page opened to an HR officer with its wage and
    dates stripped out. hr.employee's own manager-gated fields are those mirrors and nothing
    else; the national ID and the private address are hr.group_hr_user's and stay where they were.

    A field's `groups` gates reading and writing alike, and hr.version's ACL is hr.group_hr_user's,
    which every payroll officer holds: so an HR officer writes the pay and the dates too, from the
    Payroll Setup page, and a changed wage goes through the General Manager's
    hold in retail_gm_gaps. Somebody with the group and no HR role still reads only.
    """
    from odoo.addons.ar_hr.models.hr_version import _widen_field_groups

    gated = tuple(name for name, field in model._fields.items()
                  if field.groups and MANAGER_GATED in field.groups.split(','))
    _widen_field_groups(model, PAYROLL_OFFICER_GROUP, gated)


class HrVersion(models.Model):
    """The pay a version of an employment carries: basic, plus one allowance.

    Confirmed with the user: the monthly salary is the BASIC WAGE PLUS A TRANSPORT ALLOWANCE and
    nothing else. No housing, no food. So exactly one allowance field exists here rather than a
    generic table of them.

    WHY ONE NAMED FIELD AND NOT A LINE TABLE
    ----------------------------------------
    A table of arbitrary allowances is more "flexible" and worse: it invites somebody to type
    "housing" into it, which the company does not pay, and it makes the salary structure depend on
    data entry rather than on a rule. One named field says what the company actually pays, and a
    second allowance later is a field plus a rule -- a small, deliberate change, which is the right
    size of effort for changing what everybody is paid.

    Travel and transfer allowances are claimed per journey against tickets and live in
    ar_travel/retail.travel.allowance.request; this field is the fixed monthly figure. Both
    reach the same TRANSPORT line on the payslip -- confirmed with the user that the
    two are additive, not a choice between them: a standing allowance and an approved journey in
    the same month both get paid, on the same line.
    """
    _inherit = 'hr.version'

    def _register_hook(self):
        super()._register_hook()
        grant_payroll_officer_contract_access(self)

    # Who may read what an employee is paid. Odoo's own `wage` is HR-manager only; these five sat
    # beside it with no groups at all, so anybody who may list staff could read every one of them. A
    # team leader sees their people, not their pay, their bank or their insurance registration.
    # group_payroll_officer joined the list by the owner's decision that every HR officer runs
    # payroll. It cannot be left out: the figure being read IS the wage, so a payroll officer who
    # cannot see it cannot run a month. That decision widens who sees pay from "the owner and the
    # two manager roles" to "everyone in HR", which is a real change and is why it is written here
    # with the date rather than slipped in through an implied group.
    _PAY_READERS = ('hr.group_hr_manager,payroll.group_payroll_user,'
                    'ar_hr.group_finance_manager,ar_hr.group_ceo,ar_hr.group_executive_viewer,'
                    'ar_payroll.group_payroll_officer')

    @api.model_create_multi
    def create(self, vals_list):
        # One structure for the whole company: struct_id is filled in here rather than left to
        # whoever is creating the contract, and the view hides it behind readonly so nobody is
        # offered a choice that does not exist. setdefault rather than an unconditional overwrite,
        # so an explicit value passed some other way still wins.
        structure = self.env.ref('ar_payroll.structure_retail', raise_if_not_found=False)
        if structure:
            for values in vals_list:
                values.setdefault('struct_id', structure.id)
        return super().create(vals_list)

    # Restored. Removed on the reasoning that a writable box paying nothing (the TRANSPORT rule at
    # the time read only this field) invites somebody to fill it in and expect money -- see
    # migrations/19.0.1.3.0/post-drop_fixed_transport.py for that history. The reasoning no longer
    # applies: the rule now pays this field AND any approved travel/transfer request for the period,
    # so a value here is never dead data again.
    retail_transport_allowance = fields.Monetary(
        string="Transport Allowance",
        groups=_PAY_READERS,
        tracking=True,
        help="The fixed monthly transport allowance, paid every month alongside the basic wage. "
             "This adds to, rather than replaces, any approved travel or branch-transfer "
             "allowance that ended in the same payslip period -- both land on the same TRANSPORT "
             "line.")

    # Added importing branch staff from the pre-Odoo HR sheet, which records both how pay is
    # disbursed and, for a bank transfer, which account it goes to. Lives here rather than on
    # hr.employee because it is a property of the pay itself and can change between contract
    # versions -- moving from cash to bank transfer is exactly the kind of change a new version
    # exists to date-stamp.
    retail_payment_method = fields.Selection(
        groups=_PAY_READERS,
        selection=[('cash', "Cash"), ('bank_transfer', "Bank Transfer")],
        string="Salary Payment Method",
        tracking=True,
    )
    retail_bank_account_number = fields.Char(
        groups=_PAY_READERS,
        string="Bank Account Number",
        tracking=True,
        help="Required when the payment method is Bank Transfer. Not validated against any "
             "particular bank's format -- the sheet this was imported from carries numbers from "
             "several banks with no common shape.")

    # A Float with four decimals, NOT a Monetary: Monetary rounds to the currency's two decimals,
    # and this figure is then MULTIPLIED by a number of days -- a rate rounded before it is
    # multiplied produces a line whose own figures do not reconcile. Walked into this twice now.
    retail_daily_rate = fields.Float(
        groups=_PAY_READERS,
        string="Daily Rate", digits=(16, 4),
        compute='_compute_retail_daily_rate',
        help="The daily wage: the basic wage divided by 30, in every month whatever its length. "
             "What a day of absence costs and what a deduction expressed in days is converted at. "
             "The transport allowance is excluded.")

    @api.depends('wage')
    def _compute_retail_daily_rate(self):
        for version in self:
            version.retail_daily_rate = version._retail_cycle_daily_rate()

    retail_insurance_wage = fields.Monetary(
        groups=_PAY_READERS,
        string="Insurance Wage", tracking=True,
        help="The monthly wage the employee is registered on with Social Insurance (Law "
             "148/2019). The payslip takes the employee's share of it and records the company's, at "
             "the rates and inside the minimum and maximum of Payroll > Social Insurance "
             "Settings. Only used while the employee is marked insured.")

    def _retail_working_days(self, date_from, date_to):
        """Days between the two dates, both included, that the employee's working schedule
        expects them at work. The weekday pattern of the schedule, and nothing else: public
        holidays are paid days, so they are counted like any other working day."""
        self.ensure_one()
        if not (date_from and date_to) or date_to < date_from:
            return 0
        calendar = (self.resource_calendar_id or self.employee_id.resource_calendar_id
                    or self.company_id.resource_calendar_id)
        weekdays = {int(a.dayofweek) for a in calendar.attendance_ids} if calendar else set()
        if not weekdays:
            weekdays = set(range(7))
        return sum(1 for offset in range((date_to - date_from).days + 1)
                   if (date_from + timedelta(days=offset)).weekday() in weekdays)

    def _retail_cycle_daily_rate(self, date_from=None, date_to=None):
        """What one day is worth: the monthly wage over 30, in every month whatever its length
. Every figure counted in days on the payslip -- a late start, an
        absence, a penalty, the five-day cap -- is converted at this one rate. The dates are kept
        for the callers that pass the month; the rate no longer depends on it."""
        self.ensure_one()
        return (self.wage or 0.0) / PAYROLL_MONTH_DAYS

    @api.model
    def _retail_paid_month_days(self, date_from, date_to, employed_from, employed_to):
        """Of the 30 days the month counts as, the ones the person is paid for. A whole month is
        30 whether it has 28 days or 31. A part month -- joined or left inside it -- is the
        calendar days actually employed, Fridays included, at most 30."""
        if not (date_from and date_to and employed_from and employed_to) \
                or employed_to < employed_from:
            return 0
        if employed_from <= date_from and employed_to >= date_to:
            return PAYROLL_MONTH_DAYS
        employed = (min(employed_to, date_to) - max(employed_from, date_from)).days + 1
        return min(max(employed, 0), PAYROLL_MONTH_DAYS)
