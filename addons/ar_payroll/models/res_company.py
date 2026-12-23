from odoo import fields, models


class ResCompany(models.Model):
    """Payroll choices that belong to the company rather than to any one payslip.

    Set once, on the group's root company. Every branch is a company of its own and every payslip
    sits in its employee's branch, so a switch read from the payslip's company was one the parent's
    setting never reached: gross-up ticked on the parent, and a branch payslip still taxed the bare
    pay. Read through _retail_payroll_settings, the page shows on the root company alone.
    """
    _inherit = 'res.company'

    def _retail_payroll_settings(self):
        """The company whose payroll switches apply to this one: the root of its group."""
        self.ensure_one()
        return self.sudo().root_id or self.sudo()

    # WHY THIS IS A SETTING AND NOT A DECISION TAKEN IN CODE The owner's rule is that salary income
    # tax is the company's liability and never reduces what the employee is paid. Law 91/2005 then
    # treats that borne tax as a taxable benefit of the employee, so the base for it includes the
    # tax itself -- an iterative gross-up, which is what
    # retail_payroll_law.monthly_income_tax_grossed_up does. The alternative accounting treatment is
    # to tax the bare pay and carry the borne tax as a non-deductible expense instead of grossing it
    # up. Which of the two is right is the accountant's call, not ours, and it is open
    # (docs/reference/16-open-questions.md). Until it is answered, both are available and the
    # company says which it uses, so answering the question is a tick box rather than a code change
    # -- and whichever is chosen, the figure is one the company can point at a rule for. WHY THE
    # DEFAULT IS OFF EVEN THOUGH THE GROSS-UP IS THE LITERAL READING Turning it on raises the tax
    # figure the company declares and remits on every payslip. It takes nothing from any employee --
    # the net is identical either way -- but it is a change to a number on a live system, made on a
    # question the accountant has not answered yet. So the capability ships and the figure does not
    # move until somebody decides it should. Flipping this is then a tick box rather than a code
    # change, and the test suite covers both sides.
    retail_tax_gross_up = fields.Boolean(
        string="Gross Up the Tax the Company Bears",
        default=False,
        help="The company bears the employees' salary income tax. Law 91/2005 counts a tax "
             "paid on an employee's behalf as part of their taxable income, so strictly the tax "
             "is computed on the pay plus the tax itself. Leaving this off computes it on the "
             "pay alone, which is the lower figure. Either way the employee's net is the same -- "
             "this only changes what the company declares. Waiting on the accountant.")

    # WHY PAYROLL DOES NOT REFUSE AN OPEN ATTENDANCE MONTH BY DEFAULT A confirmed payslip is never recomputed,
    # so confirming one while its attendance days can still be rejudged or waived settles a month on
    # provisional figures. That is a real finding and the first fix for it refused the confirm outright. That
    # default was wrong, and the test suite is what said so: no month has ever been closed on this system
    # (closing is the owner's action alone), so refusing by default means nobody carrying a single deduction
    # can be paid at all. A control that makes payroll impossible does not get used, it gets worked around. So
    # the fact is recorded instead of the act being blocked: a payslip confirmed over an open month is stamped
    # as such, permanently and visibly, on the payslip, in the payslip list and as a search filter there. The
    # accountant can see exactly which settled months rest on figures that could still have moved, which is
    # what the finding was actually about. Once the owner starts closing months, this switch turns it back
    # into a refusal.
    retail_require_closed_month = fields.Boolean(
        string="Refuse Payroll Until the Attendance Month Is Closed",
        default=False,
        help="Off: a payslip may be confirmed while its attendance month is still open, and is "
             "permanently stamped as having been. On: confirming is refused instead. Turn it on "
             "once closing the attendance month every month is part of the routine.")
