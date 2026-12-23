"""The statutory figures a Retail Chain payslip is computed against, in one place.

Every number here comes from a law or a published decision, named beside it, so that whoever has
to change one next year changes it here and nowhere else. The figures that move by decision rather
than by statute -- the insurance wage bounds, which the National Social Insurance Authority raises
every January -- and the insurance rates are HR's settings (Payroll -> Social Insurance Settings),
so a new year or a new law is data entry rather than a deployment.

WHAT WAS CHECKED, AND AGAINST WHAT
  * Income tax brackets and the loss of the lower brackets above EGP 600,000: Income Tax Law
    91/2005, Article 8, as amended by Law 7/2024 (in force from March 2024).
  * Personal exemption EGP 20,000 a year: the same law, Article 13(1), as amended by Law 7/2024.
  * Social insurance 11% (employee) and 18.75% (employer) of the insurance wage: Social Insurance
    and Pensions Law 148/2019.
  * Insurance wage bounds for 2026, EGP 2,700 to 16,700 a month: National Social Insurance
    Authority, announced, effective.
  * A penalty deduction capped at five days' wage for one violation and in one month: Labour
    Law 14/2025, Article 143; one penalty per violation: Article 140.
"""
import logging

from odoo import _, api, models

_logger = logging.getLogger(__name__)

# Annual taxable income, in bands: (upper bound of the band, rate). None is "and above".
TAX_BRACKETS = (
    (40000.0, 0.0),
    (55000.0, 0.10),
    (70000.0, 0.15),
    (200000.0, 0.20),
    (400000.0, 0.225),
    (1200000.0, 0.25),
    (None, 0.275),
)

# Above EGP 600,000 a year the lower bands are withdrawn: the whole of the income up to the named
# threshold is taxed at the rate given, and the bands above it apply as normal. Law 7/2024.
# (income above this, taxed from zero up to this threshold, at this rate)
TAX_BRACKET_WITHDRAWAL = (
    (1200000.0, 1200000.0, 0.25),
    (900000.0, 400000.0, 0.225),
    (800000.0, 200000.0, 0.20),
    (700000.0, 70000.0, 0.15),
    (600000.0, 55000.0, 0.10),
)

PERSONAL_EXEMPTION = 20000.0

# What the social insurance settings start on: the 2026 bounds and the rates of Law 148/2019, the
# rates in percent. HR keeps them in Payroll -> Social Insurance Settings, and they carry on from
# month to month and year to year as they are: when the Authority moves the bounds or the law the
# rates, HR types the new figures in. They apply only to the employees marked insured, and nobody is
# insured yet.
INSURANCE_DEFAULTS = {
    'wage_min': 2700.0,
    'wage_max': 16700.0,
    'employee_rate': 11.0,
    'employer_rate': 18.75,
}
INSURANCE_PARAM = 'ar_payroll.insurance_%s'

PENALTY_MONTHLY_CAP_DAYS = 5.0


def annual_income_tax(taxable):
    """Tax on one year's taxable income (after the personal exemption), per Article 8."""
    if taxable <= 0:
        return 0.0
    for above, threshold, rate in TAX_BRACKET_WITHDRAWAL:
        if taxable > above:
            tax = min(taxable, threshold) * rate
            lower = threshold
            break
    else:
        tax, lower = 0.0, 0.0
    for upper, rate in TAX_BRACKETS:
        if upper is not None and upper <= lower:
            continue
        top = taxable if upper is None else min(taxable, upper)
        if top > lower:
            tax += (top - lower) * rate
            lower = top
        if upper is None or taxable <= upper:
            break
    return tax


def monthly_income_tax(monthly_taxable):
    """The month's withholding: the month annualised, less the personal exemption, taxed, and a
    twelfth of it withheld -- the method the Tax Authority uses for monthly salaries."""
    annual = monthly_taxable * 12.0 - PERSONAL_EXEMPTION
    return round(annual_income_tax(annual) / 12.0, 2)


# The gross-up below iterates until it stops moving. Each pass adds the tax from the previous
# pass back into the base, so the correction shrinks by roughly the marginal rate each time:
# at 22.5% that is a factor of about 4.5 a pass, which needs eleven or so passes to get under
# half a piaster -- not the four an earlier version of this comment claimed, and the suite
# caught the difference as a 12-piaster error. The loop is bounded only so that a bracket
# change can never turn it into an infinite one; it exits on convergence long before.
GROSS_UP_TOLERANCE = 0.005
GROSS_UP_MAX_PASSES = 40


def monthly_income_tax_grossed_up(monthly_taxable):
    """The month's withholding when the COMPANY bears the tax instead of the employee.

    WHY THIS IS NOT THE SAME NUMBER AS monthly_income_tax
    The owner's rule is that salary income tax is the company's own liability and
    never comes out of what the employee is paid. Law 91/2005 treats a tax the employer pays on
    an employee's behalf as a cash benefit accruing to that employee, so it is itself part of
    their taxable income. The base is therefore not the pay alone -- it is the pay plus the tax
    being paid on it, which is circular and settles by iteration.

    Taking it literally (the owner's instruction for the tax and insurance rules) means the
    figure declared and remitted is the grossed-up one. Computing the tax on the bare pay, as
    monthly_income_tax does, understates what is owed -- it costs the employee nothing and leaves
    a shortfall with the Tax Authority.

    Whether the correct treatment is this gross-up or an add-back disallowed as a deductible
    expense is an accounting decision, not an engineering one, and it is open with the accountant
    (docs/reference/16-open-questions.md). So the choice is a company setting and this is one
    half of it; monthly_income_tax is the other.
    """
    if monthly_taxable <= 0:
        return 0.0
    tax = monthly_income_tax(monthly_taxable)
    for _pass in range(GROSS_UP_MAX_PASSES):
        grossed = monthly_income_tax(monthly_taxable + tax)
        if abs(grossed - tax) < GROSS_UP_TOLERANCE:
            return grossed
        tax = grossed
    return tax


def lump_sum_income_tax(monthly_taxable, lump, grossed_up=False):
    """The tax on a one-off payment made with a month's salary -- unpaid leave paid in cash.

    Not monthly_income_tax on salary plus lump: that annualises the month, so a payment made once
    is taxed as if it came every month and lands in a bracket the person's year never reaches.
    Ten days' leave cash on a 9,000 wage was read as 36,000 a year of extra income. What the year
    actually owes for it is the difference between the tax on the year's salary with it and
    without it, and that difference is withheld in the month it is paid.

    With the company bearing the tax, the tax it pays on the lump is itself income and goes into
    the base, as monthly_income_tax_grossed_up does for the salary.
    """
    if lump <= 0:
        return 0.0
    salary_tax = monthly_income_tax_grossed_up(monthly_taxable) if grossed_up else 0.0
    year = (monthly_taxable + salary_tax) * 12.0 - PERSONAL_EXEMPTION

    def extra(amount):
        return annual_income_tax(year + amount) - annual_income_tax(year)

    tax = extra(lump)
    if grossed_up:
        for _pass in range(GROSS_UP_MAX_PASSES):
            grossed = extra(lump + tax)
            if abs(grossed - tax) < GROSS_UP_TOLERANCE:
                tax = grossed
                break
            tax = grossed
    return round(tax, 2)


class RetailPayrollLaw(models.AbstractModel):
    """The legal reference printed beside every payslip line, and the social insurance settings."""
    _name = 'retail.payroll.law'
    _description = "Payroll statutory references"

    @api.model
    def _insurance_settings(self):
        """{'wage_min', 'wage_max', 'employee_rate', 'employer_rate'}: HR's settings, each one
        not set falling back to INSURANCE_DEFAULTS. The rates are in percent."""
        parameters = self.env['ir.config_parameter'].sudo()
        settings = {}
        for key, default in INSURANCE_DEFAULTS.items():
            value = parameters.get_param(INSURANCE_PARAM % key)
            try:
                settings[key] = float(value) if value else default
            except ValueError:
                _logger.warning("retail payroll: the insurance setting %s is not a number: "
                                "%r; using %s", key, value, default)
                settings[key] = default
        return settings

    @api.model
    def _reference(self, code, gross_up=False, rates=None):
        """The reference for one rule code, in the reader's language. The tax text follows the
        company's gross-up switch: it must not claim a treatment the payslip did not apply. The
        insurance texts name `rates`, the ones the payslip was computed on, or today's settings."""
        if code == 'TAX':
            text = _(
                "Income Tax Law 91/2005 as amended by Law 7/2024 (Articles 8 and 13): the month's "
                "taxable pay annualised, less the EGP 20,000 personal exemption, taxed by bracket, "
                "one twelfth withheld. Borne and remitted by the company; never deducted from the "
                "employee's net.")
            if gross_up:
                text += _(
                    " Because the company bears it, the tax is itself a taxable cash benefit of "
                    "the employee and is included in the base (grossed up).")
            return text
        # The rates are HR's settings, so the text names the ones the payslip was computed on: a
        # confirmed payslip keeps saying them after HR changes the settings.
        if code in ('SIEE', 'SIER'):
            rates = rates or self._insurance_settings()
        if code == 'SIEE':
            return _(
                "Social Insurance and Pensions Law 148/2019: the employee's %(rate)s%% share of "
                "the insurance wage, kept inside the minimum and maximum in the social insurance "
                "settings.", rate='%g' % rates['employee_rate'])
        if code == 'SIER':
            return _(
                "Social Insurance and Pensions Law 148/2019: the employer's %(rate)s%% share of "
                "the insurance wage. Paid by the company, not deducted from the employee.",
                rate='%g' % rates['employer_rate'])
        return {
            'BASIC': _(
                "Labour Law 14/2025: the agreed wage, for the days of this financial month the "
                "employment covered. Daily wage = monthly wage / 30, in every month whatever its "
                "length, as set by the company."),
            'TRANSPORT': _(
                "The fixed monthly transport allowance on the employee's file, for the days of "
                "this month the employee was employed (allowance / 30 x days employed), plus "
                "approved travel and branch-transfer requests whose journey ended "
                "in this month."),
            'OT': _(
                "Labour Law 14/2025, overtime: hours the operations manager gave final approval to "
                "in this month."),
            'ADJ_ADD': _("A manual addition by HR on this payslip, with its written reason."),
            'BONUS': _("A bonus HR entered on this payslip, with its written reason, approved "
                       "with the payslip."),
            'INCENTIVE': _("Incentives HR entered on this payslip, with their written reason, "
                           "approved with the payslip."),
            'LEAVE_CASH': _(
                "Work regulation, clause 10: unused annual leave HR decided to pay in cash, at the "
                "daily wage."),
            'HOLIDAY_CASH': _(
                "Company rule: an official holiday worked, or falling on the weekly rest day or "
                "during leave, earns a day of official holiday balance for the year; the balance "
                "HR asked to pay in cash and the General Manager approved, at the daily wage."),
            'UNPAID': _(
                "Unpaid leave: the days it covers in this month, at the daily wage."),
            'SICK': _(
                "Sick leave: Labour Law 14/2025, Article 131 - leave as fixed by the medical "
                "authority, with wage compensation as set by the Social Insurance and Pensions "
                "Law 148/2019: 75% of the daily wage for the first 90 days, then 85%. This line "
                "is the part of the wage that is not paid."),
            'ABS': _(
                "Company penalty regulation, item 6 (absence without permission): one day's wage "
                "for the day not worked, plus half a day's penalty. Labour Law 14/2025, Articles "
                "138-143."),
            'LATE': _(
                "Company regulation on lateness and permissions (in force 2026-09-21): a monthly "
                "permission balance first, then a written warning, then a quarter day (under an "
                "hour) or half a day (an hour or more). Labour Law 14/2025, Articles 138-143."),
            'MANUAL': _(
                "Days HR deducted by hand on attendance days, each with its written reason. Not a "
                "penalty: outside the five-day monthly cap."),
            'MOTAMMEM': _(
                "Time not worked: the minutes between leaving and the end of the "
                "shift, or short of the full day when no shift was set, past the grace period, at "
                "the basic wage over 30 days, over the full day's hours, over 60. Wage for time "
                "not worked, not a penalty."),
            'MISSP': _(
                "Company regulation on forgotten punches (in force 2026-09-21): a warning the first "
                "time in the month, a quarter day the second, half a day from the third. Labour "
                "Law 14/2025, Articles 138-143."),
            'PEN': _(
                "Deductions the branch accountant recorded and had approved in this month: "
                "penalties (Labour Law 14/2025, Articles 138-143, written investigation above one "
                "day) and recovery of till shortages or damaged goods."),
            'CAP': _(
                "Labour Law 14/2025, Article 143: a deduction penalty may not exceed five days' "
                "basic wage for one violation, and penalties deducted in one month may not exceed "
                "five days' wage (Article 140: one penalty per violation). Anything above that is "
                "not deducted."),
            'ADJ_DED': _("A manual deduction by HR on this payslip, with its written reason."),
            'ADV': _(
                "This month's scheduled instalment of a salary advance. Labour Law 14/2025, Article "
                "113: repayment of a loan from the employer may not take more than 10% of the "
                "wage."),
            'GROSS': _("Everything earned in the month before any deduction."),
            'NET': _("What the employee is paid: the gross less every deduction above."),
        }.get(code, '')
