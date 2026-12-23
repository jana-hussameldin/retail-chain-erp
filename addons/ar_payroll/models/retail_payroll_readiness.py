"""Who cannot be paid correctly yet, and why.

A payslip for an employee with no wage comes out empty, one with no contract start counts every
hour as overtime, one with no job falls back to the default overtime class, and one with no
national ID cannot go on the tax or insurance returns. Each of these fails without an error. The
fields were reminded about one by one (phone and national ID on the employee), but nothing said
"these people are not ready for payroll" in one place before the month is closed.

HR only: the gaps name the wage, which rule 10 keeps from anybody below them.
"""
from odoo import _, api, fields, models

# The domain on hr.employee for each gap; hr.version's fields reach the employee through
# _inherits, so each is a plain domain. Kept in step with the labels in the compute below.
PAYROLL_GAP_DOMAINS = [
    [('wage', '<=', 0)],
    [('contract_date_start', '=', False)],
    [('job_id', '=', False)],
    ['&', ('is_foreign_worker', '=', False), '|', ('identification_id', '=', False),
     ('identification_id', '=', '')],
]


class HrEmployeePayrollReadiness(models.Model):
    _inherit = 'hr.employee'

    retail_payroll_gaps = fields.Char(
        string="Missing for payroll", compute='_compute_retail_payroll_gaps',
        groups='hr.group_hr_user',
        help="What this employee's payslip still needs: without it the payslip is wrong without "
             "saying so.")
    retail_payroll_ready = fields.Boolean(
        string="Ready for payroll", compute='_compute_retail_payroll_gaps',
        search='_search_retail_payroll_ready', groups='hr.group_hr_user')

    @api.depends('wage', 'contract_date_start', 'job_id', 'identification_id', 'is_foreign_worker',
                 'retail_is_executive')
    def _compute_retail_payroll_gaps(self):
        for employee in self:
            facts = employee.sudo()
            # The owner and the senior management are not on the payroll run, so nothing is missing
            # for it.
            gaps = [] if facts.retail_is_executive else [label for label, missing in (
                (_("No salary"), (facts.wage or 0) <= 0),
                (_("No contract start date"), not facts.contract_date_start),
                (_("No job position"), not facts.job_id),
                (_("No national ID"), not facts.is_foreign_worker
                 and not (facts.identification_id or '').strip()),
            ) if missing]
            employee.retail_payroll_gaps = ' · '.join(gaps)
            employee.retail_payroll_ready = not gaps

    @api.model
    def _retail_not_ready_domain(self):
        domain = []
        for gap in PAYROLL_GAP_DOMAINS:
            domain = ['|'] + domain + gap if domain else list(gap)
        return ['&', ('retail_is_executive', '=', False)] + domain

    def _search_retail_payroll_ready(self, operator, value):
        # Odoo 19 hands a search method ('in', {True}) / ('not in', {False}) for '=' and '!='.
        if operator not in ('in', 'not in'):
            return NotImplemented
        values = set(value) if not isinstance(value, (bool, int)) else {value}
        values = {bool(v) for v in values}
        if operator == 'not in':
            values = {True, False} - values
        not_ready = self._retail_not_ready_domain()
        if values == {True, False}:
            return []
        if not values:
            return [('id', '=', False)]
        return ['!'] + not_ready if True in values else not_ready
